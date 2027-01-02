"""SQLite WAL 持久化存储：事务、短写、乐观锁、变更历史、备份与主机报告导入。"""

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from typing import Any
from uuid import uuid4

from .classification import ClassificationMixin, ensure_classification_schema
from .device_tokens import DeviceTokensMixin, ensure_device_tokens_schema
from .discovery_store import DiscoveryMixin, ensure_discovery_schema, hydrate_discovery_map
from .network_relations import build_network_summary
from .network_relations_store import (
    NetworkRelationsMixin,
    ensure_network_relations_schema,
    ensure_network_relations_v4_columns,
    hydrate_network_map,
    mark_dangling_network_references,
)
from .reports import canonical_report_fingerprint, parse_host_report
from .service_curation import classify_service_tier, summarize_device_services
from .ssh_binding import row_to_binding
from .schema import (
    APIError,
    DEVICE_CREATE_KEYS,
    DEVICE_GROUPS,
    DEVICE_STATES,
    DEVICE_UPDATE_KEYS,
    INVENTORY_STATES,
    OS_STALE_AFTER_SECONDS,
    REPORT_STALE_AFTER_SECONDS,
    SCHEMA_VERSION,
    address_list_from_records,
    check_known_keys,
    clean_bool,
    clean_id,
    clean_int,
    clean_str,
    clean_string_list,
    clean_enum,
    default_os,
    normalize_address_records,
    parse_iso_dt,
    parse_timestamp,
    utc_now_iso,
    validate_links,
    validate_os_patch,
    validate_photo_key,
    validate_placement_patch,
    validate_services,
)

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL,
    note TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL DEFAULT 1,
    name TEXT NOT NULL,
    kind TEXT,
    device_group TEXT NOT NULL,
    model TEXT,
    photo TEXT,
    room TEXT,
    zone TEXT,
    slot TEXT,
    connection TEXT,
    gateway TEXT,
    dns TEXT,
    state TEXT NOT NULL DEFAULT 'unknown',
    seen_at TEXT,
    inventory TEXT NOT NULL DEFAULT 'uncollected',
    services_collected INTEGER NOT NULL DEFAULT 0,
    services_collected_at TEXT,
    services_source TEXT,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    addresses_json TEXT NOT NULL DEFAULT '[]',
    os_json TEXT NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS services (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    type TEXT,
    version TEXT,
    environment TEXT,
    endpoint TEXT,
    source TEXT,
    at TEXT,
    pinned INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'unknown',
    expected_state TEXT,
    confirmation TEXT NOT NULL DEFAULT 'manual',
    origin TEXT NOT NULL DEFAULT 'manual',
    managed_source TEXT,
    checks_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_services_device ON services(device_id);

CREATE TABLE IF NOT EXISTS links (
    id TEXT PRIMARY KEY,
    from_device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    to_device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    label TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT 'manual',
    source TEXT,
    at TEXT,
    CHECK (from_device_id != to_device_id),
    UNIQUE (from_device_id, to_device_id)
);
CREATE INDEX IF NOT EXISTS idx_links_from ON links(from_device_id);
CREATE INDEX IF NOT EXISTS idx_links_to ON links(to_device_id);

CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    source TEXT NOT NULL,
    provenance TEXT NOT NULL,
    confirmation_status TEXT NOT NULL,
    reported_at TEXT,
    received_at TEXT NOT NULL,
    applied INTEGER NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    conflicts_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reports_device_fp ON reports(device_id, fingerprint);
CREATE INDEX IF NOT EXISTS idx_reports_device_time ON reports(device_id, received_at DESC);

CREATE TABLE IF NOT EXISTS history_events (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    observed_at TEXT,
    device_id TEXT,
    service_id TEXT,
    path_id TEXT,
    category TEXT NOT NULL,
    field TEXT,
    old_value_json TEXT,
    new_value_json TEXT,
    source TEXT,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_device ON history_events(device_id, at DESC);
CREATE INDEX IF NOT EXISTS idx_history_time ON history_events(at DESC);
"""

DEVICE_MERGES_SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS device_merges (
    id TEXT PRIMARY KEY,
    target_device_id TEXT NOT NULL,
    source_device_id TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    undone_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_device_merges_target ON device_merges(target_device_id, created_at DESC);
"""

MERGE_DEVICE_KEYS = frozenset({"sourceDeviceId"})


def ensure_device_merges_schema(conn: sqlite3.Connection) -> None:
    """幂等创建 schema v4 设备合并快照表。"""
    for statement in DEVICE_MERGES_SCHEMA_V4.split(";"):
        stmt = statement.strip()
        if stmt:
            conn.execute(stmt)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def _insert_row_dict(conn: sqlite3.Connection, table: str, data: dict[str, Any], *, replace: bool = False) -> None:
    cols = list(data.keys())
    placeholders = ",".join("?" for _ in cols)
    col_sql = ",".join(cols)
    verb = "INSERT OR REPLACE" if replace else "INSERT"
    conn.execute(f"{verb} INTO {table}({col_sql}) VALUES ({placeholders})", [data[c] for c in cols])


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except ValueError:
        return fallback


def _os_identity(os_obj: dict[str, Any]) -> tuple[Any, ...]:
    return (
        os_obj.get("id"),
        os_obj.get("name"),
        os_obj.get("version"),
        os_obj.get("build"),
        os_obj.get("kernel"),
        os_obj.get("cpuArch"),
        os_obj.get("productType"),
    )


def _os_evidence_snapshot(os_obj: dict[str, Any]) -> dict[str, Any]:
    return {
        k: os_obj.get(k)
        for k in (
            "id", "name", "version", "edition", "release", "build", "kernel",
            "arch", "cpuArch", "processArch", "productType", "confidence", "source", "at",
        )
    }


def _extract_hardware_model(payload_json: str | None) -> str | None:
    payload = _loads(payload_json, {})
    if isinstance(payload, dict):
        hw = payload.get("hardwareModel")
        if isinstance(hw, str) and hw.strip():
            return hw.strip()
    return None


def _service_summary(svc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": svc.get("id"),
        "name": svc.get("name"),
        "type": svc.get("type"),
        "version": svc.get("version"),
        "environment": svc.get("environment"),
        "endpoint": svc.get("endpoint"),
        "state": svc.get("state"),
        "expectedState": svc.get("expectedState"),
        "confirmation": svc.get("confirmation"),
        "at": svc.get("at"),
        "source": svc.get("source"),
    }


def _service_semantic_summary(svc: dict[str, Any]) -> dict[str, Any]:
    """去除周期性心跳时间戳 `at` 后的语义摘要，用于 history_events 去重。"""
    summary = _service_summary(svc)
    summary.pop("at", None)
    return summary


def _service_ownership_summary(svc: dict[str, Any]) -> dict[str, Any]:
    summary = _service_summary(svc)
    summary.pop("expectedState", None)
    return summary


class InventoryStore(ClassificationMixin, DiscoveryMixin, NetworkRelationsMixin, DeviceTokensMixin):
    """面向设备清单、空间位置、服务、接入关系、只读主机报告与第一层发现的 SQLite 存储。"""

    def __init__(self, data_dir: Path, *, read_only: bool = False):
        self.data_dir = Path(data_dir)
        self.db_path = self.data_dir / "lan.db"
        self.read_only = read_only
        if not read_only:
            self._prepare_dir()
            self._init_schema()
        elif self.db_path.exists():
            self._verify_schema_version()

    def _prepare_dir(self) -> None:
        if self.data_dir.exists() and not self.data_dir.is_dir():
            raise RuntimeError(f"LAN_DATA_DIR 不是目录：{self.data_dir}")
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o750)
        if self.db_path.is_symlink():
            raise RuntimeError(f"拒绝使用符号链接数据库文件：{self.db_path}")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=5.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _verify_schema_version(self) -> None:
        conn = self._connect()
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"数据库结构版本（{version}）高于当前程序支持版本（{SCHEMA_VERSION}），已拒绝打开"
                )
        finally:
            conn.close()

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"数据库结构版本（{version}）高于当前程序支持版本（{SCHEMA_VERSION}），已拒绝打开"
                )
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = FULL")
            if version == 0:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for statement in SCHEMA_V1.split(";"):
                        stmt = statement.strip()
                        if stmt:
                            conn.execute(stmt)
                    ensure_discovery_schema(conn)
                    ensure_network_relations_schema(conn)
                    ensure_network_relations_v4_columns(conn)
                    ensure_device_merges_schema(conn)
                    ensure_device_tokens_schema(conn)
                    ensure_classification_schema(conn)
                    conn.execute(
                        "INSERT OR IGNORE INTO schema_migrations(version, applied_at, note) VALUES (?, ?, ?)",
                        (SCHEMA_VERSION, utc_now_iso(), "initial inventory, host report, discovery, network relations, device merges and device tokens schema"),
                    )
                    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                    conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            else:
                # 兼容既有 v1/v2/v3 库：安全增量补列并创建缺失新表，已有设备/服务/报告/发现记录绝不被破坏。
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(services)").fetchall()}
                if "origin" not in cols:
                    conn.execute("ALTER TABLE services ADD COLUMN origin TEXT NOT NULL DEFAULT 'manual'")
                if "managed_source" not in cols:
                    conn.execute("ALTER TABLE services ADD COLUMN managed_source TEXT")
                if "expected_state" not in cols:
                    conn.execute("ALTER TABLE services ADD COLUMN expected_state TEXT")
                if version < SCHEMA_VERSION:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        if version < 2:
                            ensure_discovery_schema(conn)
                            conn.execute(
                                "INSERT OR IGNORE INTO schema_migrations(version, applied_at, note) VALUES (?, ?, ?)",
                                (2, utc_now_iso(), "layer-1 dynamic discovery tables"),
                            )
                        if version < 3:
                            ensure_network_relations_schema(conn)
                            conn.execute(
                                "INSERT OR IGNORE INTO schema_migrations(version, applied_at, note) VALUES (?, ?, ?)",
                                (3, utc_now_iso(), "network roles and routing/proxy relations tables"),
                            )
                        if version < 4:
                            ensure_network_relations_v4_columns(conn)
                            ensure_device_merges_schema(conn)
                            conn.execute(
                                "INSERT OR IGNORE INTO schema_migrations(version, applied_at, note) VALUES (?, ?, ?)",
                                (4, utc_now_iso(), "network_relations proxy_protocol column and device_merges table"),
                            )
                        if version < 5:
                            ensure_device_tokens_schema(conn)
                            conn.execute(
                                "INSERT OR IGNORE INTO schema_migrations(version, applied_at, note) VALUES (?, ?, ?)",
                                (5, utc_now_iso(), "scoped per-device collector tokens table"),
                            )
                        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                        conn.execute("COMMIT")
                    except BaseException:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise
                ensure_classification_schema(conn)
        finally:
            conn.close()

    @contextmanager
    def _read_conn(self):
        if self.read_only and not self.db_path.exists():
            yield None
            return
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write_tx(self):
        if self.read_only:
            raise APIError(403, "当前模式为只读，未开放写入权限", code="read_only")
        conn = self._connect()
        try:
            conn.execute("PRAGMA synchronous = FULL")
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def schema_version(self) -> int:
        with self._read_conn() as conn:
            if conn is None:
                return 0
            return int(conn.execute("PRAGMA user_version").fetchone()[0])

    def backup_to(self, destination: Path) -> Path:
        """使用 SQLite 在线备份接口生成一致快照。"""
        dest = Path(destination)
        if not self.db_path.exists():
            raise FileNotFoundError(f"数据库不存在：{self.db_path}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = self._connect()
        try:
            dst = sqlite3.connect(str(dest))
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        return dest

    def _record_event(
        self,
        conn: sqlite3.Connection,
        *,
        text: str,
        category: str,
        device_id: str | None = None,
        service_id: str | None = None,
        path_id: str | None = None,
        field: str | None = None,
        old_value: Any = None,
        new_value: Any = None,
        source: str | None = None,
        observed_at: str | None = None,
        at: str | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO history_events(
                id, at, observed_at, device_id, service_id, path_id,
                category, field, old_value_json, new_value_json, source, text
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _new_id("evt"),
                at or utc_now_iso(),
                observed_at,
                device_id,
                service_id,
                path_id,
                category,
                field,
                None if old_value is None else _dumps(old_value),
                None if new_value is None else _dumps(new_value),
                source,
                text,
            ),
        )

    def _is_stale(self, timestamp: str | None, *, threshold_seconds: int, now_dt: Any) -> bool:
        dt = parse_iso_dt(timestamp)
        if dt is None:
            return False
        return (now_dt - dt).total_seconds() > threshold_seconds

    def _row_to_service(self, row: sqlite3.Row, *, now_dt: Any = None) -> dict[str, Any]:
        keys = set(row.keys())
        origin = row["origin"] if "origin" in keys and row["origin"] else "manual"
        managed_source = row["managed_source"] if "managed_source" in keys else None
        at = row["at"]
        raw_state = row["state"]
        confirmation = row["confirmation"]
        stale = False
        state = raw_state
        if now_dt is not None and origin == "report":
            if at is None:
                if raw_state == "running":
                    state = "unknown"
            elif self._is_stale(at, threshold_seconds=REPORT_STALE_AFTER_SECONDS, now_dt=now_dt):
                stale = True
                if raw_state == "running":
                    state = "unknown"
        item: dict[str, Any] = {
            "id": row["id"],
            "name": row["name"],
            "type": row["type"],
            "version": row["version"],
            "environment": row["environment"],
            "endpoint": row["endpoint"],
            "source": row["source"],
            "at": at,
            "pinned": bool(row["pinned"]),
            "state": state,
            "expectedState": row["expected_state"] if "expected_state" in keys else None,
            "confirmation": confirmation,
            "origin": origin,
            "managedSource": managed_source,
            "stale": stale,
            "checks": _loads(row["checks_json"], []),
        }
        if stale and state != raw_state:
            item["lastState"] = raw_state
        return item

    def _row_to_link(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "from": row["from_device_id"],
            "to": row["to_device_id"],
            "label": row["label"],
            "evidence": row["evidence"],
            "source": row["source"],
            "at": row["at"],
        }

    def _row_to_event(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "at": row["at"],
            "observedAt": row["observed_at"],
            "text": row["text"],
            "deviceId": row["device_id"],
            "serviceId": row["service_id"],
            "pathId": row["path_id"],
            "category": row["category"],
            "field": row["field"],
            "oldValue": _loads(row["old_value_json"], None),
            "newValue": _loads(row["new_value_json"], None),
            "source": row["source"],
        }

    def _row_to_report_summary(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "deviceId": row["device_id"],
            "source": row["source"],
            "provenance": row["provenance"],
            "confirmationStatus": row["confirmation_status"],
            "reportedAt": row["reported_at"],
            "receivedAt": row["received_at"],
            "applied": bool(row["applied"]),
            "status": row["status"],
            "summary": row["summary"],
            "hardwareModel": _extract_hardware_model(row["payload_json"]),
            "conflicts": _loads(row["conflicts_json"], []),
        }

    def _compute_address_conflicts(
        self, conn: sqlite3.Connection, device_id: str | None = None
    ) -> dict[str, list[dict[str, Any]]]:
        rows = conn.execute("SELECT id, name, addresses_json FROM devices").fetchall()
        owners: dict[str, list[tuple[str, str]]] = {}
        for row in rows:
            recs = _loads(row["addresses_json"], [])
            for addr in address_list_from_records(recs):
                owners.setdefault(addr, []).append((row["id"], row["name"]))
        by_device: dict[str, list[dict[str, Any]]] = {}
        for addr, devs in owners.items():
            if len(devs) < 2:
                continue
            for dev_id, _ in devs:
                if device_id is not None and dev_id != device_id:
                    continue
                others = [{"id": oid, "name": oname} for oid, oname in devs if oid != dev_id]
                by_device.setdefault(dev_id, []).append({
                    "type": "address_reuse",
                    "field": "addresses",
                    "address": addr,
                    "otherDevices": others,
                    "message": f"地址 {addr} 同时登记在其他设备（{', '.join(o['name'] for o in others)}），未自动合并，请核对归属",
                })
        return by_device

    def _hydrate_devices(self, conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
        if not rows:
            return []
        ids = [r["id"] for r in rows]
        placeholders = ",".join("?" for _ in ids)
        now_dt = parse_iso_dt(utc_now_iso())
        svc_rows = conn.execute(
            f"SELECT * FROM services WHERE device_id IN ({placeholders}) ORDER BY pinned DESC, name ASC, id ASC",
            ids,
        ).fetchall()
        services_by_dev: dict[str, list[dict[str, Any]]] = {}
        for sr in svc_rows:
            services_by_dev.setdefault(sr["device_id"], []).append(self._row_to_service(sr, now_dt=now_dt))

        rpt_rows = conn.execute(
            f"""
            SELECT device_id, applied, reported_at, received_at, payload_json
            FROM reports WHERE device_id IN ({placeholders})
            ORDER BY applied DESC, received_at DESC, rowid DESC
            """,
            ids,
        ).fetchall()
        hw_by_dev: dict[str, str] = {}
        for rr in rpt_rows:
            dev_id = rr["device_id"]
            if dev_id in hw_by_dev:
                continue
            hw = _extract_hardware_model(rr["payload_json"])
            if hw:
                hw_by_dev[dev_id] = hw

        addr_conflicts = self._compute_address_conflicts(conn)
        disc_map = hydrate_discovery_map(conn, ids, now_dt=now_dt)
        roles_map, net_rels_map = hydrate_network_map(conn, ids, now_dt=now_dt)
        ssh_bindings_by_dev: dict[str, dict[str, Any]] = {}
        has_ssh_tbl = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ssh_bindings'"
        ).fetchone()
        if has_ssh_tbl is not None:
            b_rows = conn.execute(
                f"SELECT * FROM ssh_bindings WHERE device_id IN ({placeholders})",
                ids,
            ).fetchall()
            for br in b_rows:
                ssh_bindings_by_dev[br["device_id"]] = row_to_binding(br)
        result: list[dict[str, Any]] = []
        for row in rows:
            records = _loads(row["addresses_json"], [])
            os_obj = {**default_os(), **_loads(row["os_json"], {})}
            os_obj["stale"] = self._is_stale(os_obj.get("at"), threshold_seconds=OS_STALE_AFTER_SECONDS, now_dt=now_dt)
            disc = disc_map.get(row["id"])
            seen_at = row["seen_at"]
            raw_state = row["state"]
            if disc is not None:
                # 第一层发现投影：过期/缺失/仅缓存不伪装为在线；人工明确设置 state 时保持人工状态。
                if disc["managedState"]:
                    if disc["presence"] == "online":
                        state = "online"
                        freshness = "fresh"
                        device_stale = False
                    elif disc["presence"] == "offline":
                        state = "offline"
                        freshness = "fresh"
                        device_stale = False
                    elif disc["presence"] == "stale":
                        state = "unknown"
                        freshness = "stale"
                        device_stale = True
                    else:
                        state = "unknown"
                        freshness = "stale" if disc["stale"] else "unknown"
                        device_stale = bool(disc["stale"])
                else:
                    state = raw_state
                    if seen_at is None:
                        freshness = "unknown"
                        device_stale = False
                    elif self._is_stale(seen_at, threshold_seconds=REPORT_STALE_AFTER_SECONDS, now_dt=now_dt):
                        freshness = "stale"
                        device_stale = True
                    else:
                        freshness = "fresh"
                        device_stale = False
                if disc.get("lastSeenAt") and (
                    seen_at is None
                    or (parse_iso_dt(disc["lastSeenAt"]) and parse_iso_dt(seen_at) and parse_iso_dt(disc["lastSeenAt"]) > parse_iso_dt(seen_at))
                ):
                    seen_at = disc["lastSeenAt"]
            else:
                state = raw_state
                if seen_at is None:
                    freshness = "unknown"
                    device_stale = False
                elif self._is_stale(seen_at, threshold_seconds=REPORT_STALE_AFTER_SECONDS, now_dt=now_dt):
                    freshness = "stale"
                    device_stale = True
                else:
                    freshness = "fresh"
                    device_stale = False
            inventory = row["inventory"]
            if (
                bool(row["services_collected"])
                and row["services_collected_at"]
                and self._is_stale(row["services_collected_at"], threshold_seconds=REPORT_STALE_AFTER_SECONDS, now_dt=now_dt)
            ):
                inventory = "stale"
            conflicts = list(os_obj.get("conflicts") or []) + addr_conflicts.get(row["id"], [])
            dev_services = services_by_dev.get(row["id"], [])
            for svc in dev_services:
                svc["tier"] = classify_service_tier(svc)
            dev_obj = {
                "id": row["id"],
                "revision": int(row["revision"]),
                "name": row["name"],
                "kind": row["kind"],
                "group": row["device_group"],
                "aliases": _loads(row["aliases_json"], []),
                "model": row["model"],
                "hardwareModel": hw_by_dev.get(row["id"]),
                "photo": row["photo"],
                "room": row["room"],
                "placement": {"zone": row["zone"], "slot": row["slot"]},
                "connection": row["connection"],
                "addresses": address_list_from_records(records),
                "addressRecords": records,
                "gateway": row["gateway"],
                "dns": row["dns"],
                "state": state,
                "seenAt": seen_at,
                "freshness": freshness,
                "stale": device_stale,
                "inventory": inventory,
                "servicesCollected": bool(row["services_collected"]),
                "servicesCollectedAt": row["services_collected_at"],
                "servicesSource": row["services_source"],
                "notes": row["notes"],
                "os": os_obj,
                "services": dev_services,
                "serviceSummary": summarize_device_services(dev_services),
                "networkRoles": roles_map.get(row["id"], []),
                "networkRelations": net_rels_map.get(row["id"], []),
                "conflicts": conflicts,
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }
            if disc is not None:
                dev_obj["discovery"] = disc
            if row["id"] in ssh_bindings_by_dev:
                dev_obj["sshBinding"] = ssh_bindings_by_dev[row["id"]]
            result.append(dev_obj)
        return result

    def _get_device_row(self, conn: sqlite3.Connection, device_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
        if row is None:
            raise APIError(404, f"设备不存在：{device_id}", code="not_found")
        return row

    def _get_device_links(self, conn: sqlite3.Connection, device_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM links WHERE from_device_id = ? OR to_device_id = ? ORDER BY id ASC",
            (device_id, device_id),
        ).fetchall()
        return [self._row_to_link(r) for r in rows]

    def _sync_services(
        self,
        conn: sqlite3.Connection,
        device_id: str,
        incoming: list[dict[str, Any]],
        *,
        now: str,
        source_hint: str,
        observed_at: str | None = None,
        sync_mode: str = "replace_all",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
        """同步设备服务。

        sync_mode:
          - "replace_all": 仅限用户显式 PUT/POST 设备写接口，可增删改任意服务。
          - "source_scoped": 主机报告完整清单（servicesCollected=true），
            仅更新/清理同一来源（origin='report' 且 managed_source==source_hint）管理的服务，
            保留用户手工登记（origin='manual'）、其他来源和历史未归属旧服务。
          - "source_merge": 主机报告部分清单（servicesCollected 未声明），
            仅新增或更新同来源已管理服务，绝不删除任何现有服务。
        """
        existing_rows = conn.execute(
            "SELECT * FROM services WHERE device_id = ?", (device_id,)
        ).fetchall()
        existing_by_id = {r["id"]: self._row_to_service(r) for r in existing_rows}

        final_items: list[dict[str, Any]] = []
        keep_ids: set[str] = set()
        changes: list[tuple[str, str | None, Any, Any, str | None, str | None]] = []
        conflicts: list[dict[str, Any]] = []
        warnings: list[str] = []

        is_report = sync_mode in ("source_scoped", "source_merge")

        for item in incoming:
            sid = item["id"] or _new_id("svc")
            owner = conn.execute("SELECT device_id FROM services WHERE id = ?", (sid,)).fetchone()
            if owner is not None and owner["device_id"] != device_id:
                raise APIError(
                    409,
                    f"服务 ID '{sid}' 已归属于其他设备（{owner['device_id']}），禁止跨设备覆盖",
                    code="service_ownership_conflict",
                    details={"serviceId": sid, "ownerDeviceId": owner["device_id"]},
                )
            old = existing_by_id.get(sid)

            # 报告导入：跨来源/手工登记同 ID 冲突保护（绝不覆盖或丢失已有数据）。
            if is_report and old is not None:
                same_managed_owner = (
                    old["origin"] == "report" and old["managedSource"] == source_hint
                )
                if not same_managed_owner:
                    old_desc = f"手工登记" if old["origin"] == "manual" else f"来源 {old['managedSource'] or old['source'] or '未知'}"
                    conflict = {
                        "type": "service_id_conflict",
                        "field": "services",
                        "serviceId": sid,
                        "oldSource": old.get("source"),
                        "oldOrigin": old.get("origin"),
                        "oldAt": old.get("at"),
                        "newSource": source_hint,
                        "newAt": item.get("at") or observed_at,
                        "oldValue": _service_summary(old),
                        "newValue": _service_summary({**item, "id": sid}),
                        "message": f"服务 ID '{sid}' 与已有记录（{old_desc}）冲突，已保留原有服务，未覆盖",
                    }
                    conflicts.append(conflict)
                    warnings.append(conflict["message"])
                    self._record_event(
                        conn,
                        text=f"主机报告服务 ID 冲突「{old['name']}」（{sid}），已保留原有服务（{old_desc}）",
                        category="conflict",
                        device_id=device_id,
                        service_id=sid,
                        field="services",
                        old_value=conflict["oldValue"],
                        new_value=conflict["newValue"],
                        source=source_hint,
                        observed_at=item.get("at") or observed_at,
                        at=now,
                    )
                    keep_ids.add(sid)
                    continue

            # 同名/同入口但不同 ID：不按名字或入口盲合并，提示并独立保留。
            if is_report and old is None:
                norm_name = (item.get("name") or "").strip().lower()
                norm_ep = (item.get("endpoint") or "").strip().lower()
                for existing in existing_by_id.values():
                    if existing["id"] == sid:
                        continue
                    same_name = norm_name and (existing.get("name") or "").strip().lower() == norm_name
                    same_ep = norm_ep and (existing.get("endpoint") or "").strip().lower() == norm_ep
                    if same_name or same_ep:
                        warnings.append(
                            f"报告服务「{item['name']}」（{sid}）与已有服务「{existing['name']}」（{existing['id']}，来源 {existing.get('source') or '未知'}）"
                            f"同名或同入口，已按独立来源保留，未自动合并"
                        )
                        break

            item_at = item["at"]
            if old is not None and item_at is None and item.get("source") == old.get("source"):
                # 未提交新的观测时间且来源不变时，保留既有观测时间。
                item_at = old["at"]
            if is_report:
                origin = "report"
                managed_source = source_hint
            elif old is not None and _service_ownership_summary(old) == _service_ownership_summary({**item, "id": sid, "at": item_at}):
                # PUT 中原样保留未改动的服务（或仅调整人工期望状态 expectedState），不破坏原有报告归属。
                origin = old["origin"]
                managed_source = old["managedSource"]
            else:
                origin = "manual"
                managed_source = None

            expected_state = item.get("expectedState")
            if is_report and old is not None and expected_state is None:
                # 报告不包含人工期望状态时保留既有 expectedState。
                expected_state = old.get("expectedState")
            saved = {
                **item,
                "id": sid,
                "at": item_at,
                "expectedState": expected_state,
                "origin": origin,
                "managedSource": managed_source,
            }
            keep_ids.add(sid)
            final_items.append(saved)

            if old is None:
                conn.execute(
                    """
                    INSERT INTO services(
                        id, device_id, name, type, version, environment, endpoint,
                        source, at, pinned, state, expected_state, confirmation, origin, managed_source,
                        checks_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid, device_id, saved["name"], saved["type"], saved["version"],
                        saved["environment"], saved["endpoint"], saved["source"], saved["at"],
                        1 if saved["pinned"] else 0, saved["state"], saved["expectedState"], saved["confirmation"],
                        origin, managed_source, _dumps(saved["checks"]), now, now,
                    ),
                )
                changes.append((f"新增服务「{saved['name']}」", sid, None, _service_summary(saved),
                                saved["source"], saved["at"] or observed_at))
            else:
                semantic_changed = (
                    _service_semantic_summary(old) != _service_semantic_summary(saved)
                    or old["pinned"] != saved["pinned"]
                    or old["checks"] != saved["checks"]
                    or old["origin"] != origin
                    or old["managedSource"] != managed_source
                )
                row_changed = semantic_changed or (old.get("at") != saved.get("at"))
                if row_changed:
                    conn.execute(
                        """
                        UPDATE services
                        SET name=?, type=?, version=?, environment=?, endpoint=?,
                            source=?, at=?, pinned=?, state=?, expected_state=?, confirmation=?,
                            origin=?, managed_source=?, checks_json=?, updated_at=?
                        WHERE id=? AND device_id=?
                        """,
                        (
                            saved["name"], saved["type"], saved["version"], saved["environment"],
                            saved["endpoint"], saved["source"], saved["at"],
                            1 if saved["pinned"] else 0, saved["state"], saved["expectedState"], saved["confirmation"],
                            origin, managed_source, _dumps(saved["checks"]), now, sid, device_id,
                        ),
                    )
                if semantic_changed:
                    changes.append((f"更新服务「{saved['name']}」", sid, _service_summary(old),
                                    _service_summary(saved), saved["source"], saved["at"] or observed_at))

        if sync_mode == "replace_all":
            for old_id, old in existing_by_id.items():
                if old_id not in keep_ids:
                    conn.execute("DELETE FROM services WHERE id = ? AND device_id = ?", (old_id, device_id))
                    changes.append((f"移除服务「{old['name']}」", None, _service_summary(old), None,
                                    source_hint, observed_at))
        elif sync_mode == "source_scoped":
            for old_id, old in existing_by_id.items():
                if old_id in keep_ids:
                    continue
                # 仅清理同一报告来源已管理的服务，绝不删除手工登记、其他来源或旧未归属服务。
                if old["origin"] == "report" and old["managedSource"] == source_hint:
                    conn.execute("DELETE FROM services WHERE id = ? AND device_id = ?", (old_id, device_id))
                    changes.append((f"移除来源「{source_hint}」已不再上报的服务「{old['name']}」",
                                    None, _service_summary(old), None, source_hint, observed_at))

        for text, sid, old_val, new_val, src, obs in changes:
            self._record_event(
                conn, text=text, category="service", device_id=device_id,
                service_id=sid, field="services", old_value=old_val, new_value=new_val,
                source=src, observed_at=obs, at=now,
            )
        return final_items, conflicts, warnings

    def _sync_links(
        self,
        conn: sqlite3.Connection,
        device_id: str,
        incoming: list[dict[str, Any]],
        *,
        now: str,
    ) -> None:
        # 校验所有端点存在，杜绝悬空关系。
        referenced = {link["from"] for link in incoming} | {link["to"] for link in incoming}
        if referenced:
            placeholders = ",".join("?" for _ in referenced)
            found = {
                r["id"]
                for r in conn.execute(
                    f"SELECT id FROM devices WHERE id IN ({placeholders})", tuple(referenced)
                ).fetchall()
            }
            missing = sorted(referenced - found)
            if missing:
                raise APIError(
                    422,
                    f"接入关系引用了不存在的设备：{', '.join(missing)}",
                    code="dangling_link_target",
                    details={"missingDevices": missing},
                )

        existing_rows = conn.execute(
            "SELECT * FROM links WHERE from_device_id = ? OR to_device_id = ?",
            (device_id, device_id),
        ).fetchall()
        old_links = [self._row_to_link(r) for r in existing_rows]
        old_by_pair = {(l["from"], l["to"]): l for l in old_links}

        conn.execute(
            "DELETE FROM links WHERE from_device_id = ? OR to_device_id = ?",
            (device_id, device_id),
        )
        new_links: list[dict[str, Any]] = []
        for item in incoming:
            pair = (item["from"], item["to"])
            lid = item["id"] or (old_by_pair[pair]["id"] if pair in old_by_pair else _new_id("lnk"))
            other = conn.execute(
                "SELECT from_device_id, to_device_id FROM links WHERE id = ?", (lid,)
            ).fetchone()
            if other is not None:
                raise APIError(409, f"接入关系 ID '{lid}' 已被占用", code="duplicate_link_id")
            conn.execute(
                """
                INSERT INTO links(id, from_device_id, to_device_id, label, evidence, source, at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (lid, item["from"], item["to"], item["label"], item["evidence"], item["source"], item["at"]),
            )
            new_links.append({**item, "id": lid})

        old_cmp = sorted((l["from"], l["to"], l["label"], l["evidence"], l["source"], l["at"]) for l in old_links)
        new_cmp = sorted((l["from"], l["to"], l["label"], l["evidence"], l["source"], l["at"]) for l in new_links)
        if old_cmp != new_cmp:
            self._record_event(
                conn,
                text="更新设备接入关系",
                category="link",
                device_id=device_id,
                field="links",
                old_value=old_links,
                new_value=new_links,
                source=new_links[0]["source"] if new_links else "手动登记",
                at=now,
            )

    def _warn_for_conflicts(self, conflicts: list[dict[str, Any]]) -> list[str]:
        return [c["message"] for c in conflicts if c.get("message")]

    def overview(self, *, capabilities: dict[str, bool], discovery_dir: Path | None = None,
                 discovery_interval: int = 0) -> dict[str, Any]:
        with self._read_conn() as conn:
            if conn is None:
                return {
                    "mode": "live",
                    "scenario": None,
                    "updatedAt": utc_now_iso(),
                    "capabilities": capabilities,
                    "devices": [],
                    "links": [],
                    "paths": [],
                    "events": [],
                    "networkSummary": build_network_summary([], [], []),
                    "networkPaths": [],
                }
            dev_rows = conn.execute("SELECT * FROM devices ORDER BY device_group, name, id").fetchall()
            devices = self._hydrate_devices(conn, dev_rows)
            valid_dev_ids = {d["id"] for d in devices}
            valid_svc_ids = {s["id"] for d in devices for s in d["services"]}
            links = [
                self._row_to_link(r)
                for r in conn.execute("SELECT * FROM links ORDER BY id ASC").fetchall()
            ]
            net_view = self._build_all_network_view(conn, devices, links)
            raw_events = conn.execute(
                "SELECT * FROM history_events ORDER BY at DESC, rowid DESC LIMIT 50"
            ).fetchall()
            events: list[dict[str, Any]] = []
            for er in raw_events:
                ev = self._row_to_event(er)
                # 确保总览事件不返回悬空引用。
                if ev["deviceId"] and ev["deviceId"] not in valid_dev_ids:
                    ev["deviceId"] = None
                if ev["serviceId"] and ev["serviceId"] not in valid_svc_ids:
                    ev["serviceId"] = None
                events.append(ev)
        disc_summary = self.discovery_status(
            devices=devices,
            discovery_dir=discovery_dir,
            discovery_interval=discovery_interval,
        )
        return {
            "mode": "live",
            "scenario": None,
            "updatedAt": utc_now_iso(),
            "capabilities": capabilities,
            "discoverySummary": disc_summary,
            "networkSummary": net_view["summary"],
            "networkPaths": net_view["paths"],
            "devices": devices,
            "links": links,
            "paths": [],
            "events": events,
        }

    def list_devices(self) -> list[dict[str, Any]]:
        with self._read_conn() as conn:
            if conn is None:
                return []
            rows = conn.execute("SELECT * FROM devices ORDER BY device_group, name, id").fetchall()
            return self._hydrate_devices(conn, rows)

    def get_device_detail(self, device_id: str, *, history_limit: int = 50, report_limit: int = 20) -> dict[str, Any]:
        with self._read_conn() as conn:
            if conn is None:
                raise APIError(404, f"设备不存在：{device_id}", code="not_found")
            row = self._get_device_row(conn, device_id)
            device = self._hydrate_devices(conn, [row])[0]
            links = self._get_device_links(conn, device_id)
            history = [
                self._row_to_event(r)
                for r in conn.execute(
                    "SELECT * FROM history_events WHERE device_id = ? ORDER BY at DESC, rowid DESC LIMIT ?",
                    (device_id, history_limit),
                ).fetchall()
            ]
            reports = [
                self._row_to_report_summary(r)
                for r in conn.execute(
                    "SELECT * FROM reports WHERE device_id = ? ORDER BY received_at DESC, rowid DESC LIMIT ?",
                    (device_id, report_limit),
                ).fetchall()
            ]
            return {"device": device, "links": links, "history": history, "reports": reports}

    def get_device_history(self, device_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._read_conn() as conn:
            if conn is None:
                raise APIError(404, f"设备不存在：{device_id}", code="not_found")
            self._get_device_row(conn, device_id)
            rows = conn.execute(
                "SELECT * FROM history_events WHERE device_id = ? ORDER BY at DESC, rowid DESC LIMIT ?",
                (device_id, limit),
            ).fetchall()
            return [self._row_to_event(r) for r in rows]

    def get_device_reports(self, device_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._read_conn() as conn:
            if conn is None:
                raise APIError(404, f"设备不存在：{device_id}", code="not_found")
            self._get_device_row(conn, device_id)
            rows = conn.execute(
                "SELECT * FROM reports WHERE device_id = ? ORDER BY received_at DESC, rowid DESC LIMIT ?",
                (device_id, limit),
            ).fetchall()
            return [self._row_to_report_summary(r) for r in rows]

    def _resolve_addresses_input(self, payload: dict[str, Any]) -> list[dict[str, Any]] | None:
        has_records = "addressRecords" in payload
        has_plain = "addresses" in payload
        if not has_records and not has_plain:
            return None
        if has_records:
            raw_records = payload["addressRecords"]
            if raw_records is None:
                records: list[dict[str, Any]] = []
            else:
                records = normalize_address_records(raw_records, "addressRecords")
            if has_plain and payload["addresses"] is not None:
                plain = normalize_address_records(payload["addresses"], "addresses")
                if address_list_from_records(plain) != address_list_from_records(records):
                    raise APIError(
                        422,
                        "同时提交的 addresses 与 addressRecords 不一致",
                        code="validation_error",
                        details={"field": "addresses"},
                    )
            return records
        if payload["addresses"] is None:
            return []
        return normalize_address_records(payload["addresses"], "addresses")

    def create_device(self, payload: Any) -> dict[str, Any]:
        data = check_known_keys(payload, DEVICE_CREATE_KEYS, "body")
        device_id = clean_id(data.get("id"), "id", required=False) or _new_id("dev")
        name = clean_str(data.get("name"), "name", required=True, max_len=120)
        kind = clean_str(data.get("kind"), "kind", max_len=64)
        group = clean_enum(data.get("group"), DEVICE_GROUPS, "group", default="智能设备")
        aliases = clean_string_list(data["aliases"], "aliases") if "aliases" in data and data["aliases"] is not None else []
        model = clean_str(data.get("model"), "model", max_len=120)
        photo = validate_photo_key(data.get("photo"), "photo") if "photo" in data else None
        room = clean_str(data.get("room"), "room", max_len=80)
        placement = validate_placement_patch(data.get("placement"), "placement") if "placement" in data else {"zone": None, "slot": None}
        zone = placement.get("zone")
        slot = placement.get("slot")
        connection = clean_str(data.get("connection"), "connection", max_len=80)
        gateway = clean_str(data.get("gateway"), "gateway", max_len=120)
        dns = clean_str(data.get("dns"), "dns", max_len=120)
        state = clean_enum(data.get("state"), DEVICE_STATES, "state", default="unknown")
        seen_at = parse_timestamp(data.get("seenAt"), "seenAt")
        inventory = clean_enum(data.get("inventory"), INVENTORY_STATES, "inventory", default="uncollected")
        has_services_collected = "servicesCollected" in data and data["servicesCollected"] is not None
        services_collected = clean_bool(data.get("servicesCollected"), "servicesCollected", default=False)
        services_collected_at = parse_timestamp(data.get("servicesCollectedAt"), "servicesCollectedAt")
        services_source = clean_str(data.get("servicesSource"), "servicesSource", max_len=120)
        notes = clean_str(data.get("notes"), "notes", max_len=1000)
        records = self._resolve_addresses_input(data) or []
        os_obj = default_os()
        if "os" in data and data["os"] is not None:
            os_obj.update(validate_os_patch(data["os"], "os"))
        has_services = "services" in data and data["services"] is not None
        services_input = validate_services(data["services"], "services") if has_services else []
        if has_services_collected and services_collected is False and services_input:
            raise APIError(
                422,
                "servicesCollected=false 时不得同时提交非空 services 列表",
                code="services_collection_conflict",
                details={"field": "services"},
            )
        if has_services_collected and services_collected is True and not has_services:
            raise APIError(
                422,
                "servicesCollected=true 时必须显式提供 services 列表（空清单请传 []）",
                code="services_collection_missing",
                details={"field": "services"},
            )
        if services_input and not has_services_collected and "inventory" not in data:
            inventory = "partial"
        links_input = validate_links(data["links"], device_id, "links") if "links" in data and data["links"] is not None else []

        now = utc_now_iso()
        with self._write_tx() as conn:
            exists = conn.execute("SELECT 1 FROM devices WHERE id = ?", (device_id,)).fetchone()
            if exists is not None:
                raise APIError(409, f"设备 ID 已存在：{device_id}", code="duplicate_device_id")

            conn.execute(
                """
                INSERT INTO devices(
                    id, revision, name, kind, device_group, model, photo,
                    room, zone, slot, connection, gateway, dns, state, seen_at,
                    inventory, services_collected, services_collected_at, services_source,
                    aliases_json, addresses_json, os_json, notes, created_at, updated_at
                ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    device_id, name, kind, group, model, photo,
                    room, zone, slot, connection, gateway, dns, state, seen_at,
                    inventory, 1 if services_collected else 0, services_collected_at, services_source,
                    _dumps(aliases), _dumps(records), _dumps(os_obj), notes, now, now,
                ),
            )
            self._record_event(
                conn,
                text=f"登记设备「{name}」",
                category="device",
                device_id=device_id,
                field="device",
                new_value={"id": device_id, "name": name, "group": group, "addresses": address_list_from_records(records)},
                source="手动登记",
                observed_at=seen_at,
                at=now,
            )
            if services_input:
                self._sync_services(conn, device_id, services_input, now=now, source_hint="手动登记", observed_at=seen_at)
            if links_input:
                self._sync_links(conn, device_id, links_input, now=now)

            row = self._get_device_row(conn, device_id)
            device = self._hydrate_devices(conn, [row])[0]
            links = self._get_device_links(conn, device_id)
            conflicts = device["conflicts"]
            if any(c.get("type") == "address_reuse" for c in conflicts):
                self._record_event(
                    conn,
                    text=f"检测到地址复用冲突（设备「{name}」）",
                    category="conflict",
                    device_id=device_id,
                    field="addresses",
                    new_value=[c for c in conflicts if c.get("type") == "address_reuse"],
                    source="系统校验",
                    at=now,
                )
            return {
                "device": device,
                "links": links,
                "conflicts": conflicts,
                "warnings": self._warn_for_conflicts(conflicts),
            }

    def update_device(self, device_id: str, payload: Any) -> dict[str, Any]:
        data = check_known_keys(payload, DEVICE_UPDATE_KEYS, "body")
        if "revision" not in data:
            raise APIError(422, "更新设备必须显式提供 revision", code="missing_revision", details={"field": "revision"})
        expected_rev = clean_int(data["revision"], "revision", minimum=1)

        now = utc_now_iso()
        with self._write_tx() as conn:
            row = self._get_device_row(conn, device_id)
            current_rev = int(row["revision"])
            if current_rev != expected_rev:
                raise APIError(
                    409,
                    f"设备版本冲突：期望 revision={expected_rev}，当前为 {current_rev}，请刷新后重试",
                    code="revision_conflict",
                    details={"expectedRevision": expected_rev, "currentRevision": current_rev},
                )

            updates: dict[str, Any] = {}
            events: list[dict[str, Any]] = []

            def track(col: str, new_val: Any, label: str, *, category: str = "device",
                      field: str | None = None, observed_at: str | None = None) -> None:
                old_val = row[col]
                if old_val != new_val:
                    updates[col] = new_val
                    events.append(dict(
                        text=f"更新设备「{updates.get('name', row['name'])}」的{label}",
                        category=category, field=field or col,
                        old_value=old_val, new_value=new_val,
                        source="手动登记", observed_at=observed_at,
                    ))

            if "name" in data:
                track("name", clean_str(data["name"], "name", required=True, max_len=120), "名称")
            if "kind" in data:
                track("kind", clean_str(data["kind"], "kind", max_len=64), "类型")
            if "group" in data:
                track("device_group", clean_enum(data["group"], DEVICE_GROUPS, "group"), "分组", field="group")
            if "model" in data:
                track("model", clean_str(data["model"], "model", max_len=120), "型号")
            if "photo" in data:
                track("photo", validate_photo_key(data["photo"], "photo"), "素材键")
            if "connection" in data:
                track("connection", clean_str(data["connection"], "connection", max_len=80), "接入方式")
            if "gateway" in data:
                track("gateway", clean_str(data["gateway"], "gateway", max_len=120), "默认网关")
            if "dns" in data:
                track("dns", clean_str(data["dns"], "dns", max_len=120), "DNS")
            if "state" in data:
                new_state = clean_enum(data["state"], DEVICE_STATES, "state")
                track("state", new_state, "在线状态")
                # 用户显式修改在线状态后，禁止被动发现覆盖手工状态。
                conn.execute("UPDATE device_discovery SET managed_state = 0 WHERE device_id = ?", (device_id,))
            if "seenAt" in data:
                new_seen = parse_timestamp(data["seenAt"], "seenAt")
                track("seen_at", new_seen, "最后出现时间", field="seenAt", observed_at=new_seen)
            if "inventory" in data:
                track("inventory", clean_enum(data["inventory"], INVENTORY_STATES, "inventory"), "清单状态")
            if "servicesCollected" in data:
                sc = clean_bool(data["servicesCollected"], "servicesCollected")
                track("services_collected", 1 if sc else 0, "服务采集标记", field="servicesCollected")
            if "servicesCollectedAt" in data:
                sca = parse_timestamp(data["servicesCollectedAt"], "servicesCollectedAt")
                track("services_collected_at", sca, "服务采集时间", field="servicesCollectedAt", observed_at=sca)
            if "servicesSource" in data:
                track("services_source", clean_str(data["servicesSource"], "servicesSource", max_len=120),
                      "服务采集来源", field="servicesSource")
            if "notes" in data:
                track("notes", clean_str(data["notes"], "notes", max_len=1000), "备注")

            # 空间位置：仅更新提交的字段，不覆盖未提交字段。
            old_place = {"room": row["room"], "zone": row["zone"], "slot": row["slot"]}
            new_place = dict(old_place)
            if "room" in data:
                new_place["room"] = clean_str(data["room"], "room", max_len=80)
                updates["room"] = new_place["room"]
            if "placement" in data:
                patch = validate_placement_patch(data["placement"], "placement")
                if "zone" in patch:
                    new_place["zone"] = patch["zone"]
                    updates["zone"] = patch["zone"]
                if "slot" in patch:
                    new_place["slot"] = patch["slot"]
                    updates["slot"] = patch["slot"]
            if new_place != old_place:
                events.append(dict(
                    text=f"更新设备「{updates.get('name', row['name'])}」的位置",
                    category="placement", field="placement",
                    old_value=old_place, new_value=new_place, source="手动登记",
                ))

            if "aliases" in data:
                old_aliases = _loads(row["aliases_json"], [])
                new_aliases = [] if data["aliases"] is None else clean_string_list(data["aliases"], "aliases")
                if old_aliases != new_aliases:
                    updates["aliases_json"] = _dumps(new_aliases)
                    events.append(dict(
                        text=f"更新设备「{updates.get('name', row['name'])}」的别名",
                        category="device", field="aliases",
                        old_value=old_aliases, new_value=new_aliases, source="手动登记",
                    ))

            new_records = self._resolve_addresses_input(data)
            if new_records is not None:
                old_records = _loads(row["addresses_json"], [])
                if old_records != new_records:
                    updates["addresses_json"] = _dumps(new_records)
                    events.append(dict(
                        text=f"更新设备「{updates.get('name', row['name'])}」的地址记录",
                        category="address", field="addresses",
                        old_value=old_records, new_value=new_records,
                        source=new_records[0]["source"] if new_records else "手动登记",
                        observed_at=new_records[0]["at"] if new_records else None,
                    ))

            if "os" in data:
                old_os = {**default_os(), **_loads(row["os_json"], {})}
                if data["os"] is None:
                    new_os = default_os()
                else:
                    patch = validate_os_patch(data["os"], "os")
                    new_os = {**old_os, **patch}
                    if "confidence" not in patch and new_os != old_os:
                        new_os["confidence"] = "manual"
                    if "source" not in patch and new_os != old_os and not old_os.get("source"):
                        new_os["source"] = "手动登记"
                if new_os != old_os:
                    updates["os_json"] = _dumps(new_os)
                    events.append(dict(
                        text=f"更新设备「{updates.get('name', row['name'])}」的系统信息",
                        category="os", field="os",
                        old_value=old_os, new_value=new_os,
                        source=new_os.get("source") or "手动登记",
                        observed_at=new_os.get("at"),
                    ))

            services_changed = False
            if "services" in data:
                if data["services"] is None:
                    raise APIError(422, "services 不能为 null，清空请传 []", code="validation_error")
                svc_input = validate_services(data["services"], "services")
                if "servicesCollected" in data and data["servicesCollected"] is False:
                    raise APIError(
                        422,
                        "servicesCollected=false 时不得同时提交 services 列表",
                        code="services_collection_conflict",
                        details={"field": "services"},
                    )
                if "servicesCollected" not in data and len(svc_input) == 0:
                    existing_svc_count = conn.execute(
                        "SELECT COUNT(*) FROM services WHERE device_id = ?", (device_id,)
                    ).fetchone()[0]
                    if existing_svc_count > 0 and bool(row["services_collected"]):
                        raise APIError(
                            422,
                            "清空已采集服务列表必须显式指定 servicesCollected=true",
                            code="services_collection_ambiguous",
                            details={"field": "servicesCollected"},
                        )
                before_count = conn.execute(
                    "SELECT COUNT(*) FROM history_events WHERE device_id = ? AND category = 'service'",
                    (device_id,),
                ).fetchone()[0]
                self._sync_services(conn, device_id, svc_input, now=now, source_hint="手动登记")
                after_count = conn.execute(
                    "SELECT COUNT(*) FROM history_events WHERE device_id = ? AND category = 'service'",
                    (device_id,),
                ).fetchone()[0]
                services_changed = after_count != before_count
            elif data.get("servicesCollected") is True:
                existing_svc_count = conn.execute(
                    "SELECT COUNT(*) FROM services WHERE device_id = ?", (device_id,)
                ).fetchone()[0]
                if existing_svc_count == 0:
                    raise APIError(
                        422,
                        "servicesCollected=true 且无已有服务时必须显式提供 services: []",
                        code="services_collection_missing",
                        details={"field": "services"},
                    )
            elif data.get("servicesCollected") is False:
                # 显式标为未采集时，不隐式删除已有服务。
                pass

            links_changed = False
            if "links" in data:
                if data["links"] is None:
                    raise APIError(422, "links 不能为 null，清空请传 []", code="validation_error")
                links_input = validate_links(data["links"], device_id, "links")
                before_count = conn.execute(
                    "SELECT COUNT(*) FROM history_events WHERE device_id = ? AND category = 'link'",
                    (device_id,),
                ).fetchone()[0]
                self._sync_links(conn, device_id, links_input, now=now)
                after_count = conn.execute(
                    "SELECT COUNT(*) FROM history_events WHERE device_id = ? AND category = 'link'",
                    (device_id,),
                ).fetchone()[0]
                links_changed = after_count != before_count

            if updates or services_changed or links_changed:
                new_rev = current_rev + 1
                updates["revision"] = new_rev
                updates["updated_at"] = now
                assigns = ", ".join(f"{col} = ?" for col in updates)
                conn.execute(
                    f"UPDATE devices SET {assigns} WHERE id = ? AND revision = ?",
                    (*updates.values(), device_id, current_rev),
                )
                for ev in events:
                    self._record_event(conn, device_id=device_id, at=now, **ev)

            refreshed = self._get_device_row(conn, device_id)
            device = self._hydrate_devices(conn, [refreshed])[0]
            links = self._get_device_links(conn, device_id)
            conflicts = device["conflicts"]
            if new_records is not None and any(c.get("type") == "address_reuse" for c in conflicts):
                self._record_event(
                    conn,
                    text=f"检测到地址复用冲突（设备「{device['name']}」）",
                    category="conflict",
                    device_id=device_id,
                    field="addresses",
                    new_value=[c for c in conflicts if c.get("type") == "address_reuse"],
                    source="系统校验",
                    at=now,
                )
            return {
                "device": device,
                "links": links,
                "conflicts": conflicts,
                "warnings": self._warn_for_conflicts(conflicts),
            }

    def delete_device(self, device_id: str, expected_rev: int) -> dict[str, Any]:
        now = utc_now_iso()
        with self._write_tx() as conn:
            row = self._get_device_row(conn, device_id)
            current_rev = int(row["revision"])
            if current_rev != expected_rev:
                raise APIError(
                    409,
                    f"设备版本冲突：期望 revision={expected_rev}，当前为 {current_rev}",
                    code="revision_conflict",
                    details={"expectedRevision": expected_rev, "currentRevision": current_rev},
                )
            mark_dangling_network_references(
                conn,
                device_id,
                row["name"],
                reason="target_deleted",
                now=now,
                record_event_fn=self._record_event,
            )
            conn.execute("DELETE FROM devices WHERE id = ? AND revision = ?", (device_id, current_rev))
            self._record_event(
                conn,
                text=f"删除设备「{row['name']}」（{device_id}）",
                category="device",
                device_id=device_id,
                field="device",
                old_value={"id": device_id, "name": row["name"]},
                new_value=None,
                source="手动登记",
                at=now,
            )
            return {"deleted": True, "id": device_id}

    def merge_devices(self, target_device_id: str, payload: Any) -> dict[str, Any]:
        """事务性合并 sourceDeviceId 到 target_device_id，并写入可回滚快照 device_merges。"""
        data = check_known_keys(payload, MERGE_DEVICE_KEYS, "body")
        source_device_id = clean_id(data.get("sourceDeviceId"), "sourceDeviceId", required=True)
        assert source_device_id is not None
        if source_device_id == target_device_id:
            raise APIError(422, "禁止将设备合并到自身", code="self_merge")

        now = utc_now_iso()
        merge_id = _new_id("mrg")

        with self._write_tx() as conn:
            ensure_device_merges_schema(conn)
            target_row = self._get_device_row(conn, target_device_id)
            source_row = self._get_device_row(conn, source_device_id)

            target_before = _row_dict(target_row)
            source_before = _row_dict(source_row)
            assert target_before is not None and source_before is not None

            # 采集完整回滚快照
            has_idents = _has_table(conn, "device_identities")
            has_disc = _has_table(conn, "device_discovery")
            has_pending = _has_table(conn, "discovery_pending")
            has_roles = _has_table(conn, "device_network_roles")
            has_rels = _has_table(conn, "network_relations")

            moved_idents = (
                [_row_dict(r) for r in conn.execute(
                    "SELECT * FROM device_identities WHERE device_id = ?", (source_device_id,)
                ).fetchall()]
                if has_idents else []
            )
            source_disc = (
                _row_dict(conn.execute(
                    "SELECT * FROM device_discovery WHERE device_id = ?", (source_device_id,)
                ).fetchone())
                if has_disc else None
            )
            target_disc_before = (
                _row_dict(conn.execute(
                    "SELECT * FROM device_discovery WHERE device_id = ?", (target_device_id,)
                ).fetchone())
                if has_disc else None
            )
            moved_services = [
                _row_dict(r) for r in conn.execute(
                    "SELECT * FROM services WHERE device_id = ?", (source_device_id,)
                ).fetchall()
            ]
            source_links = [
                _row_dict(r) for r in conn.execute(
                    "SELECT * FROM links WHERE from_device_id = ? OR to_device_id = ?",
                    (source_device_id, source_device_id),
                ).fetchall()
            ]
            target_existing_pairs = {
                (r["from_device_id"], r["to_device_id"])
                for r in conn.execute(
                    "SELECT from_device_id, to_device_id FROM links WHERE from_device_id = ? OR to_device_id = ?",
                    (target_device_id, target_device_id),
                ).fetchall()
            }
            moved_roles = (
                [_row_dict(r) for r in conn.execute(
                    "SELECT * FROM device_network_roles WHERE device_id = ?", (source_device_id,)
                ).fetchall()]
                if has_roles else []
            )
            target_role_names = (
                {r["role"] for r in conn.execute(
                    "SELECT role FROM device_network_roles WHERE device_id = ?", (target_device_id,)
                ).fetchall()}
                if has_roles else set()
            )
            moved_rels = (
                [_row_dict(r) for r in conn.execute(
                    "SELECT * FROM network_relations WHERE device_id = ?", (source_device_id,)
                ).fetchall()]
                if has_rels else []
            )
            rewritten_rels = (
                [_row_dict(r) for r in conn.execute(
                    """
                    SELECT * FROM network_relations
                    WHERE device_id != ?
                      AND (next_hop_device_id = ? OR upstream_device_id = ? OR access_point_device_id = ?)
                    """,
                    (source_device_id, source_device_id, source_device_id, source_device_id),
                ).fetchall()]
                if has_rels else []
            )
            moved_reports = [
                _row_dict(r) for r in conn.execute(
                    "SELECT * FROM reports WHERE device_id = ?", (source_device_id,)
                ).fetchall()
            ]

            moved_ikeys = {r["identity_key"] for r in moved_idents if r and r.get("identity_key")}
            resolved_pendings: list[dict[str, Any]] = []
            if has_pending:
                for prow in conn.execute("SELECT * FROM discovery_pending WHERE status = 'open'").fetchall():
                    cids = _loads(prow["conflict_device_ids_json"], [])
                    if (
                        source_device_id in cids
                        or (prow["identity_key"] and prow["identity_key"] in moved_ikeys)
                    ):
                        resolved_pendings.append(_row_dict(prow))

            snapshot = {
                "targetDeviceId": target_device_id,
                "sourceDeviceId": source_device_id,
                "targetDeviceBefore": target_before,
                "sourceDevice": source_before,
                "movedIdentities": moved_idents,
                "sourceDiscovery": source_disc,
                "targetDiscoveryBefore": target_disc_before,
                "movedServices": moved_services,
                "sourceLinks": source_links,
                "movedRoles": moved_roles,
                "movedRelations": moved_rels,
                "rewrittenRelations": rewritten_rels,
                "movedReports": moved_reports,
                "resolvedPendings": resolved_pendings,
            }

            # 1. 合并 target 设备元数据（保留 target 已有非空值，补全缺失字段）
            target_addrs = _loads(target_before["addresses_json"], [])
            source_addrs = _loads(source_before["addresses_json"], [])
            seen_addr_keys = {(r.get("address"), r.get("interface")) for r in target_addrs if isinstance(r, dict)}
            merged_addrs = list(target_addrs)
            for rec in source_addrs:
                if not isinstance(rec, dict):
                    continue
                key = (rec.get("address"), rec.get("interface"))
                if key not in seen_addr_keys:
                    seen_addr_keys.add(key)
                    merged_addrs.append(rec)

            target_aliases = _loads(target_before["aliases_json"], [])
            source_aliases = _loads(source_before["aliases_json"], [])
            merged_aliases = list(target_aliases)
            for cand in [source_before["name"], *source_aliases]:
                if cand and cand != target_before["name"] and cand not in merged_aliases:
                    merged_aliases.append(cand)

            def _pick(field: str, *, treat_unknown_empty: bool = False) -> Any:
                t_val = target_before.get(field)
                s_val = source_before.get(field)
                if t_val and not (treat_unknown_empty and t_val == "unknown"):
                    return t_val
                if s_val and not (treat_unknown_empty and s_val == "unknown"):
                    return s_val
                return t_val

            target_os = {**default_os(), **_loads(target_before["os_json"], {})}
            source_os = {**default_os(), **_loads(source_before["os_json"], {})}
            target_os_empty = not (target_os.get("id") or target_os.get("name") or target_os.get("version"))
            source_os_present = bool(source_os.get("id") or source_os.get("name") or source_os.get("version"))
            merged_os = source_os if (target_os_empty and source_os_present) else target_os

            t_seen_dt = parse_iso_dt(target_before["seen_at"])
            s_seen_dt = parse_iso_dt(source_before["seen_at"])
            if s_seen_dt and (t_seen_dt is None or s_seen_dt > t_seen_dt):
                merged_seen_at = source_before["seen_at"]
            else:
                merged_seen_at = target_before["seen_at"]

            new_rev = int(target_before["revision"]) + 1
            conn.execute(
                """
                UPDATE devices
                SET revision=?, kind=?, model=?, photo=?, room=?, zone=?, slot=?,
                    connection=?, gateway=?, dns=?, seen_at=?, notes=?,
                    aliases_json=?, addresses_json=?, os_json=?, updated_at=?
                WHERE id=?
                """,
                (
                    new_rev,
                    _pick("kind"),
                    _pick("model"),
                    _pick("photo", treat_unknown_empty=True),
                    _pick("room"),
                    _pick("zone"),
                    _pick("slot"),
                    _pick("connection"),
                    _pick("gateway"),
                    _pick("dns"),
                    merged_seen_at,
                    _pick("notes"),
                    _dumps(merged_aliases),
                    _dumps(merged_addrs),
                    _dumps(merged_os),
                    now,
                    target_device_id,
                ),
            )

            # 2. 迁移 identities / services / reports / roles / network_relations
            if has_idents and moved_idents:
                conn.execute(
                    "UPDATE device_identities SET device_id = ? WHERE device_id = ?",
                    (target_device_id, source_device_id),
                )
            if moved_services:
                conn.execute(
                    "UPDATE services SET device_id = ? WHERE device_id = ?",
                    (target_device_id, source_device_id),
                )
            if moved_reports:
                conn.execute(
                    "UPDATE reports SET device_id = ? WHERE device_id = ?",
                    (target_device_id, source_device_id),
                )
            if has_disc and source_disc is not None:
                if target_disc_before is None:
                    conn.execute(
                        "UPDATE device_discovery SET device_id = ? WHERE device_id = ?",
                        (target_device_id, source_device_id),
                    )
                else:
                    # 合并更完整的 observed_hostname 与更新的 last_seen_at/last_active_at
                    merged_host = target_disc_before["observed_hostname"] or source_disc["observed_hostname"]
                    t_la = parse_iso_dt(target_disc_before["last_active_at"])
                    s_la = parse_iso_dt(source_disc["last_active_at"])
                    merged_la = source_disc["last_active_at"] if (s_la and (t_la is None or s_la > t_la)) else target_disc_before["last_active_at"]
                    t_ls = parse_iso_dt(target_disc_before["last_seen_at"])
                    s_ls = parse_iso_dt(source_disc["last_seen_at"])
                    merged_ls = source_disc["last_seen_at"] if (s_ls and (t_ls is None or s_ls > t_ls)) else target_disc_before["last_seen_at"]
                    conn.execute(
                        """
                        UPDATE device_discovery
                        SET observed_hostname=?, last_active_at=?, last_seen_at=?
                        WHERE device_id=?
                        """,
                        (merged_host, merged_la, merged_ls, target_device_id),
                    )

            # 3. 迁移 links（丢弃会形成自环或与 target 重复的边）
            for lnk in source_links:
                if not lnk:
                    continue
                new_from = target_device_id if lnk["from_device_id"] == source_device_id else lnk["from_device_id"]
                new_to = target_device_id if lnk["to_device_id"] == source_device_id else lnk["to_device_id"]
                if new_from == new_to or (new_from, new_to) in target_existing_pairs:
                    conn.execute("DELETE FROM links WHERE id = ?", (lnk["id"],))
                else:
                    conn.execute(
                        "UPDATE links SET from_device_id=?, to_device_id=? WHERE id=?",
                        (new_from, new_to, lnk["id"]),
                    )
                    target_existing_pairs.add((new_from, new_to))

            # 4. 迁移 roles / network_relations
            if has_roles and moved_roles:
                for rl in moved_roles:
                    if not rl:
                        continue
                    if rl["role"] in target_role_names:
                        conn.execute(
                            "DELETE FROM device_network_roles WHERE device_id = ? AND role = ?",
                            (source_device_id, rl["role"]),
                        )
                    else:
                        conn.execute(
                            "UPDATE device_network_roles SET device_id = ? WHERE device_id = ? AND role = ?",
                            (target_device_id, source_device_id, rl["role"]),
                        )
                        target_role_names.add(rl["role"])
            if has_rels and moved_rels:
                conn.execute(
                    "UPDATE network_relations SET device_id = ? WHERE device_id = ?",
                    (target_device_id, source_device_id),
                )
            if has_rels and rewritten_rels:
                for rel in rewritten_rels:
                    if not rel:
                        continue
                    upd_fields: list[str] = []
                    upd_params: list[Any] = []
                    if rel["next_hop_device_id"] == source_device_id:
                        upd_fields.extend(["next_hop_device_id = ?", "next_hop_label = ?"])
                        upd_params.extend([target_device_id, target_before["name"]])
                    if rel["upstream_device_id"] == source_device_id:
                        upd_fields.extend(["upstream_device_id = ?", "upstream_label = ?"])
                        upd_params.extend([target_device_id, target_before["name"]])
                    if rel["access_point_device_id"] == source_device_id:
                        upd_fields.extend(["access_point_device_id = ?", "access_point_label = ?"])
                        upd_params.extend([target_device_id, target_before["name"]])
                    if upd_fields:
                        upd_fields.append("updated_at = ?")
                        upd_params.extend([now, rel["id"]])
                        conn.execute(
                            f"UPDATE network_relations SET {', '.join(upd_fields)} WHERE id = ?",
                            upd_params,
                        )

            # 5. 解决关联 pending
            for pr in resolved_pendings:
                conn.execute(
                    "UPDATE discovery_pending SET status='resolved', resolution_json=?, updated_at=? WHERE id=?",
                    (
                        _dumps({"action": "merge", "mergeId": merge_id, "targetDeviceId": target_device_id, "sourceDeviceId": source_device_id, "at": now}),
                        now,
                        pr["id"],
                    ),
                )

            # 6. 记录合并快照并删除源设备
            conn.execute(
                """
                INSERT INTO device_merges(id, target_device_id, source_device_id, snapshot_json, created_at, undone_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (merge_id, target_device_id, source_device_id, _dumps(snapshot), now),
            )
            conn.execute("DELETE FROM devices WHERE id = ?", (source_device_id,))

            self._record_event(
                conn,
                text=f"合并设备「{source_before['name']}」（{source_device_id}）到「{target_before['name']}」",
                category="device",
                device_id=target_device_id,
                field="merge",
                old_value={"sourceDeviceId": source_device_id, "sourceName": source_before["name"]},
                new_value={"mergeId": merge_id, "targetDeviceId": target_device_id, "movedIdentities": len(moved_idents), "movedServices": len(moved_services)},
                source="手动登记",
                at=now,
            )
            refreshed = self._get_device_row(conn, target_device_id)
            return {
                "ok": True,
                "mergeId": merge_id,
                "device": self._hydrate_devices(conn, [refreshed])[0],
            }

    def undo_device_merge(self, merge_id: str) -> dict[str, Any]:
        """回滚一次设备合并，恢复源设备及迁移前的关联记录。"""
        now = utc_now_iso()
        with self._write_tx() as conn:
            ensure_device_merges_schema(conn)
            mrow = conn.execute(
                "SELECT * FROM device_merges WHERE id = ?", (merge_id,)
            ).fetchone()
            if mrow is None:
                raise APIError(404, f"合并记录不存在：{merge_id}", code="not_found")
            if mrow["undone_at"] is not None:
                raise APIError(409, f"合并记录已撤销：{merge_id}", code="merge_already_undone")

            snapshot = _loads(mrow["snapshot_json"], None)
            if not isinstance(snapshot, dict):
                raise APIError(500, "合并快照数据损坏，无法撤销", code="corrupt_snapshot")

            target_id = snapshot["targetDeviceId"]
            source_id = snapshot["sourceDeviceId"]
            source_dev = snapshot["sourceDevice"]
            target_before = snapshot["targetDeviceBefore"]

            if conn.execute("SELECT 1 FROM devices WHERE id = ?", (source_id,)).fetchone() is not None:
                raise APIError(409, f"源设备 ID '{source_id}' 已存在，无法恢复", code="duplicate_device_id")

            # 1. 恢复源设备
            _insert_row_dict(conn, "devices", source_dev)

            # 2. 恢复目标设备合并前字段（若仍存在；revision 递增以保护乐观锁）
            target_cur = conn.execute("SELECT revision FROM devices WHERE id = ?", (target_id,)).fetchone()
            if target_cur is not None:
                restored_target = dict(target_before)
                restored_target["revision"] = int(target_cur["revision"]) + 1
                restored_target["updated_at"] = now
                assign_cols = [c for c in restored_target.keys() if c != "id"]
                conn.execute(
                    f"UPDATE devices SET {', '.join(f'{c} = ?' for c in assign_cols)} WHERE id = ?",
                    [*[restored_target[c] for c in assign_cols], target_id],
                )

            # 3. 恢复 identities / services / reports / discovery
            has_idents = _has_table(conn, "device_identities")
            has_disc = _has_table(conn, "device_discovery")
            has_pending = _has_table(conn, "discovery_pending")
            has_roles = _has_table(conn, "device_network_roles")
            has_rels = _has_table(conn, "network_relations")

            if has_idents:
                for ident in snapshot.get("movedIdentities") or []:
                    _insert_row_dict(conn, "device_identities", ident, replace=True)
            for svc in snapshot.get("movedServices") or []:
                _insert_row_dict(conn, "services", svc, replace=True)
            for rpt in snapshot.get("movedReports") or []:
                _insert_row_dict(conn, "reports", rpt, replace=True)

            if has_disc:
                source_disc = snapshot.get("sourceDiscovery")
                target_disc_before = snapshot.get("targetDiscoveryBefore")
                conn.execute("DELETE FROM device_discovery WHERE device_id = ?", (source_id,))
                if target_disc_before is None:
                    conn.execute("DELETE FROM device_discovery WHERE device_id = ?", (target_id,))
                else:
                    _insert_row_dict(conn, "device_discovery", target_disc_before, replace=True)
                if source_disc is not None:
                    _insert_row_dict(conn, "device_discovery", source_disc, replace=True)

            # 4. 恢复 links
            for lnk in snapshot.get("sourceLinks") or []:
                conn.execute("DELETE FROM links WHERE id = ?", (lnk["id"],))
                _insert_row_dict(conn, "links", lnk, replace=True)

            # 5. 恢复 roles / network_relations
            if has_roles:
                conn.execute("DELETE FROM device_network_roles WHERE device_id = ?", (source_id,))
                for rl in snapshot.get("movedRoles") or []:
                    # 若合并时该角色被迁移到了 target（即 target 原先没有），撤销时从 target 移回 source
                    if rl["role"] not in {r["role"] for r in conn.execute("SELECT role FROM device_network_roles WHERE device_id = ?", (target_id,)).fetchall()}:
                        _insert_row_dict(conn, "device_network_roles", rl, replace=True)
                    else:
                        conn.execute(
                            "DELETE FROM device_network_roles WHERE device_id = ? AND role = ? AND updated_at = ? AND source IS ?",
                            (target_id, rl["role"], rl["updated_at"], rl["source"]),
                        )
                        _insert_row_dict(conn, "device_network_roles", rl, replace=True)
            if has_rels:
                for rel in snapshot.get("movedRelations") or []:
                    _insert_row_dict(conn, "network_relations", rel, replace=True)
                for rel in snapshot.get("rewrittenRelations") or []:
                    _insert_row_dict(conn, "network_relations", rel, replace=True)

            # 6. 恢复 pending 状态
            if has_pending:
                for pr in snapshot.get("resolvedPendings") or []:
                    conn.execute(
                        "UPDATE discovery_pending SET status=?, resolution_json=?, updated_at=? WHERE id=?",
                        (pr["status"], pr["resolution_json"], pr["updated_at"], pr["id"]),
                    )

            conn.execute(
                "UPDATE device_merges SET undone_at = ? WHERE id = ?",
                (now, merge_id),
            )
            self._record_event(
                conn,
                text=f"撤销设备合并（{merge_id}），已恢复「{source_dev['name']}」（{source_id}）",
                category="device",
                device_id=target_id,
                field="merge_undo",
                new_value={"mergeId": merge_id, "restoredDeviceId": source_id, "targetDeviceId": target_id},
                source="手动登记",
                at=now,
            )
            return {
                "ok": True,
                "restoredDeviceId": source_id,
                "targetDeviceId": target_id,
            }

    def import_report(self, device_id: str, payload: Any) -> dict[str, Any]:
        parsed = parse_host_report(payload)
        now = utc_now_iso()

        with self._write_tx() as conn:
            row = self._get_device_row(conn, device_id)
            current_rev = int(row["revision"])
            if current_rev != parsed["revision"]:
                raise APIError(
                    409,
                    f"设备版本冲突：期望 revision={parsed['revision']}，当前为 {current_rev}，请刷新后重试",
                    code="revision_conflict",
                    details={"expectedRevision": parsed["revision"], "currentRevision": current_rev},
                )

            dup = conn.execute(
                "SELECT * FROM reports WHERE device_id = ? AND fingerprint = ? LIMIT 1",
                (device_id, parsed["fingerprint"]),
            ).fetchone()
            if dup is None:
                # 兼容旧数据：早期版本指纹按原始时区偏移字符串计算，这里补充按 UTC 瞬时规范化比对。
                cand_rows = conn.execute(
                    "SELECT * FROM reports WHERE device_id = ? AND source = ? AND provenance = ?",
                    (device_id, parsed["source"], parsed["provenance"]),
                ).fetchall()
                for cand in cand_rows:
                    cand_payload = _loads(cand["payload_json"], None)
                    if isinstance(cand_payload, dict) and canonical_report_fingerprint(cand_payload) == parsed["fingerprint"]:
                        dup = cand
                        break
            if dup is not None:
                device = self._hydrate_devices(conn, [row])[0]
                return {
                    "status": "duplicate",
                    "applied": False,
                    "report": self._row_to_report_summary(dup),
                    "device": device,
                    "conflicts": device["conflicts"],
                    "warnings": ["收到完全重复的主机报告，未修改当前快照或观测时间"],
                }

            reported_at = parsed["reportedAt"]
            reported_dt = parse_iso_dt(reported_at)
            # 找到最近一次已应用的报告时间（按真实 UTC 时刻比较，避免不同时区偏移导致字符串排序失准）。
            applied_ts_rows = conn.execute(
                "SELECT reported_at FROM reports WHERE device_id = ? AND applied = 1 AND reported_at IS NOT NULL",
                (device_id,),
            ).fetchall()
            latest_applied_dt = max(
                (dt for dt in (parse_iso_dt(r["reported_at"]) for r in applied_ts_rows) if dt is not None),
                default=None,
            )
            old_os = {**default_os(), **_loads(row["os_json"], {})}
            old_os_dt = parse_iso_dt(old_os.get("at"))
            baseline_dt = latest_applied_dt
            if old_os_dt and (baseline_dt is None or old_os_dt > baseline_dt):
                baseline_dt = old_os_dt

            if reported_dt is not None and baseline_dt is not None and reported_dt < baseline_dt:
                report_id = _new_id("rpt")
                summary = f"忽略较旧报告（观测时间 {reported_at} 早于现有记录）"
                conn.execute(
                    """
                    INSERT INTO reports(
                        id, device_id, fingerprint, source, provenance, confirmation_status,
                        reported_at, received_at, applied, status, summary, conflicts_json, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 'stale_ignored', ?, '[]', ?)
                    """,
                    (
                        report_id, device_id, parsed["fingerprint"], parsed["source"],
                        parsed["provenance"], "pending", reported_at, now, summary,
                        _dumps(parsed["canonicalPayload"]),
                    ),
                )
                self._record_event(
                    conn,
                    text=f"保留较旧主机报告（{parsed['source']}，观测时间 {reported_at}），未覆盖当前快照",
                    category="report",
                    device_id=device_id,
                    field="report",
                    new_value={"reportId": report_id, "reportedAt": reported_at, "status": "stale_ignored"},
                    source=parsed["source"],
                    observed_at=reported_at,
                    at=now,
                )
                rpt_row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
                device = self._hydrate_devices(conn, [row])[0]
                return {
                    "status": "stale_ignored",
                    "applied": False,
                    "report": self._row_to_report_summary(rpt_row),
                    "device": device,
                    "conflicts": device["conflicts"],
                    "warnings": ["报告观测时间早于现有已应用数据，未覆盖当前快照，已保留历史记录"],
                }

            updates: dict[str, Any] = {}
            report_conflicts = list(parsed["conflicts"])
            warnings = list(parsed["warnings"])
            report_status = "applied"
            applied = True
            os_rejected_as_conflict = False
            conf_status = (
                "confirmed"
                if parsed["provenance"] == "collected" and reported_at and not report_conflicts
                else ("manual" if parsed["provenance"] == "manual" and not report_conflicts else "pending")
            )

            # 系统信息合并与冲突检测（不猜测硬件 model/photo/kind，不破坏已确认快照与历史冲突）。
            if parsed["os"] is not None:
                new_os = dict(parsed["os"])
                old_is_confirmed = old_os.get("confidence") == "confirmed"
                same_time_diff = (
                    old_is_confirmed
                    and reported_dt is not None
                    and old_os_dt is not None
                    and reported_dt == old_os_dt
                    and _os_identity(old_os) != _os_identity(new_os)
                )
                unconfirmed_override = (
                    old_is_confirmed
                    and parsed["provenance"] in ("manual", "pending")
                    and _os_identity(old_os) != _os_identity(new_os)
                )
                internal_conflict = bool(parsed["conflicts"])
                preserve_confirmed_on_conflict = old_is_confirmed and (
                    same_time_diff or unconfirmed_override or internal_conflict
                )

                if preserve_confirmed_on_conflict:
                    report_status = "conflict"
                    applied = False
                    os_rejected_as_conflict = True
                    reason = (
                        report_conflicts[0].get("type")
                        if report_conflicts and report_conflicts[0].get("type")
                        else ("same_time_os_diff" if same_time_diff else "unconfirmed_override")
                    )
                    conflict_entry = {
                        "type": "os_conflict",
                        "reason": reason,
                        "field": "os",
                        "oldValue": _os_evidence_snapshot(old_os),
                        "newValue": _os_evidence_snapshot(new_os),
                        "oldSource": old_os.get("source"),
                        "oldAt": old_os.get("at"),
                        "newSource": parsed["source"],
                        "newAt": reported_at,
                        "source": parsed["source"],
                        "at": reported_at,
                        "message": "报告系统信息存在矛盾或与现有已确认记录冲突，已保留已确认快照与原观测时间，并记录双方证据待核实",
                    }
                    report_conflicts.append(conflict_entry)
                    warnings.append(conflict_entry["message"])
                    merged_conflicts = list(old_os.get("conflicts") or []) + [conflict_entry]
                    updated_os = {**old_os, "conflicts": merged_conflicts}
                    updates["os_json"] = _dumps(updated_os)
                    self._record_event(
                        conn,
                        text=f"主机报告系统信息冲突（{parsed['source']}），已保留现有已确认结果与原冲突记录",
                        category="conflict",
                        device_id=device_id,
                        field="os",
                        old_value=conflict_entry["oldValue"],
                        new_value=conflict_entry["newValue"],
                        source=parsed["source"],
                        observed_at=reported_at,
                        at=now,
                    )
                else:
                    if internal_conflict:
                        report_status = "conflict"
                        applied = False
                        os_rejected_as_conflict = True
                        merged_conflicts = list(old_os.get("conflicts") or []) + [
                            {
                                **c,
                                "oldValue": _os_evidence_snapshot(old_os),
                                "newValue": _os_evidence_snapshot(new_os),
                                "oldSource": old_os.get("source"),
                                "oldAt": old_os.get("at"),
                                "newSource": parsed["source"],
                                "newAt": reported_at,
                                "source": parsed["source"],
                                "at": reported_at,
                            }
                            for c in parsed["conflicts"]
                        ]
                        new_os["conflicts"] = merged_conflicts
                        if _os_identity(old_os) != _os_identity(new_os) or old_os.get("confidence") != new_os.get("confidence") or old_os.get("conflicts") != merged_conflicts:
                            updates["os_json"] = _dumps(new_os)
                            self._record_event(
                                conn,
                                text=f"主机报告存在矛盾（{parsed['source']}），已标为待确认并保留历史冲突",
                                category="conflict",
                                device_id=device_id,
                                field="os",
                                old_value=_os_evidence_snapshot(old_os),
                                new_value=_os_evidence_snapshot(new_os),
                                source=parsed["source"],
                                observed_at=reported_at,
                                at=now,
                            )
                    elif _os_identity(old_os) != _os_identity(new_os) or old_os.get("confidence") != new_os.get("confidence") or old_os.get("conflicts") != new_os.get("conflicts"):
                        updates["os_json"] = _dumps(new_os)
                        self._record_event(
                            conn,
                            text=f"通过主机报告更新系统信息（{new_os.get('name') or '未知'} {new_os.get('version') or ''}）".strip(),
                            category="os",
                            device_id=device_id,
                            field="os",
                            old_value=_os_evidence_snapshot(old_os),
                            new_value=_os_evidence_snapshot(new_os),
                            source=parsed["source"],
                            observed_at=reported_at,
                            at=now,
                        )

            # 更新观测时间 seenAt：仅当报告自带更晚的 reportedAt 且未被判为冲突拒绝时推进，绝不伪造，也不改动 device.state。
            if reported_dt is not None and not os_rejected_as_conflict:
                old_seen_dt = parse_iso_dt(row["seen_at"])
                if old_seen_dt is None or reported_dt > old_seen_dt:
                    updates["seen_at"] = reported_at

            # 地址更新（绝不修改设备 ID，也不按 IP 合并；冲突报告不覆盖既有地址）。
            if parsed["addresses"] is not None and not os_rejected_as_conflict:
                old_records = _loads(row["addresses_json"], [])
                if old_records != parsed["addresses"]:
                    updates["addresses_json"] = _dumps(parsed["addresses"])
                    self._record_event(
                        conn,
                        text=f"通过主机报告更新地址记录（{parsed['source']}）",
                        category="address",
                        device_id=device_id,
                        field="addresses",
                        old_value=old_records,
                        new_value=parsed["addresses"],
                        source=parsed["source"],
                        observed_at=reported_at,
                        at=now,
                    )

            # 服务清单更新：严格区分未采集 vs 已采集空清单；按来源隔离同步，绝不删除手工登记或其他来源服务。
            services_changed = False
            if os_rejected_as_conflict:
                if parsed["services"] is not None or parsed["servicesCollected"] is not None:
                    warnings.append("系统字段存在矛盾，本次报告未改动已有服务清单")
            elif parsed["services"] is not None:
                sync_mode = "source_scoped" if parsed["servicesCollected"] is True else "source_merge"
                before = conn.execute(
                    "SELECT COUNT(*) FROM history_events WHERE device_id = ? AND category = 'service'",
                    (device_id,),
                ).fetchone()[0]
                _, svc_conflicts, svc_warnings = self._sync_services(
                    conn, device_id, parsed["services"], now=now,
                    source_hint=parsed["source"], observed_at=reported_at,
                    sync_mode=sync_mode,
                )
                after = conn.execute(
                    "SELECT COUNT(*) FROM history_events WHERE device_id = ? AND category = 'service'",
                    (device_id,),
                ).fetchone()[0]
                services_changed = after != before
                warnings.extend(svc_warnings)
                if svc_conflicts:
                    report_conflicts.extend(svc_conflicts)
                    report_status = "conflict"
                    if not services_changed and set(updates.keys()) <= {"seen_at"}:
                        applied = False
                        updates.pop("seen_at", None)
                if parsed["servicesCollected"] is True and (not svc_conflicts or services_changed):
                    updates["services_collected"] = 1
                    updates["services_collected_at"] = reported_at
                    updates["services_source"] = parsed["source"]
                    updates["inventory"] = "complete" if reported_at else "partial"
                elif parsed["servicesCollected"] is None:
                    # 提供了具体服务列表但未声明完整采集，不擅自将未采集标为 complete。
                    if not bool(row["services_collected"]):
                        updates["inventory"] = "partial"
            elif parsed["servicesCollected"] is False:
                existing_svc_count = conn.execute(
                    "SELECT COUNT(*) FROM services WHERE device_id = ?", (device_id,)
                ).fetchone()[0]
                updates["services_collected"] = 0
                if existing_svc_count == 0:
                    updates["inventory"] = "uncollected"

            report_id = _new_id("rpt")
            summary = f"{parsed['platform']} 主机报告（{report_status}，来源 {parsed['source']}）"
            conn.execute(
                """
                INSERT INTO reports(
                    id, device_id, fingerprint, source, provenance, confirmation_status,
                    reported_at, received_at, applied, status, summary, conflicts_json, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report_id, device_id, parsed["fingerprint"], parsed["source"],
                    parsed["provenance"], conf_status, reported_at, now,
                    1 if applied else 0, report_status, summary,
                    _dumps(report_conflicts), _dumps(parsed["canonicalPayload"]),
                ),
            )
            self._record_event(
                conn,
                text=f"导入只读主机报告：{summary}",
                category="report",
                device_id=device_id,
                field="report",
                new_value={"reportId": report_id, "platform": parsed["platform"], "status": report_status, "reportedAt": reported_at},
                source=parsed["source"],
                observed_at=reported_at,
                at=now,
            )

            if updates or services_changed:
                updates["revision"] = current_rev + 1
                updates["updated_at"] = now
                assigns = ", ".join(f"{col} = ?" for col in updates)
                conn.execute(
                    f"UPDATE devices SET {assigns} WHERE id = ? AND revision = ?",
                    (*updates.values(), device_id, current_rev),
                )

            refreshed = self._get_device_row(conn, device_id)
            device = self._hydrate_devices(conn, [refreshed])[0]
            rpt_row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()

            all_conflicts = list(report_conflicts)
            for c in device["conflicts"]:
                if c.get("type") == "address_reuse" and c not in all_conflicts:
                    all_conflicts.append(c)
                    warnings.append(c["message"])
            return {
                "status": report_status,
                "applied": applied,
                "report": self._row_to_report_summary(rpt_row),
                "device": device,
                "conflicts": all_conflicts,
                "warnings": warnings,
            }

    def apply_ssh_probe_enrichment(
        self,
        device_id: str,
        *,
        hostname: str | None = None,
        hardware_model: str | None = None,
        addresses: list[str] | None = None,
        mark_online: bool = True,
        observed_at: str | None = None,
        source: str = "ssh",
    ) -> dict[str, Any]:
        """SSH 探测成功后安全补全设备信息（不覆盖已有型号、不删除既有地址）。

        - 若 discovery.confirmation == 'pending'，自动标记为 'confirmed'。
        - 若设备名称以 '未知终端' 开头且探测返回真实主机名/ComputerName，自动更新 name。
        - 若设备原 model 为空且探测返回 hardwareModel，自动写入 model。
        - 若探测返回新 IP，按 append-only 方式追加（绝不删除 overlay 或手工地址）。
        - 若 mark_online=True，推进 seen_at 并在状态非 online 时记录干净的在线状态切换事件。
        """
        import ipaddress

        now = utc_now_iso()
        obs_ts = observed_at or now
        obs_dt = parse_iso_dt(obs_ts)
        changed_fields: list[str] = []

        with self._write_tx() as conn:
            row = self._get_device_row(conn, device_id)
            current_rev = int(row["revision"])
            updates: dict[str, Any] = {}

            # 1) 自动确认 pending 发现状态，并同步 SSH 实测活跃在线证据
            if _has_table(conn, "device_discovery"):
                d_row = conn.execute(
                    "SELECT confirmation, last_evidence_class, last_seen_at FROM device_discovery WHERE device_id = ?",
                    (device_id,),
                ).fetchone()
                if d_row is not None:
                    if (d_row["confirmation"] or "") == "pending":
                        conn.execute(
                            "UPDATE device_discovery SET confirmation = 'confirmed' WHERE device_id = ?",
                            (device_id,),
                        )
                        changed_fields.append("discovery.confirmation")
                        self._record_event(
                            conn,
                            text=f"SSH 探测成功，自动确认发现设备 {device_id}",
                            category="discovery",
                            device_id=device_id,
                            field="discovery.confirmation",
                            old_value="pending",
                            new_value="confirmed",
                            source=source,
                            observed_at=obs_ts,
                            at=now,
                        )
                    if mark_online:
                        disc_seen_dt = parse_iso_dt(d_row["last_seen_at"])
                        if obs_dt is not None and (disc_seen_dt is None or obs_dt >= disc_seen_dt):
                            conn.execute(
                                """
                                UPDATE device_discovery
                                SET last_seen_at = ?, last_active_at = ?, last_state = 'online',
                                    last_evidence_class = 'active', missing_from_latest = 0
                                WHERE device_id = ?
                                """,
                                (obs_ts, obs_ts, device_id),
                            )

            # 2) 自动重命名“未知终端...”为真实主机名/ComputerName
            current_name = str(row["name"] or "")
            clean_host = clean_str(hostname, "hostname", max_len=120) if hostname else None
            if clean_host and current_name.startswith("未知终端") and not clean_host.startswith("未知终端"):
                is_ip_literal = False
                try:
                    ipaddress.ip_address(clean_host)
                    is_ip_literal = True
                except ValueError:
                    pass
                if not is_ip_literal and clean_host != current_name:
                    updates["name"] = clean_host
                    changed_fields.append("name")
                    self._record_event(
                        conn,
                        text=f"SSH 探测识别真实主机名：{current_name} -> {clean_host}",
                        category="device",
                        device_id=device_id,
                        field="name",
                        old_value=current_name,
                        new_value=clean_host,
                        source=source,
                        observed_at=obs_ts,
                        at=now,
                    )

            # 3) 仅在设备无 model 时填充探测到的硬件型号
            current_model = str(row["model"] or "").strip()
            clean_model = clean_str(hardware_model, "model", max_len=120) if hardware_model else None
            if not current_model and clean_model:
                updates["model"] = clean_model
                changed_fields.append("model")
                self._record_event(
                    conn,
                    text=f"SSH 探测识别硬件型号：{clean_model}",
                    category="device",
                    device_id=device_id,
                    field="model",
                    old_value=None,
                    new_value=clean_model,
                    source=source,
                    observed_at=obs_ts,
                    at=now,
                )

            # 4) Append-only 地址补全（绝不删除已有 overlay/manual 地址）
            if addresses:
                old_records = _loads(row["addresses_json"], [])
                if not isinstance(old_records, list):
                    old_records = []
                existing_ips: set[str] = set()
                for rec in old_records:
                    raw_ip = rec.get("address") if isinstance(rec, dict) else (rec if isinstance(rec, str) else None)
                    if isinstance(raw_ip, str) and raw_ip.strip():
                        try:
                            existing_ips.add(str(ipaddress.ip_address(raw_ip.strip())))
                        except ValueError:
                            existing_ips.add(raw_ip.strip())
                merged = list(old_records)
                added_ips: list[str] = []
                for raw_ip in addresses:
                    if not isinstance(raw_ip, str):
                        continue
                    try:
                        ip_obj = ipaddress.ip_address(raw_ip.strip())
                    except ValueError:
                        continue
                    norm_ip = str(ip_obj)
                    if norm_ip in existing_ips:
                        continue
                    existing_ips.add(norm_ip)
                    added_ips.append(norm_ip)
                    kind = "ipv6" if ip_obj.version == 6 else "lan"
                    merged.append({
                        "address": norm_ip,
                        "kind": kind,
                        "interface": None,
                        "source": source,
                        "at": obs_ts,
                        "confirmation": "confirmed",
                    })
                if added_ips:
                    updates["addresses_json"] = _dumps(merged)
                    changed_fields.append("addresses")
                    self._record_event(
                        conn,
                        text=f"SSH 探测补充设备地址：{', '.join(added_ips)}",
                        category="address",
                        device_id=device_id,
                        field="addresses",
                        old_value=old_records,
                        new_value=merged,
                        source=source,
                        observed_at=obs_ts,
                        at=now,
                    )

            # 5) 标记在线并推进 seen_at（仅在状态变化时写事件，避免刷屏）
            if mark_online:
                old_state = str(row["state"] or "unknown")
                if old_state != "online":
                    updates["state"] = "online"
                    changed_fields.append("state")
                    self._record_event(
                        conn,
                        text=f"SSH 探测可达，设备状态：{old_state} -> online",
                        category="device",
                        device_id=device_id,
                        field="state",
                        old_value=old_state,
                        new_value="online",
                        source=source,
                        observed_at=obs_ts,
                        at=now,
                    )
                old_seen_dt = parse_iso_dt(row["seen_at"])
                if obs_dt is not None and (old_seen_dt is None or obs_dt > old_seen_dt):
                    updates["seen_at"] = obs_ts

            if updates:
                updates["revision"] = current_rev + 1
                updates["updated_at"] = now
                assigns = ", ".join(f"{col} = ?" for col in updates)
                conn.execute(
                    f"UPDATE devices SET {assigns} WHERE id = ? AND revision = ?",
                    (*updates.values(), device_id, current_rev),
                )

            refreshed = self._get_device_row(conn, device_id)
            device = self._hydrate_devices(conn, [refreshed])[0]
            return {"changedFields": changed_fields, "device": device}

    def mark_device_ssh_offline(
        self,
        device_id: str,
        *,
        source: str = "ssh-auto-poll",
        reason: str = "timeout",
        at: str | None = None,
    ) -> bool:
        """在连续多次 SSH 连接超时/拒绝后，将设备状态平滑切为 offline（已 offline 时不重复记事件）。"""
        now = utc_now_iso()
        obs_ts = at or now
        with self._write_tx() as conn:
            row = self._get_device_row(conn, device_id)
            old_state = str(row["state"] or "unknown")
            if old_state == "offline":
                return False
            current_rev = int(row["revision"])
            conn.execute(
                "UPDATE devices SET state = 'offline', revision = ?, updated_at = ? WHERE id = ? AND revision = ?",
                (current_rev + 1, now, device_id, current_rev),
            )
            if _has_table(conn, "device_discovery"):
                conn.execute(
                    """
                    UPDATE device_discovery
                    SET last_state = 'offline', last_evidence_class = 'unreachable'
                    WHERE device_id = ?
                    """,
                    (device_id,),
                )
            self._record_event(
                conn,
                text=f"SSH 自动轮询连续失败（{reason}），设备状态：{old_state} -> offline",
                category="device",
                device_id=device_id,
                field="state",
                old_value=old_state,
                new_value="offline",
                source=source,
                observed_at=obs_ts,
                at=now,
            )
            return True
