"""主路由、旁路由/代理节点与设备转发/代理关系的纯领域契约、校验、路径重建与概览汇总。

设计原则：
- 设备身份（id、名称、型号、图片、IP、位置）与网络职责（networkRoles）完全分离。
- 不因设备名称含 "mint" 或默认网关指向某台设备，就自动将其标为已确认职责或代理流量。
- 严格区分：
  - 已配置（configured） vs 实际观测（observed） vs 未测（untested）
  - 局域网直连 / 主路由直出 / 默认网关指向 mint / 显式代理 / PAC 按规则 / 设备内隧道 / 仅 DNS / 未核实
- 仅 DNS 经 mint（dns_only）绝不推断为业务流量走了代理。
- 接入点（AP / 交换机）仅表示接入拓扑，不等同于流量出口。
- 路径重建绝不凭空补跳点；上游未确认时边样式为 dashed/dotted 而非 solid。
- 本模块纯只读校验与计算，不执行或应用任何网络策略，也不包含凭据。
"""

from __future__ import annotations

from datetime import datetime
import ipaddress
import re
from typing import Any

from .schema import (
    APIError,
    CONFIRMATION_STATES,
    DISCOVERY_FUTURE_SKEW_SECONDS,
    LINK_EVIDENCES,
    OS_STALE_AFTER_SECONDS,
    REPORT_STALE_AFTER_SECONDS,
    check_known_keys,
    clean_id,
    clean_int,
    clean_str,
    clean_enum,
    parse_iso_dt,
    parse_timestamp,
    reject_forbidden_report_keys,
    utc_now_iso,
)

# 网络职责（可多选，与设备身份/硬件型号独立）
NETWORK_ROLES = frozenset({
    "main_router",   # 主路由
    "proxy_node",    # 代理节点 / 旁路由
    "switch",        # 交换机
    "ap",            # 无线接入点 (AP)
    "dns_server",    # DNS 节点
    "overlay_node",  # 组网 / 中转节点
    "endpoint",      # 普通终端
})

NETWORK_ROLE_LABELS: dict[str, str] = {
    "main_router": "主路由",
    "proxy_node": "代理节点 / 旁路由",
    "switch": "交换机",
    "ap": "无线接入点 (AP)",
    "dns_server": "DNS 节点",
    "overlay_node": "组网节点",
    "endpoint": "普通终端",
}

# 路由 / 代理模式（同设备可按用途多模式并存）
NETWORK_MODES = frozenset({
    "lan_direct",      # 局域网直连
    "router_direct",   # 主路由直出
    "gateway_mint",    # 默认网关指向 mint（或指定旁路由）
    "explicit_proxy",  # 显式 HTTP/SOCKS
    "pac_rule",        # PAC / 按规则
    "device_tunnel",   # 设备内隧道 / 组网
    "dns_only",        # 仅 DNS 经 mint（不代表业务流量走代理）
    "unverified",      # 未核实
})

NETWORK_MODE_LABELS: dict[str, str] = {
    "lan_direct": "局域网直连",
    "router_direct": "主路由直出",
    "gateway_mint": "默认网关指向旁路由",
    "explicit_proxy": "显式 HTTP/SOCKS",
    "pac_rule": "PAC / 按规则",
    "device_tunnel": "设备内隧道 / 组网",
    "dns_only": "仅 DNS 经旁路由",
    "unverified": "未核实",
}

# 真正代表“配置了流量经代理/旁路由/隧道”的模式（不包含 dns_only、lan_direct、router_direct、unverified）
PROXY_TRAFFIC_MODES = frozenset({"gateway_mint", "explicit_proxy", "pac_rule", "device_tunnel"})
EXPLICIT_OR_PAC_MODES = frozenset({"explicit_proxy", "pac_rule"})
DIRECT_MODES = frozenset({"lan_direct", "router_direct"})

TARGET_CATEGORIES = frozenset({
    "default",   # 默认 / 未细分
    "lan",       # 局域网
    "internet",  # 互联网通用
    "domestic",  # 国内直连类别
    "overseas",  # 代理目标类别
    "dns",       # DNS 解析
    "overlay",   # 组网 / 远程回家
    "app",       # 特定应用
    "other",     # 其他
})

CONFIGURED_STATES = frozenset({"configured", "not_configured", "unknown"})
OBSERVED_STATES = frozenset({"observed", "untested", "failed", "unknown"})

# 代理/转发协议（区分 HTTP 与 SOCKS5/SOCKS4/混合/PAC/TUN/DNS）
PROXY_PROTOCOLS = frozenset({
    "http",
    "https",
    "socks5",
    "socks4",
    "mixed",
    "pac",
    "tun",
    "dns",
    "direct",
    "unknown",
})

PROXY_PROTOCOL_LABELS: dict[str, str] = {
    "http": "HTTP 代理",
    "https": "HTTPS 代理",
    "socks5": "SOCKS5",
    "socks4": "SOCKS4",
    "mixed": "HTTP/SOCKS 混合",
    "pac": "PAC 规则",
    "tun": "TUN / 组网隧道",
    "dns": "DNS",
    "direct": "直连",
    "unknown": "未知协议",
}

# 不可作为“已观测”可追溯依据的泛化手工占位来源
GENERIC_MANUAL_SOURCES = frozenset({
    "",
    "手动登记",
    "手工登记",
    "手工录入",
    "手动录入",
    "人工登记",
    "manual",
    "unknown",
    "未知",
    "none",
    "n/a",
})

NETWORK_ROLE_ITEM_KEYS = frozenset({
    "role", "confirmation", "evidence", "source", "at", "note",
})
NETWORK_ROLES_PUT_KEYS = frozenset({"revision", "roles"})

NETWORK_RELATION_FIELDS = frozenset({
    "id",
    "purpose",
    "targetCategory",
    "mode",
    "proxyProtocol",
    "nextHopDeviceId",
    "nextHopAddress",
    "upstreamDeviceId",
    "accessPointDeviceId",
    "proxyEndpoint",
    "destination",
    "configuredState",
    "observedState",
    "evidence",
    "confirmation",
    "source",
    "at",
    "observedAt",
    "ttlSeconds",
    "note",
})
NETWORK_RELATION_CREATE_KEYS = NETWORK_RELATION_FIELDS | {"revision"}
NETWORK_RELATION_UPDATE_KEYS = (NETWORK_RELATION_FIELDS - {"id"}) | {"revision", "deviceId"}
NETWORK_RELATIONS_PUT_KEYS = frozenset({"revision", "relations"})

RELATION_MIN_TTL_SECONDS = 30
RELATION_MAX_TTL_SECONDS = 604800  # 7 天


def default_ttl_for_evidence(evidence: str | None) -> int:
    """实际观测默认 15 分钟过期；静态配置/手工录入默认 24 小时。"""
    if evidence == "observed":
        return REPORT_STALE_AFTER_SECONDS
    return OS_STALE_AFTER_SECONDS


def is_traceable_source(source: str | None) -> bool:
    if not isinstance(source, str):
        return False
    norm = source.strip().lower()
    return norm not in GENERIC_MANUAL_SOURCES and len(norm) >= 2


