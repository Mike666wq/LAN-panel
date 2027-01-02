"""IP 主机位与组网网段自动分类规则引擎（纯标准库实现）。"""

from __future__ import annotations

import ipaddress
import json
from typing import Any
from uuid import uuid4

from .schema import (
    APIError,
    DEVICE_GROUPS,
    address_list_from_records,
    check_known_keys,
    clean_bool,
    clean_enum,
    clean_id,
    clean_int,
    clean_str,
    utc_now_iso,
)

CLASSIFICATION_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS classification_rules (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    subnet TEXT NOT NULL,
    host_start INTEGER,
    host_end INTEGER,
    device_group TEXT NOT NULL,
    kind TEXT,
    room TEXT,
    zone TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS classification_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    customized INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
"""

CLASSIFICATION_RULE_KEYS = frozenset({
    "id", "name", "subnet", "hostStart", "hostEnd",
    "group", "kind", "room", "zone", "enabled",
})
CLASSIFICATION_PUT_KEYS = frozenset({"rules"})
CLASSIFICATION_APPLY_KEYS = frozenset({"onlyUnclassified"})
MAX_CLASSIFICATION_RULES = 100

DEFAULT_CLASSIFICATION_RULES: tuple[dict[str, Any], ...] = (
    {
        "id": "rule-easytier-overlay",
        "name": "EasyTier 组网节点",
        "subnet": "10.144.144.0/24",
        "hostStart": None,
        "hostEnd": None,
        "group": "远程节点",
        "kind": "远程终端",
        "room": "远程区域",
        "zone": "remote",
        "enabled": True,
    },
    {
        "id": "rule-lan-gateway",
        "name": "核心路由与网关",
        "subnet": "192.168.31.0/24",
        "hostStart": 1,
        "hostEnd": 1,
        "group": "网络设备",
        "kind": "路由器",
        "room": "核心网络",
        "zone": "core",
        "enabled": True,
    },
    {
        "id": "rule-lan-hosts",
        "name": "局域网服务主机",
        "subnet": "192.168.31.0/24",
        "hostStart": 50,
        "hostEnd": 99,
        "group": "服务主机",
        "kind": "主机",
        "room": None,
        "zone": None,
        "enabled": True,
    },
    {
        "id": "rule-lan-iot",
        "name": "局域网智能设备",
        "subnet": "192.168.31.0/24",
        "hostStart": 100,
        "hostEnd": 199,
        "group": "智能设备",
        "kind": None,
        "room": None,
        "zone": None,
        "enabled": True,
    },
    {
        "id": "rule-lan-clients",
        "name": "局域网个人终端",
        "subnet": "192.168.31.0/24",
        "hostStart": 200,
        "hostEnd": 254,
        "group": "个人终端",
        "kind": None,
        "room": None,
        "zone": None,
        "enabled": True,
    },
)


def default_classification_rules() -> list[dict[str, Any]]:
    """返回默认规则的独立拷贝，避免调用方意外修改模块常量。"""
    return [dict(r) for r in DEFAULT_CLASSIFICATION_RULES]


def ensure_classification_schema(conn) -> None:
    """幂等创建分类规则持久化表（不破坏现有 schema version）。"""
    for statement in CLASSIFICATION_SCHEMA_DDL.split(";"):
        stmt = statement.strip()
        if stmt:
            conn.execute(stmt)


def _has_table(conn, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def _row_to_rule(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "subnet": row["subnet"],
        "hostStart": int(row["host_start"]) if row["host_start"] is not None else None,
        "hostEnd": int(row["host_end"]) if row["host_end"] is not None else None,
        "group": row["device_group"],
        "kind": row["kind"],
        "room": row["room"],
        "zone": row["zone"],
        "enabled": bool(row["enabled"]),
    }


def load_classification_rules(conn) -> list[dict[str, Any]]:
    """从 SQLite 读取有效分类规则；若尚未自定义则返回内置默认规则。"""
    if conn is None:
        return default_classification_rules()
    if not _has_table(conn, "classification_rules"):
        return default_classification_rules()
    customized = False
    if _has_table(conn, "classification_state"):
        state_row = conn.execute(
            "SELECT customized FROM classification_state WHERE id = 1"
        ).fetchone()
        if state_row is not None:
            customized = bool(state_row["customized"])
    rows = conn.execute(
        "SELECT * FROM classification_rules ORDER BY position ASC, id ASC"
    ).fetchall()
    if not rows and not customized:
        return default_classification_rules()
    return [_row_to_rule(r) for r in rows]


def _normalize_subnet(raw: Any, field: str) -> tuple[str, ipaddress.IPv4Network | ipaddress.IPv6Network]:
    text = clean_str(raw, field, required=True, max_len=64)
    assert text is not None
    if any(ch.isspace() for ch in text):
        raise APIError(422, f"{field} 不能包含空白字符", code="validation_error", details={"field": field})
    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError:
        raise APIError(422, f"{field} 不是合法的 CIDR 网段：{text}", code="validation_error", details={"field": field}) from None
    return str(net), net


def _clean_optional_octet(raw: Any, field: str) -> int | None:
    if raw is None or raw == "":
        return None
    val = clean_int(raw, field, minimum=0)
    if val > 255:
        raise APIError(422, f"{field} 必须在 0 到 255 之间", code="validation_error", details={"field": field})
    return val


def validate_classification_rules(payload: Any) -> list[dict[str, Any]]:
    """校验并规范化 PUT /api/classification/rules 请求体。"""
    body = check_known_keys(payload, CLASSIFICATION_PUT_KEYS, "body")
    raw_rules = body.get("rules")
    if not isinstance(raw_rules, list):
        raise APIError(422, "rules 必须是数组", code="validation_error", details={"field": "rules"})
    if len(raw_rules) > MAX_CLASSIFICATION_RULES:
        raise APIError(
            422,
            f"规则数量不能超过 {MAX_CLASSIFICATION_RULES}",
            code="validation_error",
            details={"field": "rules"},
        )

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_rules):
        rf = f"rules[{idx}]"
        obj = check_known_keys(item, CLASSIFICATION_RULE_KEYS, rf)

        raw_id = obj.get("id")
        if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()):
            rule_id = f"rule-{uuid4().hex[:8]}"
        else:
            rule_id = clean_id(raw_id, f"{rf}.id", required=True)
            assert rule_id is not None
        if rule_id in seen_ids:
            raise APIError(
                422,
                f"分类规则存在重复 ID：{rule_id}",
                code="duplicate_rule_id",
                details={"field": f"{rf}.id"},
            )
        seen_ids.add(rule_id)

        name = clean_str(obj.get("name"), f"{rf}.name", required=True, max_len=120)
        subnet_str, net = _normalize_subnet(obj.get("subnet"), f"{rf}.subnet")
        host_start = _clean_optional_octet(obj.get("hostStart"), f"{rf}.hostStart")
        host_end = _clean_optional_octet(obj.get("hostEnd"), f"{rf}.hostEnd")
        if (host_start is None) != (host_end is None):
            raise APIError(
                422,
                f"{rf} 的 hostStart 与 hostEnd 必须同时填写或同时留空",
                code="validation_error",
                details={"field": rf},
            )
        if host_start is not None and host_end is not None:
            if net.version != 4:
                raise APIError(
                    422,
                    f"{rf} 主机位范围仅支持 IPv4 网段",
                    code="validation_error",
                    details={"field": f"{rf}.subnet"},
                )
            if host_start > host_end:
                raise APIError(
                    422,
                    f"{rf}.hostStart（{host_start}）不能大于 hostEnd（{host_end}）",
                    code="validation_error",
                    details={"field": rf},
                )

        group = clean_enum(obj.get("group"), DEVICE_GROUPS, f"{rf}.group")
        kind = clean_str(obj.get("kind"), f"{rf}.kind", max_len=64)
        room = clean_str(obj.get("room"), f"{rf}.room", max_len=80)
        zone = clean_str(obj.get("zone"), f"{rf}.zone", max_len=80)
        enabled = clean_bool(obj.get("enabled"), f"{rf}.enabled", default=True)

        normalized.append({
            "id": rule_id,
            "name": name,
            "subnet": subnet_str,
            "hostStart": host_start,
            "hostEnd": host_end,
            "group": group,
            "kind": kind,
            "room": room,
            "zone": zone,
            "enabled": enabled,
        })
    return normalized


def _rule_priority(rule: dict[str, Any]) -> int:
    """优先级：精确主机位(0) > 远程组网网段(1) > 主机位范围(2) > 宽泛网段(3)。"""
    h_start = rule.get("hostStart")
    h_end = rule.get("hostEnd")
    if h_start is not None and h_end is not None:
        if h_start == h_end:
            return 0
        return 2
    if rule.get("group") == "远程节点":
        return 1
    return 3


def classify_addresses(
    addresses: list[str],
    rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """按规则匹配设备 IP 地址列表，返回首个最高优先级匹配规则结果。

    返回值：{ruleId, ruleName, group, kind, room, zone} 或 None。
    """
    if not addresses:
        return None
    effective_rules = default_classification_rules() if rules is None else rules
    if not effective_rules:
        return None

    parsed_ips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for raw in addresses:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip().split("%", 1)[0]
        if not cleaned:
            continue
        try:
            parsed_ips.append(ipaddress.ip_address(cleaned))
        except ValueError:
            continue
    if not parsed_ips:
        return None

    best_key: tuple[int, int] | None = None
    best_match: dict[str, Any] | None = None

    for idx, rule in enumerate(effective_rules):
        if not rule.get("enabled", True):
            continue
        raw_subnet = rule.get("subnet")
        if not isinstance(raw_subnet, str) or not raw_subnet.strip():
            continue
        try:
            net = ipaddress.ip_network(raw_subnet.strip(), strict=False)
        except ValueError:
            continue
        h_start = rule.get("hostStart")
        h_end = rule.get("hostEnd")
        has_range = isinstance(h_start, int) and not isinstance(h_start, bool) and isinstance(h_end, int) and not isinstance(h_end, bool)

        matched = False
        for ip_obj in parsed_ips:
            if ip_obj.version != net.version or ip_obj not in net:
                continue
            if has_range:
                if ip_obj.version != 4:
                    continue
                last_octet = int(str(ip_obj).rsplit(".", 1)[1])
                if not (h_start <= last_octet <= h_end):
                    continue
            matched = True
            break

        if matched:
            rank = (_rule_priority(rule), idx)
            if best_key is None or rank < best_key:
                best_key = rank
                best_match = {
                    "ruleId": rule.get("id"),
                    "ruleName": rule.get("name"),
                    "group": rule.get("group"),
                    "kind": rule.get("kind"),
                    "room": rule.get("room"),
                    "zone": rule.get("zone"),
                }

    return best_match


class ClassificationMixin:
    """为 InventoryStore 提供自动分类规则持久化与批量应用方法。"""

    def list_classification_rules(self) -> list[dict[str, Any]]:
        with self._read_conn() as conn:
            return load_classification_rules(conn)

    def save_classification_rules(self, payload: Any) -> dict[str, Any]:
        rules = validate_classification_rules(payload)
        now = utc_now_iso()
        with self._write_tx() as conn:
            ensure_classification_schema(conn)
            old_rules = load_classification_rules(conn)
            conn.execute("DELETE FROM classification_rules")
            for idx, r in enumerate(rules):
                conn.execute(
                    """
                    INSERT INTO classification_rules(
                        id, position, name, subnet, host_start, host_end,
                        device_group, kind, room, zone, enabled, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["id"], idx, r["name"], r["subnet"], r["hostStart"], r["hostEnd"],
                        r["group"], r["kind"], r["room"], r["zone"],
                        1 if r["enabled"] else 0, now,
                    ),
                )
            conn.execute(
                """
                INSERT INTO classification_state(id, customized, updated_at)
                VALUES (1, 1, ?)
                ON CONFLICT(id) DO UPDATE SET customized=1, updated_at=excluded.updated_at
                """,
                (now,),
            )
            self._record_event(
                conn,
                text=f"更新自动分类规则（共 {len(rules)} 条）",
                category="classification",
                field="rules",
                old_value={"count": len(old_rules)},
                new_value={"count": len(rules)},
                source="人工配置",
                at=now,
            )
            return {"ok": True, "rules": rules}

    def apply_classification_rules(self, payload: Any = None) -> dict[str, Any]:
        data = check_known_keys(payload or {}, CLASSIFICATION_APPLY_KEYS, "body")
        only_unclassified = clean_bool(data.get("onlyUnclassified"), "onlyUnclassified", default=True)
        now = utc_now_iso()
        updated_ids: list[str] = []

        with self._write_tx() as conn:
            ensure_classification_schema(conn)
            rules = load_classification_rules(conn)
            has_disc = _has_table(conn, "device_discovery")
            if has_disc:
                rows = conn.execute(
                    """
                    SELECT d.*, dd.confirmation AS disc_confirmation
                    FROM devices d
                    LEFT JOIN device_discovery dd ON dd.device_id = d.id
                    ORDER BY d.id ASC
                    """
                ).fetchall()
            else:
                rows = conn.execute("SELECT d.*, NULL AS disc_confirmation FROM devices d ORDER BY d.id ASC").fetchall()

            for row in rows:
                room_empty = not (row["room"] or "").strip()
                group_empty = not (row["device_group"] or "").strip()
                is_pending = (row["disc_confirmation"] or "") == "pending"
                if only_unclassified and not (room_empty or group_empty or is_pending):
                    continue

                try:
                    addr_records = json.loads(row["addresses_json"] or "[]")
                except ValueError:
                    addr_records = []
                addrs = address_list_from_records(addr_records) if isinstance(addr_records, list) else []
                matched = classify_addresses(addrs, rules)
                if not matched:
                    continue

                updates: dict[str, Any] = {}
                old_summary: dict[str, Any] = {}
                new_summary: dict[str, Any] = {}

                if matched.get("group") and row["device_group"] != matched["group"]:
                    updates["device_group"] = matched["group"]
                    old_summary["group"] = row["device_group"]
                    new_summary["group"] = matched["group"]
                if matched.get("kind") and row["kind"] != matched["kind"]:
                    updates["kind"] = matched["kind"]
                    old_summary["kind"] = row["kind"]
                    new_summary["kind"] = matched["kind"]
                if matched.get("room") and row["room"] != matched["room"]:
                    updates["room"] = matched["room"]
                    old_summary["room"] = row["room"]
                    new_summary["room"] = matched["room"]
                if matched.get("zone") and row["zone"] != matched["zone"]:
                    updates["zone"] = matched["zone"]
                    old_summary["zone"] = row["zone"]
                    new_summary["zone"] = matched["zone"]

                if not updates:
                    continue

                new_rev = int(row["revision"]) + 1
                updates["revision"] = new_rev
                updates["updated_at"] = now
                assigns = ", ".join(f"{col} = ?" for col in updates)
                conn.execute(
                    f"UPDATE devices SET {assigns} WHERE id = ?",
                    (*updates.values(), row["id"]),
                )
                self._record_event(
                    conn,
                    text=f"按规则「{matched['ruleName']}」自动分类设备「{row['name']}」",
                    category="classification",
                    device_id=row["id"],
                    field="classification",
                    old_value=old_summary,
                    new_value={"ruleId": matched["ruleId"], **new_summary},
                    source="分类规则",
                    at=now,
                )
                updated_ids.append(row["id"])

        return {
            "ok": True,
            "updatedCount": len(updated_ids),
            "updatedDeviceIds": updated_ids,
        }
