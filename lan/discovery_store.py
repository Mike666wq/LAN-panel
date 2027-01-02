"""第一层在线设备发现持久化与合并引擎（供 InventoryStore 组合调用）。"""

import json
import os
from datetime import timedelta
from pathlib import Path
import stat
from threading import Lock
from typing import Any
from uuid import uuid4

from .classification import classify_addresses, load_classification_rules
from .discovery import (
    mac_suffix,
    normalize_mac,
    parse_discovery_snapshot,
    parse_source_config,
)
from .fingerprint import infer_device_fingerprint
from .network_relations_store import (
    check_device_has_owned_network_data,
    mark_dangling_network_references,
)
from .oui import lookup_oui_vendor
from .schema import (
    APIError,
    DEVICE_GROUPS,
    DISCOVERY_DEFAULT_TTL_SECONDS,
    DISCOVERY_FUTURE_SKEW_SECONDS,
    DISCOVERY_MAX_SNAPSHOT_BYTES,
    DISCOVERY_PENDING_ACTIONS,
    check_known_keys,
    clean_enum,
    clean_id,
    clean_int,
    clean_str,
    clean_string_list,
    default_os,
    infer_address_kind,
    parse_iso_dt,
    utc_now_iso,
    validate_photo_key,
    validate_placement_patch,
)