def evaluate_observation_trust(
    relation: dict[str, Any],
    *,
    now_dt: datetime | None = None,
) -> tuple[bool, str, bool, str, str | None]:
    """只读评估观测可信度与时效，返回：
    (is_trusted_observed, freshness, stale, effective_observed_state, downgrade_reason)

    严格防御纵深：
    - 手工/配置证据（evidence != 'observed'）即使填写了 observedAt，也不得视为已观测。
    - 缺失可追溯 source（如空或「手动登记」）、缺失 observedAt、confirmation 为 pending/unknown、
      mode 为 unverified、存在 danglingReason、时间超前 > 300s 或超 TTL，均降级且不背书当前运行。
    """
    ref_now = now_dt or parse_iso_dt(utc_now_iso())
    assert ref_now is not None
    mode = relation.get("mode") or "unverified"
    evidence = relation.get("evidence") or "unknown"
    confirmation = relation.get("confirmation") or "unknown"
    raw_observed = relation.get("observedState") or "unknown"
    source = relation.get("source")
    dangling = bool(relation.get("danglingReason"))

    ttl = relation.get("ttlSeconds")
    if not isinstance(ttl, int) or ttl <= 0:
        ttl = default_ttl_for_evidence(evidence)

    # 首先检查基础时效
    check_ts = relation.get("observedAt") if raw_observed in ("observed", "failed") and relation.get("observedAt") else relation.get("at")
    dt = parse_iso_dt(check_ts)
    if dt is None:
        freshness = "unknown"
        stale = False
    else:
        age_seconds = (ref_now - dt).total_seconds()
        if age_seconds < -DISCOVERY_FUTURE_SKEW_SECONDS:
            freshness = "anomaly"
            stale = False
        elif age_seconds > ttl:
            freshness = "stale"
            stale = True
        else:
            freshness = "fresh"
            stale = False

    if raw_observed != "observed":
        if stale and raw_observed == "failed":
            return False, freshness, True, "unknown", "stale_observation"
        return False, freshness, stale, raw_observed, ("stale_observation" if stale else None)

    # raw_observed == "observed" 时执行严格可信检查
    if mode == "unverified":
        return False, freshness, stale, "unknown", "unverified_mode"
    if dangling:
        return False, freshness, stale, "unknown", "dangling_target"
    if evidence != "observed":
        return False, freshness, stale, "unknown", "non_observed_evidence"
    if confirmation in ("pending", "unknown"):
        return False, freshness, stale, "unknown", "unconfirmed"
    if not is_traceable_source(source):
        return False, freshness, stale, "unknown", "untraceable_source"
    obs_dt = parse_iso_dt(relation.get("observedAt"))
    if obs_dt is None:
        return False, freshness, stale, "unknown", "missing_observed_at"
    obs_age = (ref_now - obs_dt).total_seconds()
    if obs_age < -DISCOVERY_FUTURE_SKEW_SECONDS:
        return False, "anomaly", False, "unknown", "future_observation_time"
    if obs_age > ttl:
        return False, "stale", True, "unknown", "stale_observation"
    return True, "fresh", False, "observed", None


def compute_relation_freshness(
    relation: dict[str, Any],
    *,
    now_dt: datetime | None = None,
) -> tuple[str, bool, str | None]:
    """返回 (freshness, stale, effective_observed_state)。只读投影，不篡改原始记录。"""
    _, freshness, stale, eff_obs, _ = evaluate_observation_trust(relation, now_dt=now_dt)
    return freshness, stale, eff_obs


def validate_network_role_item(raw: Any, field: str = "roles[]") -> dict[str, Any]:
    obj = check_known_keys(raw, NETWORK_ROLE_ITEM_KEYS, field)
    reject_forbidden_report_keys(obj, field)
    role = clean_enum(obj.get("role"), NETWORK_ROLES, f"{field}.role")
    confirmation = clean_enum(
        obj.get("confirmation"), CONFIRMATION_STATES, f"{field}.confirmation", default="manual"
    )
    evidence = clean_enum(
        obj.get("evidence"), LINK_EVIDENCES, f"{field}.evidence", default="manual"
    )
    source = clean_str(obj.get("source"), f"{field}.source", max_len=120) or "手动登记"
    at = parse_timestamp(obj.get("at"), f"{field}.at")
    note = clean_str(obj.get("note"), f"{field}.note", max_len=400)
    return {
        "role": role,
        "confirmation": confirmation,
        "evidence": evidence,
        "source": source,
        "at": at,
        "note": note,
    }


def validate_network_roles_list(raw: Any, field: str = "roles") -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise APIError(422, f"{field} 必须是数组", code="validation_error", details={"field": field})
    if len(raw) > len(NETWORK_ROLES):
        raise APIError(422, f"{field} 数量超出上限", code="validation_error", details={"field": field})
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw):
        cleaned = validate_network_role_item(item, f"{field}[{idx}]")
        if cleaned["role"] in seen:
            raise APIError(
                422,
                f"{field} 存在重复职责：{cleaned['role']}",
                code="duplicate_network_role",
                details={"role": cleaned["role"]},
            )
        seen.add(cleaned["role"])
        result.append(cleaned)
    return result


