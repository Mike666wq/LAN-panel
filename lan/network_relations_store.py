"""主路由、旁路由/代理节点与设备转发/代理关系的 SQLite 持久化层（schema v3）。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from .network_relations import (
    NETWORK_MODES,
    NETWORK_RELATION_CREATE_KEYS,
    NETWORK_RELATION_FIELDS,
    NETWORK_RELATION_UPDATE_KEYS,
    NETWORK_RELATIONS_PUT_KEYS,
    NETWORK_ROLES_PUT_KEYS,
    NETWORK_ROLE_LABELS,
    build_network_summary,
    compute_relation_freshness,
    detect_device_relation_conflicts,
    reconstruct_relation_path,
    suggest_roles_for_device,
    validate_network_relation_fields,
    validate_network_roles_list,
)
from .schema import (
    APIError,
    check_known_keys,
    clean_enum,
    clean_id,
    clean_int,
    clean_str,
    parse_iso_dt,
    utc_now_iso,
)

NETWORK_RELATIONS_SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS device_network_roles (
    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    confirmation TEXT NOT NULL DEFAULT 'manual',
    evidence TEXT NOT NULL DEFAULT 'manual',
    source TEXT,
    at TEXT,
    note TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (device_id, role)
);
CREATE INDEX IF NOT EXISTS idx_net_roles_role ON device_network_roles(role);

CREATE TABLE IF NOT EXISTS network_relations (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL,
    target_category TEXT NOT NULL DEFAULT 'default',
    mode TEXT NOT NULL,
    next_hop_device_id TEXT REFERENCES devices(id) ON DELETE SET NULL,
    next_hop_address TEXT,
    next_hop_label TEXT,
    upstream_device_id TEXT REFERENCES devices(id) ON DELETE SET NULL,
    upstream_label TEXT,
    access_point_device_id TEXT REFERENCES devices(id) ON DELETE SET NULL,
    access_point_label TEXT,
    proxy_endpoint TEXT,
    proxy_protocol TEXT,
    destination TEXT,
    configured_state TEXT NOT NULL DEFAULT 'configured',
    observed_state TEXT NOT NULL DEFAULT 'untested',
    evidence TEXT NOT NULL DEFAULT 'manual',
    confirmation TEXT NOT NULL DEFAULT 'manual',
    source TEXT,
    at TEXT,
    observed_at TEXT,
    ttl_seconds INTEGER,
    dangling_reason TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_net_rel_device ON network_relations(device_id);
CREATE INDEX IF NOT EXISTS idx_net_rel_mode ON network_relations(mode);
CREATE INDEX IF NOT EXISTS idx_net_rel_next_hop ON network_relations(next_hop_device_id);
CREATE INDEX IF NOT EXISTS idx_net_rel_upstream ON network_relations(upstream_device_id);
CREATE INDEX IF NOT EXISTS idx_net_rel_ap ON network_relations(access_point_device_id);
"""


def _new_rel_id() -> str:
    return f"nr-{uuid4().hex[:12]}"


def ensure_network_relations_schema(conn: sqlite3.Connection) -> None:
    """幂等创建 schema v3 网络职责与转发/代理关系表，绝不影响既有表。"""
    for statement in NETWORK_RELATIONS_SCHEMA_V3.split(";"):
        stmt = statement.strip()
        if stmt:
            conn.execute(stmt)
    ensure_network_relations_v4_columns(conn)


def ensure_network_relations_v4_columns(conn: sqlite3.Connection) -> None:
    """幂等为 schema v4 补充 network_relations.proxy_protocol 列。"""
    if not _has_table(conn, "network_relations"):
        return
    cols = {r[1] for r in conn.execute("PRAGMA table_info(network_relations)").fetchall()}
    if "proxy_protocol" not in cols:
        conn.execute("ALTER TABLE network_relations ADD COLUMN proxy_protocol TEXT")


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def _row_to_role(row: sqlite3.Row) -> dict[str, Any]:
    role = row["role"]
    return {
        "deviceId": row["device_id"],
        "role": role,
        "label": NETWORK_ROLE_LABELS.get(role, role),
        "confirmation": row["confirmation"],
        "evidence": row["evidence"],
        "source": row["source"],
        "at": row["at"],
        "note": row["note"],
        "updatedAt": row["updated_at"],
    }