DISCOVERY_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS discovery_sources (
    source TEXT PRIMARY KEY,
    source_kind TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    allowed_interfaces_json TEXT NOT NULL DEFAULT '[]',
    visibility_scope TEXT NOT NULL,
    completeness TEXT NOT NULL DEFAULT 'partial',
    ttl_seconds INTEGER NOT NULL DEFAULT 900,
    notes TEXT,
    last_collected_at TEXT,
    last_synced_at TEXT,
    last_status TEXT,
    last_error TEXT,
    last_fingerprint TEXT,
    last_observation_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS discovery_snapshots (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    interface TEXT,
    visibility_scope TEXT NOT NULL,
    completeness TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    ttl_seconds INTEGER NOT NULL,
    status TEXT NOT NULL,
    applied INTEGER NOT NULL,
    observation_count INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    errors_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_disc_snap_source_fp ON discovery_snapshots(source, fingerprint);
CREATE INDEX IF NOT EXISTS idx_disc_snap_source_time ON discovery_snapshots(source, received_at DESC);

CREATE TABLE IF NOT EXISTS device_identities (
    identity_key TEXT PRIMARY KEY,
    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    identity_kind TEXT NOT NULL,
    mac TEXT,
    is_randomized INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    interface TEXT,
    first_seen_at TEXT,
    last_seen_at TEXT,
    last_active_at TEXT,
    last_state TEXT,
    last_evidence_class TEXT,
    observed_hostname TEXT
);
CREATE INDEX IF NOT EXISTS idx_dev_ident_device ON device_identities(device_id);

CREATE TABLE IF NOT EXISTS device_discovery (
    device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    managed_state INTEGER NOT NULL DEFAULT 1,
    confirmation TEXT NOT NULL DEFAULT 'pending',
    last_source TEXT,
    last_source_kind TEXT,
    last_interface TEXT,
    first_seen_at TEXT,
    last_seen_at TEXT,
    last_active_at TEXT,
    last_state TEXT,
    last_evidence_class TEXT,
    observed_hostname TEXT,
    missing_from_latest INTEGER NOT NULL DEFAULT 0,
    ttl_seconds INTEGER NOT NULL DEFAULT 900,
    visibility_scope TEXT
);

CREATE TABLE IF NOT EXISTS discovery_pending (
    id TEXT PRIMARY KEY,
    candidate_key TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    interface TEXT,
    identity_key TEXT,
    identity_kind TEXT,
    mac TEXT,
    is_randomized INTEGER NOT NULL DEFAULT 0,
    addresses_json TEXT NOT NULL DEFAULT '[]',
    observed_hostname TEXT,
    evidence_class TEXT NOT NULL,
    raw_state TEXT NOT NULL,
    reason TEXT NOT NULL,
    conflict_device_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'open',
    resolution_json TEXT,
    first_seen_at TEXT,
    last_seen_at TEXT,
    seen_count INTEGER NOT NULL DEFAULT 1,
    visibility_scope TEXT,
    message TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_disc_pending_status ON discovery_pending(status, updated_at DESC);
"""

CONFIRM_DEVICE_KEYS = frozenset({
    "revision", "name", "kind", "group", "aliases", "model", "photo",
    "room", "placement", "notes",
})
LINK_DEVICE_KEYS = frozenset({"revision", "targetDeviceId", "targetRevision"})
RESOLVE_PENDING_KEYS = frozenset({
    "action", "targetDeviceId", "targetRevision",
    "name", "kind", "group", "model", "photo", "room", "placement", "notes",
})

DISCOVERY_SNAPSHOT_KEEP_LATEST = 200
DISCOVERY_SNAPSHOT_KEEP_DAYS = 14
DISCOVERY_SNAPSHOT_PRUNE_THRESHOLD = 250
DISCOVERY_CONFLICT_COOLDOWN_SECONDS = 86400  # 24 小时同类未解决冲突事件去重冷却

BIND_MAC_KEYS = frozenset({"mac", "pendingId"})

_SYNC_STATE_DDL = """
CREATE TABLE IF NOT EXISTS discovery_sync_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_sync_at TEXT,
    last_sync_ok INTEGER NOT NULL DEFAULT 1,
    last_sync_error TEXT
)
"""

_SYNC_LOCK = Lock()


def _ensure_sync_state_table(conn) -> None:
    conn.execute(_SYNC_STATE_DDL)


def _record_sync_state(conn, *, ok: bool, error: str | None, at: str) -> None:
    _ensure_sync_state_table(conn)
    conn.execute(
        """
        INSERT INTO discovery_sync_state(id, last_sync_at, last_sync_ok, last_sync_error)
        VALUES (1, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            last_sync_at=excluded.last_sync_at,
            last_sync_ok=excluded.last_sync_ok,
            last_sync_error=excluded.last_sync_error
        """,
        (at, 1 if ok else 0, error),
    )


def _read_sync_state(conn) -> dict[str, Any]:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='discovery_sync_state'"
    ).fetchone()
    if exists is None:
        return {"lastSyncAt": None, "lastSyncOk": True, "lastSyncError": None}
    row = conn.execute("SELECT * FROM discovery_sync_state WHERE id = 1").fetchone()
    if row is None:
        return {"lastSyncAt": None, "lastSyncOk": True, "lastSyncError": None}
    return {
        "lastSyncAt": row["last_sync_at"],
        "lastSyncOk": bool(row["last_sync_ok"]),
        "lastSyncError": row["last_sync_error"],
    }


def _prune_source_snapshots(
    conn,
    source: str,
    *,
    now_dt,
    keep_fingerprint: str | None = None,
    keep_latest: int = DISCOVERY_SNAPSHOT_KEEP_LATEST,
    keep_days: int = DISCOVERY_SNAPSHOT_KEEP_DAYS,
) -> int:
    """安全裁剪旧快照审计行：始终保留最近 keep_latest 条、keep_days 天内记录及当前最新指纹。

    不触碰 device_identities、device_discovery、devices、discovery_pending 或来源最新时间戳。
    """
    total = int(conn.execute(
        "SELECT COUNT(*) FROM discovery_snapshots WHERE source = ?", (source,)
    ).fetchone()[0])
    if total <= max(keep_latest, DISCOVERY_SNAPSHOT_PRUNE_THRESHOLD):
        return 0
    cutoff_iso = (now_dt - timedelta(days=keep_days)).isoformat(timespec="seconds")
    keep_ids = {
        r["id"]
        for r in conn.execute(
            "SELECT id FROM discovery_snapshots WHERE source = ? ORDER BY received_at DESC, rowid DESC LIMIT ?",
            (source, keep_latest),
        ).fetchall()
    }
    rows = conn.execute(
        "SELECT id, received_at, fingerprint FROM discovery_snapshots WHERE source = ?",
        (source,),
    ).fetchall()
    cutoff_dt = parse_iso_dt(cutoff_iso)
    to_delete: list[str] = []
    for r in rows:
        if r["id"] in keep_ids:
            continue
        if keep_fingerprint and r["fingerprint"] == keep_fingerprint:
            continue
        rdt = parse_iso_dt(r["received_at"])
        if rdt is not None and cutoff_dt is not None and rdt >= cutoff_dt:
            continue
        to_delete.append(r["id"])
    if to_delete:
        placeholders = ",".join("?" for _ in to_delete)
        conn.execute(f"DELETE FROM discovery_snapshots WHERE id IN ({placeholders})", to_delete)
    return len(to_delete)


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


def _later_ts(ts_a: str | None, ts_b: str | None) -> str | None:
    """按真实 UTC 时刻取较晚的时间戳（保留原始时区字符串），避免 SQL 字符串 MAX 误判。"""
    dt_a = parse_iso_dt(ts_a)
    dt_b = parse_iso_dt(ts_b)
    if dt_a is not None and dt_b is not None:
        return ts_b if dt_b > dt_a else ts_a
    if dt_a is not None:
        return ts_a
    if dt_b is not None:
        return ts_b
    return None


def _earlier_ts(ts_a: str | None, ts_b: str | None) -> str | None:
    dt_a = parse_iso_dt(ts_a)
    dt_b = parse_iso_dt(ts_b)
    if dt_a is not None and dt_b is not None:
        return ts_b if dt_b < dt_a else ts_a
    if dt_a is not None:
        return ts_a
    if dt_b is not None:
        return ts_b
    return None


def _is_ts_after(cand: str | None, ref: str | None) -> bool:
    cand_dt = parse_iso_dt(cand)
    if cand_dt is None:
        return False
    ref_dt = parse_iso_dt(ref)
    if ref_dt is None:
        return True
    return cand_dt > ref_dt


def _is_ts_at_or_after(cand: str | None, ref: str | None) -> bool:
    cand_dt = parse_iso_dt(cand)
    if cand_dt is None:
        return False
    ref_dt = parse_iso_dt(ref)
    if ref_dt is None:
        return True
    return cand_dt >= ref_dt


def _is_evidence_fresh(ts: str | None, ttl_seconds: int, now_dt) -> bool:
    dt = parse_iso_dt(ts)
    if dt is None or now_dt is None:
        return False
    return (now_dt - dt).total_seconds() <= ttl_seconds


def _merge_discovery_record(
    dst_dd,
    *,
    src_source: str | None,
    src_source_kind: str | None,
    src_interface: str | None,
    src_first_seen: str | None,
    src_last_seen: str | None,
    src_last_active: str | None,
    src_evidence_class: str | None,
    src_hostname: str | None,
    src_missing: int,
    src_ttl: int,
    src_scope: str | None,
    now_dt,
) -> tuple[dict[str, Any], bool]:
    """按真实 UTC 时序与时效合并 discovery 元数据，保持来源与观测时间出自同一原始记录。

    返回 (merged_fields_dict, candidate_won_fresh_active)。
    """
    dst_ttl = int(dst_dd["ttl_seconds"] or DISCOVERY_DEFAULT_TTL_SECONDS)
    dst_ev = dst_dd["last_evidence_class"] or "unknown"
    dst_state = dst_dd["last_state"] or "unknown"
    dst_seen = dst_dd["last_seen_at"]
    dst_active = dst_dd["last_active_at"]

    src_ev = src_evidence_class or "unknown"
    src_active_ts = src_last_active if src_ev == "active" else None
    src_active_fresh = src_ev == "active" and _is_evidence_fresh(src_active_ts, src_ttl, now_dt)
    dst_active_fresh = (
        (dst_ev == "active" or dst_state == "online")
        and _is_evidence_fresh(dst_active, dst_ttl, now_dt)
    )
    src_offline_fresh = src_ev == "unreachable" and _is_evidence_fresh(src_last_seen, src_ttl, now_dt)

    cand_newer_seen = _is_ts_after(src_last_seen, dst_seen)
    cand_offline_not_older = src_offline_fresh and _is_ts_at_or_after(src_last_seen, dst_active) and cand_newer_seen
    cand_wins_active = src_active_fresh and (
        cand_newer_seen or (not dst_active_fresh and _is_ts_after(src_active_ts, dst_active))
    )

    if cand_wins_active:
        chosen_source = src_source
        chosen_kind = src_source_kind
        chosen_iface = src_interface
        chosen_scope = src_scope
        chosen_ttl = src_ttl
        chosen_state = "online"
        chosen_ev = "active"
        chosen_missing = 0 if not src_missing else 1
    elif cand_offline_not_older:
        chosen_source = src_source
        chosen_kind = src_source_kind
        chosen_iface = src_interface
        chosen_scope = src_scope
        chosen_ttl = src_ttl
        chosen_state = "offline"
        chosen_ev = "unreachable"
        chosen_missing = 0 if not src_missing else 1
    elif cand_newer_seen and not dst_active_fresh and src_ev in ("cached", "lease_only", "unknown"):
        chosen_source = src_source
        chosen_kind = src_source_kind
        chosen_iface = src_interface
        chosen_scope = src_scope
        chosen_ttl = src_ttl
        chosen_state = "unknown"
        chosen_ev = src_ev
        chosen_missing = 0 if not src_missing else 1
    else:
        chosen_source = dst_dd["last_source"]
        chosen_kind = dst_dd["last_source_kind"]
        chosen_iface = dst_dd["last_interface"]
        chosen_scope = dst_dd["visibility_scope"]
        chosen_ttl = dst_ttl
        chosen_state = dst_state
        chosen_ev = dst_ev
        chosen_missing = int(dst_dd["missing_from_latest"] or 0)

    merged = {
        "last_source": chosen_source,
        "last_source_kind": chosen_kind,
        "last_interface": chosen_iface,
        "visibility_scope": chosen_scope,
        "ttl_seconds": chosen_ttl,
        "first_seen_at": _earlier_ts(dst_dd["first_seen_at"], src_first_seen),
        "last_seen_at": _later_ts(dst_seen, src_last_seen),
        "last_active_at": _later_ts(dst_active, src_active_ts),
        "last_state": chosen_state,
        "last_evidence_class": chosen_ev,
        "observed_hostname": dst_dd["observed_hostname"] or src_hostname,
        "missing_from_latest": chosen_missing,
    }
    return merged, cand_wins_active


def ensure_discovery_schema(conn) -> None:
    for statement in DISCOVERY_SCHEMA_V2.split(";"):
        stmt = statement.strip()
        if stmt:
            conn.execute(stmt)
    _ensure_sync_state_table(conn)


def _row_to_source(row, *, now_dt=None) -> dict[str, Any]:
    last_collected = row["last_collected_at"]
    ttl = int(row["ttl_seconds"] or DISCOVERY_DEFAULT_TTL_SECONDS)
    stale = False
    if now_dt is not None and last_collected:
        dt = parse_iso_dt(last_collected)
        if dt is not None:
            stale = (now_dt - dt).total_seconds() > ttl
    elif last_collected is None:
        stale = False
    return {
        "source": row["source"],
        "sourceKind": row["source_kind"],
        "enabled": bool(row["enabled"]),
        "allowedInterfaces": _loads(row["allowed_interfaces_json"], []),
        "visibilityScope": row["visibility_scope"],
        "completeness": row["completeness"],
        "ttlSeconds": ttl,
        "notes": row["notes"],
        "lastCollectedAt": last_collected,
        "lastSyncedAt": row["last_synced_at"],
        "lastStatus": row["last_status"],
        "lastError": row["last_error"],
        "lastObservationCount": int(row["last_observation_count"] or 0),
        "stale": stale,
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _row_to_pending(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "source": row["source"],
        "sourceKind": row["source_kind"],
        "interface": row["interface"],
        "identityKey": row["identity_key"],
        "mac": row["mac"],
        "isRandomized": bool(row["is_randomized"]),
        "addresses": _loads(row["addresses_json"], []),
        "observedHostname": row["observed_hostname"],
        "evidenceClass": row["evidence_class"],
        "isUnreachableOnly": row["evidence_class"] == "unreachable",
        "rawState": row["raw_state"],
        "reason": row["reason"],
        "conflictDeviceIds": _loads(row["conflict_device_ids_json"], []),
        "status": row["status"],
        "resolution": _loads(row["resolution_json"], None),
        "firstSeenAt": row["first_seen_at"],
        "lastSeenAt": row["last_seen_at"],
        "seenCount": int(row["seen_count"] or 1),
        "visibilityScope": row["visibility_scope"],
        "message": row["message"],
        "updatedAt": row["updated_at"],
    }


_CONN_MERGE_PRIORITY = {
    "有线": 40,
    "lan-wired": 40,
    "Wi-Fi 5GHz": 30,
    "wifi-5g": 30,
    "Wi-Fi 2.4GHz": 20,
    "wifi-2.4g": 20,
    "访客 Wi-Fi": 10,
    "wifi-guest": 10,
}


def _matched_rule_is_specific(matched: dict[str, Any] | None, rules: list[dict[str, Any]]) -> bool:
    if not matched:
        return False
    if matched.get("group") == "远程节点":
        return True
    rid = matched.get("ruleId")
    for r in rules:
        if r.get("id") == rid:
            hs = r.get("hostStart")
            he = r.get("hostEnd")
            return hs is not None and he is not None and hs == he
    return False


def _merge_observations_by_identity(observations: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """合并同一快照内同一身份的多条记录（如 IPv4+IPv6），并检测同快照跨身份 IP 碰撞。"""
    strength = {"active": 4, "unreachable": 3, "cached": 2, "lease_only": 1, "unknown": 0}
    by_id: dict[str, dict[str, Any]] = {}
    no_id: list[dict[str, Any]] = []

    for ob in observations:
        ikey = ob.get("identityKey")
        if not ikey:
            no_id.append(dict(ob))
            continue
        cur = by_id.get(ikey)
        if cur is None:
            by_id[ikey] = {**ob, "addresses": list(ob["addresses"]), "addressKinds": dict(ob["addressKinds"])}
        else:
            for addr in ob["addresses"]:
                if addr not in cur["addresses"]:
                    cur["addresses"].append(addr)
                    cur["addressKinds"][addr] = ob["addressKinds"].get(addr, infer_address_kind(addr))
            if strength.get(ob["evidenceClass"], 0) > strength.get(cur["evidenceClass"], 0):
                cur["evidenceClass"] = ob["evidenceClass"]
                cur["state"] = ob["state"]
            if not cur.get("hostname") and ob.get("hostname"):
                cur["hostname"] = ob["hostname"]
            ob_conn = ob.get("connectionHint")
            cur_conn = cur.get("connectionHint")
            if ob_conn and (
                not cur_conn
                or _CONN_MERGE_PRIORITY.get(ob_conn, 0) > _CONN_MERGE_PRIORITY.get(cur_conn, 0)
            ):
                cur["connectionHint"] = ob_conn
                if ob.get("interface"):
                    cur["interface"] = ob["interface"]
            cur_dt = parse_iso_dt(cur.get("seenAt"))
            ob_dt = parse_iso_dt(ob.get("seenAt"))
            if ob_dt is not None and (cur_dt is None or ob_dt > cur_dt):
                cur["seenAt"] = ob["seenAt"]

    merged = list(by_id.values()) + no_id
    # 同快照跨身份 IP 碰撞检测
    ip_owners: dict[str, list[dict[str, Any]]] = {}
    for ob in merged:
        for addr in ob["addresses"]:
            ip_owners.setdefault(addr, []).append(ob)
    colliding_ips = {ip for ip, owners in ip_owners.items() if len(owners) > 1}
    collisions: list[dict[str, Any]] = []
    if colliding_ips:
        clean_merged: list[dict[str, Any]] = []
        for ob in merged:
            hits = [a for a in ob["addresses"] if a in colliding_ips]
            if hits:
                collisions.append({**ob, "_collidingIps": hits})
            else:
                clean_merged.append(ob)
        return clean_merged, collisions
    return merged, []


def _format_unknown_name(mac: str | None, observed_id: str | None, addrs: list[str]) -> str:
    if mac:
        return f"未知终端 ({mac_suffix(mac)})"
    if observed_id:
        return f"未知终端 ({observed_id[:8]})"
    if addrs:
        return f"未知终端 ({addrs[0]})"
    return "未知终端"


def _build_ip_owner_map(conn) -> dict[str, list[tuple[str, str]]]:
    owners: dict[str, list[tuple[str, str]]] = {}
    for row in conn.execute("SELECT id, name, addresses_json FROM devices").fetchall():
        recs = _loads(row["addresses_json"], [])
        seen: set[str] = set()
        for r in recs:
            addr = r.get("address") if isinstance(r, dict) else None
            if addr and addr not in seen:
                seen.add(addr)
                owners.setdefault(addr, []).append((row["id"], row["name"]))
    return owners


def hydrate_discovery_map(conn, device_ids: list[str], *, now_dt) -> dict[str, dict[str, Any]]:
    if not device_ids:
        return {}
    placeholders = ",".join("?" for _ in device_ids)
    dd_rows = conn.execute(
        f"SELECT * FROM device_discovery WHERE device_id IN ({placeholders})",
        device_ids,
    ).fetchall()
    ident_rows = conn.execute(
        f"SELECT * FROM device_identities WHERE device_id IN ({placeholders}) ORDER BY last_seen_at DESC, identity_key ASC",
        device_ids,
    ).fetchall()
    idents_by_dev: dict[str, list[dict[str, Any]]] = {}
    for ir in ident_rows:
        idents_by_dev.setdefault(ir["device_id"], []).append({
            "identityKey": ir["identity_key"],
            "kind": ir["identity_kind"],
            "mac": ir["mac"],
            "randomized": bool(ir["is_randomized"]),
            "source": ir["source"],
            "interface": ir["interface"],
            "firstSeenAt": ir["first_seen_at"],
            "lastSeenAt": ir["last_seen_at"],
            "lastActiveAt": ir["last_active_at"],
            "lastState": ir["last_state"],
            "lastEvidenceClass": ir["last_evidence_class"],
            "observedHostname": ir["observed_hostname"],
        })
    result: dict[str, dict[str, Any]] = {}
    for dr in dd_rows:
        dev_id = dr["device_id"]
        ttl = int(dr["ttl_seconds"] or DISCOVERY_DEFAULT_TTL_SECONDS)
        last_active = dr["last_active_at"]
        last_seen = dr["last_seen_at"]
        last_state = dr["last_state"]
        evidence_class = dr["last_evidence_class"] or "unknown"
        ref_ts = last_active or last_seen
        ref_dt = parse_iso_dt(ref_ts)
        is_stale = False
        if ref_dt is not None:
            is_stale = (now_dt - ref_dt).total_seconds() > ttl
        if last_active is not None:
            active_dt = parse_iso_dt(last_active)
            active_fresh = active_dt is not None and (now_dt - active_dt).total_seconds() <= ttl
        else:
            active_fresh = False

        # 计算精确的第一层在线存在状态
        if active_fresh and last_state == "online":
            presence = "online"
        elif last_state == "offline" and not is_stale:
            presence = "offline"
        elif ref_dt is not None and is_stale:
            presence = "stale"
        elif evidence_class in ("cached", "lease_only"):
            presence = "unknown"
        else:
            presence = "unknown"

        idents = idents_by_dev.get(dev_id, [])
        macs = []
        primary_vendor: str | None = None
        for i in idents:
            if not i["mac"]:
                continue
            vendor = None if i["randomized"] else lookup_oui_vendor(i["mac"])
            if primary_vendor is None and vendor:
                primary_vendor = vendor
            macs.append({
                "mac": i["mac"],
                "randomized": i["randomized"],
                "vendor": vendor,
                "source": i["source"],
                "interface": i["interface"],
                "at": i["lastSeenAt"],
            })
        result[dev_id] = {
            "tracked": True,
            "managedState": bool(dr["managed_state"]),
            "confirmation": dr["confirmation"] or "pending",
            "presence": presence,
            "evidenceClass": evidence_class,
            "source": dr["last_source"],
            "sourceKind": dr["last_source_kind"],
            "interface": dr["last_interface"],
            "firstSeenAt": dr["first_seen_at"],
            "lastSeenAt": last_seen,
            "lastActiveAt": last_active,
            "lastState": last_state,
            "observedHostname": dr["observed_hostname"],
            "vendor": primary_vendor,
            "macs": macs,
            "identitiesCount": len(idents),
            "missingFromLatest": bool(dr["missing_from_latest"]),
            "ttlSeconds": ttl,
            "stale": is_stale,
            "visibilityScope": dr["visibility_scope"],
            "sshEligible": presence in ("online", "stale", "offline") and (dr["confirmation"] != "ignored"),
        }
    return result


class DiscoveryMixin:
    """为 InventoryStore 提供第一层发现存储、快照导入、待确认队列与关联操作。"""

    def list_discovery_sources(self) -> list[dict[str, Any]]:
        now_dt = parse_iso_dt(utc_now_iso())
        with self._read_conn() as conn:
            if conn is None:
                return []
            rows = conn.execute("SELECT * FROM discovery_sources ORDER BY source ASC").fetchall()
            return [_row_to_source(r, now_dt=now_dt) for r in rows]

    def configure_discovery_source(self, source: str, payload: Any) -> dict[str, Any]:
        clean_source = clean_id(source, "source", required=True)
        assert clean_source is not None
        cfg = parse_source_config(payload)
        now = utc_now_iso()
        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT * FROM discovery_sources WHERE source = ?", (clean_source,)
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO discovery_sources(
                        source, source_kind, enabled, allowed_interfaces_json,
                        visibility_scope, completeness, ttl_seconds, notes,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_source, cfg["sourceKind"], 1 if cfg["enabled"] else 0,
                        _dumps(cfg["allowedInterfaces"]), cfg["visibilityScope"],
                        cfg["completeness"], cfg["ttlSeconds"], cfg["notes"], now, now,
                    ),
                )
                self._record_event(
                    conn,
                    text=f"授权第一层采集源「{clean_source}」（范围：{cfg['visibilityScope']}）",
                    category="discovery",
                    field="source",
                    new_value=cfg,
                    source=clean_source,
                    at=now,
                )
            else:
                conn.execute(
                    """
                    UPDATE discovery_sources
                    SET source_kind=?, enabled=?, allowed_interfaces_json=?,
                        visibility_scope=?, completeness=?, ttl_seconds=?, notes=?, updated_at=?
                    WHERE source=?
                    """,
                    (
                        cfg["sourceKind"], 1 if cfg["enabled"] else 0,
                        _dumps(cfg["allowedInterfaces"]), cfg["visibilityScope"],
                        cfg["completeness"], cfg["ttlSeconds"], cfg["notes"], now, clean_source,
                    ),
                )
                self._record_event(
                    conn,
                    text=f"更新第一层采集源配置「{clean_source}」",
                    category="discovery",
                    field="source",
                    old_value=_row_to_source(existing),
                    new_value=cfg,
                    source=clean_source,
                    at=now,
                )
            row = conn.execute("SELECT * FROM discovery_sources WHERE source = ?", (clean_source,)).fetchone()
            return {"source": _row_to_source(row, now_dt=parse_iso_dt(now))}

    def delete_discovery_source(self, source: str) -> dict[str, Any]:
        clean_source = clean_id(source, "source", required=True)
        assert clean_source is not None
        now = utc_now_iso()
        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT * FROM discovery_sources WHERE source = ?", (clean_source,)
            ).fetchone()
            if existing is None:
                raise APIError(404, f"采集源不存在：{clean_source}", code="not_found")
            conn.execute("DELETE FROM discovery_sources WHERE source = ?", (clean_source,))
            self._record_event(
                conn,
                text=f"撤销第一层采集源「{clean_source}」（已保留历史设备与观测记录）",
                category="discovery",
                field="source",
                old_value={"source": clean_source},
                new_value=None,
                source=clean_source,
                at=now,
            )
            return {"deleted": True, "source": clean_source}

    def list_discovery_pending(self, *, status: str = "open") -> list[dict[str, Any]]:
        if status not in ("open", "resolved", "dismissed", "all"):
            raise APIError(400, "status 仅允许 open、resolved、dismissed 或 all", code="invalid_query")
        with self._read_conn() as conn:
            if conn is None:
                return []
            if status == "all":
                rows = conn.execute("SELECT * FROM discovery_pending ORDER BY updated_at DESC LIMIT 200").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM discovery_pending WHERE status = ? ORDER BY updated_at DESC LIMIT 200",
                    (status,),
                ).fetchall()
            return [_row_to_pending(r) for r in rows]

    def discovery_status(self, *, devices: list[dict[str, Any]] | None = None,
                         discovery_dir: Path | None = None,
                         discovery_interval: int = 0) -> dict[str, Any]:
        now_dt = parse_iso_dt(utc_now_iso())
        with self._read_conn() as conn:
            if conn is None:
                return {
                    "configured": False,
                    "directoryConfigured": False,
                    "intervalSeconds": 0,
                    "sources": [],
                    "pendingCount": 0,
                    "pendingDeviceCount": 0,
                    "counts": {"total": 0, "online": 0, "pending": 0, "pendingDevices": 0, "pendingCandidates": 0, "departed": 0, "stale": 0, "unknown": 0},
                    "lastSyncedAt": None,
                    "lastError": None,
                }
            src_rows = conn.execute("SELECT * FROM discovery_sources ORDER BY source ASC").fetchall()
            sources = [_row_to_source(r, now_dt=now_dt) for r in src_rows]
            pending_count = int(conn.execute(
                "SELECT COUNT(*) FROM discovery_pending WHERE status = 'open'"
            ).fetchone()[0])
            sync_state = _read_sync_state(conn)
            if devices is None:
                dev_rows = conn.execute("SELECT * FROM devices ORDER BY device_group, name, id").fetchall()
                devices = self._hydrate_devices(conn, dev_rows)

        online = 0
        pending_devs = 0
        departed = 0
        stale = 0
        unknown = 0
        for d in devices:
            disc = d.get("discovery") or {}
            presence = disc.get("presence") if disc.get("tracked") else None
            self_online = bool((d.get("selfLiveness") or {}).get("applied"))
            if presence == "online" or self_online or (not disc.get("tracked") and d.get("state") == "online" and not d.get("stale")):
                online += 1
            elif presence == "offline" or (not disc.get("tracked") and d.get("state") == "offline"):
                departed += 1
            elif presence == "stale" or d.get("stale"):
                stale += 1
                if disc.get("tracked"):
                    departed += 1
            else:
                unknown += 1
            if disc.get("tracked") and disc.get("confirmation") == "pending":
                pending_devs += 1

        synced_times = [s["lastSyncedAt"] for s in sources if s.get("lastSyncedAt")]
        if sync_state.get("lastSyncAt"):
            synced_times.append(sync_state["lastSyncAt"])
        last_synced = max(synced_times) if synced_times else None
        errors = [f"{s['source']}: {s['lastError']}" for s in sources if s.get("lastError")]
        if not sync_state.get("lastSyncOk") and sync_state.get("lastSyncError"):
            errors.append(f"目录同步: {sync_state['lastSyncError']}")
        return {
            "configured": any(s["enabled"] for s in sources),
            "directoryConfigured": discovery_dir is not None,
            "intervalSeconds": discovery_interval,
            "sources": sources,
            "pendingCount": pending_count,
            "pendingDeviceCount": pending_devs,
            "counts": {
                "total": len(devices),
                "online": online,
                "pending": pending_count + pending_devs,
                "pendingDevices": pending_devs,
                "pendingCandidates": pending_count,
                "departed": departed,
                "stale": stale,
                "unknown": unknown,
            },
            "lastSyncedAt": last_synced,
            "lastError": "; ".join(errors) if errors else None,
        }

    def _upsert_pending(
        self,
        conn,
        *,
        candidate_key: str,
        source: str,
        source_kind: str,
        interface: str | None,
        identity_key: str | None,
        identity_kind: str | None,
        mac: str | None,
        is_randomized: bool,
        addresses: list[str],
        hostname: str | None,
        evidence_class: str,
        raw_state: str,
        reason: str,
        conflict_device_ids: list[str],
        seen_at: str | None,
        visibility_scope: str,
        message: str,
        now: str,
    ) -> str:
        existing = conn.execute(
            "SELECT * FROM discovery_pending WHERE candidate_key = ?", (candidate_key,)
        ).fetchone()
        if existing is None:
            pid = _new_id("pnd")
            conn.execute(
                """
                INSERT INTO discovery_pending(
                    id, candidate_key, source, source_kind, interface,
                    identity_key, identity_kind, mac, is_randomized,
                    addresses_json, observed_hostname, evidence_class, raw_state,
                    reason, conflict_device_ids_json, status, first_seen_at, last_seen_at,
                    seen_count, visibility_scope, message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, 1, ?, ?, ?)
                """,
                (
                    pid, candidate_key, source, source_kind, interface,
                    identity_key, identity_kind, mac, 1 if is_randomized else 0,
                    _dumps(addresses), hostname, evidence_class, raw_state,
                    reason, _dumps(conflict_device_ids), seen_at or now, seen_at or now,
                    visibility_scope, message, now,
                ),
            )
            return pid
        # 若先前被忽略但这次是新的冲突或活跃证据，不擅自复活 dismissed；保留记录并更新次数
        next_status = existing["status"]
        if existing["status"] == "resolved":
            next_status = "open"
        conn.execute(
            """
            UPDATE discovery_pending
            SET source=?, source_kind=?, interface=?, addresses_json=?,
                observed_hostname=COALESCE(?, observed_hostname),
                evidence_class=?, raw_state=?, reason=?,
                conflict_device_ids_json=?, status=?,
                last_seen_at=?, seen_count=seen_count+1,
                visibility_scope=?, message=?, updated_at=?
            WHERE id=?
            """,
            (
                source, source_kind, interface, _dumps(addresses),
                hostname, evidence_class, raw_state, reason,
                _dumps(conflict_device_ids), next_status,
                seen_at or existing["last_seen_at"],
                visibility_scope, message, now, existing["id"],
            ),
        )
        return existing["id"]

    def _merge_device_addresses_for_discovery(
        self,
        conn,
        *,
        device_id: str,
        device_name: str,
        old_records: list[dict[str, Any]],
        new_addrs: list[str],
        source: str,
        interface: str | None,
        seen_at: str | None,
        evidence_class: str,
        now: str,
    ) -> list[dict[str, Any]]:
        if not new_addrs:
            return old_records
        confirmation = "observed" if evidence_class == "active" else "pending"
        # 先按同来源+同接口+同地址族替换掉旧地址（支持 DHCP 换 IP 后不遗留幽灵冲突，历史中保留旧→新）。
        new_kinds = {infer_address_kind(a) for a in new_addrs}
        new_set = set(new_addrs)
        updated: list[dict[str, Any]] = []
        replaced_old: list[str] = []
        matched_new: set[str] = set()

        for rec in old_records:
            addr = rec.get("address")
            if not addr:
                continue
            same_slot = (
                rec.get("source") == source
                and rec.get("interface") == interface
                and rec.get("confirmation") in ("observed", "pending")
            )
            if addr in new_set:
                matched_new.add(addr)
                if same_slot:
                    updated.append({
                        **rec,
                        "at": seen_at or rec.get("at"),
                        "confirmation": "observed" if evidence_class == "active" else rec.get("confirmation"),
                    })
                else:
                    updated.append(rec)
            elif same_slot and evidence_class == "active" and infer_address_kind(addr) in new_kinds:
                replaced_old.append(addr)
            else:
                updated.append(rec)

        for addr in new_addrs:
            if addr not in matched_new:
                updated.append({
                    "address": addr,
                    "kind": infer_address_kind(addr),
                    "interface": interface,
                    "source": source,
                    "at": seen_at,
                    "confirmation": confirmation,
                })

        old_addr_set = {r.get("address") for r in old_records if r.get("address")}
        new_addr_set = {r.get("address") for r in updated if r.get("address")}
        if old_addr_set != new_addr_set or replaced_old:
            old_list = [r.get("address") for r in old_records]
            new_list = [r.get("address") for r in updated]
            msg = (
                f"设备「{device_name}」地址变化：{', '.join(replaced_old)} → {', '.join(new_addrs)}（来源 {source}）"
                if replaced_old else
                f"更新设备「{device_name}」观测地址：{', '.join(new_list)}（来源 {source}）"
            )
            self._record_event(
                conn,
                text=msg,
                category="address",
                device_id=device_id,
                field="addresses",
                old_value=old_list,
                new_value=new_list,
                source=source,
                observed_at=seen_at,
                at=now,
            )
        return updated

    def _should_record_conflict_event(
        self,
        conn,
        *,
        device_id: str | None,
        identity_key: str | None,
        addresses: list[str],
        reason: str,
        now_dt,
        cooldown_seconds: int = DISCOVERY_CONFLICT_COOLDOWN_SECONDS,
    ) -> bool:
        """若 24h 内已记录过相同的 discovery 冲突事件，则跳过重复写入以防刷屏。"""
        if device_id is None:
            rows = conn.execute(
                """
                SELECT at, new_value_json FROM history_events
                WHERE category = 'conflict' AND field = 'discovery' AND device_id IS NULL
                ORDER BY at DESC, rowid DESC LIMIT 20
                """,
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT at, new_value_json FROM history_events
                WHERE category = 'conflict' AND field = 'discovery' AND device_id = ?
                ORDER BY at DESC, rowid DESC LIMIT 20
                """,
                (device_id,),
            ).fetchall()
        target_addrs = sorted(addresses)
        for r in rows:
            evt_dt = parse_iso_dt(r["at"])
            if evt_dt is None:
                continue
            if (now_dt - evt_dt).total_seconds() >= cooldown_seconds:
                break
            nv = _loads(r["new_value_json"], None)
            if not isinstance(nv, dict):
                continue
            same_id = nv.get("identityKey") == identity_key
            same_addrs = sorted(nv.get("addresses") or []) == target_addrs
            same_reason = nv.get("reason") == reason
            if same_id and same_addrs and same_reason:
                return False
        return True

    def ingest_discovery_snapshot(self, payload: Any) -> dict[str, Any]:
        parsed = parse_discovery_snapshot(payload)
        source = parsed["source"]
        now = utc_now_iso()
        now_dt = parse_iso_dt(now)
        assert now_dt is not None
        collected_dt = parse_iso_dt(parsed["collectedAt"])
        assert collected_dt is not None

        with _SYNC_LOCK, self._write_tx() as conn:
            src_row = conn.execute(
                "SELECT * FROM discovery_sources WHERE source = ?", (source,)
            ).fetchone()
            if src_row is None or not bool(src_row["enabled"]):
                raise APIError(
                    403,
                    f"采集源 '{source}' 尚未显式授权或已禁用，请先配置允许范围",
                    code="source_not_authorized",
                    details={"source": source},
                )
            if src_row["source_kind"] != parsed["sourceKind"]:
                raise APIError(
                    403,
                    f"快照类型 '{parsed['sourceKind']}' 与授权类型 '{src_row['source_kind']}' 不一致",
                    code="source_kind_mismatch",
                )
            allowed_ifaces = _loads(src_row["allowed_interfaces_json"], [])
            if parsed["sourceKind"] == "host_neighbor":
                if parsed["interface"] not in allowed_ifaces:
                    raise APIError(
                        403,
                        f"接口 '{parsed['interface']}' 不在采集源 '{source}' 的授权范围 {allowed_ifaces} 内",
                        code="interface_not_authorized",
                        details={"interface": parsed["interface"], "allowedInterfaces": allowed_ifaces},
                    )
            effective_ttl = min(int(parsed["ttlSeconds"]), int(src_row["ttl_seconds"] or DISCOVERY_DEFAULT_TTL_SECONDS))
            visibility_scope = parsed["visibilityScope"] or src_row["visibility_scope"]
            source_errors = list(parsed["errors"])
            warnings = list(parsed["warnings"])

            # 1) 未来时间异常保护
            if (collected_dt - now_dt).total_seconds() > DISCOVERY_FUTURE_SKEW_SECONDS:
                err_msg = f"快照时间 {parsed['collectedAt']} 超前当前时间超过 {DISCOVERY_FUTURE_SKEW_SECONDS}s，已拒绝应用"
                snap_id = _new_id("snp")
                conn.execute(
                    """
                    INSERT INTO discovery_snapshots(
                        id, source, fingerprint, source_kind, interface, visibility_scope,
                        completeness, collected_at, received_at, ttl_seconds,
                        status, applied, observation_count, summary, warnings_json, errors_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'time_anomaly', 0, ?, ?, ?, ?)
                    """,
                    (
                        snap_id, source, parsed["fingerprint"], parsed["sourceKind"],
                        parsed["interface"], visibility_scope, parsed["completeness"],
                        parsed["collectedAt"], now, effective_ttl,
                        len(parsed["observations"]), err_msg, _dumps(warnings), _dumps([err_msg] + source_errors),
                    ),
                )
                conn.execute(
                    """
                    UPDATE discovery_sources
                    SET last_synced_at=?, last_status='time_anomaly', last_error=?, updated_at=?
                    WHERE source=?
                    """,
                    (now, err_msg, now, source),
                )
                self._record_event(
                    conn, text=f"采集源「{source}」{err_msg}", category="discovery",
                    field="collectedAt", source=source, observed_at=parsed["collectedAt"], at=now,
                )
                return {
                    "status": "time_anomaly",
                    "applied": False,
                    "snapshotId": snap_id,
                    "source": source,
                    "warnings": [err_msg] + warnings,
                    "errors": [err_msg] + source_errors,
                }

            # 2) 完全重复快照幂等去重
            dup = conn.execute(
                "SELECT id, status FROM discovery_snapshots WHERE source = ? AND fingerprint = ? LIMIT 1",
                (source, parsed["fingerprint"]),
            ).fetchone()
            if dup is not None:
                return {
                    "status": "duplicate",
                    "applied": False,
                    "snapshotId": dup["id"],
                    "source": source,
                    "warnings": ["收到完全重复的发现快照，未重复写入或改动设备状态"],
                    "errors": source_errors,
                }

            # 3) 乱序/旧快照不覆盖新快照
            last_collected = src_row["last_collected_at"]
            last_collected_dt = parse_iso_dt(last_collected)
            if last_collected_dt is not None and collected_dt < last_collected_dt:
                msg = f"快照时间 {parsed['collectedAt']} 早于该源最新快照 {last_collected}，已忽略覆盖"
                snap_id = _new_id("snp")
                conn.execute(
                    """
                    INSERT INTO discovery_snapshots(
                        id, source, fingerprint, source_kind, interface, visibility_scope,
                        completeness, collected_at, received_at, ttl_seconds,
                        status, applied, observation_count, summary, warnings_json, errors_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'stale_ignored', 0, ?, ?, ?, ?)
                    """,
                    (
                        snap_id, source, parsed["fingerprint"], parsed["sourceKind"],
                        parsed["interface"], visibility_scope, parsed["completeness"],
                        parsed["collectedAt"], now, effective_ttl,
                        len(parsed["observations"]), msg, _dumps(warnings), _dumps(source_errors),
                    ),
                )
                return {
                    "status": "stale_ignored",
                    "applied": False,
                    "snapshotId": snap_id,
                    "source": source,
                    "warnings": [msg] + warnings,
                    "errors": source_errors,
                }

            # 4) 到达即过期：仅记录审计，绝不把设备标记为当前在线
            if (now_dt - collected_dt).total_seconds() > effective_ttl:
                msg = f"快照已超过有效期（{effective_ttl}s，采集于 {parsed['collectedAt']}），仅保留记录，未作为当前在线证据"
                snap_id = _new_id("snp")
                conn.execute(
                    """
                    INSERT INTO discovery_snapshots(
                        id, source, fingerprint, source_kind, interface, visibility_scope,
                        completeness, collected_at, received_at, ttl_seconds,
                        status, applied, observation_count, summary, warnings_json, errors_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'expired_snapshot', 0, ?, ?, ?, ?)
                    """,
                    (
                        snap_id, source, parsed["fingerprint"], parsed["sourceKind"],
                        parsed["interface"], visibility_scope, parsed["completeness"],
                        parsed["collectedAt"], now, effective_ttl,
                        len(parsed["observations"]), msg, _dumps(warnings), _dumps(source_errors),
                    ),
                )
                conn.execute(
                    """
                    UPDATE discovery_sources
                    SET last_collected_at=?, last_synced_at=?, last_status='expired_snapshot',
                        last_error=?, last_fingerprint=?, last_observation_count=?, updated_at=?
                    WHERE source=?
                    """,
                    (
                        parsed["collectedAt"], now, msg, parsed["fingerprint"],
                        len(parsed["observations"]), now, source,
                    ),
                )
                return {
                    "status": "expired_snapshot",
                    "applied": False,
                    "snapshotId": snap_id,
                    "source": source,
                    "warnings": [msg] + warnings,
                    "errors": source_errors,
                }

            # 5) 正常应用（部分来源 errors 不清全网）
            merged_obs, collisions = _merge_observations_by_identity(parsed["observations"])
            ip_owners = _build_ip_owner_map(conn)

            created_ids: list[str] = []
            updated_ids: list[str] = []
            pending_ids: list[str] = []
            seen_device_ids: set[str] = set()

            for col in collisions:
                hits = col.get("_collidingIps") or col["addresses"]
                ckey = f"collision:{source}:{col.get('identityKey') or ','.join(sorted(hits))}"
                msg = f"同一快照内存在地址碰撞（{', '.join(hits)}），已转入待确认，未覆盖任何设备"
                pid = self._upsert_pending(
                    conn,
                    candidate_key=ckey,
                    source=source,
                    source_kind=parsed["sourceKind"],
                    interface=col.get("interface"),
                    identity_key=col.get("identityKey"),
                    identity_kind=col.get("identityKind"),
                    mac=col.get("mac"),
                    is_randomized=bool(col.get("isRandomized")),
                    addresses=col["addresses"],
                    hostname=col.get("hostname"),
                    evidence_class=col["evidenceClass"],
                    raw_state=col["state"],
                    reason="identity_collision",
                    conflict_device_ids=[],
                    seen_at=col.get("seenAt") or parsed["collectedAt"],
                    visibility_scope=visibility_scope,
                    message=msg,
                    now=now,
                )
                pending_ids.append(pid)
                warnings.append(msg)
                if self._should_record_conflict_event(
                    conn,
                    device_id=None,
                    identity_key=col.get("identityKey"),
                    addresses=hits,
                    reason="identity_collision",
                    now_dt=now_dt,
                ):
                    self._record_event(
                        conn, text=msg, category="conflict", field="discovery",
                        new_value={
                            "identityKey": col.get("identityKey"),
                            "mac": col.get("mac"),
                            "addresses": hits,
                            "source": source,
                            "reason": "identity_collision",
                        },
                        source=source, observed_at=parsed["collectedAt"], at=now,
                    )

            for ob in merged_obs:
                ikey = ob.get("identityKey")
                ob_addrs = ob["addresses"]
                ev_class = ob["evidenceClass"]
                ob_seen_at = ob.get("seenAt")
                ob_seen_dt = parse_iso_dt(ob_seen_at) if ob_seen_at else None

                # 单条观测时间真实性校验：未来时间忽略；无时间或自身已过期的 active 证据降级，绝不标记当前在线。
                if ob_seen_dt is not None and (ob_seen_dt - now_dt).total_seconds() > DISCOVERY_FUTURE_SKEW_SECONDS:
                    warnings.append(
                        f"观测记录 {ob.get('mac') or ob.get('observedId') or ob_addrs} 时间 {ob_seen_at} 超前当前时间超过 {DISCOVERY_FUTURE_SKEW_SECONDS}s，已忽略"
                    )
                    continue
                ob_expired = (
                    ob_seen_dt is not None and (now_dt - ob_seen_dt).total_seconds() > effective_ttl
                )
                if ev_class == "active":
                    if ob_seen_dt is None:
                        ev_class = "unknown"
                        warnings.append(
                            f"观测记录 {ob.get('mac') or ob.get('observedId') or ob_addrs} 缺少有效观测时间，未标为在线"
                        )
                    elif ob_expired:
                        ev_class = "cached"
                        warnings.append(
                            f"观测记录 {ob.get('mac') or ob.get('observedId') or ob_addrs} 时间 {ob_seen_at} 已超过 TTL（{effective_ttl}s），未刷新为在线"
                        )

                if not ikey:
                    # 仅 IP 无 MAC/observedId：绝不作为稳定身份自动关联或创建重复设备
                    conflict_devs = sorted({did for a in ob_addrs for did, _ in ip_owners.get(a, [])})
                    # 当无关联设备冲突，且来自路由器列表或已有启用的 router_clients 权威源时，
                    # 跳过无 MAC 的裸 FAILED/不可达 ARP 噪音，避免 pending 队列刷屏。
                    if ev_class == "unreachable" and ob.get("mac") is None and not conflict_devs:
                        has_router_src = parsed["sourceKind"] == "router_clients" or (
                            conn.execute(
                                "SELECT 1 FROM discovery_sources WHERE source_kind = 'router_clients' AND enabled = 1 LIMIT 1"
                            ).fetchone()
                            is not None
                        )
                        if has_router_src:
                            continue
                    ckey = f"ip_only:{source}:{','.join(sorted(ob_addrs))}"
                    msg = f"观测记录仅含地址 {', '.join(ob_addrs)}（缺少 MAC 或稳定 ID），已转入待确认，未自动关联"
                    pid = self._upsert_pending(
                        conn,
                        candidate_key=ckey,
                        source=source,
                        source_kind=parsed["sourceKind"],
                        interface=ob.get("interface"),
                        identity_key=None,
                        identity_kind=None,
                        mac=None,
                        is_randomized=False,
                        addresses=ob_addrs,
                        hostname=ob.get("hostname"),
                        evidence_class=ev_class,
                        raw_state=ob["state"],
                        reason="ip_reuse" if conflict_devs else "cached_only",
                        conflict_device_ids=conflict_devs,
                        seen_at=ob_seen_at,
                        visibility_scope=visibility_scope,
                        message=msg,
                        now=now,
                    )
                    pending_ids.append(pid)
                    warnings.append(msg)
                    continue

                ident_row = conn.execute(
                    "SELECT * FROM device_identities WHERE identity_key = ?", (ikey,)
                ).fetchone()

                if ident_row is not None:
                    dev_id = ident_row["device_id"]
                    seen_device_ids.add(dev_id)
                    dev_row = conn.execute("SELECT * FROM devices WHERE id = ?", (dev_id,)).fetchone()
                    if dev_row is None:
                        continue
                    old_records = _loads(dev_row["addresses_json"], [])
                    # 检测是否与其他设备存在 IP 冲突
                    other_conflicts = [
                        (a, [f"{oname} ({oid})" for oid, oname in ip_owners.get(a, []) if oid != dev_id])
                        for a in ob_addrs
                    ]
                    other_conflicts = [(a, names) for a, names in other_conflicts if names]
                    for a, names in other_conflicts:
                        warnings.append(f"地址 {a} 同时登记在其他设备（{', '.join(names)}），已保留各自身份，未合并")

                    new_records = self._merge_device_addresses_for_discovery(
                        conn,
                        device_id=dev_id,
                        device_name=dev_row["name"],
                        old_records=old_records,
                        new_addrs=ob_addrs,
                        source=source,
                        interface=ob.get("interface"),
                        seen_at=ob_seen_at,
                        evidence_class=ev_class,
                        now=now,
                    )
                    # 更新身份最近记录
                    ident_last_seen = ident_row["last_seen_at"]
                    if ob_seen_at and (not ident_last_seen or parse_iso_dt(ob_seen_at) > parse_iso_dt(ident_last_seen)):
                        ident_last_seen = ob_seen_at
                    ident_last_active = ident_row["last_active_at"]
                    if ev_class == "active" and ob_seen_at:
                        if not ident_last_active or parse_iso_dt(ob_seen_at) > parse_iso_dt(ident_last_active):
                            ident_last_active = ob_seen_at
                    conn.execute(
                        """
                        UPDATE device_identities
                        SET source=?, interface=?, last_seen_at=?, last_active_at=?,
                            last_state=?, last_evidence_class=?,
                            observed_hostname=COALESCE(?, observed_hostname)
                        WHERE identity_key=?
                        """,
                        (
                            source, ob.get("interface"), ident_last_seen, ident_last_active,
                            ob["state"], ev_class, ob.get("hostname"), ikey,
                        ),
                    )
                    # 计算设备整体发现状态（防止旧 REACHABLE 覆盖新离线，或旧 FAILED 覆盖新在线）
                    dd_row = conn.execute(
                        "SELECT * FROM device_discovery WHERE device_id = ?", (dev_id,)
                    ).fetchone()
                    managed_state = bool(dd_row["managed_state"]) if dd_row else False
                    prev_state = dd_row["last_state"] if dd_row else None
                    prev_last_seen = dd_row["last_seen_at"] if dd_row else None
                    prev_last_active = dd_row["last_active_at"] if dd_row else None
                    prev_seen_dt = parse_iso_dt(prev_last_seen)
                    prev_active_dt = parse_iso_dt(prev_last_active)
                    new_last_seen = prev_last_seen
                    if ob_seen_dt is not None and (prev_seen_dt is None or ob_seen_dt > prev_seen_dt):
                        new_last_seen = ob_seen_at
                    new_last_active = prev_last_active
                    new_disc_state = prev_state
                    if ev_class == "active" and ob_seen_dt is not None:
                        newer_than_active = prev_active_dt is None or ob_seen_dt >= prev_active_dt
                        newer_than_offline = prev_state != "offline" or prev_seen_dt is None or ob_seen_dt > prev_seen_dt
                        if newer_than_active and newer_than_offline:
                            new_disc_state = "online"
                            if prev_active_dt is None or ob_seen_dt > prev_active_dt:
                                new_last_active = ob_seen_at
                    elif ev_class == "unreachable" and ob_seen_dt is not None:
                        not_older_than_active = prev_active_dt is None or ob_seen_dt >= prev_active_dt
                        if not_older_than_active:
                            # 仅当没有其他新鲜活跃身份时才标记离线
                            other_active = conn.execute(
                                """
                                SELECT last_active_at FROM device_identities
                                WHERE device_id = ? AND identity_key != ? AND last_evidence_class = 'active'
                                """,
                                (dev_id, ikey),
                            ).fetchall()
                            still_active = any(
                                (parse_iso_dt(r["last_active_at"]) is not None and
                                 (now_dt - parse_iso_dt(r["last_active_at"])).total_seconds() <= effective_ttl)
                                for r in other_active
                            )
                            if not still_active:
                                new_disc_state = "offline"

                    if dd_row is None:
                        conn.execute(
                            """
                            INSERT INTO device_discovery(
                                device_id, managed_state, confirmation, last_source, last_source_kind,
                                last_interface, first_seen_at, last_seen_at, last_active_at,
                                last_state, last_evidence_class, observed_hostname,
                                missing_from_latest, ttl_seconds, visibility_scope
                            ) VALUES (?, 0, 'confirmed', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                            """,
                            (
                                dev_id, source, parsed["sourceKind"], ob.get("interface"),
                                ob_seen_at or now, new_last_seen, new_last_active,
                                new_disc_state, ev_class, ob.get("hostname"),
                                effective_ttl, visibility_scope,
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE device_discovery
                            SET last_source=?, last_source_kind=?, last_interface=?,
                                last_seen_at=?, last_active_at=?, last_state=?,
                                last_evidence_class=?, observed_hostname=COALESCE(?, observed_hostname),
                                missing_from_latest=0, ttl_seconds=?, visibility_scope=?
                            WHERE device_id=?
                            """,
                            (
                                source, parsed["sourceKind"], ob.get("interface"),
                                new_last_seen, new_last_active, new_disc_state,
                                ev_class, ob.get("hostname"), effective_ttl, visibility_scope, dev_id,
                            ),
                        )

                    dev_updates: dict[str, Any] = {}
                    if new_records != old_records:
                        dev_updates["addresses_json"] = _dumps(new_records)
                    if ev_class == "active" and ob_seen_at:
                        old_seen_dt = parse_iso_dt(dev_row["seen_at"])
                        if old_seen_dt is None or parse_iso_dt(ob_seen_at) > old_seen_dt:
                            dev_updates["seen_at"] = ob_seen_at

                    # 被动设备与 OS 候选指纹自动补全（仅填补空缺，绝不覆盖已确认/手工 OS 或修改 revision）
                    effective_hostname = (
                        ob.get("hostname")
                        or (dd_row["observed_hostname"] if dd_row is not None else None)
                        or ident_row["observed_hostname"]
                    )
                    effective_conn_hint = ob.get("connectionHint")
                    cur_os = {**default_os(), **_loads(dev_row["os_json"], {})}
                    cur_name = dev_row["name"] or ""
                    cur_group = (dev_row["device_group"] or "").strip()
                    cur_kind = (dev_row["kind"] or "").strip()
                    cur_model = (dev_row["model"] or "").strip()
                    cur_conn = (dev_row["connection"] or "").strip()
                    cur_os_conf = cur_os.get("confidence") or "unknown"
                    cur_os_unconfirmed = cur_os_conf in ("unknown", "pending")
                    is_pending_dev = (dd_row["confirmation"] if dd_row is not None else "confirmed") == "pending"
                    has_new_hostname = bool(ob.get("hostname")) and ob.get("hostname") != (
                        dd_row["observed_hostname"] if dd_row is not None else None
                    )
                    if (
                        (effective_hostname or effective_conn_hint)
                        and (
                            cur_name.startswith("未知终端")
                            or has_new_hostname
                            or not cur_group
                            or not cur_kind
                            or not cur_model
                            or not cur_conn
                            or cur_os_unconfirmed
                        )
                    ):
                        ob_vendor = None if ob.get("isRandomized") else lookup_oui_vendor(ob.get("mac"))
                        fp = infer_device_fingerprint(
                            hostname=effective_hostname,
                            vendor=ob_vendor,
                            mac=ob.get("mac"),
                            connection_hint=effective_conn_hint,
                        )
                        if fp:
                            if fp.get("group") and (
                                not cur_group
                                or (
                                    is_pending_dev
                                    and cur_name.startswith("未知终端")
                                    and cur_group == "智能设备"
                                    and fp["group"] != cur_group
                                )
                            ):
                                dev_updates["device_group"] = fp["group"]
                            if fp.get("kind") and not cur_kind:
                                dev_updates["kind"] = fp["kind"]
                            if fp.get("model") and not cur_model:
                                dev_updates["model"] = fp["model"]
                            if fp.get("connection") and not cur_conn:
                                dev_updates["connection"] = fp["connection"]
                            if fp.get("osCandidate") and cur_os_unconfirmed:
                                cur_os["id"] = fp.get("osIconHint") or cur_os.get("id")
                                cur_os["name"] = fp["osCandidate"]
                                cur_os["confidence"] = "confirmed"
                                cur_os["candidate"] = None
                                cur_os["source"] = "名称指纹识别"
                                cur_os["at"] = ob_seen_at or parsed["collectedAt"]
                                dev_updates["os_json"] = _dumps(cur_os)

                    if managed_state and new_disc_state in ("online", "offline") and dev_row["state"] != new_disc_state:
                        dev_updates["state"] = new_disc_state
                        label = "重新上线" if new_disc_state == "online" else "明确失联/不可达"
                        self._record_event(
                            conn,
                            text=f"设备「{dev_row['name']}」{label}（来源 {source}）",
                            category="discovery",
                            device_id=dev_id,
                            field="state",
                            old_value=dev_row["state"],
                            new_value=new_disc_state,
                            source=source,
                            observed_at=ob_seen_at,
                            at=now,
                        )
                    elif new_disc_state in ("online", "offline") and prev_state != new_disc_state:
                        label = "观测到在线" if new_disc_state == "online" else "观测到不可达"
                        self._record_event(
                            conn,
                            text=f"设备「{dev_row['name']}」{label}（来源 {source}，保留手工状态）",
                            category="discovery",
                            device_id=dev_id,
                            field="discovery.presence",
                            old_value=prev_state,
                            new_value=new_disc_state,
                            source=source,
                            observed_at=ob_seen_at,
                            at=now,
                        )

                    if dev_updates:
                        # Background discovery sync must NOT increment devices.revision,
                        # so periodic 30s observations never trigger false 409 conflicts
                        # while a user is editing a device.
                        dev_updates["updated_at"] = now
                        assigns = ", ".join(f"{c} = ?" for c in dev_updates)
                        conn.execute(
                            f"UPDATE devices SET {assigns} WHERE id = ?",
                            (*dev_updates.values(), dev_id),
                        )
                    # 更新本轮内存 IP 映射，防止同一轮稍后另一身份复用刚更新的 IP
                    for addr in ob_addrs:
                        lst = ip_owners.setdefault(addr, [])
                        if all(oid != dev_id for oid, _ in lst):
                            lst.append((dev_id, dev_row["name"]))
                    updated_ids.append(dev_id)
                else:
                    # 未知新身份：先检查 IP 是否已被已有设备使用（复用旧 IP 绝不自动合并或覆盖！）
                    conflict_devs_pairs = [
                        (oid, oname)
                        for a in ob_addrs
                        for oid, oname in ip_owners.get(a, [])
                    ]
                    conflict_dev_ids = sorted({oid for oid, _ in conflict_devs_pairs})
                    if conflict_dev_ids:
                        conflict_names = sorted({f"{oname} ({oid})" for oid, oname in conflict_devs_pairs})
                        reason = "randomized_conflict" if ob.get("isRandomized") else "ip_reuse"
                        msg = (
                            f"发现新身份 {ob.get('mac') or ob.get('observedId')} 使用了已有设备地址 "
                            f"{', '.join(ob_addrs)}（当前关联：{', '.join(conflict_names)}），"
                            f"已转入待确认，未覆盖或合并旧主机"
                        )
                        pid = self._upsert_pending(
                            conn,
                            candidate_key=f"reuse:{ikey}",
                            source=source,
                            source_kind=parsed["sourceKind"],
                            interface=ob.get("interface"),
                            identity_key=ikey,
                            identity_kind=ob.get("identityKind"),
                            mac=ob.get("mac"),
                            is_randomized=bool(ob.get("isRandomized")),
                            addresses=ob_addrs,
                            hostname=ob.get("hostname"),
                            evidence_class=ev_class,
                            raw_state=ob["state"],
                            reason=reason,
                            conflict_device_ids=conflict_dev_ids,
                            seen_at=ob_seen_at or parsed["collectedAt"],
                            visibility_scope=visibility_scope,
                            message=msg,
                            now=now,
                        )
                        pending_ids.append(pid)
                        warnings.append(msg)
                        if self._should_record_conflict_event(
                            conn,
                            device_id=conflict_dev_ids[0],
                            identity_key=ikey,
                            addresses=ob_addrs,
                            reason=reason,
                            now_dt=now_dt,
                        ):
                            self._record_event(
                                conn,
                                text=msg,
                                category="conflict",
                                device_id=conflict_dev_ids[0],
                                field="discovery",
                                new_value={"identityKey": ikey, "addresses": ob_addrs, "source": source, "reason": reason},
                                source=source,
                                observed_at=ob_seen_at or parsed["collectedAt"],
                                at=now,
                            )
                        continue

                    if ev_class == "active":
                        # 活跃在线未知终端：自动进入空间（未分配区、未知型号/系统、服务未采集、待确认）
                        new_dev_id = _new_id("dev")
                        addr_records = [
                            {
                                "address": a,
                                "kind": infer_address_kind(a),
                                "interface": ob.get("interface"),
                                "source": source,
                                "at": ob_seen_at or parsed["collectedAt"],
                                "confirmation": "observed",
                            }
                            for a in ob_addrs
                        ]
                        cls_rules = load_classification_rules(conn)
                        matched_rule = classify_addresses(ob_addrs, cls_rules)
                        ob_vendor = None if ob.get("isRandomized") else lookup_oui_vendor(ob.get("mac"))
                        fp = infer_device_fingerprint(
                            hostname=ob.get("hostname"),
                            vendor=ob_vendor,
                            mac=ob.get("mac"),
                            connection_hint=ob.get("connectionHint"),
                        )
                        fp_display_name = str(fp.get("displayName") or "").strip() if fp else ""
                        if parsed["sourceKind"] == "router_clients" and fp_display_name:
                            new_name = fp_display_name
                        else:
                            new_name = _format_unknown_name(ob.get("mac"), ob.get("observedId"), ob_addrs)
                        rule_is_specific = _matched_rule_is_specific(matched_rule, cls_rules)
                        if rule_is_specific and matched_rule:
                            init_group = matched_rule["group"]
                            init_kind = matched_rule["kind"] or fp.get("kind")
                        else:
                            init_group = fp.get("group") or (matched_rule["group"] if matched_rule else "智能设备")
                            init_kind = fp.get("kind") or (matched_rule["kind"] if matched_rule else None)
                        init_room = matched_rule["room"] if matched_rule else None
                        init_zone = matched_rule["zone"] if matched_rule else None
                        init_model = fp.get("model")
                        init_conn = fp.get("connection")
                        init_os = default_os()
                        if fp.get("osCandidate"):
                            init_os["id"] = fp.get("osIconHint")
                            init_os["name"] = fp["osCandidate"]
                            init_os["confidence"] = "confirmed"
                            init_os["candidate"] = None
                            init_os["source"] = "名称指纹识别"
                            init_os["at"] = ob_seen_at or parsed["collectedAt"]
                        conn.execute(
                            """
                            INSERT INTO devices(
                                id, revision, name, kind, device_group, model, photo,
                                room, zone, slot, connection, gateway, dns, state, seen_at,
                                inventory, services_collected, services_collected_at, services_source,
                                aliases_json, addresses_json, os_json, notes, created_at, updated_at
                            ) VALUES (?, 1, ?, ?, ?, ?, 'unknown',
                                      ?, ?, NULL, ?, NULL, NULL, 'online', ?,
                                      'uncollected', 0, NULL, NULL,
                                      '[]', ?, ?, NULL, ?, ?)
                            """,
                            (
                                new_dev_id, new_name, init_kind, init_group, init_model,
                                init_room, init_zone, init_conn, ob_seen_at or parsed["collectedAt"],
                                _dumps(addr_records), _dumps(init_os), now, now,
                            ),
                        )
                        conn.execute(
                            """
                            INSERT INTO device_identities(
                                identity_key, device_id, identity_kind, mac, is_randomized,
                                source, interface, first_seen_at, last_seen_at, last_active_at,
                                last_state, last_evidence_class, observed_hostname
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                ikey, new_dev_id, ob.get("identityKind") or "mac",
                                ob.get("mac"), 1 if ob.get("isRandomized") else 0,
                                source, ob.get("interface"),
                                ob_seen_at or parsed["collectedAt"],
                                ob_seen_at or parsed["collectedAt"],
                                ob_seen_at or parsed["collectedAt"],
                                ob["state"], "active", ob.get("hostname"),
                            ),
                        )
                        conn.execute(
                            """
                            INSERT INTO device_discovery(
                                device_id, managed_state, confirmation, last_source, last_source_kind,
                                last_interface, first_seen_at, last_seen_at, last_active_at,
                                last_state, last_evidence_class, observed_hostname,
                                missing_from_latest, ttl_seconds, visibility_scope
                            ) VALUES (?, 1, 'pending', ?, ?, ?, ?, ?, ?, 'online', 'active', ?, 0, ?, ?)
                            """,
                            (
                                new_dev_id, source, parsed["sourceKind"], ob.get("interface"),
                                ob_seen_at or parsed["collectedAt"],
                                ob_seen_at or parsed["collectedAt"],
                                ob_seen_at or parsed["collectedAt"],
                                ob.get("hostname"), effective_ttl, visibility_scope,
                            ),
                        )
                        self._record_event(
                            conn,
                            text=f"发现新在线终端「{new_name}」（来源 {source}，未分配区，待确认）",
                            category="discovery",
                            device_id=new_dev_id,
                            field="device",
                            new_value={"identityKey": ikey, "addresses": ob_addrs, "source": source},
                            source=source,
                            observed_at=ob_seen_at or parsed["collectedAt"],
                            at=now,
                        )
                        for a in ob_addrs:
                            ip_owners.setdefault(a, []).append((new_dev_id, new_name))
                        seen_device_ids.add(new_dev_id)
                        created_ids.append(new_dev_id)
                    elif ev_class in ("cached", "lease_only"):
                        reason = "lease_only" if ev_class == "lease_only" else "cached_only"
                        msg = (
                            f"仅观测到{'DHCP 租约' if ev_class == 'lease_only' else '历史缓存'}记录 "
                            f"{ob.get('mac') or ob.get('observedId')}（{', '.join(ob_addrs) or '无地址'}），"
                            f"不能证明当前在线，已放入待确认"
                        )
                        pid = self._upsert_pending(
                            conn,
                            candidate_key=f"cand:{ikey}",
                            source=source,
                            source_kind=parsed["sourceKind"],
                            interface=ob.get("interface"),
                            identity_key=ikey,
                            identity_kind=ob.get("identityKind"),
                            mac=ob.get("mac"),
                            is_randomized=bool(ob.get("isRandomized")),
                            addresses=ob_addrs,
                            hostname=ob.get("hostname"),
                            evidence_class=ev_class,
                            raw_state=ob["state"],
                            reason=reason,
                            conflict_device_ids=[],
                            seen_at=ob_seen_at,
                            visibility_scope=visibility_scope,
                            message=msg,
                            now=now,
                        )
                        pending_ids.append(pid)

            # 缺失观测不是离线证据：仅标记 missing_from_latest=1，绝不删设备或标 offline。
            if seen_device_ids:
                placeholders = ",".join("?" for _ in seen_device_ids)
                conn.execute(
                    f"""
                    UPDATE device_discovery
                    SET missing_from_latest = 1
                    WHERE last_source = ? AND device_id NOT IN ({placeholders})
                    """,
                    (source, *seen_device_ids),
                )
            else:
                conn.execute(
                    "UPDATE device_discovery SET missing_from_latest = 1 WHERE last_source = ?",
                    (source,),
                )

            snap_id = _new_id("snp")
            status = "applied_with_errors" if source_errors else "applied"
            summary = (
                f"新增 {len(created_ids)} 台 · 更新 {len(updated_ids)} 台 · 待确认 {len(pending_ids)} 项"
                + (f" · 错误 {len(source_errors)} 项" if source_errors else "")
            )
            conn.execute(
                """
                INSERT INTO discovery_snapshots(
                    id, source, fingerprint, source_kind, interface, visibility_scope,
                    completeness, collected_at, received_at, ttl_seconds,
                    status, applied, observation_count, summary, warnings_json, errors_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    snap_id, source, parsed["fingerprint"], parsed["sourceKind"],
                    parsed["interface"], visibility_scope, parsed["completeness"],
                    parsed["collectedAt"], now, effective_ttl, status,
                    len(parsed["observations"]), summary, _dumps(warnings), _dumps(source_errors),
                ),
            )
            next_last_collected = (
                parsed["collectedAt"]
                if parsed.get("sourceTimestampPresent", True)
                else src_row["last_collected_at"]
            )
            conn.execute(
                """
                UPDATE discovery_sources
                SET last_collected_at=?, last_synced_at=?, last_status=?,
                    last_error=?, last_fingerprint=?, last_observation_count=?, updated_at=?
                WHERE source=?
                """,
                (
                    next_last_collected, now, status,
                    "; ".join(source_errors) if source_errors else None,
                    parsed["fingerprint"], len(parsed["observations"]), now, source,
                ),
            )
            _prune_source_snapshots(
                conn,
                source,
                now_dt=now_dt,
                keep_fingerprint=parsed["fingerprint"],
            )
            return {
                "status": status,
                "applied": True,
                "snapshotId": snap_id,
                "source": source,
                "createdDeviceIds": created_ids,
                "updatedDeviceIds": updated_ids,
                "pendingIds": pending_ids,
                "visibilityScope": visibility_scope,
                "warnings": warnings,
                "errors": source_errors,
                "summary": summary,
            }

    def _save_sync_state(self, *, ok: bool, error: str | None) -> None:
        if self.read_only:
            return
        try:
            with self._write_tx() as conn:
                _record_sync_state(conn, ok=ok, error=error, at=utc_now_iso())
        except Exception:
            # 记录同步状态失败不得掩盖原始同步结果。
            pass

    def sync_discovery_dir(self, discovery_dir: Path | None) -> dict[str, Any]:
        """安全读取只读挂载目录内的 .json 快照文件（禁符号链接、限大小、幂等，并持久化目录级错误）。"""
        if discovery_dir is None:
            return {"ok": False, "configured": False, "results": [], "errors": ["未配置 LAN_DISCOVERY_DIR"]}
        root = Path(discovery_dir)
        if not root.exists():
            err = f"发现快照目录不存在：{root}"
            self._save_sync_state(ok=False, error=err)
            return {"ok": False, "configured": True, "results": [], "errors": [err]}
        if root.is_symlink() or not root.is_dir():
            err = f"拒绝非目录或符号链接快照路径：{root}"
            self._save_sync_state(ok=False, error=err)
            return {"ok": False, "configured": True, "results": [], "errors": [err]}

        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        results: list[dict[str, Any]] = []
        errors: list[str] = []
        try:
            dir_fd = os.open(root, flags | os.O_DIRECTORY)
        except OSError as err:
            msg = f"无法打开快照目录：{err}"
            self._save_sync_state(ok=False, error=msg)
            return {"ok": False, "configured": True, "results": [], "errors": [msg]}
        try:
            entries = sorted(name for name in os.listdir(dir_fd) if name.endswith(".json") and not name.startswith("."))
            for name in entries[:32]:
                try:
                    fd = os.open(name, flags, dir_fd=dir_fd)
                    try:
                        st = os.fstat(fd)
                        if not stat.S_ISREG(st.st_mode):
                            errors.append(f"{name}: 跳过非常规文件")
                            continue
                        if st.st_size > DISCOVERY_MAX_SNAPSHOT_BYTES:
                            errors.append(f"{name}: 超过大小上限 {DISCOVERY_MAX_SNAPSHOT_BYTES} 字节")
                            continue
                        with os.fdopen(fd, "rb") as fh:
                            fd = -1
                            raw = fh.read(DISCOVERY_MAX_SNAPSHOT_BYTES + 1)
                        payload = json.loads(raw.decode("utf-8"))
                    finally:
                        if fd >= 0:
                            os.close(fd)
                    res = self.ingest_discovery_snapshot(payload)
                    results.append({"file": name, **res})
                except APIError as err:
                    errors.append(f"{name}: {err.message}")
                    results.append({"file": name, "status": "error", "applied": False, "error": err.message, "code": err.code})
                except (OSError, UnicodeDecodeError, ValueError) as err:
                    errors.append(f"{name}: {err}")
                    results.append({"file": name, "status": "error", "applied": False, "error": str(err)})
        finally:
            os.close(dir_fd)
        self._save_sync_state(ok=not errors, error="; ".join(errors) if errors else None)
        return {"ok": not errors, "configured": True, "results": results, "errors": errors}

    def confirm_discovered_device(self, device_id: str, payload: Any) -> dict[str, Any]:
        data = check_known_keys(payload or {}, CONFIRM_DEVICE_KEYS, "body")
        now = utc_now_iso()
        with self._write_tx() as conn:
            row = self._get_device_row(conn, device_id)
            current_rev = int(row["revision"])
            if "revision" in data:
                expected_rev = clean_int(data["revision"], "revision", minimum=1)
                if current_rev != expected_rev:
                    raise APIError(
                        409, f"设备版本冲突：期望 revision={expected_rev}，当前为 {current_rev}",
                        code="revision_conflict",
                        details={"expectedRevision": expected_rev, "currentRevision": current_rev},
                    )
            updates: dict[str, Any] = {}
            if "name" in data:
                updates["name"] = clean_str(data["name"], "name", required=True, max_len=120)
            if "kind" in data:
                updates["kind"] = clean_str(data["kind"], "kind", max_len=64)
            if "group" in data:
                updates["device_group"] = clean_enum(data["group"], DEVICE_GROUPS, "group")
            if "model" in data:
                updates["model"] = clean_str(data["model"], "model", max_len=120)
            if "photo" in data:
                updates["photo"] = validate_photo_key(data["photo"], "photo")
            if "room" in data:
                updates["room"] = clean_str(data["room"], "room", max_len=80)
            if "placement" in data:
                patch = validate_placement_patch(data["placement"], "placement")
                if "zone" in patch:
                    updates["zone"] = patch["zone"]
                if "slot" in patch:
                    updates["slot"] = patch["slot"]
            if "aliases" in data:
                updates["aliases_json"] = _dumps(clean_string_list(data["aliases"], "aliases") if data["aliases"] else [])
            if "notes" in data:
                updates["notes"] = clean_str(data["notes"], "notes", max_len=1000)

            dd_row = conn.execute("SELECT * FROM device_discovery WHERE device_id = ?", (device_id,)).fetchone()
            if dd_row is not None:
                conn.execute("UPDATE device_discovery SET confirmation = 'confirmed' WHERE device_id = ?", (device_id,))
            updates["revision"] = current_rev + 1
            updates["updated_at"] = now
            assigns = ", ".join(f"{c} = ?" for c in updates)
            conn.execute(f"UPDATE devices SET {assigns} WHERE id = ?", (*updates.values(), device_id))
            self._record_event(
                conn,
                text=f"确认设备身份「{updates.get('name', row['name'])}」",
                category="discovery",
                device_id=device_id,
                field="discovery.confirmation",
                old_value="pending",
                new_value="confirmed",
                source="人工确认",
                at=now,
            )
            refreshed = self._get_device_row(conn, device_id)
            return {"device": self._hydrate_devices(conn, [refreshed])[0]}

    def link_discovered_device(self, device_id: str, payload: Any) -> dict[str, Any]:
        """将待确认发现终端关联到已有已登记设备，严格保留目标设备的 OS、服务、房间与摆位。"""
        data = check_known_keys(payload, LINK_DEVICE_KEYS, "body")
        target_id = clean_id(data.get("targetDeviceId"), "targetDeviceId", required=True)
        assert target_id is not None
        if target_id == device_id:
            raise APIError(422, "不能将设备关联到自身", code="validation_error")

        now = utc_now_iso()
        with self._write_tx() as conn:
            src_row = self._get_device_row(conn, device_id)
            dst_row = self._get_device_row(conn, target_id)
            if "revision" in data:
                exp = clean_int(data["revision"], "revision", minimum=1)
                if int(src_row["revision"]) != exp:
                    raise APIError(409, f"待关联设备版本冲突：期望 {exp}，当前 {src_row['revision']}", code="revision_conflict")
            if "targetRevision" in data:
                exp_t = clean_int(data["targetRevision"], "targetRevision", minimum=1)
                if int(dst_row["revision"]) != exp_t:
                    raise APIError(409, f"目标设备版本冲突：期望 {exp_t}，当前 {dst_row['revision']}", code="revision_conflict")

            # 迁移所有观测身份到目标设备
            src_idents = conn.execute(
                "SELECT * FROM device_identities WHERE device_id = ?", (device_id,)
            ).fetchall()
            conn.execute("UPDATE device_identities SET device_id = ? WHERE device_id = ?", (target_id, device_id))

            # 合并地址记录（不重复、保留目标原有手工与报告地址）
            dst_recs = _loads(dst_row["addresses_json"], [])
            src_recs = _loads(src_row["addresses_json"], [])
            existing_keys = {(r.get("address"), r.get("interface")) for r in dst_recs if isinstance(r, dict)}
            merged_recs = list(dst_recs)
            for r in src_recs:
                if isinstance(r, dict) and (r.get("address"), r.get("interface")) not in existing_keys:
                    merged_recs.append(r)
                    existing_keys.add((r.get("address"), r.get("interface")))

            # 合并 discovery 状态（不覆盖目标的 OS、服务、房间、型号、摆位，按真实 UTC 时序与时效合并！）
            now_dt = parse_iso_dt(now)
            src_dd = conn.execute("SELECT * FROM device_discovery WHERE device_id = ?", (device_id,)).fetchone()
            dst_dd = conn.execute("SELECT * FROM device_discovery WHERE device_id = ?", (target_id,)).fetchone()
            src_fresh_online = False
            src_cand_offline = False
            if src_dd is not None:
                src_ttl = int(src_dd["ttl_seconds"] or DISCOVERY_DEFAULT_TTL_SECONDS)
                src_ev = src_dd["last_evidence_class"] or "unknown"
                src_active_ts = src_dd["last_active_at"] if src_ev == "active" else None
                src_fresh_online = src_ev == "active" and _is_evidence_fresh(src_active_ts, src_ttl, now_dt)
                src_cand_offline = src_ev == "unreachable" and _is_evidence_fresh(src_dd["last_seen_at"], src_ttl, now_dt)
                if dst_dd is None:
                    # 源过期时不得把目标标为 online；来源与观测时间保持同一原始记录。
                    init_disc_state = "online" if src_fresh_online else ("offline" if src_cand_offline else "unknown")
                    conn.execute(
                        """
                        INSERT INTO device_discovery(
                            device_id, managed_state, confirmation, last_source, last_source_kind,
                            last_interface, first_seen_at, last_seen_at, last_active_at,
                            last_state, last_evidence_class, observed_hostname,
                            missing_from_latest, ttl_seconds, visibility_scope
                        ) VALUES (?, 1, 'confirmed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            target_id, src_dd["last_source"], src_dd["last_source_kind"],
                            src_dd["last_interface"], src_dd["first_seen_at"], src_dd["last_seen_at"],
                            src_active_ts, init_disc_state, src_ev,
                            src_dd["observed_hostname"], int(src_dd["missing_from_latest"] or 0),
                            src_ttl, src_dd["visibility_scope"],
                        ),
                    )
                    won_active = src_fresh_online
                else:
                    merged_dd, won_active = _merge_discovery_record(
                        dst_dd,
                        src_source=src_dd["last_source"],
                        src_source_kind=src_dd["last_source_kind"],
                        src_interface=src_dd["last_interface"],
                        src_first_seen=src_dd["first_seen_at"],
                        src_last_seen=src_dd["last_seen_at"],
                        src_last_active=src_active_ts,
                        src_evidence_class=src_ev,
                        src_hostname=src_dd["observed_hostname"],
                        src_missing=int(src_dd["missing_from_latest"] or 0),
                        src_ttl=src_ttl,
                        src_scope=src_dd["visibility_scope"],
                        now_dt=now_dt,
                    )
                    conn.execute(
                        """
                        UPDATE device_discovery
                        SET confirmation='confirmed',
                            last_source=?, last_source_kind=?, last_interface=?,
                            first_seen_at=?, last_seen_at=?, last_active_at=?,
                            last_state=?, last_evidence_class=?, observed_hostname=?,
                            missing_from_latest=?, ttl_seconds=?, visibility_scope=?
                        WHERE device_id=?
                        """,
                        (
                            merged_dd["last_source"], merged_dd["last_source_kind"], merged_dd["last_interface"],
                            merged_dd["first_seen_at"], merged_dd["last_seen_at"], merged_dd["last_active_at"],
                            merged_dd["last_state"], merged_dd["last_evidence_class"], merged_dd["observed_hostname"],
                            merged_dd["missing_from_latest"], merged_dd["ttl_seconds"], merged_dd["visibility_scope"],
                            target_id,
                        ),
                    )
            else:
                won_active = False

            dst_updates: dict[str, Any] = {
                "addresses_json": _dumps(merged_recs),
                "revision": int(dst_row["revision"]) + 1,
                "updated_at": now,
            }
            if src_row["seen_at"] and _is_ts_after(src_row["seen_at"], dst_row["seen_at"]):
                dst_updates["seen_at"] = src_row["seen_at"]
            # 只有源最新活跃证据未过期（且目标允许被发现管理）时才更新 devices.state 为 online。
            if won_active and (dst_dd is None or bool(dst_dd["managed_state"])):
                dst_updates["state"] = "online"
            elif (
                src_dd is not None
                and dst_dd is not None
                and bool(dst_dd["managed_state"])
                and merged_dd["last_state"] == "offline"
                and dst_row["state"] != "offline"
            ):
                dst_updates["state"] = "offline"

            roles_cnt, rels_cnt = check_device_has_owned_network_data(conn, device_id)
            if roles_cnt > 0 or rels_cnt > 0:
                raise APIError(
                    409,
                    f"待关联设备「{src_row['name']}」已有独立网络职责（{roles_cnt}）或路由/代理关系（{rels_cnt}），"
                    f"请先处理或清理后再关联，避免静默丢失",
                    code="source_has_network_relations",
                    details={"rolesCount": roles_cnt, "relationsCount": rels_cnt},
                )
            mark_dangling_network_references(
                conn,
                device_id,
                src_row["name"],
                reason=f"target_merged:{target_id}",
                now=now,
                record_event_fn=self._record_event,
            )
            assigns = ", ".join(f"{c} = ?" for c in dst_updates)
            conn.execute(f"UPDATE devices SET {assigns} WHERE id = ?", (*dst_updates.values(), target_id))
            conn.execute("DELETE FROM devices WHERE id = ?", (device_id,))

            self._record_event(
                conn,
                text=f"将发现终端「{src_row['name']}」关联至已有设备「{dst_row['name']}」（保留原系统、服务与房间）",
                category="discovery",
                device_id=target_id,
                field="discovery.identities",
                old_value={"mergedDeviceId": device_id, "mergedName": src_row["name"]},
                new_value={"identities": [r["identity_key"] for r in src_idents]},
                source="人工关联",
                at=now,
            )
            refreshed = self._get_device_row(conn, target_id)
            return {
                "linked": True,
                "removedDeviceId": device_id,
                "device": self._hydrate_devices(conn, [refreshed])[0],
            }

    def resolve_discovery_pending(self, pending_id: str, payload: Any) -> dict[str, Any]:
        data = check_known_keys(payload, RESOLVE_PENDING_KEYS, "body")
        action = clean_enum(data.get("action"), DISCOVERY_PENDING_ACTIONS, "action")
        now = utc_now_iso()
        with self._write_tx() as conn:
            prow = conn.execute("SELECT * FROM discovery_pending WHERE id = ?", (pending_id,)).fetchone()
            if prow is None:
                raise APIError(404, f"待确认记录不存在：{pending_id}", code="not_found")
            if prow["status"] != "open":
                raise APIError(409, "该待确认记录已处理", code="already_resolved")

            addrs = _loads(prow["addresses_json"], [])
            ikey = prow["identity_key"]
            mac = prow["mac"]

            if action == "dismiss":
                conn.execute(
                    "UPDATE discovery_pending SET status='dismissed', resolution_json=?, updated_at=? WHERE id=?",
                    (_dumps({"action": "dismiss", "at": now}), now, pending_id),
                )
                return {"resolved": True, "action": "dismiss", "pendingId": pending_id}

            if action == "link":
                target_id = clean_id(data.get("targetDeviceId"), "targetDeviceId", required=True)
                assert target_id is not None
                dst_row = self._get_device_row(conn, target_id)
                if "targetRevision" in data:
                    exp_t = clean_int(data["targetRevision"], "targetRevision", minimum=1)
                    if int(dst_row["revision"]) != exp_t:
                        raise APIError(409, f"目标设备版本冲突：期望 {exp_t}，当前 {dst_row['revision']}", code="revision_conflict")
                # 防止过期候选把已绑定到其他设备的稳定身份静默抢绑。
                if ikey:
                    existing_ident = conn.execute(
                        "SELECT device_id, last_seen_at, last_active_at FROM device_identities WHERE identity_key = ?",
                        (ikey,),
                    ).fetchone()
                    if existing_ident is not None and existing_ident["device_id"] != target_id:
                        raise APIError(
                            409,
                            f"身份 '{ikey}' 已绑定至其他设备（{existing_ident['device_id']}），拒绝静默抢绑",
                            code="identity_already_bound",
                            details={"identityKey": ikey, "ownerDeviceId": existing_ident["device_id"]},
                        )
                src_ttl_row = conn.execute(
                    "SELECT ttl_seconds FROM discovery_sources WHERE source = ?", (prow["source"],)
                ).fetchone()
                src_ttl = int(src_ttl_row["ttl_seconds"]) if src_ttl_row and src_ttl_row["ttl_seconds"] else DISCOVERY_DEFAULT_TTL_SECONDS
                prow_seen_dt = parse_iso_dt(prow["last_seen_at"])
                now_dt = parse_iso_dt(now)
                prow_active_fresh = (
                    prow["evidence_class"] == "active"
                    and prow_seen_dt is not None
                    and now_dt is not None
                    and (now_dt - prow_seen_dt).total_seconds() <= src_ttl
                )
                prow_active_at = prow["last_seen_at"] if prow["evidence_class"] == "active" else None
                if ikey:
                    existing_ident = conn.execute(
                        "SELECT last_seen_at, last_active_at FROM device_identities WHERE identity_key = ?",
                        (ikey,),
                    ).fetchone()
                    if existing_ident is None:
                        conn.execute(
                            """
                            INSERT INTO device_identities(
                                identity_key, device_id, identity_kind, mac, is_randomized,
                                source, interface, first_seen_at, last_seen_at, last_active_at,
                                last_state, last_evidence_class, observed_hostname
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                ikey, target_id, prow["identity_kind"] or "mac", mac,
                                prow["is_randomized"], prow["source"], prow["interface"],
                                prow["first_seen_at"], prow["last_seen_at"], prow_active_at,
                                prow["raw_state"], prow["evidence_class"], prow["observed_hostname"],
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE device_identities
                            SET last_seen_at=?, last_active_at=?,
                                observed_hostname=COALESCE(observed_hostname, ?)
                            WHERE identity_key=?
                            """,
                            (
                                _later_ts(existing_ident["last_seen_at"], prow["last_seen_at"]),
                                _later_ts(existing_ident["last_active_at"], prow_active_at),
                                prow["observed_hostname"],
                                ikey,
                            ),
                        )
                # 立即写入/更新 device_discovery，使关联后无需等待下次快照即可展示第一层证据，
                # 同时保持目标设备原有 OS、服务、房间、摆位与手工在线状态不被覆盖（新建行 managed_state=0）。
                dst_dd = conn.execute(
                    "SELECT * FROM device_discovery WHERE device_id = ?", (target_id,)
                ).fetchone()
                linked_state = "online" if prow_active_fresh else ("offline" if prow["evidence_class"] == "unreachable" else "unknown")
                won_active = False
                merged_dd = None
                if dst_dd is None:
                    conn.execute(
                        """
                        INSERT INTO device_discovery(
                            device_id, managed_state, confirmation, last_source, last_source_kind,
                            last_interface, first_seen_at, last_seen_at, last_active_at,
                            last_state, last_evidence_class, observed_hostname,
                            missing_from_latest, ttl_seconds, visibility_scope
                        ) VALUES (?, 0, 'confirmed', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                        """,
                        (
                            target_id, prow["source"], prow["source_kind"], prow["interface"],
                            prow["first_seen_at"], prow["last_seen_at"], prow_active_at,
                            linked_state, prow["evidence_class"], prow["observed_hostname"],
                            src_ttl, prow["visibility_scope"],
                        ),
                    )
                else:
                    merged_dd, won_active = _merge_discovery_record(
                        dst_dd,
                        src_source=prow["source"],
                        src_source_kind=prow["source_kind"],
                        src_interface=prow["interface"],
                        src_first_seen=prow["first_seen_at"],
                        src_last_seen=prow["last_seen_at"],
                        src_last_active=prow_active_at,
                        src_evidence_class=prow["evidence_class"],
                        src_hostname=prow["observed_hostname"],
                        src_missing=0,
                        src_ttl=src_ttl,
                        src_scope=prow["visibility_scope"],
                        now_dt=now_dt,
                    )
                    conn.execute(
                        """
                        UPDATE device_discovery
                        SET confirmation='confirmed',
                            last_source=?, last_source_kind=?, last_interface=?,
                            first_seen_at=?, last_seen_at=?, last_active_at=?,
                            last_state=?, last_evidence_class=?, observed_hostname=?,
                            missing_from_latest=?, ttl_seconds=?, visibility_scope=?
                        WHERE device_id=?
                        """,
                        (
                            merged_dd["last_source"], merged_dd["last_source_kind"], merged_dd["last_interface"],
                            merged_dd["first_seen_at"], merged_dd["last_seen_at"], merged_dd["last_active_at"],
                            merged_dd["last_state"], merged_dd["last_evidence_class"], merged_dd["observed_hostname"],
                            merged_dd["missing_from_latest"], merged_dd["ttl_seconds"], merged_dd["visibility_scope"],
                            target_id,
                        ),
                    )
                old_recs = _loads(dst_row["addresses_json"], [])
                new_recs = self._merge_device_addresses_for_discovery(
                    conn, device_id=target_id, device_name=dst_row["name"],
                    old_records=old_recs, new_addrs=addrs, source=prow["source"],
                    interface=prow["interface"], seen_at=prow["last_seen_at"],
                    evidence_class=prow["evidence_class"], now=now,
                )
                dev_updates: dict[str, Any] = {
                    "addresses_json": _dumps(new_recs),
                    "revision": int(dst_row["revision"]) + 1,
                    "updated_at": now,
                }
                if prow["last_seen_at"] and _is_ts_after(prow["last_seen_at"], dst_row["seen_at"]):
                    dev_updates["seen_at"] = prow["last_seen_at"]
                # 只有目标原为 discovery 管理状态时才随更新的活跃/离线证据同步 devices.state，绝不覆盖人工登记状态。
                if dst_dd is not None and bool(dst_dd["managed_state"]):
                    if won_active:
                        dev_updates["state"] = "online"
                    elif merged_dd is not None and merged_dd["last_state"] == "offline" and dst_row["state"] != "offline":
                        dev_updates["state"] = "offline"
                assigns = ", ".join(f"{c} = ?" for c in dev_updates)
                conn.execute(f"UPDATE devices SET {assigns} WHERE id = ?", (*dev_updates.values(), target_id))
                conn.execute(
                    "UPDATE discovery_pending SET status='resolved', resolution_json=?, updated_at=? WHERE id=?",
                    (_dumps({"action": "link", "targetDeviceId": target_id, "at": now}), now, pending_id),
                )
                self._record_event(
                    conn,
                    text=f"待确认项「{mac or addrs}」已人工关联至「{dst_row['name']}」（保留原系统与服务）",
                    category="discovery", device_id=target_id, field="discovery.identities",
                    new_value={"pendingId": pending_id, "identityKey": ikey}, source="人工确认", at=now,
                )
                refreshed = self._get_device_row(conn, target_id)
                return {
                    "resolved": True, "action": "link", "pendingId": pending_id,
                    "device": self._hydrate_devices(conn, [refreshed])[0],
                }

            # action == "create_new"
            if ikey:
                existing_ident = conn.execute(
                    "SELECT device_id FROM device_identities WHERE identity_key = ?", (ikey,)
                ).fetchone()
                if existing_ident is not None:
                    raise APIError(
                        409,
                        f"身份 '{ikey}' 已绑定至其他设备（{existing_ident['device_id']}），请刷新待确认列表",
                        code="identity_already_bound",
                        details={"identityKey": ikey, "ownerDeviceId": existing_ident["device_id"]},
                    )
            src_ttl_row = conn.execute(
                "SELECT ttl_seconds FROM discovery_sources WHERE source = ?", (prow["source"],)
            ).fetchone()
            src_ttl = int(src_ttl_row["ttl_seconds"]) if src_ttl_row and src_ttl_row["ttl_seconds"] else DISCOVERY_DEFAULT_TTL_SECONDS
            prow_seen_dt = parse_iso_dt(prow["last_seen_at"])
            now_dt = parse_iso_dt(now)
            prow_active_fresh = (
                prow["evidence_class"] == "active"
                and prow_seen_dt is not None
                and now_dt is not None
                and (now_dt - prow_seen_dt).total_seconds() <= src_ttl
            )
            new_dev_id = _new_id("dev")
            name = clean_str(data.get("name"), "name", max_len=120) or _format_unknown_name(mac, None, addrs)
            kind = clean_str(data.get("kind"), "kind", max_len=64)
            group = clean_enum(data.get("group"), DEVICE_GROUPS, "group", default="智能设备")
            model = clean_str(data.get("model"), "model", max_len=120)
            photo = validate_photo_key(data.get("photo"), "photo") if "photo" in data else "unknown"
            room = clean_str(data.get("room"), "room", max_len=80)
            placement = validate_placement_patch(data.get("placement"), "placement") if "placement" in data else {"zone": None, "slot": None}
            notes = clean_str(data.get("notes"), "notes", max_len=1000)
            init_state = "online" if prow_active_fresh else "unknown"
            addr_records = [
                {
                    "address": a, "kind": infer_address_kind(a), "interface": prow["interface"],
                    "source": prow["source"], "at": prow["last_seen_at"],
                    "confirmation": "observed" if prow_active_fresh else "pending",
                }
                for a in addrs
            ]
            conn.execute(
                """
                INSERT INTO devices(
                    id, revision, name, kind, device_group, model, photo,
                    room, zone, slot, connection, gateway, dns, state, seen_at,
                    inventory, services_collected, services_collected_at, services_source,
                    aliases_json, addresses_json, os_json, notes, created_at, updated_at
                ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?,
                          'uncollected', 0, NULL, NULL, '[]', ?, ?, ?, ?, ?)
                """,
                (
                    new_dev_id, name, kind, group, model, photo or "unknown",
                    room, placement.get("zone"), placement.get("slot"),
                    init_state, prow["last_seen_at"], _dumps(addr_records),
                    _dumps(default_os()), notes, now, now,
                ),
            )
            if ikey:
                conn.execute(
                    """
                    INSERT INTO device_identities(
                        identity_key, device_id, identity_kind, mac, is_randomized,
                        source, interface, first_seen_at, last_seen_at, last_active_at,
                        last_state, last_evidence_class, observed_hostname
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ikey, new_dev_id, prow["identity_kind"] or "mac", mac,
                        prow["is_randomized"], prow["source"], prow["interface"],
                        prow["first_seen_at"], prow["last_seen_at"],
                        prow["last_seen_at"] if prow["evidence_class"] == "active" else None,
                        prow["raw_state"], prow["evidence_class"], prow["observed_hostname"],
                    ),
                )
            conn.execute(
                """
                INSERT INTO device_discovery(
                    device_id, managed_state, confirmation, last_source, last_source_kind,
                    last_interface, first_seen_at, last_seen_at, last_active_at,
                    last_state, last_evidence_class, observed_hostname,
                    missing_from_latest, ttl_seconds, visibility_scope
                ) VALUES (?, 1, 'confirmed', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    new_dev_id, prow["source"], prow["source_kind"], prow["interface"],
                    prow["first_seen_at"], prow["last_seen_at"],
                    prow["last_seen_at"] if prow["evidence_class"] == "active" else None,
                    init_state, prow["evidence_class"], prow["observed_hostname"],
                    src_ttl, prow["visibility_scope"],
                ),
            )
            conn.execute(
                "UPDATE discovery_pending SET status='resolved', resolution_json=?, updated_at=? WHERE id=?",
                (_dumps({"action": "create_new", "deviceId": new_dev_id, "at": now}), now, pending_id),
            )
            self._record_event(
                conn,
                text=f"从待确认项新建独立设备「{name}」",
                category="discovery", device_id=new_dev_id, field="device",
                new_value={"pendingId": pending_id, "addresses": addrs}, source="人工确认", at=now,
            )
            refreshed = self._get_device_row(conn, new_dev_id)
            return {
                "resolved": True, "action": "create_new", "pendingId": pending_id,
                "device": self._hydrate_devices(conn, [refreshed])[0],
            }

    def bind_device_mac(self, device_id: str, payload: Any) -> dict[str, Any]:
        """将规范化 MAC 身份绑定到指定设备，并自动解决匹配的 open pending 冲突。"""
        data = check_known_keys(payload, BIND_MAC_KEYS, "body")
        raw_mac = data.get("mac")
        if raw_mac is None:
            raise APIError(422, "mac 不能为空", code="validation_error", details={"field": "mac"})
        norm_mac, is_rand = normalize_mac(raw_mac, "mac")
        if not norm_mac:
            raise APIError(
                422,
                "mac 无效（不接受全零、广播或多播地址）",
                code="validation_error",
                details={"field": "mac"},
            )
        pending_id = clean_id(data.get("pendingId"), "pendingId", required=False)
        identity_key = f"mac:{norm_mac}"
        now = utc_now_iso()

        with self._write_tx() as conn:
            dev_row = self._get_device_row(conn, device_id)
            prow = None
            if pending_id is not None:
                prow = conn.execute(
                    "SELECT * FROM discovery_pending WHERE id = ?", (pending_id,)
                ).fetchone()
                if prow is None:
                    raise APIError(404, f"待确认项不存在：{pending_id}", code="not_found")
                if prow["mac"] and prow["mac"].strip().lower() != norm_mac:
                    p_norm, _ = normalize_mac(prow["mac"], "pending.mac")
                    if p_norm and p_norm != norm_mac:
                        raise APIError(
                            409,
                            f"待确认项 MAC（{p_norm}）与提交的 MAC（{norm_mac}）不一致",
                            code="mac_mismatch",
                        )

            existing_ident = conn.execute(
                "SELECT * FROM device_identities WHERE identity_key = ?", (identity_key,)
            ).fetchone()
            if existing_ident is not None and existing_ident["device_id"] != device_id:
                owner_id = existing_ident["device_id"]
                owner_row = conn.execute("SELECT name FROM devices WHERE id = ?", (owner_id,)).fetchone()
                owner_name = owner_row["name"] if owner_row else owner_id
                raise APIError(
                    409,
                    f"MAC {norm_mac} 已绑定到设备「{owner_name}」（{owner_id}），请先合并或解绑",
                    code="identity_conflict",
                    details={"identityKey": identity_key, "ownerDeviceId": owner_id},
                )

            src_name = prow["source"] if prow is not None else "manual"
            src_kind = prow["source_kind"] if prow is not None else "host_neighbor"
            iface = prow["interface"] if prow is not None else None
            seen_at = (prow["last_seen_at"] if prow is not None else None) or now
            first_seen = (prow["first_seen_at"] if prow is not None else None) or seen_at
            active_at = seen_at if (prow is not None and prow["evidence_class"] == "active") else None
            raw_state = prow["raw_state"] if prow is not None else "unknown"
            ev_class = prow["evidence_class"] if prow is not None else "unknown"
            hostname = prow["observed_hostname"] if prow is not None else None
            vis_scope = (prow["visibility_scope"] if prow is not None else None) or "手动绑定 MAC 身份"

            if existing_ident is None:
                conn.execute(
                    """
                    INSERT INTO device_identities(
                        identity_key, device_id, identity_kind, mac, is_randomized,
                        source, interface, first_seen_at, last_seen_at, last_active_at,
                        last_state, last_evidence_class, observed_hostname
                    ) VALUES (?, ?, 'mac', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identity_key, device_id, norm_mac, 1 if is_rand else 0,
                        src_name, iface, first_seen, seen_at, active_at,
                        raw_state, ev_class, hostname,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE device_identities
                    SET last_seen_at=COALESCE(?, last_seen_at),
                        last_active_at=COALESCE(?, last_active_at),
                        observed_hostname=COALESCE(?, observed_hostname)
                    WHERE identity_key=?
                    """,
                    (seen_at if prow else None, active_at, hostname, identity_key),
                )

            dd_row = conn.execute(
                "SELECT * FROM device_discovery WHERE device_id = ?", (device_id,)
            ).fetchone()
            if dd_row is None:
                conn.execute(
                    """
                    INSERT INTO device_discovery(
                        device_id, managed_state, confirmation, last_source, last_source_kind,
                        last_interface, first_seen_at, last_seen_at, last_active_at,
                        last_state, last_evidence_class, observed_hostname,
                        missing_from_latest, ttl_seconds, visibility_scope
                    ) VALUES (?, 0, 'confirmed', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        device_id, src_name, src_kind, iface,
                        first_seen, seen_at, active_at, raw_state, ev_class, hostname,
                        DISCOVERY_DEFAULT_TTL_SECONDS, vis_scope,
                    ),
                )
            elif dd_row["confirmation"] != "confirmed":
                conn.execute(
                    "UPDATE device_discovery SET confirmation='confirmed' WHERE device_id=?",
                    (device_id,),
                )

            # 将匹配的 open pending 冲突全部标为 resolved
            open_pendings = conn.execute(
                "SELECT * FROM discovery_pending WHERE status = 'open'"
            ).fetchall()
            resolved_ids: list[str] = []
            for r in open_pendings:
                match_id = pending_id is not None and r["id"] == pending_id
                match_ikey = r["identity_key"] == identity_key
                match_mac = bool(r["mac"]) and r["mac"].strip().lower() == norm_mac
                if match_id or match_ikey or match_mac:
                    conn.execute(
                        "UPDATE discovery_pending SET status='resolved', resolution_json=?, updated_at=? WHERE id=?",
                        (
                            _dumps({"action": "bind_mac", "deviceId": device_id, "mac": norm_mac, "at": now}),
                            now,
                            r["id"],
                        ),
                    )
                    resolved_ids.append(r["id"])

            new_rev = int(dev_row["revision"]) + 1
            conn.execute(
                "UPDATE devices SET revision=?, updated_at=? WHERE id=?",
                (new_rev, now, device_id),
            )
            self._record_event(
                conn,
                text=f"绑定 MAC {norm_mac} 到设备「{dev_row['name']}」"
                + (f"，并解决 {len(resolved_ids)} 条待确认冲突" if resolved_ids else ""),
                category="discovery",
                device_id=device_id,
                field="identity",
                new_value={"identityKey": identity_key, "mac": norm_mac, "resolvedPendingIds": resolved_ids},
                source="手动登记",
                at=now,
            )
            refreshed = self._get_device_row(conn, device_id)
            return {
                "ok": True,
                "deviceId": device_id,
                "mac": norm_mac,
                "identityKey": identity_key,
                "resolvedPendingIds": resolved_ids,
                "device": self._hydrate_devices(conn, [refreshed])[0],
            }