def validate_network_relation_fields(
    raw: dict[str, Any],
    device_id: str,
    field: str = "relation",
    *,
    partial: bool = False,
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """校验单条网络关系字段（支持全量创建与局部更新）。

    严格禁止：
    - 命令执行字段（绝不应用网络策略）
    - 自环引用（nextHopDeviceId/upstreamDeviceId/accessPointDeviceId 指向自身）
    - 仅凭 dns_only / configuredState 伪造 observedState='observed'（无 observedAt 且无 observed 证据提示校验）
    """
    reject_forbidden_report_keys(raw, field)
    merged: dict[str, Any] = dict(existing or {})
    if not partial:
        rel_id = clean_id(raw.get("id"), f"{field}.id", required=False)
        merged["id"] = rel_id
        merged["purpose"] = clean_str(raw.get("purpose"), f"{field}.purpose", required=True, max_len=120)
        merged["targetCategory"] = clean_enum(
            raw.get("targetCategory"), TARGET_CATEGORIES, f"{field}.targetCategory", default="default"
        )
        merged["mode"] = clean_enum(raw.get("mode"), NETWORK_MODES, f"{field}.mode")
        if raw.get("proxyProtocol") is None:
            merged["proxyProtocol"] = None
        else:
            merged["proxyProtocol"] = clean_enum(raw.get("proxyProtocol"), PROXY_PROTOCOLS, f"{field}.proxyProtocol")
        merged["nextHopDeviceId"] = clean_id(raw.get("nextHopDeviceId"), f"{field}.nextHopDeviceId", required=False)
        merged["nextHopAddress"] = clean_str(raw.get("nextHopAddress"), f"{field}.nextHopAddress", max_len=128)
        merged["upstreamDeviceId"] = clean_id(raw.get("upstreamDeviceId"), f"{field}.upstreamDeviceId", required=False)
        merged["accessPointDeviceId"] = clean_id(raw.get("accessPointDeviceId"), f"{field}.accessPointDeviceId", required=False)
        merged["proxyEndpoint"] = clean_str(raw.get("proxyEndpoint"), f"{field}.proxyEndpoint", max_len=240)
        merged["destination"] = clean_str(raw.get("destination"), f"{field}.destination", max_len=240)
        merged["configuredState"] = clean_enum(
            raw.get("configuredState"), CONFIGURED_STATES, f"{field}.configuredState",
            default="unknown" if merged["mode"] == "unverified" else "configured",
        )
        merged["observedState"] = clean_enum(
            raw.get("observedState"), OBSERVED_STATES, f"{field}.observedState",
            default="unknown" if merged["mode"] == "unverified" else "untested",
        )
        merged["evidence"] = clean_enum(
            raw.get("evidence"), LINK_EVIDENCES, f"{field}.evidence",
            default="unknown" if merged["mode"] == "unverified" else "manual",
        )
        merged["confirmation"] = clean_enum(
            raw.get("confirmation"), CONFIRMATION_STATES, f"{field}.confirmation",
            default="unknown" if merged["mode"] == "unverified" else "manual",
        )
        merged["source"] = clean_str(raw.get("source"), f"{field}.source", max_len=120) or "手动登记"
        merged["at"] = parse_timestamp(raw.get("at"), f"{field}.at")
        merged["observedAt"] = parse_timestamp(raw.get("observedAt"), f"{field}.observedAt")
        if "ttlSeconds" in raw and raw["ttlSeconds"] is not None:
            ttl = clean_int(raw["ttlSeconds"], f"{field}.ttlSeconds", minimum=RELATION_MIN_TTL_SECONDS)
            if ttl > RELATION_MAX_TTL_SECONDS:
                raise APIError(
                    422,
                    f"{field}.ttlSeconds 不能超过 {RELATION_MAX_TTL_SECONDS}",
                    code="validation_error",
                    details={"field": f"{field}.ttlSeconds"},
                )
            merged["ttlSeconds"] = ttl
        else:
            merged["ttlSeconds"] = None
        merged["note"] = clean_str(raw.get("note"), f"{field}.note", max_len=400)
    else:
        if "purpose" in raw:
            merged["purpose"] = clean_str(raw["purpose"], f"{field}.purpose", required=True, max_len=120)
        if "targetCategory" in raw:
            merged["targetCategory"] = clean_enum(raw["targetCategory"], TARGET_CATEGORIES, f"{field}.targetCategory")
        if "mode" in raw:
            merged["mode"] = clean_enum(raw["mode"], NETWORK_MODES, f"{field}.mode")
        if "proxyProtocol" in raw:
            if raw["proxyProtocol"] is None:
                merged["proxyProtocol"] = None
            else:
                merged["proxyProtocol"] = clean_enum(raw["proxyProtocol"], PROXY_PROTOCOLS, f"{field}.proxyProtocol")
        if "nextHopDeviceId" in raw:
            merged["nextHopDeviceId"] = clean_id(raw["nextHopDeviceId"], f"{field}.nextHopDeviceId", required=False)
        if "nextHopAddress" in raw:
            merged["nextHopAddress"] = clean_str(raw["nextHopAddress"], f"{field}.nextHopAddress", max_len=128)
        if "upstreamDeviceId" in raw:
            merged["upstreamDeviceId"] = clean_id(raw["upstreamDeviceId"], f"{field}.upstreamDeviceId", required=False)
        if "accessPointDeviceId" in raw:
            merged["accessPointDeviceId"] = clean_id(raw["accessPointDeviceId"], f"{field}.accessPointDeviceId", required=False)
        if "proxyEndpoint" in raw:
            merged["proxyEndpoint"] = clean_str(raw["proxyEndpoint"], f"{field}.proxyEndpoint", max_len=240)
        if "destination" in raw:
            merged["destination"] = clean_str(raw["destination"], f"{field}.destination", max_len=240)
        if "configuredState" in raw:
            merged["configuredState"] = clean_enum(raw["configuredState"], CONFIGURED_STATES, f"{field}.configuredState")
        if "observedState" in raw:
            merged["observedState"] = clean_enum(raw["observedState"], OBSERVED_STATES, f"{field}.observedState")
        if "evidence" in raw:
            merged["evidence"] = clean_enum(raw["evidence"], LINK_EVIDENCES, f"{field}.evidence")
        if "confirmation" in raw:
            merged["confirmation"] = clean_enum(raw["confirmation"], CONFIRMATION_STATES, f"{field}.confirmation")
        if "source" in raw:
            merged["source"] = clean_str(raw["source"], f"{field}.source", max_len=120) or "手动登记"
        if "at" in raw:
            merged["at"] = parse_timestamp(raw["at"], f"{field}.at")
        if "observedAt" in raw:
            merged["observedAt"] = parse_timestamp(raw["observedAt"], f"{field}.observedAt")
        if "ttlSeconds" in raw:
            if raw["ttlSeconds"] is None:
                merged["ttlSeconds"] = None
            else:
                ttl = clean_int(raw["ttlSeconds"], f"{field}.ttlSeconds", minimum=RELATION_MIN_TTL_SECONDS)
                if ttl > RELATION_MAX_TTL_SECONDS:
                    raise APIError(
                        422,
                        f"{field}.ttlSeconds 不能超过 {RELATION_MAX_TTL_SECONDS}",
                        code="validation_error",
                        details={"field": f"{field}.ttlSeconds"},
                    )
                merged["ttlSeconds"] = ttl
        if "note" in raw:
            merged["note"] = clean_str(raw["note"], f"{field}.note", max_len=400)

    # 禁止自环引用（设备自身的下一跳、上游或接入点不能指向自身）
    for key in ("nextHopDeviceId", "upstreamDeviceId", "accessPointDeviceId"):
        if merged.get(key) == device_id:
            raise APIError(
                422,
                f"{field}.{key} 不能指向设备自身（{device_id}）",
                code="self_loop_relation",
                details={"field": f"{field}.{key}"},
            )

    # 语义保护：未核实模式不允许伪装为已观测或已确认
    if merged.get("mode") == "unverified":
        if merged.get("observedState") == "observed" or merged.get("evidence") == "observed":
            raise APIError(
                422,
                f"{field} 为未核实（unverified）模式时，不能标记为已观测（observed）",
                code="unverified_cannot_be_observed",
                details={"field": f"{field}.observedState"},
            )

    # 语义保护：严格隔离配置/手工与实际观测。
    # 手工录入（evidence!='observed'）即使填写了 observedAt，也绝不允许自动升为 observedState='observed'。
    if merged.get("observedState") == "observed":
        if merged.get("evidence") != "observed":
            raise APIError(
                422,
                f"{field} 证据类型为 {merged.get('evidence')}，手工/配置记录即使填写观测时间也不能标为 observed",
                code="manual_cannot_be_observed",
                details={"field": f"{field}.evidence"},
            )
        if not merged.get("observedAt"):
            raise APIError(
                422,
                f"{field}.observedState='observed' 必须提供独立的 observedAt 观测时间",
                code="missing_observation_evidence",
                details={"field": f"{field}.observedAt"},
            )
        if not is_traceable_source(merged.get("source")):
            raise APIError(
                422,
                f"{field}.observedState='observed' 必须提供可追溯的观测来源（不得为空或泛化的「手动登记」）",
                code="untraceable_observation_source",
                details={"field": f"{field}.source"},
            )
        if merged.get("confirmation") in ("pending", "unknown"):
            raise APIError(
                422,
                f"{field} 处于待核实/未知状态（confirmation={merged.get('confirmation')}），不能标为 observed",
                code="unconfirmed_cannot_be_observed",
                details={"field": f"{field}.confirmation"},
            )

    # 拒绝明显超前的观测时间（> 5 分钟）
    if merged.get("observedAt"):
        obs_dt = parse_iso_dt(merged["observedAt"])
        now_dt = parse_iso_dt(utc_now_iso())
        if obs_dt is not None and now_dt is not None and (obs_dt - now_dt).total_seconds() > DISCOVERY_FUTURE_SKEW_SECONDS:
            raise APIError(
                422,
                f"{field}.observedAt 超过当前时间 5 分钟以上，拒绝作为有效观测时间",
                code="future_observation_time",
                details={"field": f"{field}.observedAt"},
            )

    return merged


def suggest_roles_for_device(device: dict[str, Any]) -> list[dict[str, Any]]:
    """仅提供未确认的参考提示，绝不自动写入或将名字含 mint / 网关当成已确认职责。"""
    suggestions: list[dict[str, Any]] = []
    existing_roles = {
        r.get("role")
        for r in (device.get("networkRoles") or [])
        if isinstance(r, dict)
    }
    name = str(device.get("name") or "").lower()
    kind = str(device.get("kind") or "").lower()

    def add(role: str, reason: str) -> None:
        if role not in existing_roles:
            suggestions.append({
                "role": role,
                "label": NETWORK_ROLE_LABELS.get(role, role),
                "autoConfirmed": False,
                "confirmation": "pending",
                "reason": reason,
            })

    if "主路由" in name or "路由器" in kind or "router" in kind:
        add("main_router", "名称或类型似主路由（未自动确认，请人工核实）")
    if "mint" in name or "旁路由" in name or "代理" in name:
        add("proxy_node", "名称含 mint / 旁路由 / 代理（未自动确认，请人工核实）")
    if "交换机" in kind or "switch" in kind:
        add("switch", "设备类型似交换机（未自动确认，请人工核实）")
    if "接入点" in kind or "ap" in name.split():
        add("ap", "名称或类型似无线接入点（未自动确认，请人工核实）")
    return suggestions


_WIRED_RE = re.compile(r"有线|以太网|网线|ethernet|wired|\b(?:eth|enp|eno|ens|lan)\d*", re.IGNORECASE)
_WIFI_RE = re.compile(r"wi-?fi|无线|2\.4g|5g|6g|\b(?:wlan|wlo|wlp)\d*", re.IGNORECASE)
_IFACE_RE = re.compile(r"\b(?:eth|enp|eno|ens|en|wlan|wlo|wlp|wg|et|utun|br|bond)\d+[a-z0-9_.-]*\b", re.IGNORECASE)


def _extract_medium_and_ifaces(text: str | None) -> tuple[str | None, set[str]]:
    raw = str(text or "")
    has_wired = bool(_WIRED_RE.search(raw))
    has_wifi = bool(_WIFI_RE.search(raw))
    if has_wired and has_wifi:
        medium: str | None = "dual"
    elif has_wifi:
        medium = "wifi"
    elif has_wired:
        medium = "wired"
    else:
        medium = None
    ifaces = {m.group(0).lower() for m in _IFACE_RE.finditer(raw)}
    return medium, ifaces


def _evaluate_link_freshness(link: dict[str, Any], ref_now: datetime) -> tuple[str, bool]:
    ev = link.get("evidence") or "unknown"
    dt = parse_iso_dt(link.get("at"))
    if dt is None:
        return "unknown", False
    age = (ref_now - dt).total_seconds()
    if age < -DISCOVERY_FUTURE_SKEW_SECONDS:
        return "anomaly", False
    ttl = default_ttl_for_evidence(ev)
    if age > ttl:
        return "stale", True
    return "fresh", False


def _peer_access_role(peer: dict[str, Any]) -> tuple[str | None, bool]:
    roles = [r for r in (peer.get("networkRoles") or []) if isinstance(r, dict)]
    confirmed = {r.get("role") for r in roles if r.get("confirmation") in ("confirmed", "manual")}
    all_roles = {r.get("role") for r in roles}
    kind = str(peer.get("kind") or "")
    if "ap" in confirmed:
        return "ap", True
    if "switch" in confirmed:
        return "switch", True
    if "ap" in all_roles or kind in ("无线接入点", "AP"):
        return "ap", False
    if "switch" in all_roles or kind in ("交换机", "Switch"):
        return "switch", False
    return None, False


def _find_access_point_from_links(
    device_id: str,
    devices_by_id: dict[str, dict[str, Any]],
    links: list[dict[str, Any]],
    *,
    now_dt: datetime | None = None,
) -> dict[str, Any] | None:
    """从已有接入关系 links 中评估已知 AP 或交换机候选。

    规则：
    - 区分上下游方向：标准接入为 from=AP/交换机 -> to=设备；核心/交换/AP 设备自身绝不把下游节点当作上游接入点。
    - 对照 device.connection、link.label 的介质/接口与 link.evidence / link.at 时效。
    - 当多个候选在方向、接口、介质与新鲜度上并列冲突时，绝不按输入顺序猜唯一路线，保留候选与原因并标为待核实。
    - AP 与交换机均仅表示物理接入层，isTrafficExit 恒为 False。
    """
    ref_now = now_dt or parse_iso_dt(utc_now_iso())
    assert ref_now is not None
    origin = devices_by_id.get(device_id) or {}
    origin_roles = {r.get("role") for r in (origin.get("networkRoles") or []) if isinstance(r, dict)}
    origin_kind = str(origin.get("kind") or "")
    origin_is_infra = bool(origin_roles & {"main_router", "switch", "ap"}) or origin_kind in ("路由器", "交换机", "无线接入点", "AP")
    dev_medium, dev_ifaces = _extract_medium_and_ifaces(origin.get("connection"))

    by_peer: dict[str, tuple[tuple[int, int, int, int, int], dict[str, Any]]] = {}
    for link in links:
        src = link.get("from")
        dst = link.get("to")
        if dst == device_id and src in devices_by_id:
            peer = devices_by_id[src]
            direction = "upstream"
        elif src == device_id and dst in devices_by_id:
            if origin_is_infra:
                continue
            peer = devices_by_id[dst]
            direction = "reverse"
        else:
            continue

        access_role, role_confirmed = _peer_access_role(peer)
        if not access_role:
            continue

        link_label = str(link.get("label") or "")
        link_iface_text = f"{link_label} {link.get('interface') or ''}"
        link_medium, link_ifaces = _extract_medium_and_ifaces(link_iface_text)
        if link_medium is None:
            link_medium = "wifi" if access_role == "ap" else "wired"

        iface_match = bool(dev_ifaces and link_ifaces and (dev_ifaces & link_ifaces))
        if iface_match or (dev_medium in ("wired", "wifi") and link_medium == dev_medium):
            medium_match = "exact"
        elif dev_medium in ("wired", "wifi") and link_medium in ("wired", "wifi") and link_medium != dev_medium:
            medium_match = "conflict"
        else:
            medium_match = "neutral"

        ev = link.get("evidence") or "unknown"
        freshness, link_stale = _evaluate_link_freshness(link, ref_now)
        is_fresh_observed = ev == "observed" and freshness == "fresh"
        is_fresh_cfg = ev in ("configured", "manual") and not link_stale and freshness != "anomaly"

        dir_rank = 2 if direction == "upstream" else 1
        iface_rank = 2 if iface_match else 1
        medium_rank = 2 if medium_match == "exact" else (0 if medium_match == "conflict" else 1)
        fresh_rank = 3 if is_fresh_observed else (2 if is_fresh_cfg else (1 if (not link_stale and freshness != "anomaly") else 0))
        rank = (dir_rank, iface_rank, medium_rank, fresh_rank, 1 if role_confirmed else 0)

        cand = {
            "deviceId": peer["id"],
            "name": peer.get("name") or peer["id"],
            "accessRole": access_role,
            "roleConfirmed": role_confirmed,
            "evidence": ev,
            "freshness": freshness,
            "stale": link_stale,
            "source": link.get("source"),
            "at": link.get("at"),
            "label": link_label,
            "direction": direction,
            "medium": link_medium,
            "mediumMatch": medium_match,
            "interfaceMatch": iface_match,
            "isTrafficExit": False,
        }
        prev = by_peer.get(peer["id"])
        if prev is None or rank > prev[0]:
            by_peer[peer["id"]] = (rank, cand)

    if not by_peer:
        return None

    ranked = list(by_peer.values())
    if any(c["direction"] == "upstream" for _, c in ranked):
        ranked = [(r, c) for r, c in ranked if c["direction"] == "upstream"]

    best_key = max((r[0], r[1], r[2], r[3]) for r, _ in ranked)
    top = [c for r, c in ranked if (r[0], r[1], r[2], r[3]) == best_key]

    if len(top) == 1:
        winner = dict(top[0])
        winner["ambiguous"] = False
        winner["candidates"] = []
        winner["ambiguityReason"] = None
        return winner

    top_sorted = sorted(top, key=lambda c: c["deviceId"])
    roles_present = {c["accessRole"] for c in top_sorted}
    if "ap" in roles_present and "switch" in roles_present:
        reason = "同时存在同等可信的有线交换机与无线 AP 接入候选，缺少显式接入点或接口区分"
    elif roles_present == {"ap"}:
        reason = "同时存在多个同等可信的无线 AP 候选，缺少显式接入点区分"
    else:
        reason = "同时存在多个同等可信的接入层候选，缺少显式接入点或接口区分"

    return {
        "ambiguous": True,
        "deviceId": None,
        "name": f"接入点待核实（{len(top_sorted)} 个候选）",
        "accessRole": "ambiguous",
        "evidence": "unknown",
        "freshness": "unknown",
        "stale": False,
        "source": None,
        "at": None,
        "label": "",
        "direction": top_sorted[0]["direction"],
        "mediumMatch": "neutral",
        "interfaceMatch": False,
        "isTrafficExit": False,
        "candidates": top_sorted,
        "ambiguityReason": reason,
    }


_ADDR_SPLIT_RE = re.compile(r"[\s,;，；]+")
DEFAULT_GATEWAY_CONFLICT_CATEGORIES = frozenset({"default", "internet"})
DEFAULT_DNS_CONFLICT_CATEGORIES = frozenset({"default", "dns", "internet"})


def _parse_canonical_ip(raw_token: Any) -> str | None:
    """将单个 IP/CIDR/带方括号或端口/带 zone ID 的字符串规范化为标准 IPv4/IPv6 字符串；非 IP 返回 None。"""
    if not isinstance(raw_token, str):
        return None
    tok = raw_token.strip()
    if not tok:
        return None
    # 处理 [ipv6]:port 或 [ipv6]
    if tok.startswith("["):
        end_idx = tok.find("]")
        if end_idx > 1:
            tok = tok[1:end_idx]
    # 去掉 CIDR 前缀（如 192.0.2.60/24 或 fd00::60/64）
    if "/" in tok:
        tok = tok.split("/", 1)[0]
    # 去掉 IPv6 zone ID（如 fe80::1%en0）
    if "%" in tok:
        tok = tok.split("%", 1)[0]
    # 处理 IPv4:port（恰好一个冒号且右侧为纯数字）
    if tok.count(":") == 1:
        host_part, port_part = tok.rsplit(":", 1)
        if port_part.isdigit():
            tok = host_part
    try:
        ip_obj = ipaddress.ip_address(tok)
    except ValueError:
        return None
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return str(ip_obj.ipv4_mapped)
    return str(ip_obj)


def _extract_canonical_ips(value: Any) -> set[str]:
    """从单值或多值地址字段（逗号/分号/空白分隔）中提取规范化 IP 集合。"""
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set)):
        out: set[str] = set()
        for item in value:
            out.update(_extract_canonical_ips(item))
        return out
    if not isinstance(value, str):
        return set()
    out = set()
    for part in _ADDR_SPLIT_RE.split(value.strip()):
        ip_str = _parse_canonical_ip(part)
        if ip_str is not None:
            out.add(ip_str)
    return out