def _row_to_relation(row: sqlite3.Row, *, now_dt: Any = None) -> dict[str, Any]:
    rel = {
        "id": row["id"],
        "deviceId": row["device_id"],
        "purpose": row["purpose"],
        "targetCategory": row["target_category"],
        "mode": row["mode"],
        "nextHopDeviceId": row["next_hop_device_id"],
        "nextHopAddress": row["next_hop_address"],
        "nextHopLabel": row["next_hop_label"],
        "upstreamDeviceId": row["upstream_device_id"],
        "upstreamLabel": row["upstream_label"],
        "accessPointDeviceId": row["access_point_device_id"],
        "accessPointLabel": row["access_point_label"],
        "proxyEndpoint": row["proxy_endpoint"],
        "proxyProtocol": row["proxy_protocol"] if "proxy_protocol" in row.keys() else None,
        "destination": row["destination"],
        "configuredState": row["configured_state"],
        "observedState": row["observed_state"],
        "evidence": row["evidence"],
        "confirmation": row["confirmation"],
        "source": row["source"],
        "at": row["at"],
        "observedAt": row["observed_at"],
        "ttlSeconds": row["ttl_seconds"],
        "danglingReason": row["dangling_reason"],
        "note": row["note"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }
    freshness, stale, eff_obs = compute_relation_freshness(rel, now_dt=now_dt)
    rel["freshness"] = freshness
    rel["stale"] = stale
    if stale and eff_obs != rel["observedState"]:
        rel["lastObservedState"] = rel["observedState"]
        rel["effectiveObservedState"] = eff_obs
    else:
        rel["effectiveObservedState"] = eff_obs
    return rel


def hydrate_network_map(
    conn: sqlite3.Connection,
    device_ids: list[str],
    *,
    now_dt: Any = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """批量加载设备网络职责与关系映射，兼容尚未建表的只读旧库。"""
    roles_by_dev: dict[str, list[dict[str, Any]]] = {}
    rels_by_dev: dict[str, list[dict[str, Any]]] = {}
    if not device_ids:
        return roles_by_dev, rels_by_dev
    placeholders = ",".join("?" for _ in device_ids)
    if _has_table(conn, "device_network_roles"):
        rows = conn.execute(
            f"SELECT * FROM device_network_roles WHERE device_id IN ({placeholders}) ORDER BY role ASC",
            device_ids,
        ).fetchall()
        for r in rows:
            roles_by_dev.setdefault(r["device_id"], []).append(_row_to_role(r))
    if _has_table(conn, "network_relations"):
        rows = conn.execute(
            f"SELECT * FROM network_relations WHERE device_id IN ({placeholders}) ORDER BY purpose ASC, id ASC",
            device_ids,
        ).fetchall()
        for r in rows:
            rels_by_dev.setdefault(r["device_id"], []).append(_row_to_relation(r, now_dt=now_dt))
    return roles_by_dev, rels_by_dev


def mark_dangling_network_references(
    conn: sqlite3.Connection,
    deleted_device_id: str,
    deleted_device_name: str,
    *,
    reason: str = "target_deleted",
    now: str | None = None,
    record_event_fn: Any = None,
) -> int:
    """在删除/合并设备前，保留其他设备引用该节点的关系并显式标为待核实/悬空。"""
    if not _has_table(conn, "network_relations"):
        return 0
    ts = now or utc_now_iso()
    rows = conn.execute(
        """
        SELECT * FROM network_relations
        WHERE device_id != ?
          AND (next_hop_device_id = ? OR upstream_device_id = ? OR access_point_device_id = ?)
        """,
        (deleted_device_id, deleted_device_id, deleted_device_id, deleted_device_id),
    ).fetchall()
    if not rows:
        return 0

    label_snapshot = f"{deleted_device_name}（原 ID: {deleted_device_id}）"
    for r in rows:
        updates: list[str] = [
            "dangling_reason = ?",
            "confirmation = CASE WHEN confirmation = 'confirmed' THEN 'pending' ELSE confirmation END",
            "observed_state = CASE WHEN observed_state = 'observed' THEN 'unknown' ELSE observed_state END",
            "updated_at = ?",
        ]
        params: list[Any] = [reason, ts]
        affected_fields: list[str] = []
        if r["next_hop_device_id"] == deleted_device_id:
            updates.append("next_hop_device_id = NULL")
            updates.append("next_hop_label = ?")
            params.append(label_snapshot)
            affected_fields.append("下一跳")
        if r["upstream_device_id"] == deleted_device_id:
            updates.append("upstream_device_id = NULL")
            updates.append("upstream_label = ?")
            params.append(label_snapshot)
            affected_fields.append("上游")
        if r["access_point_device_id"] == deleted_device_id:
            updates.append("access_point_device_id = NULL")
            updates.append("access_point_label = ?")
            params.append(label_snapshot)
            affected_fields.append("接入点")
        params.append(r["id"])
        conn.execute(
            f"UPDATE network_relations SET {', '.join(updates)} WHERE id = ?",
            params,
        )
        if record_event_fn is not None:
            record_event_fn(
                conn,
                text=f"关系「{r['purpose']}」的{'/'.join(affected_fields)}设备「{deleted_device_name}」已移除（{reason}），已标为待核实",
                category="conflict",
                device_id=r["device_id"],
                field="network_relations",
                old_value={"relationId": r["id"], "targetDeviceId": deleted_device_id},
                new_value={"relationId": r["id"], "danglingReason": reason},
                source="系统校验",
                at=ts,
            )
    return len(rows)


def check_device_has_owned_network_data(conn: sqlite3.Connection, device_id: str) -> tuple[int, int]:
    """返回 (roles_count, relations_count)，供关联/删除冲突检查使用。"""
    roles_cnt = 0
    rels_cnt = 0
    if _has_table(conn, "device_network_roles"):
        roles_cnt = int(
            conn.execute("SELECT COUNT(*) FROM device_network_roles WHERE device_id = ?", (device_id,)).fetchone()[0]
        )
    if _has_table(conn, "network_relations"):
        rels_cnt = int(
            conn.execute("SELECT COUNT(*) FROM network_relations WHERE device_id = ?", (device_id,)).fetchone()[0]
        )
    return roles_cnt, rels_cnt


class NetworkRelationsMixin:
    """为 InventoryStore 提供网络职责与代理/网关关系的增删改查、路径重建与概览聚合。"""

    def _validate_relation_target_devices(
        self, conn: sqlite3.Connection, rel: dict[str, Any]
    ) -> dict[str, str]:
        """校验下一跳/上游/AP 引用的设备存在，返回 id -> name 映射作为快照标签。"""
        ref_ids = {
            rel[k]
            for k in ("nextHopDeviceId", "upstreamDeviceId", "accessPointDeviceId")
            if rel.get(k)
        }
        if not ref_ids:
            return {}
        placeholders = ",".join("?" for _ in ref_ids)
        rows = conn.execute(
            f"SELECT id, name FROM devices WHERE id IN ({placeholders})", tuple(ref_ids)
        ).fetchall()
        found = {r["id"]: r["name"] for r in rows}
        missing = sorted(ref_ids - set(found))
        if missing:
            raise APIError(
                422,
                f"网络关系引用了不存在的设备：{', '.join(missing)}",
                code="dangling_relation_target",
                details={"missingDevices": missing},
            )
        return found

    def _build_all_network_view(
        self,
        conn: sqlite3.Connection,
        devices: list[dict[str, Any]],
        links: list[dict[str, Any]],
        *,
        purpose: str | None = None,
        mode: str | None = None,
        device_id: str | None = None,
    ) -> dict[str, Any]:
        now_dt = parse_iso_dt(utc_now_iso())
        devices_by_id = {d["id"]: d for d in devices}
        all_roles = [
            role
            for d in devices
            for role in (d.get("networkRoles") or [])
        ]
        all_relations = [
            rel
            for d in devices
            for rel in (d.get("networkRelations") or [])
        ]
        conflicts_by_dev: dict[str, list[dict[str, Any]]] = {}
        conflict_rel_ids: set[str] = set()
        for dev in devices:
            dev_rels = dev.get("networkRelations") or []
            dev_conflicts = detect_device_relation_conflicts(dev, dev_rels, devices_by_id)
            if dev_conflicts:
                conflicts_by_dev[dev["id"]] = dev_conflicts
                for c in dev_conflicts:
                    if c.get("relationId"):
                        conflict_rel_ids.add(c["relationId"])
                    for rid in (c.get("relationIds") or []):
                        conflict_rel_ids.add(rid)

        all_paths = [
            reconstruct_relation_path(
                rel,
                devices_by_id,
                links,
                now_dt=now_dt,
                has_conflict=(rel["id"] in conflict_rel_ids),
            )
            for rel in all_relations
        ]
        summary = build_network_summary(devices, all_relations, all_paths, purpose=purpose)

        # 应用查询过滤（summary 仍保留 purposes 全集，buckets/counts 按 purpose 计算）
        filtered_rels = all_relations
        filtered_paths = all_paths
        filtered_roles = all_roles
        if device_id:
            filtered_rels = [r for r in filtered_rels if r["deviceId"] == device_id]
            filtered_paths = [p for p in filtered_paths if p["deviceId"] == device_id]
            filtered_roles = [r for r in filtered_roles if r["deviceId"] == device_id]
        if purpose:
            filtered_rels = [r for r in filtered_rels if r["purpose"] == purpose]
            filtered_paths = [p for p in filtered_paths if p["purpose"] == purpose]
        if mode:
            filtered_rels = [r for r in filtered_rels if r["mode"] == mode]
            filtered_paths = [p for p in filtered_paths if p["mode"] == mode]

        return {
            "roles": filtered_roles,
            "relations": filtered_rels,
            "paths": filtered_paths,
            "conflictsByDevice": conflicts_by_dev,
            "summary": summary,
        }

    def list_network_relations(
        self,
        *,
        purpose: str | None = None,
        mode: str | None = None,
        device_id: str | None = None,
    ) -> dict[str, Any]:
        if mode is not None:
            clean_enum(mode, NETWORK_MODES, "mode")
        if device_id is not None:
            clean_id(device_id, "deviceId", required=True)
        if purpose is not None:
            purpose = clean_str(purpose, "purpose", required=True, max_len=120)
        with self._read_conn() as conn:
            if conn is None:
                return {
                    "mode": "live",
                    "updatedAt": utc_now_iso(),
                    "roles": [],
                    "relations": [],
                    "paths": [],
                    "summary": build_network_summary([], [], [], purpose=purpose),
                }
            if device_id is not None:
                self._get_device_row(conn, device_id)
            dev_rows = conn.execute("SELECT * FROM devices ORDER BY device_group, name, id").fetchall()
            devices = self._hydrate_devices(conn, dev_rows)
            links = [self._row_to_link(r) for r in conn.execute("SELECT * FROM links ORDER BY id ASC").fetchall()]
            view = self._build_all_network_view(conn, devices, links, purpose=purpose, mode=mode, device_id=device_id)
            return {
                "mode": "live",
                "updatedAt": utc_now_iso(),
                "roles": view["roles"],
                "relations": view["relations"],
                "paths": view["paths"],
                "summary": view["summary"],
            }

    def get_device_network_relations(self, device_id: str) -> dict[str, Any]:
        with self._read_conn() as conn:
            if conn is None:
                raise APIError(404, f"设备不存在：{device_id}", code="not_found")
            self._get_device_row(conn, device_id)
            dev_rows = conn.execute("SELECT * FROM devices ORDER BY id ASC").fetchall()
            devices = self._hydrate_devices(conn, dev_rows)
            links = [self._row_to_link(r) for r in conn.execute("SELECT * FROM links ORDER BY id ASC").fetchall()]
            devices_by_id = {d["id"]: d for d in devices}
            target = devices_by_id[device_id]
            view = self._build_all_network_view(conn, devices, links, device_id=device_id)
            return {
                "deviceId": device_id,
                "revision": target["revision"],
                "roles": target.get("networkRoles") or [],
                "relations": target.get("networkRelations") or [],
                "paths": view["paths"],
                "conflicts": view["conflictsByDevice"].get(device_id, []),
                "suggestedRoles": suggest_roles_for_device(target),
            }

    def replace_device_network_roles(self, device_id: str, payload: Any) -> dict[str, Any]:
        data = check_known_keys(payload, NETWORK_ROLES_PUT_KEYS, "body")
        if "revision" not in data:
            raise APIError(422, "更新网络职责必须显式提供 revision", code="missing_revision", details={"field": "revision"})
        expected_rev = clean_int(data["revision"], "revision", minimum=1)
        if "roles" not in data:
            raise APIError(422, "缺少 roles 数组", code="validation_error", details={"field": "roles"})
        roles_in = validate_network_roles_list(data["roles"], "roles")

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
            old_rows = conn.execute(
                "SELECT * FROM device_network_roles WHERE device_id = ? ORDER BY role ASC", (device_id,)
            ).fetchall()
            old_roles = [_row_to_role(r) for r in old_rows]

            conn.execute("DELETE FROM device_network_roles WHERE device_id = ?", (device_id,))
            for item in roles_in:
                conn.execute(
                    """
                    INSERT INTO device_network_roles(
                        device_id, role, confirmation, evidence, source, at, note, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        device_id, item["role"], item["confirmation"], item["evidence"],
                        item["source"], item["at"], item["note"], now,
                    ),
                )
            new_rev = current_rev + 1
            conn.execute(
                "UPDATE devices SET revision = ?, updated_at = ? WHERE id = ? AND revision = ?",
                (new_rev, now, device_id, current_rev),
            )
            new_rows = conn.execute(
                "SELECT * FROM device_network_roles WHERE device_id = ? ORDER BY role ASC", (device_id,)
            ).fetchall()
            new_roles = [_row_to_role(r) for r in new_rows]
            self._record_event(
                conn,
                text=f"更新设备「{row['name']}」的网络职责",
                category="network_role",
                device_id=device_id,
                field="networkRoles",
                old_value=[{"role": r["role"], "confirmation": r["confirmation"]} for r in old_roles],
                new_value=[{"role": r["role"], "confirmation": r["confirmation"]} for r in new_roles],
                source=new_roles[0]["source"] if new_roles else "手动登记",
                at=now,
            )
            refreshed = self._get_device_row(conn, device_id)
            device = self._hydrate_devices(conn, [refreshed])[0]
            return {"device": device, "roles": new_roles}

    def create_network_relation(self, device_id: str, payload: Any) -> dict[str, Any]:
        data = check_known_keys(payload, NETWORK_RELATION_CREATE_KEYS, "body")
        if "revision" not in data:
            raise APIError(422, "新增网络关系必须显式提供 revision", code="missing_revision", details={"field": "revision"})
        expected_rev = clean_int(data["revision"], "revision", minimum=1)
        rel_fields = {k: v for k, v in data.items() if k != "revision"}
        cleaned = validate_network_relation_fields(rel_fields, device_id, "body", partial=False)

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
            rid = cleaned["id"] or _new_rel_id()
            existing = conn.execute("SELECT device_id FROM network_relations WHERE id = ?", (rid,)).fetchone()
            if existing is not None:
                raise APIError(
                    409,
                    f"网络关系 ID '{rid}' 已存在（归属 {existing['device_id']}）",
                    code="relation_ownership_conflict",
                    details={"relationId": rid, "ownerDeviceId": existing["device_id"]},
                )
            target_names = self._validate_relation_target_devices(conn, cleaned)

            conn.execute(
                """
                INSERT INTO network_relations(
                    id, device_id, purpose, target_category, mode,
                    next_hop_device_id, next_hop_address, next_hop_label,
                    upstream_device_id, upstream_label,
                    access_point_device_id, access_point_label,
                    proxy_endpoint, proxy_protocol, destination,
                    configured_state, observed_state, evidence, confirmation,
                    source, at, observed_at, ttl_seconds, dangling_reason, note,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
                """,
                (
                    rid, device_id, cleaned["purpose"], cleaned["targetCategory"], cleaned["mode"],
                    cleaned["nextHopDeviceId"], cleaned["nextHopAddress"], target_names.get(cleaned["nextHopDeviceId"]) if cleaned["nextHopDeviceId"] else None,
                    cleaned["upstreamDeviceId"], target_names.get(cleaned["upstreamDeviceId"]) if cleaned["upstreamDeviceId"] else None,
                    cleaned["accessPointDeviceId"], target_names.get(cleaned["accessPointDeviceId"]) if cleaned["accessPointDeviceId"] else None,
                    cleaned["proxyEndpoint"], cleaned.get("proxyProtocol"), cleaned["destination"],
                    cleaned["configuredState"], cleaned["observedState"], cleaned["evidence"], cleaned["confirmation"],
                    cleaned["source"], cleaned["at"], cleaned["observedAt"], cleaned["ttlSeconds"], cleaned["note"],
                    now, now,
                ),
            )
            conn.execute(
                "UPDATE devices SET revision = ?, updated_at = ? WHERE id = ? AND revision = ?",
                (current_rev + 1, now, device_id, current_rev),
            )
            self._record_event(
                conn,
                text=f"新增网络关系「{cleaned['purpose']}」（{cleaned['mode']}）",
                category="network_relation",
                device_id=device_id,
                field="networkRelations",
                new_value={"id": rid, "purpose": cleaned["purpose"], "mode": cleaned["mode"]},
                source=cleaned["source"],
                observed_at=cleaned["observedAt"] or cleaned["at"],
                at=now,
            )
            return self._single_relation_response(conn, device_id, rid)

    def replace_device_network_relations(self, device_id: str, payload: Any) -> dict[str, Any]:
        data = check_known_keys(payload, NETWORK_RELATIONS_PUT_KEYS, "body")
        if "revision" not in data:
            raise APIError(422, "更新网络关系必须显式提供 revision", code="missing_revision", details={"field": "revision"})
        expected_rev = clean_int(data["revision"], "revision", minimum=1)
        raw_list = data.get("relations")
        if not isinstance(raw_list, list):
            raise APIError(422, "relations 必须是数组", code="validation_error", details={"field": "relations"})
        if len(raw_list) > 64:
            raise APIError(422, "单设备网络关系数量不能超过 64", code="validation_error", details={"field": "relations"})

        validated: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx, item in enumerate(raw_list):
            if not isinstance(item, dict):
                raise APIError(422, f"relations[{idx}] 必须是 JSON 对象", code="validation_error")
            check_known_keys(item, NETWORK_RELATION_FIELDS, f"relations[{idx}]")
            cleaned = validate_network_relation_fields(item, device_id, f"relations[{idx}]", partial=False)
            if cleaned["id"]:
                if cleaned["id"] in seen_ids:
                    raise APIError(422, f"提交的 relations 中存在重复 ID：{cleaned['id']}", code="duplicate_relation_id")
                seen_ids.add(cleaned["id"])
            validated.append(cleaned)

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
            for item in validated:
                if item["id"]:
                    owner = conn.execute(
                        "SELECT device_id FROM network_relations WHERE id = ?", (item["id"],)
                    ).fetchone()
                    if owner is not None and owner["device_id"] != device_id:
                        raise APIError(
                            409,
                            f"网络关系 ID '{item['id']}' 已归属于其他设备（{owner['device_id']}）",
                            code="relation_ownership_conflict",
                            details={"relationId": item["id"], "ownerDeviceId": owner["device_id"]},
                        )
            target_maps = [self._validate_relation_target_devices(conn, item) for item in validated]
            old_rows = conn.execute(
                "SELECT * FROM network_relations WHERE device_id = ?", (device_id,)
            ).fetchall()
            old_by_id = {r["id"]: r for r in old_rows}

            conn.execute("DELETE FROM network_relations WHERE device_id = ?", (device_id,))
            for item, tnames in zip(validated, target_maps):
                rid = item["id"] or _new_rel_id()
                created_at = old_by_id[rid]["created_at"] if rid in old_by_id else now
                conn.execute(
                    """
                    INSERT INTO network_relations(
                        id, device_id, purpose, target_category, mode,
                        next_hop_device_id, next_hop_address, next_hop_label,
                        upstream_device_id, upstream_label,
                        access_point_device_id, access_point_label,
                        proxy_endpoint, proxy_protocol, destination,
                        configured_state, observed_state, evidence, confirmation,
                        source, at, observed_at, ttl_seconds, dangling_reason, note,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
                    """,
                    (
                        rid, device_id, item["purpose"], item["targetCategory"], item["mode"],
                        item["nextHopDeviceId"], item["nextHopAddress"], tnames.get(item["nextHopDeviceId"]) if item["nextHopDeviceId"] else None,
                        item["upstreamDeviceId"], tnames.get(item["upstreamDeviceId"]) if item["upstreamDeviceId"] else None,
                        item["accessPointDeviceId"], tnames.get(item["accessPointDeviceId"]) if item["accessPointDeviceId"] else None,
                        item["proxyEndpoint"], item.get("proxyProtocol"), item["destination"],
                        item["configuredState"], item["observedState"], item["evidence"], item["confirmation"],
                        item["source"], item["at"], item["observedAt"], item["ttlSeconds"], item["note"],
                        created_at, now,
                    ),
                )
            conn.execute(
                "UPDATE devices SET revision = ?, updated_at = ? WHERE id = ? AND revision = ?",
                (current_rev + 1, now, device_id, current_rev),
            )
            self._record_event(
                conn,
                text=f"批量更新设备「{row['name']}」的网络关系（共 {len(validated)} 条）",
                category="network_relation",
                device_id=device_id,
                field="networkRelations",
                old_value={"count": len(old_rows)},
                new_value={"count": len(validated)},
                source=validated[0]["source"] if validated else "手动登记",
                at=now,
            )
            dev_rows = conn.execute("SELECT * FROM devices ORDER BY id ASC").fetchall()
            devices = self._hydrate_devices(conn, dev_rows)
            links = [self._row_to_link(r) for r in conn.execute("SELECT * FROM links ORDER BY id ASC").fetchall()]
            dev = next(d for d in devices if d["id"] == device_id)
            view = self._build_all_network_view(conn, devices, links, device_id=device_id)
            conflicts = view["conflictsByDevice"].get(device_id, [])
            return {
                "device": dev,
                "relations": dev.get("networkRelations") or [],
                "paths": view["paths"],
                "conflicts": conflicts,
                "warnings": [c["message"] for c in conflicts],
            }

    def update_network_relation(self, relation_id: str, payload: Any) -> dict[str, Any]:
        data = check_known_keys(payload, NETWORK_RELATION_UPDATE_KEYS, "body")
        if "revision" not in data:
            raise APIError(422, "更新网络关系必须显式提供 revision", code="missing_revision", details={"field": "revision"})
        expected_rev = clean_int(data["revision"], "revision", minimum=1)

        now = utc_now_iso()
        with self._write_tx() as conn:
            rel_row = conn.execute(
                "SELECT * FROM network_relations WHERE id = ?", (relation_id,)
            ).fetchone()
            if rel_row is None:
                raise APIError(404, f"网络关系不存在：{relation_id}", code="not_found")
            device_id = rel_row["device_id"]
            if "deviceId" in data and data["deviceId"] is not None:
                supplied_did = clean_id(data["deviceId"], "deviceId", required=True)
                if supplied_did != device_id:
                    raise APIError(
                        409,
                        f"网络关系 '{relation_id}' 归属于设备 '{device_id}'，不允许跨设备修改",
                        code="relation_ownership_conflict",
                        details={"relationId": relation_id, "ownerDeviceId": device_id},
                    )
            dev_row = self._get_device_row(conn, device_id)
            current_rev = int(dev_row["revision"])
            if current_rev != expected_rev:
                raise APIError(
                    409,
                    f"设备版本冲突：期望 revision={expected_rev}，当前为 {current_rev}，请刷新后重试",
                    code="revision_conflict",
                    details={"expectedRevision": expected_rev, "currentRevision": current_rev},
                )
            existing = _row_to_relation(rel_row)
            patch = {k: v for k, v in data.items() if k not in ("revision", "deviceId")}
            cleaned = validate_network_relation_fields(patch, device_id, "body", partial=True, existing=existing)
            target_names = self._validate_relation_target_devices(conn, cleaned)

            # 若用户显式修复了任一目标节点或重填关系，清除旧悬空标记
            clear_dangling = any(
                k in patch for k in ("nextHopDeviceId", "upstreamDeviceId", "accessPointDeviceId", "mode")
            )
            new_dangling = None if clear_dangling else rel_row["dangling_reason"]

            conn.execute(
                """
                UPDATE network_relations
                SET purpose=?, target_category=?, mode=?,
                    next_hop_device_id=?, next_hop_address=?, next_hop_label=?,
                    upstream_device_id=?, upstream_label=?,
                    access_point_device_id=?, access_point_label=?,
                    proxy_endpoint=?, proxy_protocol=?, destination=?,
                    configured_state=?, observed_state=?, evidence=?, confirmation=?,
                    source=?, at=?, observed_at=?, ttl_seconds=?, dangling_reason=?, note=?,
                    updated_at=?
                WHERE id=? AND device_id=?
                """,
                (
                    cleaned["purpose"], cleaned["targetCategory"], cleaned["mode"],
                    cleaned["nextHopDeviceId"], cleaned["nextHopAddress"],
                    target_names.get(cleaned["nextHopDeviceId"]) if cleaned["nextHopDeviceId"] else None,
                    cleaned["upstreamDeviceId"],
                    target_names.get(cleaned["upstreamDeviceId"]) if cleaned["upstreamDeviceId"] else None,
                    cleaned["accessPointDeviceId"],
                    target_names.get(cleaned["accessPointDeviceId"]) if cleaned["accessPointDeviceId"] else None,
                    cleaned["proxyEndpoint"], cleaned.get("proxyProtocol"), cleaned["destination"],
                    cleaned["configuredState"], cleaned["observedState"], cleaned["evidence"], cleaned["confirmation"],
                    cleaned["source"], cleaned["at"], cleaned["observedAt"], cleaned["ttlSeconds"], new_dangling, cleaned["note"],
                    now, relation_id, device_id,
                ),
            )
            conn.execute(
                "UPDATE devices SET revision = ?, updated_at = ? WHERE id = ? AND revision = ?",
                (current_rev + 1, now, device_id, current_rev),
            )
            self._record_event(
                conn,
                text=f"更新网络关系「{cleaned['purpose']}」（{cleaned['mode']}）",
                category="network_relation",
                device_id=device_id,
                field="networkRelations",
                old_value={"id": relation_id, "purpose": existing["purpose"], "mode": existing["mode"], "observedState": existing["observedState"]},
                new_value={"id": relation_id, "purpose": cleaned["purpose"], "mode": cleaned["mode"], "observedState": cleaned["observedState"]},
                source=cleaned["source"],
                observed_at=cleaned["observedAt"] or cleaned["at"],
                at=now,
            )
            return self._single_relation_response(conn, device_id, relation_id)

    def delete_network_relation(self, relation_id: str, expected_rev: int) -> dict[str, Any]:
        now = utc_now_iso()
        with self._write_tx() as conn:
            rel_row = conn.execute(
                "SELECT * FROM network_relations WHERE id = ?", (relation_id,)
            ).fetchone()
            if rel_row is None:
                raise APIError(404, f"网络关系不存在：{relation_id}", code="not_found")
            device_id = rel_row["device_id"]
            dev_row = self._get_device_row(conn, device_id)
            current_rev = int(dev_row["revision"])
            if current_rev != expected_rev:
                raise APIError(
                    409,
                    f"设备版本冲突：期望 revision={expected_rev}，当前为 {current_rev}",
                    code="revision_conflict",
                    details={"expectedRevision": expected_rev, "currentRevision": current_rev},
                )
            conn.execute("DELETE FROM network_relations WHERE id = ? AND device_id = ?", (relation_id, device_id))
            new_rev = current_rev + 1
            conn.execute(
                "UPDATE devices SET revision = ?, updated_at = ? WHERE id = ? AND revision = ?",
                (new_rev, now, device_id, current_rev),
            )
            self._record_event(
                conn,
                text=f"删除网络关系「{rel_row['purpose']}」（{rel_row['mode']}）",
                category="network_relation",
                device_id=device_id,
                field="networkRelations",
                old_value={"id": relation_id, "purpose": rel_row["purpose"], "mode": rel_row["mode"]},
                new_value=None,
                source="手动登记",
                at=now,
            )
            return {"deleted": True, "id": relation_id, "deviceId": device_id, "revision": new_rev}

    def _single_relation_response(
        self, conn: sqlite3.Connection, device_id: str, relation_id: str
    ) -> dict[str, Any]:
        dev_rows = conn.execute("SELECT * FROM devices ORDER BY id ASC").fetchall()
        devices = self._hydrate_devices(conn, dev_rows)
        links = [self._row_to_link(r) for r in conn.execute("SELECT * FROM links ORDER BY id ASC").fetchall()]
        dev = next(d for d in devices if d["id"] == device_id)
        view = self._build_all_network_view(conn, devices, links, device_id=device_id)
        rel = next(r for r in (dev.get("networkRelations") or []) if r["id"] == relation_id)
        path = next(p for p in view["paths"] if p["relationId"] == relation_id)
        conflicts = view["conflictsByDevice"].get(device_id, [])
        return {
            "device": dev,
            "relation": rel,
            "path": path,
            "conflicts": conflicts,
            "warnings": [c["message"] for c in conflicts],
        }
