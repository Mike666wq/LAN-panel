"""第一层局域网在线终端只读发现协议：规范化、MAC/IP 校验、离线样本解析与快照构造。

本模块为纯标准库实现，不执行任何网络扫描，不访问真实网卡或路由器。
宿主采集脚本（lan.discovery_collector）与服务端导入（lan.store）共用本协议。
"""

from datetime import UTC, datetime
import hashlib
import ipaddress
import json
import re
from typing import Any

from .schema import (
    APIError,
    DISCOVERY_COMPLETENESS,
    DISCOVERY_DEFAULT_TTL_SECONDS,
    DISCOVERY_EVIDENCE_CLASSES,
    DISCOVERY_INTERFACE_PATTERN,
    DISCOVERY_MAX_OBSERVATIONS,
    DISCOVERY_MAX_TTL_SECONDS,
    DISCOVERY_MIN_TTL_SECONDS,
    DISCOVERY_SOURCE_KINDS,
    check_known_keys,
    clean_bool,
    clean_enum,
    clean_id,
    clean_int,
    clean_str,
    clean_string_list,
    infer_address_kind,
    parse_iso_dt,
    parse_timestamp,
    reject_forbidden_report_keys,
    validate_address_str,
)

DISCOVERY_SCHEMA_VERSION = 1

SOURCE_CONFIG_KEYS = frozenset({
    "sourceKind", "enabled", "allowedInterfaces", "visibilityScope",
    "completeness", "ttlSeconds", "notes",
})
SNAPSHOT_KEYS = frozenset({
    "schemaVersion", "source", "sourceKind", "interface", "visibilityScope",
    "completeness", "collectedAt", "sourceTimestampPresent", "ttlSeconds", "observations", "errors",
    "routerMeta",
})
ROUTER_META_KEYS = frozenset({
    "displayName", "routername", "model", "hardware", "romversion",
})
OBSERVATION_KEYS = frozenset({
    "observedId", "mac", "ip", "addresses", "interface", "state",
    "evidenceClass", "hostname", "connectionHint", "seenAt",
})

MAC_HEX_PATTERN = re.compile(r"^[0-9a-f]{12}$")

# 明确区分“活跃通信/已关联证据”与“等待/探测中/未完成/旧缓存/旧租约/明确不可达”。
# DELAY/PROBE 正在等待或探测，INCOMPLETE 未完成解析，均不得作为新的在线或明确离线证据；
# STALE/PERMANENT/DHCP 租约绝不可单独作为当前在线证据。
NEIGH_STATE_TO_EVIDENCE: dict[str, str] = {
    "REACHABLE": "active",
    "DELAY": "unknown",
    "PROBE": "unknown",
    "INCOMPLETE": "unknown",
    "ONLINE": "active",
    "CONNECTED": "active",
    "ASSOCIATED": "active",
    "ACTIVE": "active",
    "STALE": "cached",
    "PERMANENT": "cached",
    "NOARP": "unknown",
    "NONE": "unknown",
    "LEASE": "lease_only",
    "LEASE_ONLY": "lease_only",
    "DHCP_LEASE": "lease_only",
    "FAILED": "unreachable",
    "OFFLINE": "unreachable",
    "DISCONNECTED": "unreachable",
    "UNREACHABLE": "unreachable",
}

TEXT_NEIGH_RE = re.compile(
    r"^(?P<ip>\S+)(?:\s+dev\s+(?P<dev>\S+))?(?:\s+lladdr\s+(?P<mac>[0-9a-fA-F:.-]+))?.*?\s+(?P<state>[A-Z]+)(?:\s+.*)?$"
)


def normalize_mac(raw: Any, field: str = "mac") -> tuple[str | None, bool]:
    """规范化 MAC 地址为小写冒号格式；拒绝全零、广播、多播地址。

    返回 (normalized_mac_or_none, is_locally_administered_randomized)。
    不根据 OUI 猜测厂商、设备型号或操作系统。
    """
    if raw is None:
        return None, False
    text = clean_str(raw, field, max_len=32)
    if text is None:
        return None, False
    stripped = re.sub(r"[:\-.]", "", text).lower()
    if not MAC_HEX_PATTERN.fullmatch(stripped):
        raise APIError(422, f"{field} 不是合法的 MAC 地址：{text}", code="validation_error", details={"field": field})
    if stripped == "000000000000" or stripped == "ffffffffffff":
        return None, False
    first_octet = int(stripped[0:2], 16)
    if first_octet & 0x01:
        # 多播 MAC 不作为终端稳定身份。
        return None, False
    is_randomized = bool(first_octet & 0x02)
    formatted = ":".join(stripped[i:i + 2] for i in range(0, 12, 2))
    return formatted, is_randomized