def _collect_device_canonical_ips(dev: dict[str, Any] | None) -> tuple[set[str], list[str]]:
    """汇总设备的规范化 IP 集合（合并 addresses 与 addressRecords），同时返回原始地址列表。"""
    if not isinstance(dev, dict):
        return set(), []
    raw_addrs: list[str] = []
    seen_raw: set[str] = set()
    for a in (dev.get("addresses") or []):
        if isinstance(a, str) and a.strip() and a.strip() not in seen_raw:
            seen_raw.add(a.strip())
            raw_addrs.append(a.strip())
    for rec in (dev.get("addressRecords") or []):
        if isinstance(rec, dict):
            a = rec.get("address")
            if isinstance(a, str) and a.strip() and a.strip() not in seen_raw:
                seen_raw.add(a.strip())
                raw_addrs.append(a.strip())
    return _extract_canonical_ips(raw_addrs), raw_addrs


def detect_device_relation_conflicts(
    device: dict[str, Any],
    relations: list[dict[str, Any]],
    devices_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """检测单个设备上的网络关系冲突（不自动覆盖或合并）。"""
    conflicts: list[dict[str, Any]] = []
    device_id = device["id"]

    # 1. 同用途 + 同目标类别存在多条不同模式或不同下一跳的记录
    by_slot: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for rel in relations:
        key = ((rel.get("purpose") or "").strip().lower(), rel.get("targetCategory") or "default")
        by_slot.setdefault(key, []).append(rel)

    for (purpose_norm, category), group in by_slot.items():
        if len(group) < 2:
            continue
        signatures = {
            (r.get("mode"), r.get("proxyProtocol"), r.get("nextHopDeviceId"), r.get("nextHopAddress"), r.get("upstreamDeviceId"))
            for r in group
        }
        if len(signatures) > 1:
            mode_summary = " vs ".join(
                f"{NETWORK_MODE_LABELS.get(r.get('mode') or '', r.get('mode') or '')}"
                f"{('[' + r['proxyProtocol'] + ']') if r.get('proxyProtocol') else ''}"
                f"→{r.get('nextHopDeviceId') or r.get('nextHopAddress') or '未指定'}"
                for r in group
            )
            conflicts.append({
                "type": "relation_mode_conflict",
                "deviceId": device_id,
                "purpose": group[0].get("purpose"),
                "targetCategory": category,
                "relationIds": [r.get("id") for r in group],
                "message": f"用途「{group[0].get('purpose')}」（同一目标类别 {category}）存在多条不一致记录（{mode_summary}），未自动覆盖，请核实",
            })

    # 2. 悬空引用（例如下一跳/上游/AP 设备被删除）
    for rel in relations:
        if rel.get("danglingReason"):
            conflicts.append({
                "type": "dangling_relation_target",
                "deviceId": device_id,
                "relationId": rel.get("id"),
                "reason": rel["danglingReason"],
                "message": f"关系「{rel.get('purpose')}」关联的设备已变更或删除（{rel['danglingReason']}），请重新核对",
            })

    # 3. 与设备默认网关 / DNS 字段的显式不一致提示（只提示冲突，不自动改任一方）
    #    仅对默认/通用出口类别（default / internet）检查默认网关冲突，对 app/overseas/domestic/lan/overlay/other 等特定用途不误报；
    #    使用规范化 IPv4/IPv6 集合求交，兼容双栈、CIDR、IPv6 缩写/大小写、多地址与 addressRecords。
    dev_gateway = (device.get("gateway") or "").strip()
    dev_gateway_ips = _extract_canonical_ips(dev_gateway)
    if dev_gateway_ips:
        for rel in relations:
            cat = rel.get("targetCategory") or "default"
            if (
                rel.get("mode") in ("gateway_mint", "router_direct")
                and rel.get("nextHopDeviceId")
                and cat in DEFAULT_GATEWAY_CONFLICT_CATEGORIES
            ):
                nh_dev = devices_by_id.get(rel["nextHopDeviceId"])
                nh_ips, nh_raw = _collect_device_canonical_ips(nh_dev)
                if nh_dev and nh_ips and not (dev_gateway_ips & nh_ips):
                    conflicts.append({
                        "type": "gateway_field_mismatch",
                        "deviceId": device_id,
                        "relationId": rel.get("id"),
                        "deviceGateway": dev_gateway,
                        "nextHopDeviceId": rel["nextHopDeviceId"],
                        "nextHopAddresses": nh_raw,
                        "message": f"设备默认网关字段（{dev_gateway}）与关系「{rel.get('purpose')}」指向的节点（{nh_dev.get('name')}）地址不一致",
                    })

    dev_dns = (device.get("dns") or "").strip()
    dev_dns_ips = _extract_canonical_ips(dev_dns)
    if dev_dns_ips:
        for rel in relations:
            cat = rel.get("targetCategory") or "default"
            if (
                rel.get("mode") == "dns_only"
                and rel.get("nextHopDeviceId")
                and cat in DEFAULT_DNS_CONFLICT_CATEGORIES
            ):
                nh_dev = devices_by_id.get(rel["nextHopDeviceId"])
                nh_ips, nh_raw = _collect_device_canonical_ips(nh_dev)
                if nh_dev and nh_ips and not (dev_dns_ips & nh_ips):
                    conflicts.append({
                        "type": "dns_field_mismatch",
                        "deviceId": device_id,
                        "relationId": rel.get("id"),
                        "deviceDns": dev_dns,
                        "nextHopDeviceId": rel["nextHopDeviceId"],
                        "nextHopAddresses": nh_raw,
                        "message": f"设备 DNS 字段（{dev_dns}）与仅 DNS 关系「{rel.get('purpose')}」指向的节点（{nh_dev.get('name')}）地址不一致",
                    })

    return conflicts


def _edge_line_style(evidence: str, state: str, confirmed: bool) -> str:
    """只有已观测且新鲜且已确认且无冲突的边才画 solid 实线。"""
    if not confirmed or state in ("unknown", "untested", "stale", "conflict", "failed"):
        return "dotted" if state in ("unknown", "untested", "conflict") else "dashed"
    if evidence == "observed":
        return "solid"
    if evidence in ("configured", "manual"):
        return "dashed"
    return "dotted"


def reconstruct_relation_path(
    relation: dict[str, Any],
    devices_by_id: dict[str, dict[str, Any]],
    links: list[dict[str, Any]],
    *,
    now_dt: datetime | None = None,
    has_conflict: bool = False,
) -> dict[str, Any]:
    """按证据重建单条网络关系路径：
    设备 → 接入点（已知才显示）→ 实际下一跳 → 主路由或 mint（仅已确认/有记录时）→ 目的

    原则：
    - 绝不凭空补不存在证据的跳点。
    - 接入点 AP / 交换机标记 isTrafficExit=False，不等同流量出口。
    - 默认网关指向 mint 但上游未确认时，只显示已配置下一跳（或未确认提示），不画实线。
    - dns_only 关系标记 provesProxyTraffic=False。
    """
    device_id = relation["deviceId"]
    origin = devices_by_id.get(device_id, {"id": device_id, "name": device_id})
    mode = relation.get("mode") or "unverified"
    evidence = relation.get("evidence") or "unknown"
    proxy_protocol = relation.get("proxyProtocol")
    is_trusted_observed, freshness, stale, eff_observed, downgrade_reason = evaluate_observation_trust(
        relation, now_dt=now_dt
    )
    dangling = bool(relation.get("danglingReason"))

    flags: list[str] = []
    if mode == "dns_only":
        flags.append("dns_only")
    if mode == "unverified":
        flags.append("unverified")
    if stale:
        flags.append("stale")
    if downgrade_reason and downgrade_reason not in ("stale_observation", "unverified_mode", "dangling_target"):
        flags.append("evidence_downgraded")
        flags.append(downgrade_reason)
    if freshness == "anomaly":
        flags.append("time_anomaly")
    if has_conflict or dangling:
        flags.append("conflict")
    if dangling:
        flags.append("dangling_target")
    if eff_observed == "untested":
        flags.append("untested")
    if mode in PROXY_TRAFFIC_MODES and not is_trusted_observed:
        flags.append("configured_only_traffic")

    # 决定整条路径的综合状态（绝不强行提升证据等级）
    if has_conflict or dangling:
        status = "conflict"
    elif eff_observed == "failed":
        status = "failed"
    elif stale:
        status = "stale"
    elif freshness == "anomaly":
        status = "unknown"
    elif mode == "unverified":
        status = "unknown"
    elif is_trusted_observed:
        status = "observed"
    elif relation.get("configuredState") == "configured" and eff_observed == "untested":
        status = "untested"
    elif relation.get("configuredState") == "configured":
        status = "configured"
    elif evidence == "manual":
        status = "manual"
    else:
        status = "unknown"

    hops: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    # 1. 起点设备
    hops.append({
        "kind": "device",
        "deviceId": device_id,
        "label": origin.get("name") or device_id,
        "evidence": evidence,
        "state": "conflict" if (has_conflict or dangling) else ("stale" if stale else ("ok" if eff_observed == "observed" else "unknown")),
        "source": relation.get("source"),
        "at": relation.get("observedAt") or relation.get("at"),
        "isTrafficExit": False,
        "confirmed": relation.get("confirmation") in ("confirmed", "manual"),
    })

    # 2. 接入点（已知才显示；AP / 交换机不等同流量出口；多候选冲突时不猜测、标待核实）
    ref_now = now_dt or parse_iso_dt(utc_now_iso())
    assert ref_now is not None
    ap_info: dict[str, Any] | None = None
    ap_candidates: list[dict[str, Any]] = []
    ap_ambiguity_reason: str | None = None
    explicit_ap_id = relation.get("accessPointDeviceId")
    if explicit_ap_id and explicit_ap_id in devices_by_id:
        ap_dev = devices_by_id[explicit_ap_id]
        ap_role, _ = _peer_access_role(ap_dev)
        matched_link = next(
            (l for l in links if l.get("from") == explicit_ap_id and l.get("to") == device_id),
            next((l for l in links if l.get("from") == device_id and l.get("to") == explicit_ap_id), None),
        )
        if matched_link is not None:
            m_ev = matched_link.get("evidence") or "unknown"
            _, m_stale = _evaluate_link_freshness(matched_link, ref_now)
            ap_ev = "observed" if (m_ev == "observed" and not m_stale) else (evidence if evidence in ("configured", "manual") else m_ev)
            ap_stale = m_stale if m_ev == "observed" else False
            ap_at = matched_link.get("at") or relation.get("at")
            ap_src = matched_link.get("source") or relation.get("source")
            ap_lbl = matched_link.get("label") or "显式指定接入点"
        else:
            ap_ev = "observed" if is_trusted_observed else (evidence if evidence in ("configured", "manual") else "unknown")
            ap_stale = stale
            ap_at = relation.get("observedAt") or relation.get("at")
            ap_src = relation.get("source")
            ap_lbl = "显式指定接入点"
        ap_info = {
            "ambiguous": False,
            "deviceId": explicit_ap_id,
            "name": ap_dev.get("name") or explicit_ap_id,
            "accessRole": ap_role or "access_point",
            "evidence": ap_ev,
            "stale": ap_stale,
            "source": ap_src,
            "at": ap_at,
            "label": ap_lbl,
            "direction": "explicit",
            "mediumMatch": "exact",
            "isTrafficExit": False,
            "candidates": [],
            "ambiguityReason": None,
        }
    elif explicit_ap_id:
        ap_info = {
            "ambiguous": False,
            "deviceId": None,
            "name": relation.get("accessPointLabel") or f"已删除接入点 ({explicit_ap_id})",
            "accessRole": "missing",
            "evidence": "unknown",
            "stale": False,
            "source": relation.get("source"),
            "at": relation.get("at"),
            "label": "接入点已缺失",
            "direction": "explicit",
            "mediumMatch": "neutral",
            "isTrafficExit": False,
            "candidates": [],
            "ambiguityReason": None,
        }
    else:
        ap_info = _find_access_point_from_links(device_id, devices_by_id, links, now_dt=ref_now)

    if ap_info is not None:
        flags.append("ap_is_not_exit")
        if ap_info.get("ambiguous"):
            flags.append("access_point_ambiguous")
            ap_candidates = list(ap_info.get("candidates") or [])
            ap_ambiguity_reason = ap_info.get("ambiguityReason")
            cand_names = " / ".join(c["name"] for c in ap_candidates)
            hops.append({
                "kind": "access_point",
                "deviceId": None,
                "label": ap_info["name"],
                "detail": f"接入层待核实（不等同流量出口） · 候选：{cand_names} · {ap_ambiguity_reason}",
                "evidence": "unknown",
                "state": "unknown",
                "source": None,
                "at": None,
                "isTrafficExit": False,
                "confirmed": False,
                "candidates": ap_candidates,
                "ambiguityReason": ap_ambiguity_reason,
            })
            prev_idx = len(hops) - 2
            cur_idx = len(hops) - 1
            edges.append({
                "from": prev_idx,
                "to": cur_idx,
                "style": "dotted",
                "evidence": "unknown",
                "state": "unknown",
                "label": "接入待核实",
                "confirmed": False,
            })
        else:
            ap_link_stale = bool(ap_info.get("stale"))
            ap_unconfirmed = ap_info.get("direction") == "reverse" or ap_info.get("mediumMatch") == "conflict"
            if ap_link_stale:
                flags.append("access_point_stale")
            if ap_unconfirmed:
                flags.append("access_point_unconfirmed")
            ap_is_stale = stale or ap_link_stale
            ap_ev = ap_info["evidence"]
            if ap_info["deviceId"] is None or ap_unconfirmed:
                ap_state = "unknown"
                ap_confirmed = False
                ap_edge_ev = "unknown"
                ap_edge_style = "dotted"
                ap_edge_label = "接入待核实" if ap_unconfirmed else "接入缺失"
            elif ap_is_stale:
                ap_state = "stale"
                ap_confirmed = False
                ap_edge_ev = ap_ev
                ap_edge_style = "dashed"
                ap_edge_label = "接入（已过期）"
            elif ap_ev == "observed":
                ap_state = "ok"
                ap_confirmed = True
                ap_edge_ev = "observed"
                ap_edge_style = "solid"
                ap_edge_label = "接入"
            elif ap_ev in ("configured", "manual"):
                ap_state = "configured"
                ap_confirmed = True
                ap_edge_ev = ap_ev
                ap_edge_style = "dashed"
                ap_edge_label = "已配置接入"
            else:
                ap_state = "unknown"
                ap_confirmed = False
                ap_edge_ev = "unknown"
                ap_edge_style = "dotted"
                ap_edge_label = "接入"
            role_tag = "交换机接入层" if ap_info.get("accessRole") == "switch" else "接入层"
            detail_tail = f" · {ap_info['label']}" if ap_info.get("label") else ""
            if ap_unconfirmed:
                detail_tail += " · 方向或介质待核实"
            hops.append({
                "kind": "access_point",
                "deviceId": ap_info["deviceId"],
                "label": ap_info["name"],
                "detail": f"{role_tag}（不等同流量出口）{detail_tail}",
                "evidence": ap_edge_ev,
                "state": ap_state,
                "source": ap_info["source"],
                "at": ap_info["at"],
                "isTrafficExit": False,
                "confirmed": ap_confirmed,
            })
            prev_idx = len(hops) - 2
            cur_idx = len(hops) - 1
            edges.append({
                "from": prev_idx,
                "to": cur_idx,
                "style": ap_edge_style,
                "evidence": ap_edge_ev,
                "state": ap_state,
                "label": ap_edge_label,
                "confirmed": ap_confirmed,
            })

    # 3. 实际下一跳（仅在存在证据或记录时显示；unverified 不编造跳点）
    nh_id = relation.get("nextHopDeviceId")
    nh_addr = relation.get("nextHopAddress")
    nh_label_snap = relation.get("nextHopLabel")
    proxy_ep = relation.get("proxyEndpoint")
    upstream_confirmed = False
    has_observed_proxy_hop = False

    if mode == "unverified":
        hops.append({
            "kind": "unknown_next_hop",
            "deviceId": None,
            "label": "下一跳未核实",
            "detail": "无可靠配置或观测记录",
            "evidence": "unknown",
            "state": "unknown",
            "source": relation.get("source"),
            "at": relation.get("at"),
            "isTrafficExit": False,
            "confirmed": False,
        })
        prev_idx = len(hops) - 2
        cur_idx = len(hops) - 1
        edges.append({
            "from": prev_idx,
            "to": cur_idx,
            "style": "dotted",
            "evidence": "unknown",
            "state": "unknown",
            "label": "未核实",
            "confirmed": False,
        })
    elif nh_id or nh_addr or proxy_ep or nh_label_snap:
        if nh_id and nh_id in devices_by_id:
            nh_dev = devices_by_id[nh_id]
            nh_name = nh_dev.get("name") or nh_id
            nh_dev_id: str | None = nh_id
        elif nh_id:
            nh_name = nh_label_snap or f"已缺失节点 ({nh_id})"
            nh_dev_id = None
        else:
            nh_name = nh_label_snap or proxy_ep or nh_addr or "未命名下一跳"
            nh_dev_id = None

        hop_kind = (
            "dns_resolver" if mode == "dns_only" else
            "proxy_entry" if mode in ("explicit_proxy", "pac_rule") else
            "tunnel_peer" if mode == "device_tunnel" else
            "gateway" if mode in ("gateway_mint", "router_direct") else
            "peer"
        )
        detail_parts: list[str] = [NETWORK_MODE_LABELS.get(mode, mode)]
        if proxy_protocol and proxy_protocol != "unknown":
            detail_parts.append(PROXY_PROTOCOL_LABELS.get(proxy_protocol, proxy_protocol))
        if proxy_ep and proxy_ep not in nh_name:
            detail_parts.append(proxy_ep)
        elif nh_addr and nh_addr not in nh_name:
            detail_parts.append(nh_addr)
        nh_target_missing = nh_id is not None and nh_dev_id is None
        nh_is_observed_proxy = (
            mode in PROXY_TRAFFIC_MODES
            and is_trusted_observed
            and not has_conflict
            and not dangling
            and not stale
            and not nh_target_missing
        )
        if nh_is_observed_proxy:
            has_observed_proxy_hop = True

        if mode == "dns_only":
            detail_parts.append("仅 DNS，不代表业务流量走代理")
        elif has_conflict or dangling:
            detail_parts.append("存在冲突，保留原始观测，生效结论待核实")
        elif mode == "gateway_mint" and not is_trusted_observed:
            detail_parts.append("仅已配置下一跳，未证实全部流量已代理")

        nh_state = (
            "conflict" if (has_conflict or dangling or nh_target_missing) else
            "failed" if eff_observed == "failed" else
            "stale" if stale else
            "ok" if is_trusted_observed else
            "untested" if eff_observed == "untested" else
            "unknown"
        )
        nh_confirmed = (
            not has_conflict
            and not dangling
            and not nh_target_missing
            and relation.get("confirmation") in ("confirmed", "manual")
        )
        edge_ev = "observed" if is_trusted_observed else (evidence if evidence in ("configured", "manual") else "unknown")
        hops.append({
            "kind": hop_kind,
            "deviceId": nh_dev_id,
            "label": nh_name,
            "detail": " · ".join(detail_parts),
            "evidence": edge_ev,
            "state": nh_state,
            "source": relation.get("source"),
            "at": relation.get("observedAt") or relation.get("at"),
            "isTrafficExit": mode in ("router_direct", "gateway_mint", "explicit_proxy", "pac_rule", "device_tunnel"),
            "isProxyTraffic": mode in PROXY_TRAFFIC_MODES,
            "isObservedProxy": nh_is_observed_proxy,
            "confirmed": nh_confirmed,
        })
        prev_idx = len(hops) - 2
        cur_idx = len(hops) - 1
        edges.append({
            "from": prev_idx,
            "to": cur_idx,
            "style": _edge_line_style(edge_ev, nh_state, nh_confirmed),
            "evidence": edge_ev,
            "state": nh_state,
            "label": "DNS 查询" if mode == "dns_only" else (
                f"{PROXY_PROTOCOL_LABELS.get(proxy_protocol, proxy_protocol)}" if proxy_protocol and proxy_protocol not in ("unknown", "direct", "dns") and is_trusted_observed
                else ("已配置下一跳" if not is_trusted_observed and edge_ev in ("configured", "manual") else NETWORK_MODE_LABELS.get(mode, mode))
            ),
            "confirmed": nh_confirmed,
        })
    elif mode == "lan_direct":
        # 局域网直连：无强制网关或代理下一跳
        pass
    else:
        hops.append({
            "kind": "unknown_next_hop",
            "deviceId": None,
            "label": "下一跳未登记",
            "detail": f"{NETWORK_MODE_LABELS.get(mode, mode)} · 缺少下一跳节点或地址",
            "evidence": "unknown",
            "state": "unknown",
            "source": relation.get("source"),
            "at": relation.get("at"),
            "isTrafficExit": False,
            "confirmed": False,
        })
        prev_idx = len(hops) - 2
        cur_idx = len(hops) - 1
        edges.append({
            "from": prev_idx,
            "to": cur_idx,
            "style": "dotted",
            "evidence": "unknown",
            "state": "unknown",
            "label": "缺失",
            "confirmed": False,
        })

    # 4. 上游（主路由或 mint）：仅在明确登记 upstreamDeviceId 或 dns_only/lan_direct/router_direct 无需额外上游时处理
    up_id = relation.get("upstreamDeviceId")
    up_label_snap = relation.get("upstreamLabel")
    if up_id or up_label_snap:
        if up_id and up_id in devices_by_id:
            up_dev = devices_by_id[up_id]
            up_name = up_dev.get("name") or up_id
            up_dev_id: str | None = up_id
            up_state = "conflict" if (has_conflict or dangling) else ("stale" if stale else ("ok" if is_trusted_observed else ("untested" if eff_observed == "untested" else "unknown")))
            upstream_confirmed = not stale and not has_conflict and not dangling and relation.get("confirmation") in ("confirmed", "manual")
        else:
            up_name = up_label_snap or f"已缺失上游 ({up_id})"
            up_dev_id = None
            up_state = "conflict"
            upstream_confirmed = False
        hops.append({
            "kind": "upstream",
            "deviceId": up_dev_id,
            "label": up_name,
            "detail": "上游出口" if upstream_confirmed else "上游待核实",
            "evidence": evidence if up_dev_id else "unknown",
            "state": up_state,
            "source": relation.get("source"),
            "at": relation.get("observedAt") or relation.get("at"),
            "isTrafficExit": bool(up_dev_id),
            "confirmed": upstream_confirmed,
        })
        prev_idx = len(hops) - 2
        cur_idx = len(hops) - 1
        edges.append({
            "from": prev_idx,
            "to": cur_idx,
            "style": _edge_line_style(evidence if up_dev_id else "unknown", up_state, upstream_confirmed),
            "evidence": evidence if up_dev_id else "unknown",
            "state": up_state,
            "label": "上游",
            "confirmed": upstream_confirmed,
        })
    elif mode in ("gateway_mint", "explicit_proxy", "pac_rule", "device_tunnel"):
        # 上游未确认：绝不画实线，明确标示 upstream_unconfirmed
        flags.append("upstream_unconfirmed")
        upstream_confirmed = False

    # 5. 目的
    dest_label = relation.get("destination")
    if not dest_label:
        if mode == "dns_only":
            dest_label = "DNS 查询（不代表业务流量）"
        elif mode == "lan_direct":
            dest_label = "局域网目标"
        elif mode == "unverified":
            dest_label = "目的未核实"
        else:
            dest_label = {
                "lan": "局域网目标",
                "domestic": "国内目标",
                "overseas": "代理目标类别",
                "dns": "DNS 查询",
                "overlay": "组网 / 远程目标",
                "app": "指定应用",
                "internet": "互联网目标",
            }.get(relation.get("targetCategory") or "default", "未指定目的")

    # 区分：某段流量已观测进入代理节点（provesProxySegment）vs 全路径已验证经代理（provesProxyTraffic）
    proves_proxy_segment = has_observed_proxy_hop
    proves_proxy_traffic = has_observed_proxy_hop and upstream_confirmed and not has_conflict and not dangling and not stale
    if proves_proxy_segment and not proves_proxy_traffic:
        flags.append("partial_proxy_proof")

    dest_state = (
        "conflict" if (has_conflict or dangling) else
        "unknown" if (mode in ("unverified", "dns_only") or "upstream_unconfirmed" in flags) else
        "failed" if eff_observed == "failed" else
        "stale" if stale else
        "ok" if is_trusted_observed else
        "untested" if eff_observed == "untested" else
        "unknown"
    )
    dest_confirmed = (
        "upstream_unconfirmed" not in flags
        and mode != "unverified"
        and is_trusted_observed
        and not stale
        and not has_conflict
        and not dangling
    )
    hops.append({
        "kind": "destination",
        "deviceId": None,
        "label": dest_label,
        "detail": (
            "仅 DNS 解析路径" if mode == "dns_only" else
            "存在冲突，生效结论待核实" if (has_conflict or dangling) else
            "上游未确认，全路径仅部分可证" if "upstream_unconfirmed" in flags else
            None
        ),
        "evidence": "observed" if dest_confirmed else ("configured" if relation.get("configuredState") == "configured" and mode != "unverified" else "unknown"),
        "state": dest_state,
        "source": relation.get("source"),
        "at": relation.get("observedAt") or relation.get("at"),
        "isTrafficExit": False,
        "confirmed": dest_confirmed,
    })
    prev_idx = len(hops) - 2
    cur_idx = len(hops) - 1
    # 若上游未确认、存在冲突或模式未核实，通往目的的边绝不画实线！
    if "upstream_unconfirmed" in flags or mode == "unverified" or has_conflict or dangling:
        dest_edge_style = "dotted"
    elif mode == "dns_only":
        dest_edge_style = "dashed" if dest_state != "unknown" else "dotted"
    else:
        dest_edge_style = _edge_line_style("observed" if dest_confirmed else "unknown", dest_state, dest_confirmed)
    edges.append({
        "from": prev_idx,
        "to": cur_idx,
        "style": dest_edge_style,
        "evidence": "observed" if dest_confirmed else "unknown",
        "state": dest_state,
        "label": (
            "冲突待核实" if (has_conflict or dangling) else
            "上游未确认" if "upstream_unconfirmed" in flags else
            "仅 DNS" if mode == "dns_only" else
            "目的"
        ),
        "confirmed": dest_confirmed,
    })

    return {
        "id": f"nrpath-{relation['id']}",
        "relationId": relation["id"],
        "deviceId": device_id,
        "purpose": relation.get("purpose"),
        "targetCategory": relation.get("targetCategory") or "default",
        "mode": mode,
        "modeLabel": NETWORK_MODE_LABELS.get(mode, mode),
        "proxyProtocol": proxy_protocol,
        "proxyProtocolLabel": PROXY_PROTOCOL_LABELS.get(proxy_protocol, proxy_protocol) if proxy_protocol else None,
        "status": status,
        "freshness": freshness,
        "stale": stale,
        "downgradeReason": downgrade_reason,
        "configuredState": relation.get("configuredState") or "unknown",
        "observedState": eff_observed,
        "isTrustedObserved": is_trusted_observed,
        "provesProxySegment": proves_proxy_segment,
        "provesProxyTraffic": proves_proxy_traffic,
        "configuredForProxy": mode in PROXY_TRAFFIC_MODES,
        "upstreamConfirmed": upstream_confirmed,
        "flags": flags,
        "accessPointCandidates": ap_candidates,
        "accessPointAmbiguityReason": ap_ambiguity_reason,
        "source": relation.get("source"),
        "at": relation.get("at"),
        "observedAt": relation.get("observedAt"),
        "hops": hops,
        "edges": edges,
    }


def build_network_summary(
    devices: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    paths: list[dict[str, Any]] | None = None,
    *,
    purpose: str | None = None,
) -> dict[str, Any]:
    """生成总览分类汇总。

    关键防误判与去重规则：
    - 同台设备有多条路径/模式时，uniqueDevicesWithRelations 去重计为 1。
    - dns_only 桶仅包含“有 dns_only 记录且没有任何流量代理模式（gateway_mint/explicit_proxy/pac_rule/device_tunnel）”的设备。
    - 没有任何可信记录（无记录，或仅有 unverified / dangling / 全部 stale 且无有效配置）的设备归入 noTrustedRecord。
    - 可按 purpose 过滤视图。
    """
    all_purposes = sorted({
        str(r.get("purpose")).strip()
        for r in relations
        if r.get("purpose") and str(r.get("purpose")).strip()
    })
    active_relations = (
        [r for r in relations if r.get("purpose") == purpose]
        if purpose
        else list(relations)
    )

    device_ids = [d["id"] for d in devices if d.get("id")]
    by_device: dict[str, list[dict[str, Any]]] = {did: [] for did in device_ids}
    for rel in active_relations:
        did = rel.get("deviceId")
        if did in by_device:
            by_device[did].append(rel)

    paths_by_rel = {p["relationId"]: p for p in (paths or []) if p.get("relationId")}

    gateway_ids: list[str] = []
    explicit_pac_ids: list[str] = []
    tunnel_ids: list[str] = []
    direct_ids: list[str] = []
    dns_only_ids: list[str] = []
    dns_related_ids: list[str] = []
    observed_proxy_ids: list[str] = []
    configured_only_proxy_ids: list[str] = []
    unverified_ids: list[str] = []
    no_trusted_ids: list[str] = []
    unique_with_relations: set[str] = set()
    conflict_device_ids: set[str] = set()
    stale_device_ids: set[str] = set()

    for did in device_ids:
        rels = by_device[did]
        if rels:
            unique_with_relations.add(did)

        has_proxy_traffic = False
        has_observed_proxy = False
        has_gateway = False
        has_explicit_or_pac = False
        has_tunnel = False
        has_direct = False
        has_dns = False
        has_unverified = False
        has_trusted = False

        for r in rels:
            mode = r.get("mode") or "unverified"
            p = paths_by_rel.get(r.get("id"))
            is_stale = bool(r.get("stale") or (p and p.get("stale")))
            is_conflict = bool(r.get("danglingReason") or (p and "conflict" in (p.get("flags") or [])))
            is_obs_trusted = bool(
                p.get("isTrustedObserved")
                if p is not None
                else r.get("isTrustedObserved")
            )
            if is_conflict:
                conflict_device_ids.add(did)
            if is_stale:
                stale_device_ids.add(did)

            if mode == "unverified" or r.get("confirmation") in ("pending", "unknown") or r.get("danglingReason"):
                has_unverified = True
            if mode != "unverified" and not r.get("danglingReason") and r.get("confirmation") in ("confirmed", "manual"):
                has_trusted = True
            proves_full_proxy = (
                bool(p.get("provesProxyTraffic"))
                if p is not None
                else (
                    mode in PROXY_TRAFFIC_MODES
                    and is_obs_trusted
                    and not is_stale
                    and not is_conflict
                    and bool(r.get("upstreamDeviceId"))
                    and bool(r.get("nextHopDeviceId") or r.get("nextHopAddress") or r.get("proxyEndpoint"))
                )
            )
            if mode == "gateway_mint":
                has_gateway = True
                has_proxy_traffic = True
                if proves_full_proxy:
                    has_observed_proxy = True
            elif mode in EXPLICIT_OR_PAC_MODES:
                has_explicit_or_pac = True
                has_proxy_traffic = True
                if proves_full_proxy:
                    has_observed_proxy = True
            elif mode == "device_tunnel":
                has_tunnel = True
                has_proxy_traffic = True
                if proves_full_proxy:
                    has_observed_proxy = True
            elif mode in DIRECT_MODES:
                has_direct = True
            elif mode == "dns_only":
                has_dns = True

        if has_gateway:
            gateway_ids.append(did)
        if has_explicit_or_pac:
            explicit_pac_ids.append(did)
        if has_tunnel:
            tunnel_ids.append(did)
        if has_direct:
            direct_ids.append(did)
        if has_dns:
            dns_related_ids.append(did)
        if has_dns and not has_proxy_traffic:
            dns_only_ids.append(did)
        if has_observed_proxy:
            observed_proxy_ids.append(did)
        elif has_proxy_traffic:
            configured_only_proxy_ids.append(did)
        if has_unverified:
            unverified_ids.append(did)
        if not has_trusted:
            no_trusted_ids.append(did)

    # 角色汇总：仅统计已显式登记的职责（confirmed/manual 单独与 pending 分开）
    roles_confirmed: dict[str, list[str]] = {role: [] for role in sorted(NETWORK_ROLES)}
    roles_pending: dict[str, list[str]] = {role: [] for role in sorted(NETWORK_ROLES)}
    for dev in devices:
        did = dev.get("id")
        if not did:
            continue
        for rr in (dev.get("networkRoles") or []):
            role = rr.get("role")
            if role not in roles_confirmed:
                continue
            if rr.get("confirmation") in ("confirmed", "manual"):
                roles_confirmed[role].append(did)
            else:
                roles_pending[role].append(did)

    return {
        "purposeFilter": purpose,
        "purposes": all_purposes,
        "buckets": {
            "gateway": gateway_ids,
            "explicit_or_pac": explicit_pac_ids,
            "device_tunnel": tunnel_ids,
            "direct": direct_ids,
            "dns_only": dns_only_ids,
            "dns_related": dns_related_ids,
            "observed_proxy": observed_proxy_ids,
            "configured_proxy": configured_only_proxy_ids,
            "unverified": unverified_ids,
            "no_trusted": no_trusted_ids,
        },
        "counts": {
            "totalDevices": len(device_ids),
            "totalRelations": len(active_relations),
            "uniqueDevicesWithRelations": len(unique_with_relations),
            "gatewayCount": len(gateway_ids),
            "explicitOrPacCount": len(explicit_pac_ids),
            "deviceTunnelCount": len(tunnel_ids),
            "directCount": len(direct_ids),
            "dnsOnlyCount": len(dns_only_ids),
            "observedProxyTrafficCount": len(observed_proxy_ids),
            "configuredOnlyProxyTrafficCount": len(configured_only_proxy_ids),
            "unverifiedDeviceCount": len(unverified_ids),
            "noTrustedRecordCount": len(no_trusted_ids),
            "conflictDeviceCount": len(conflict_device_ids),
            "staleDeviceCount": len(stale_device_ids),
        },
        "roles": {
            "confirmed": roles_confirmed,
            "pending": roles_pending,
        },
    }