def mac_suffix(mac: str | None) -> str:
    if not mac:
        return "未知"
    parts = mac.split(":")
    if len(parts) == 6:
        return "".join(parts[4:6]).upper()
    return mac[-4:].upper()


def classify_raw_state(raw_state: str | None, *, default: str = "unknown") -> str:
    if not raw_state:
        return default
    return NEIGH_STATE_TO_EVIDENCE.get(raw_state.strip().upper(), default)


def clean_interface_name(value: Any, field: str = "interface", *, required: bool = False) -> str | None:
    text = clean_str(value, field, required=required, max_len=32)
    if text is None:
        return None
    if not DISCOVERY_INTERFACE_PATTERN.fullmatch(text):
        raise APIError(
            422,
            f"{field} 仅允许字母、数字、下划线、点、冒号与连字符（长度 1–32）",
            code="invalid_interface",
            details={"field": field},
        )
    return text


def is_link_local_or_loopback_ip(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
        return bool(ip.is_loopback or ip.is_multicast or ip.is_unspecified)
    except ValueError:
        return False


def is_usable_observation_ip(addr: str) -> bool:
    """过滤回环、多播、未指定及 IPv4/IPv6 链路本地地址（含 fe80::/10），避免跨接口虚假 IP 冲突。"""
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
        if ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_link_local:
            return False
        return True
    except ValueError:
        return False


def normalize_hostname_hint(raw: Any, field: str = "hostname") -> str | None:
    """只保留可读主机名线索，不做类型/型号/系统猜测，不作为稳定身份。"""
    text = clean_str(raw, field, max_len=120)
    if text is None:
        return None
    cleaned = text.strip(".")
    if not cleaned or cleaned.lower() in ("unknown", "*", "localhost", "localhost.localdomain"):
        return None
    return cleaned


def default_visibility_scope(source_kind: str, interface: str | None = None) -> str:
    if source_kind == "host_neighbor":
        iface = interface or "未指定接口"
        return f"仅可见宿主接口 {iface} 的当前内核邻居缓存，不包含其他接口、未近期通信终端、旧 DHCP 租约或容器自身网桥"
    if source_kind == "router_clients":
        return "仅可见所导入路由器客户端列表快照中的记录，不包含其他网段、未上报子设备或已过期租约"
    return "仅可见明确配置的探测目标可达性，不遍历网段或端口"


def parse_source_config(payload: Any) -> dict[str, Any]:
    reject_forbidden_report_keys(payload)
    obj = check_known_keys(payload, SOURCE_CONFIG_KEYS, "body")
    source_kind = clean_enum(obj.get("sourceKind"), DISCOVERY_SOURCE_KINDS, "sourceKind", default="host_neighbor")
    enabled = clean_bool(obj.get("enabled"), "enabled", default=True)
    raw_ifaces = obj.get("allowedInterfaces")
    if raw_ifaces is None:
        allowed_interfaces: list[str] = []
    else:
        raw_list = clean_string_list(raw_ifaces, "allowedInterfaces", max_items=16, max_len=32)
        allowed_interfaces = [
            iface for iface in (clean_interface_name(i, "allowedInterfaces") for i in raw_list) if iface
        ]
    if source_kind == "host_neighbor" and enabled and not allowed_interfaces:
        raise APIError(
            422,
            "启用 host_neighbor 采集源必须显式指定 allowedInterfaces（至少一个明确选择的局域网接口）",
            code="missing_allowed_interfaces",
            details={"field": "allowedInterfaces"},
        )
    visibility_scope = clean_str(obj.get("visibilityScope"), "visibilityScope", max_len=300) or default_visibility_scope(
        source_kind, allowed_interfaces[0] if allowed_interfaces else None
    )
    completeness = clean_enum(obj.get("completeness"), DISCOVERY_COMPLETENESS, "completeness", default="partial")
    ttl_raw = obj.get("ttlSeconds")
    if ttl_raw is None:
        ttl_seconds = DISCOVERY_DEFAULT_TTL_SECONDS
    else:
        ttl_seconds = clean_int(ttl_raw, "ttlSeconds", minimum=DISCOVERY_MIN_TTL_SECONDS)
        if ttl_seconds > DISCOVERY_MAX_TTL_SECONDS:
            raise APIError(
                422,
                f"ttlSeconds 不能超过 {DISCOVERY_MAX_TTL_SECONDS}",
                code="validation_error",
                details={"field": "ttlSeconds"},
            )
    notes = clean_str(obj.get("notes"), "notes", max_len=500)
    return {
        "sourceKind": source_kind,
        "enabled": enabled,
        "allowedInterfaces": allowed_interfaces,
        "visibilityScope": visibility_scope,
        "completeness": completeness,
        "ttlSeconds": ttl_seconds,
        "notes": notes,
    }


def _canonical_snapshot_hash_obj(data: dict[str, Any]) -> dict[str, Any]:
    dt = parse_iso_dt(data["collectedAt"])
    collected_utc = dt.astimezone(UTC).isoformat() if dt is not None else data["collectedAt"]
    obs_norm = []
    for ob in data["observations"]:
        ob_dt = parse_iso_dt(ob["seenAt"]) if ob.get("seenAt") else None
        obs_norm.append({
            "observedId": ob.get("observedId"),
            "mac": ob.get("mac"),
            "addresses": sorted(ob.get("addresses") or []),
            "interface": ob.get("interface"),
            "state": ob.get("state"),
            "evidenceClass": ob.get("evidenceClass"),
            "hostname": ob.get("hostname"),
            "seenAt": ob_dt.astimezone(UTC).isoformat() if ob_dt is not None else None,
        })
    obs_norm.sort(key=lambda x: json.dumps(x, ensure_ascii=False, sort_keys=True))
    return {
        "schemaVersion": data["schemaVersion"],
        "source": data["source"],
        "sourceKind": data["sourceKind"],
        "interface": data["interface"],
        "completeness": data["completeness"],
        "collectedAt": collected_utc,
        "observations": obs_norm,
        "errors": sorted(data.get("errors") or []),
    }


def snapshot_fingerprint(parsed: dict[str, Any]) -> str:
    canonical = json.dumps(_canonical_snapshot_hash_obj(parsed), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_discovery_snapshot(payload: Any) -> dict[str, Any]:
    """严格校验第一层发现快照结构。拒绝任何命令执行字段与无时区时间。"""
    reject_forbidden_report_keys(payload)
    obj = check_known_keys(payload, SNAPSHOT_KEYS, "body")

    schema_version = obj.get("schemaVersion", DISCOVERY_SCHEMA_VERSION)
    if isinstance(schema_version, bool) or schema_version != DISCOVERY_SCHEMA_VERSION:
        raise APIError(
            422,
            f"不支持的发现快照 schemaVersion：{schema_version}（当前支持 {DISCOVERY_SCHEMA_VERSION}）",
            code="unsupported_schema_version",
            details={"field": "schemaVersion"},
        )

    source = clean_id(obj.get("source"), "source", required=True)
    assert source is not None
    source_kind = clean_enum(obj.get("sourceKind"), DISCOVERY_SOURCE_KINDS, "sourceKind", default="host_neighbor")
    interface = clean_interface_name(obj.get("interface"), "interface", required=False)
    if source_kind == "host_neighbor" and not interface:
        raise APIError(
            422,
            "host_neighbor 快照必须显式注明采集接口 interface",
            code="missing_interface",
            details={"field": "interface"},
        )
    completeness = clean_enum(obj.get("completeness"), DISCOVERY_COMPLETENESS, "completeness", default="partial")
    collected_at = parse_timestamp(obj.get("collectedAt"), "collectedAt", required=True)
    assert collected_at is not None
    source_ts_present = clean_bool(obj.get("sourceTimestampPresent"), "sourceTimestampPresent", default=True)

    ttl_raw = obj.get("ttlSeconds")
    if ttl_raw is None:
        ttl_seconds = DISCOVERY_DEFAULT_TTL_SECONDS
    else:
        ttl_seconds = clean_int(ttl_raw, "ttlSeconds", minimum=DISCOVERY_MIN_TTL_SECONDS)
        if ttl_seconds > DISCOVERY_MAX_TTL_SECONDS:
            raise APIError(
                422,
                f"ttlSeconds 不能超过 {DISCOVERY_MAX_TTL_SECONDS}",
                code="validation_error",
                details={"field": "ttlSeconds"},
            )

    visibility_scope = clean_str(obj.get("visibilityScope"), "visibilityScope", max_len=300) or default_visibility_scope(
        source_kind, interface
    )

    raw_errors = obj.get("errors")
    errors = clean_string_list(raw_errors, "errors", max_items=32, max_len=300) if raw_errors is not None else []

    router_meta: dict[str, str] | None = None
    if obj.get("routerMeta") is not None:
        rm_obj = check_known_keys(obj.get("routerMeta"), ROUTER_META_KEYS, "routerMeta")
        cleaned_rm: dict[str, str] = {}
        for rm_key in ("displayName", "routername", "model", "hardware", "romversion"):
            rm_val = clean_str(rm_obj.get(rm_key), f"routerMeta.{rm_key}", max_len=120)
            if rm_val is not None:
                cleaned_rm[rm_key] = rm_val
        if cleaned_rm:
            router_meta = cleaned_rm

    raw_obs = obj.get("observations")
    if not isinstance(raw_obs, list):
        raise APIError(422, "observations 必须是数组", code="validation_error", details={"field": "observations"})
    if len(raw_obs) > DISCOVERY_MAX_OBSERVATIONS:
        raise APIError(
            422,
            f"observations 数量不能超过 {DISCOVERY_MAX_OBSERVATIONS}",
            code="validation_error",
            details={"field": "observations"},
        )

    observations: list[dict[str, Any]] = []
    warnings: list[str] = []
    for idx, raw_item in enumerate(raw_obs):
        field = f"observations[{idx}]"
        item = check_known_keys(raw_item, OBSERVATION_KEYS, field)
        observed_id = clean_str(item.get("observedId"), f"{field}.observedId", max_len=120)
        mac, is_randomized = normalize_mac(item.get("mac"), f"{field}.mac")
        item_iface = clean_interface_name(item.get("interface"), f"{field}.interface", required=False) or interface

        addrs: list[str] = []
        raw_ip = item.get("ip")
        if raw_ip is not None:
            addr = validate_address_str(raw_ip, f"{field}.ip")
            if is_usable_observation_ip(addr):
                addrs.append(addr)
        raw_addrs = item.get("addresses")
        if raw_addrs is not None:
            if not isinstance(raw_addrs, list):
                raise APIError(422, f"{field}.addresses 必须是数组", code="validation_error", details={"field": f"{field}.addresses"})
            for a_idx, raw_a in enumerate(raw_addrs[:16]):
                addr = validate_address_str(raw_a, f"{field}.addresses[{a_idx}]")
                if is_usable_observation_ip(addr) and addr not in addrs:
                    addrs.append(addr)

        raw_state = clean_str(item.get("state"), f"{field}.state", max_len=40)
        if "evidenceClass" in item and item["evidenceClass"] is not None:
            evidence_class = clean_enum(item["evidenceClass"], DISCOVERY_EVIDENCE_CLASSES, f"{field}.evidenceClass")
            # 安全防线：DELAY/PROBE/INCOMPLETE/STALE/PERMANENT/LEASE_ONLY/FAILED 不得被伪造为 active；
            # INCOMPLETE 不得被伪造为确定 offline/unreachable。
            inferred = classify_raw_state(raw_state, default=evidence_class)
            if evidence_class == "active" and raw_state and inferred != "active":
                evidence_class = inferred
                warnings.append(f"{field} 原始状态 {raw_state} 不能证明当前活跃在线，已降级为 {inferred}")
            elif evidence_class == "unreachable" and raw_state and raw_state.upper() == "INCOMPLETE":
                evidence_class = "unknown"
                warnings.append(f"{field} 原始状态 INCOMPLETE 属于未完成解析，不能证明明确离线，已降级为 unknown")
        else:
            evidence_class = classify_raw_state(raw_state, default="unknown")

        hostname = normalize_hostname_hint(item.get("hostname"), f"{field}.hostname")
        connection_hint = clean_str(item.get("connectionHint"), f"{field}.connectionHint", max_len=64)
        seen_at = parse_timestamp(item.get("seenAt"), f"{field}.seenAt", required=False)
        if seen_at is None:
            if not source_ts_present:
                if evidence_class == "active":
                    evidence_class = "unknown"
                    warnings.append(f"{field} 来源快照及记录均缺少观测时间，已降级为 unknown，未作为当前在线证据")
            elif evidence_class in ("active", "unreachable"):
                seen_at = collected_at

        # 没有稳定标识（MAC 或 observedId）也没有地址的条目跳过并警告。
        if not mac and not observed_id and not addrs:
            warnings.append(f"{field} 缺少 MAC、observedId 与有效地址，已忽略")
            continue

        identity_key: str | None = None
        identity_kind: str | None = None
        if mac:
            identity_key = f"mac:{mac}"
            identity_kind = "mac"
        elif observed_id:
            identity_key = f"source_id:{source}:{observed_id}"
            identity_kind = "source_id"

        parsed_ob: dict[str, Any] = {
            "observedId": observed_id,
            "identityKey": identity_key,
            "identityKind": identity_kind,
            "mac": mac,
            "isRandomized": is_randomized,
            "addresses": addrs,
            "addressKinds": {a: infer_address_kind(a) for a in addrs},
            "interface": item_iface,
            "state": raw_state.upper() if raw_state else "UNKNOWN",
            "evidenceClass": evidence_class,
            "hostname": hostname,
            "seenAt": seen_at,
        }
        if connection_hint is not None:
            parsed_ob["connectionHint"] = connection_hint
        observations.append(parsed_ob)

    parsed = {
        "schemaVersion": schema_version,
        "source": source,
        "sourceKind": source_kind,
        "interface": interface,
        "visibilityScope": visibility_scope,
        "completeness": completeness,
        "collectedAt": collected_at,
        "sourceTimestampPresent": source_ts_present,
        "ttlSeconds": ttl_seconds,
        "observations": observations,
        "errors": errors,
        "warnings": warnings,
    }
    if router_meta is not None:
        parsed["routerMeta"] = router_meta
    parsed["fingerprint"] = snapshot_fingerprint(parsed)
    return parsed


def parse_ip_neigh_json(text: str, *, interface: str | None = None) -> list[dict[str, Any]]:
    """解析 Linux `ip -j neigh show dev <iface>` 只读输出（离线样本或宿主执行输出）。"""
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("ip -j neigh 输出必须是 JSON 数组")
    observations: list[dict[str, Any]] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        dst = entry.get("dst")
        dev = entry.get("dev") or interface
        if interface and dev and dev != interface:
            continue
        if not dst or not is_usable_observation_ip(str(dst)):
            continue
        lladdr = entry.get("lladdr")
        mac = None
        if lladdr:
            mac, _ = normalize_mac(str(lladdr))
        states = entry.get("state")
        if isinstance(states, list) and states:
            upper_states = [str(st).upper() for st in states]
            raw_state = upper_states[0]
            # 按真实性保守选取：仅 REACHABLE 为明确活跃，FAILED 为明确失败，其余等待/探测/未完成/缓存均如实保留。
            for preferred in ("REACHABLE", "FAILED", "INCOMPLETE", "PROBE", "DELAY", "STALE", "PERMANENT"):
                if preferred in upper_states:
                    raw_state = preferred
                    break
        elif isinstance(states, str):
            raw_state = states.upper()
        else:
            raw_state = "UNKNOWN"
        observations.append({
            "ip": str(dst),
            "mac": mac,
            "interface": dev,
            "state": raw_state,
            "evidenceClass": classify_raw_state(raw_state, default="unknown"),
        })
    return observations


def parse_ip_neigh_text(text: str, *, interface: str | None = None) -> list[dict[str, Any]]:
    """解析 Linux `ip neigh show dev <iface>` 文本输出（兼容离线样本）。"""
    observations: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        m = TEXT_NEIGH_RE.match(line)
        if not m:
            continue
        ip = m.group("ip")
        dev = m.group("dev") or interface
        if interface and dev and dev != interface:
            continue
        if not is_usable_observation_ip(ip):
            continue
        mac = None
        if m.group("mac"):
            try:
                mac, _ = normalize_mac(m.group("mac"))
            except APIError:
                mac = None
        raw_state = m.group("state").upper()
        observations.append({
            "ip": ip,
            "mac": mac,
            "interface": dev,
            "state": raw_state,
            "evidenceClass": classify_raw_state(raw_state, default="unknown"),
        })
    return observations


def parse_ip_neigh_output(text: str, *, interface: str | None = None) -> list[dict[str, Any]]:
    stripped = text.lstrip()
    if stripped.startswith("["):
        return parse_ip_neigh_json(text, interface=interface)
    return parse_ip_neigh_text(text, interface=interface)


def parse_router_clients_export(text: str, *, interface: str | None = None) -> tuple[list[dict[str, Any]], str | None, bool]:
    """解析合法导出的路由器客户端只读 JSON，保留原始导出时间与每条记录时间。

    返回 (observations, source_collected_at_iso_or_none, has_source_timestamp)。
    绝不把缺失时间的记录伪造为当前在线。
    """
    data = json.loads(text)
    source_collected_at: str | None = None
    if isinstance(data, dict):
        for key in ("collectedAt", "generatedAt", "updatedAt", "exportedAt", "timestamp"):
            raw_ts = data.get(key)
            if isinstance(raw_ts, str) and raw_ts.strip():
                try:
                    source_collected_at = parse_timestamp(raw_ts, key, required=False)
                    if source_collected_at:
                        break
                except APIError:
                    pass
        items = data.get("clients")
    else:
        items = data
    if not isinstance(items, list):
        raise ValueError("路由器客户端导出必须是 JSON 数组或包含 clients 数组的对象")
    observations: list[dict[str, Any]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        ip = entry.get("ip") or entry.get("ipv4") or entry.get("address")
        raw_addrs = entry.get("addresses") if isinstance(entry.get("addresses"), list) else []
        addrs = []
        if ip and is_usable_observation_ip(str(ip)):
            addrs.append(str(ip))
        for a in raw_addrs:
            if a and is_usable_observation_ip(str(a)) and str(a) not in addrs:
                addrs.append(str(a))
        mac = None
        if entry.get("mac"):
            try:
                mac, _ = normalize_mac(str(entry["mac"]))
            except APIError:
                mac = None
        observed_id = str(entry["id"]).strip() if entry.get("id") else None
        hostname = normalize_hostname_hint(entry.get("hostname") or entry.get("name"))
        raw_state = str(entry.get("state") or entry.get("status") or "").strip().upper()
        if not raw_state:
            if entry.get("online") is True or entry.get("connected") is True:
                raw_state = "ONLINE"
            elif entry.get("online") is False or entry.get("connected") is False:
                raw_state = "OFFLINE"
            elif entry.get("leaseOnly") is True:
                raw_state = "LEASE_ONLY"
            else:
                raw_state = "UNKNOWN"
        entry_seen: str | None = None
        for ts_key in ("seenAt", "lastSeen", "lastSeenAt", "updatedAt"):
            val = entry.get(ts_key)
            if isinstance(val, str) and val.strip():
                try:
                    entry_seen = parse_timestamp(val, ts_key, required=False)
                    if entry_seen:
                        break
                except APIError:
                    pass
        obs: dict[str, Any] = {
            "observedId": observed_id,
            "mac": mac,
            "addresses": addrs,
            "interface": str(entry.get("interface") or interface) if (entry.get("interface") or interface) else None,
            "state": raw_state,
            "evidenceClass": classify_raw_state(raw_state, default="unknown"),
            "hostname": hostname,
        }
        if entry_seen:
            obs["seenAt"] = entry_seen
        observations.append(obs)
    return observations, source_collected_at, source_collected_at is not None


def parse_router_clients_json(text: str, *, interface: str | None = None) -> list[dict[str, Any]]:
    """解析合法导出的路由器客户端只读 JSON（仅提取规范字段，不猜型号/OS）。"""
    observations, _, _ = parse_router_clients_export(text, interface=interface)
    return observations


def build_snapshot(
    *,
    source: str,
    source_kind: str,
    interface: str | None,
    observations: list[dict[str, Any]],
    collected_at: str | None = None,
    source_timestamp_present: bool = True,
    ttl_seconds: int = DISCOVERY_DEFAULT_TTL_SECONDS,
    completeness: str = "partial",
    visibility_scope: str | None = None,
    errors: list[str] | None = None,
    router_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now_iso = collected_at or datetime.now(UTC).isoformat(timespec="seconds")
    payload = {
        "schemaVersion": DISCOVERY_SCHEMA_VERSION,
        "source": source,
        "sourceKind": source_kind,
        "interface": interface,
        "visibilityScope": visibility_scope or default_visibility_scope(source_kind, interface),
        "completeness": completeness,
        "collectedAt": now_iso,
        "sourceTimestampPresent": bool(source_timestamp_present),
        "ttlSeconds": ttl_seconds,
        "observations": observations,
        "errors": list(errors or []),
    }
    if router_meta is not None:
        payload["routerMeta"] = dict(router_meta)
    # 自检确保输出完全符合接收协议。
    parse_discovery_snapshot(payload)
    return payload
