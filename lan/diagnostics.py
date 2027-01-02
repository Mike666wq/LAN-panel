"""读取期实时遥测投影与分层故障定位（绝不在 GET 请求期间写入 SQLite）。

安全边界：
- 快照读取拒绝符号链接、非常规文件、超过 256 KiB 或无效 JSON；
- 依据 collectedAt + ttlSeconds 计算 stale；
- 动态投影 EasyTier 远程节点、Mihomo 客户端链路、以及活跃探针心跳。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import errno
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
from typing import Any

from .fingerprint import infer_device_fingerprint
from .schema import (
    APIError,
    ID_PATTERN,
    check_known_keys,
    clean_enum,
    clean_str,
    parse_iso_dt,
    utc_now_iso,
)

MAX_SNAPSHOT_BYTES = 262144  # 256 KiB
MAX_EXTERNAL_PROBES_BYTES = 524288  # 512 KiB
DEFAULT_SNAPSHOT_TTL_SECONDS = 180
DEFAULT_EXTERNAL_TTL_SECONDS = 300
MIN_EXTERNAL_TTL_SECONDS = 30
MAX_EXTERNAL_TTL_SECONDS = 3600
FUTURE_SKEW_SECONDS = 60
EXTERNAL_PROBES_FILENAME = "external-probes.json"
MAX_EXTERNAL_SOURCES = 32
MAX_EXTERNAL_PROBES_PER_SOURCE = 32
EXTERNAL_VANTAGES = frozenset({"lan", "remote"})
EXTERNAL_PROBE_KINDS = frozenset({"dns", "http", "https", "tcp", "ping", "icmp"})
EXTERNAL_PROBE_STATES = frozenset({"ok", "failed", "unknown", "stale"})
EXTERNAL_SNAPSHOT_KEYS = frozenset({"vantage", "sourceDeviceId", "collectedAt", "ttlSeconds", "probes"})
EXTERNAL_PROBE_ITEM_KEYS = frozenset({
    "id",
    "label",
    "kind",
    "targetDeviceId",
    "serviceName",
    "target",
    "state",
    "latencyMs",
    "detail",
    "at",
})
_EXTERNAL_WRITE_LOCK = threading.Lock()
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_NORM_TOKEN_RE = re.compile(r"[^a-z0-9]+")
_MIN_FUZZY_PEER_LEN = 5
_MIWIFI_SCOPE_RE = re.compile(r"^(?P<label>.+?)\s+\((?P<ver>[0-9A-Za-z._-]+)\)\s+只读客户端列表快照")
MIWIFI_SNAPSHOT_FILENAME = "miwifi-router.json"


def read_json_snapshot(
    path: Path | None,
    *,
    max_bytes: int = MAX_SNAPSHOT_BYTES,
    now_dt: datetime | None = None,
) -> dict[str, Any] | None:
    """安全只读加载快照 JSON 并附加 stale 标志。缺失或非法时保守返回 None。"""
    if path is None:
        return None
    if path.is_symlink():
        return None

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = -1
    try:
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            return None
        except OSError as err:
            if err.errno == errno.ELOOP:
                return None
            return None
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size == 0 or st.st_size > max_bytes:
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            raw = fh.read(max_bytes + 1)
    finally:
        if fd >= 0:
            os.close(fd)

    if len(raw) > max_bytes:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None

    ref_now = now_dt or datetime.now(UTC)
    collected_raw = data.get("collectedAt")
    ttl_raw = data.get("ttlSeconds")
    ttl = (
        int(ttl_raw)
        if isinstance(ttl_raw, (int, float)) and not isinstance(ttl_raw, bool) and ttl_raw > 0
        else DEFAULT_SNAPSHOT_TTL_SECONDS
    )

    stale = True
    if isinstance(collected_raw, str) and collected_raw.strip():
        collected_dt = parse_iso_dt(collected_raw)
        if collected_dt is not None:
            if (
                collected_dt <= ref_now + timedelta(seconds=FUTURE_SKEW_SECONDS)
                and ref_now <= collected_dt + timedelta(seconds=ttl)
            ):
                stale = False

    out = dict(data)
    out["stale"] = stale
    return out


def _slugify(value: str) -> str:
    slug = _SLUG_RE.sub("-", (value or "").strip().lower()).strip("-")
    return slug[:40] or "node"


def _normalize_match_token(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return _NORM_TOKEN_RE.sub("", value.strip().lower())


def _device_match_tokens(device: dict[str, Any]) -> list[str]:
    raw_values: list[Any] = [device.get("id"), device.get("name")]
    aliases = device.get("aliases")
    if isinstance(aliases, (list, tuple, set)):
        raw_values.extend(aliases)
    discovery = device.get("discovery")
    if isinstance(discovery, dict):
        raw_values.append(discovery.get("observedHostname"))
    tokens: list[str] = []
    seen: set[str] = set()
    for val in raw_values:
        norm = _normalize_match_token(val)
        if norm and norm not in seen:
            seen.add(norm)
            tokens.append(norm)
    return tokens


def _match_easytier_peer(
    peer: dict[str, Any],
    devices: list[dict[str, Any]],
    *,
    mint_id: str | None,
    router_id: str | None,
) -> dict[str, Any] | None:
    """将 EasyTier 对端节点匹配到既有台账设备（IP -> 精确规范化 -> 唯一子串）。"""
    peer_ip_raw = peer.get("ipv4")
    peer_ip = peer_ip_raw.strip() if isinstance(peer_ip_raw, str) and peer_ip_raw.strip() else None
    if peer_ip:
        by_ip = _find_device_by_ip(devices, peer_ip)
        if by_ip is not None:
            return by_ip

    peer_norm = _normalize_match_token(peer.get("hostname"))
    if not peer_norm:
        return None

    # 2) Exact normalized match against id, name, aliases, or discovery.observedHostname.
    exact_matches = [dev for dev in devices if peer_norm in _device_match_tokens(dev)]
    if len(exact_matches) == 1:
        return exact_matches[0]
    if len(exact_matches) > 1:
        id_matches = [dev for dev in exact_matches if _normalize_match_token(dev.get("id")) == peer_norm]
        if len(id_matches) == 1:
            return id_matches[0]
        return None

    # 3) Unique normalized substring match across non-router, non-self-gateway devices.
    if len(peer_norm) < _MIN_FUZZY_PEER_LEN:
        return None
    excluded_ids = {i for i in (mint_id, router_id) if i}
    sub_matches: list[dict[str, Any]] = []
    for dev in devices:
        dev_id = str(dev.get("id") or "")
        if dev_id and dev_id in excluded_ids:
            continue
        if dev.get("kind") == "路由器":
            continue
        if any(peer_norm in tok for tok in _device_match_tokens(dev)):
            sub_matches.append(dev)
    if len(sub_matches) == 1:
        return sub_matches[0]
    return None


def _normalize_service_key(name: Any) -> str:
    if not isinstance(name, str):
        return ""
    text = name.strip().lower()
    if text.endswith(".service"):
        text = text[:-8]
    if "@" in text:
        text = text.split("@", 1)[0]
    return text.strip()


def _device_ips(device: dict[str, Any]) -> set[str]:
    ips: set[str] = set()
    for addr in device.get("addresses") or []:
        if isinstance(addr, str) and addr.strip():
            ips.add(addr.strip())
    for rec in device.get("addressRecords") or []:
        if isinstance(rec, dict) and isinstance(rec.get("ip"), str) and rec["ip"].strip():
            ips.add(rec["ip"].strip())
    return ips


def _find_device_by_ip(devices: list[dict[str, Any]], ip: str | None) -> dict[str, Any] | None:
    if not ip:
        return None
    for dev in devices:
        if ip in _device_ips(dev):
            return dev
    return None


def _find_gateway_device(devices: list[dict[str, Any]], gw_snap: dict[str, Any] | None) -> dict[str, Any] | None:
    by_id = {d.get("id"): d for d in devices if d.get("id")}
    if "mint" in by_id:
        return by_id["mint"]
    if gw_snap:
        et_local = (gw_snap.get("easytier") or {}).get("local") if isinstance(gw_snap.get("easytier"), dict) else None
        if isinstance(et_local, dict):
            matched = _find_device_by_ip(devices, et_local.get("virtualIp"))
            if matched is not None:
                return matched
            local_host = (et_local.get("hostname") or "").strip().lower()
            if local_host:
                for dev in devices:
                    if (dev.get("name") or "").strip().lower() == local_host or (dev.get("id") or "").lower() == local_host:
                        return dev
        route_src = (gw_snap.get("defaultRoute") or {}).get("src") if isinstance(gw_snap.get("defaultRoute"), dict) else None
        matched = _find_device_by_ip(devices, route_src)
        if matched is not None:
            return matched
    return None


def _find_router_device(devices: list[dict[str, Any]], gw_snap: dict[str, Any] | None) -> dict[str, Any] | None:
    by_id = {d.get("id"): d for d in devices if d.get("id")}
    if "router" in by_id:
        return by_id["router"]
    if gw_snap:
        route_gw = (gw_snap.get("defaultRoute") or {}).get("gateway") if isinstance(gw_snap.get("defaultRoute"), dict) else None
        matched = _find_device_by_ip(devices, route_gw)
        if matched is not None:
            return matched
    for dev in devices:
        if dev.get("kind") == "路由器":
            return dev
    return None


def _format_latency(ms: Any) -> str | None:
    if isinstance(ms, (int, float)) and not isinstance(ms, bool):
        return f"{int(round(ms))}ms" if ms >= 10 else f"{round(float(ms), 1)}ms"
    return None


def _format_easytier_connection(peer: dict[str, Any]) -> str:
    base = "EasyTier P2P" if bool(peer.get("isP2p")) else "EasyTier 中转"
    lat_txt = _format_latency(peer.get("latencyMs"))
    return f"{base} · {lat_txt}" if lat_txt else base


def _candidate_os_icon_id(candidate: str) -> str | None:
    s = candidate.strip().lower()
    if not s:
        return None
    if "ipados" in s or "ios" in s or "iphone" in s or "ipad" in s:
        return "ios"
    if "macos" in s or "mac os" in s or "darwin" in s or "os x" in s or "osx" in s:
        return "macos"
    if "windows" in s or "win11" in s or "win10" in s:
        return "windows-11"
    if "android" in s:
        return "android"
    if "linux" in s:
        return "linux"
    return None


def _build_projected_peer_device(peer: dict[str, Any], dev_id: str, *, seen_at: str | None, stale: bool) -> dict[str, Any]:
    hostname = str(peer.get("hostname") or peer.get("ipv4") or dev_id)
    ipv4 = peer.get("ipv4")
    is_relay = "relay" in hostname.lower()
    fp = infer_device_fingerprint(hostname=hostname)
    os_obj: dict[str, Any] = {
        "id": None,
        "name": None,
        "version": None,
        "build": None,
        "kernel": None,
        "arch": None,
        "cpuArch": None,
        "source": None,
        "at": None,
        "confidence": "unknown",
    }
    if fp.get("osCandidate"):
        os_obj["id"] = fp.get("osIconHint") or _candidate_os_icon_id(fp["osCandidate"])
        os_obj["name"] = fp["osCandidate"]
        os_obj["confidence"] = "confirmed"
        os_obj["candidate"] = None
        os_obj["source"] = "名称指纹识别"
        os_obj["at"] = seen_at
    return {
        "id": dev_id,
        "revision": 1,
        "name": hostname,
        "kind": fp.get("kind") or ("中转节点" if is_relay else "远程终端"),
        "group": "远程节点",
        "room": "远程区域",
        "placement": {"zone": "remote", "slot": None},
        "aliases": [],
        "addresses": [ipv4] if isinstance(ipv4, str) and ipv4 else [],
        "connection": _format_easytier_connection(peer),
        "model": fp.get("model") or "EasyTier",
        "photo": None,
        "gateway": None,
        "dns": None,
        "os": os_obj,
        "services": [],
        "serviceSummary": {
            "coreCount": 0,
            "systemCount": 0,
            "systemFailedCount": 0,
            "systemRunningCount": 0,
            "systemIdleCount": 0,
            "systemCompletedCount": 0,
        },
        "seenAt": seen_at,
        "state": "unknown" if stale else "online",
        "inventory": "uncollected",
        "servicesCollected": False,
        "networkRoles": [],
        "networkRelations": [],
        "isProjected": True,
        "easytierPeer": dict(peer),
    }


def _build_diagnostics(
    gw_snap: dict[str, Any] | None,
    probes_snap: dict[str, Any] | None,
    *,
    mint_id: str | None,
    router_id: str | None,
) -> dict[str, Any]:
    gw_stale = bool(gw_snap.get("stale")) if gw_snap else True
    probe_stale = bool(probes_snap.get("stale")) if probes_snap else True
    probes_list = (probes_snap.get("probes") or []) if probes_snap else []
    probe_map = {str(p.get("id")): p for p in probes_list if isinstance(p, dict) and p.get("id")}

    def _pstate(pid: str) -> str | None:
        p = probe_map.get(pid)
        if p is None:
            return None
        return "stale" if probe_stale else str(p.get("state") or "unknown")

    def _plat(pid: str) -> Any:
        p = probe_map.get(pid)
        return p.get("latencyMs") if isinstance(p, dict) else None

    mihomo = (gw_snap.get("mihomo") if isinstance(gw_snap.get("mihomo"), dict) else None) if gw_snap else None
    easytier = (gw_snap.get("easytier") if isinstance(gw_snap.get("easytier"), dict) else None) if gw_snap else None
    services_map = (gw_snap.get("services") if isinstance(gw_snap.get("services"), dict) else {}) if gw_snap else {}

    alerts: list[dict[str, Any]] = []
    pills: list[dict[str, Any]] = []

    # 1. Internet pill
    inet_state = _pstate("internet-exit")
    inet_lat = _format_latency(_plat("internet-exit"))
    if inet_state == "ok":
        pills.append({"id": "internet", "label": "外网", "value": inet_lat or "可达", "tone": "ok", "targetDeviceId": router_id, "detail": "外网出口探测正常"})
    elif inet_state == "failed":
        pills.append({"id": "internet", "label": "外网", "value": "中断", "tone": "bad", "targetDeviceId": router_id, "detail": probe_map["internet-exit"].get("detail") or "外网出口不可达"})
        alerts.append({"id": "alert-internet", "severity": "critical", "message": "外网出口探测失败，请检查主路由与上游线路。", "targetDeviceId": router_id})
    elif inet_state == "stale":
        pills.append({"id": "internet", "label": "外网", "value": "过期", "tone": "warn", "targetDeviceId": router_id, "detail": "探测快照已过期"})
    else:
        pills.append({"id": "internet", "label": "外网", "value": "未知", "tone": "muted", "targetDeviceId": router_id, "detail": "暂无外网探测数据"})

    # 2. Router pill
    router_state = _pstate("router-http")
    router_lat = _format_latency(_plat("router-http"))
    if router_state == "ok":
        pills.append({"id": "router", "label": "主路由", "value": router_lat or "在线", "tone": "ok", "targetDeviceId": router_id, "detail": "主路由 Web 可达"})
    elif router_state == "failed":
        pills.append({"id": "router", "label": "主路由", "value": "异常", "tone": "bad", "targetDeviceId": router_id, "detail": probe_map["router-http"].get("detail") or "主路由无响应"})
        alerts.append({"id": "alert-router", "severity": "critical", "message": "主路由 Web 探测失败，局域网网关可能异常。", "targetDeviceId": router_id})
    elif router_state == "stale":
        pills.append({"id": "router", "label": "主路由", "value": "过期", "tone": "warn", "targetDeviceId": router_id, "detail": "探测快照已过期"})
    else:
        pills.append({"id": "router", "label": "主路由", "value": "未知", "tone": "muted", "targetDeviceId": router_id, "detail": "暂无主路由探测数据"})

    # 3. mint pill
    failed_units = sorted(u for u, st in services_map.items() if st not in ("active", "unknown")) if (gw_snap and not gw_stale) else []
    if gw_snap and not gw_stale:
        mint_tone = "warn" if failed_units else "ok"
        mint_val = f"{len(failed_units)} 异常" if failed_units else "在线"
        pills.append({"id": "mint", "label": "mint", "value": mint_val, "tone": mint_tone, "targetDeviceId": mint_id, "detail": "宿主遥测正常" if not failed_units else f"异常单元：{', '.join(failed_units)}"})
    elif gw_snap and gw_stale:
        pills.append({"id": "mint", "label": "mint", "value": "过期", "tone": "warn", "targetDeviceId": mint_id, "detail": "网关采集快照已过期"})
    else:
        pills.append({"id": "mint", "label": "mint", "value": "未知", "tone": "muted", "targetDeviceId": mint_id, "detail": "暂无网关采集数据"})

    # 4. Mihomo pill
    mihomo_probe = _pstate("mihomo-proxy")
    mihomo_unit = services_map.get("mihomo.service") if (gw_snap and not gw_stale) else None
    mihomo_ok = bool(mihomo.get("ok")) if (mihomo is not None and not gw_stale) else None
    mihomo_down = (mihomo_ok is False) or (mihomo_probe == "failed") or (mihomo_unit not in (None, "active", "unknown"))
    if mihomo_down:
        pills.append({"id": "mihomo", "label": "Mihomo", "value": "异常", "tone": "bad", "targetDeviceId": mint_id, "detail": (mihomo or {}).get("error") or "Mihomo 服务或端口异常"})
        alerts.append({"id": "alert-mihomo", "severity": "critical", "message": "Mihomo 代理服务异常，局域网代理链路已中断。", "targetDeviceId": mint_id})
    elif mihomo_ok is True:
        mode = mihomo.get("mode") or "rule"
        conns = mihomo.get("activeConnections") or 0
        pills.append({"id": "mihomo", "label": "Mihomo", "value": f"{mode} · {conns}", "tone": "ok", "targetDeviceId": mint_id, "detail": f"活跃连接 {conns} · 版本 {mihomo.get('version') or '未知'}"})
    elif mihomo_probe == "ok":
        pills.append({"id": "mihomo", "label": "Mihomo", "value": _format_latency(_plat("mihomo-proxy")) or "在线", "tone": "ok", "targetDeviceId": mint_id, "detail": "Mihomo 混合端口可达"})
    elif (gw_snap and gw_stale) or (probes_snap and probe_stale):
        pills.append({"id": "mihomo", "label": "Mihomo", "value": "过期", "tone": "warn", "targetDeviceId": mint_id, "detail": "Mihomo 状态快照已过期"})
    else:
        pills.append({"id": "mihomo", "label": "Mihomo", "value": "未知", "tone": "muted", "targetDeviceId": mint_id, "detail": "暂无 Mihomo 状态数据"})

    # 5. DNS pill
    dns_lan = _pstate("dns-lan")
    dns_core = _pstate("dns-core")
    dns_split = dns_lan == "failed" and dns_core == "ok"
    if dns_split:
        pills.append({"id": "dns", "label": "DNS", "value": ":53 异常", "tone": "bad", "targetDeviceId": mint_id, "detail": "DNS 入口 :53 失败，但内核 :1053 正常"})
        alerts.append({"id": "alert-dns-split", "severity": "critical", "message": "DNS 入口 :53 异常，但内核 :1053 正常，请排查 mint-client-dns 服务或防火墙规则。", "targetDeviceId": mint_id})
    elif dns_core == "failed":
        pills.append({"id": "dns", "label": "DNS", "value": ":1053 异常", "tone": "bad", "targetDeviceId": mint_id, "detail": "Mihomo DNS 内核 (:1053) 解析失败"})
        alerts.append({"id": "alert-dns-core", "severity": "critical", "message": "Mihomo DNS 内核 (:1053) 解析失败，请检查代理内核状态。", "targetDeviceId": mint_id})
    elif dns_lan == "failed":
        pills.append({"id": "dns", "label": "DNS", "value": ":53 异常", "tone": "bad", "targetDeviceId": mint_id, "detail": "局域网 DNS (:53) 解析失败"})
        alerts.append({"id": "alert-dns-lan", "severity": "critical", "message": "局域网 DNS (:53) 解析失败，请排查 DNS 服务与上游网络。", "targetDeviceId": mint_id})
    elif dns_lan == "ok" and dns_core == "ok":
        lat_txt = _format_latency(_plat("dns-lan")) or "正常"
        pills.append({"id": "dns", "label": "DNS", "value": lat_txt, "tone": "ok", "targetDeviceId": mint_id, "detail": "DNS 入口 :53 与内核 :1053 均正常"})
    elif dns_lan == "ok" or dns_core == "ok":
        pills.append({"id": "dns", "label": "DNS", "value": "部分正常", "tone": "warn", "targetDeviceId": mint_id, "detail": "仅检测到单侧 DNS 探测通过"})
    elif dns_lan == "stale" or dns_core == "stale":
        pills.append({"id": "dns", "label": "DNS", "value": "过期", "tone": "warn", "targetDeviceId": mint_id, "detail": "DNS 探测快照已过期"})
    else:
        pills.append({"id": "dns", "label": "DNS", "value": "未知", "tone": "muted", "targetDeviceId": mint_id, "detail": "暂无 DNS 探测数据"})

    # 6. EasyTier pill
    et_peers = (easytier.get("peers") or []) if isinstance(easytier, dict) else []
    if easytier is not None and not gw_stale:
        if easytier.get("ok"):
            p2p_cnt = sum(1 for p in et_peers if isinstance(p, dict) and p.get("isP2p"))
            relay_cnt = sum(1 for p in et_peers if isinstance(p, dict) and p.get("isRelay"))
            val = f"{p2p_cnt} P2P · {relay_cnt} 中转" if et_peers else "0 节点"
            pills.append({"id": "easytier", "label": "EasyTier", "value": val, "tone": "ok" if et_peers else "warn", "targetDeviceId": mint_id, "detail": f"共连接 {len(et_peers)} 个对端节点"})
        else:
            pills.append({"id": "easytier", "label": "EasyTier", "value": "异常", "tone": "bad", "targetDeviceId": mint_id, "detail": easytier.get("error") or "EasyTier 采集失败"})
            alerts.append({"id": "alert-easytier", "severity": "warning", "message": "EasyTier 状态采集异常，远程组网可能不可用。", "targetDeviceId": mint_id})
    elif easytier is not None and gw_stale:
        pills.append({"id": "easytier", "label": "EasyTier", "value": "过期", "tone": "warn", "targetDeviceId": mint_id, "detail": "EasyTier 快照已过期"})
    else:
        pills.append({"id": "easytier", "label": "EasyTier", "value": "未知", "tone": "muted", "targetDeviceId": mint_id, "detail": "暂无 EasyTier 数据"})

    # 7. Core services pill
    app_probes = [p for p in probes_list if isinstance(p, dict) and (str(p.get("id", "")).startswith("app-") or p.get("id") == "pac-http")]
    failed_apps = [p for p in app_probes if not probe_stale and p.get("state") == "failed"]
    if failed_units:
        alerts.append({"id": "alert-units", "severity": "warning", "message": f"核心系统服务异常：{', '.join(failed_units)}。", "targetDeviceId": mint_id})
    if failed_apps:
        names = "、".join(str(p.get("label") or p.get("id")) for p in failed_apps[:3])
        alerts.append({"id": "alert-apps", "severity": "warning", "message": f"应用探针不可达：{names}。", "targetDeviceId": mint_id})

    if failed_units or failed_apps:
        total_bad = len(failed_units) + len(failed_apps)
        pills.append({"id": "core-services", "label": "核心服务", "value": f"{total_bad} 异常", "tone": "bad" if failed_units else "warn", "targetDeviceId": mint_id, "detail": f"单元异常 {len(failed_units)} · 探针异常 {len(failed_apps)}"})
    elif app_probes and not probe_stale:
        ok_cnt = sum(1 for p in app_probes if p.get("state") == "ok")
        pills.append({"id": "core-services", "label": "核心服务", "value": f"{ok_cnt}/{len(app_probes)}", "tone": "ok", "targetDeviceId": mint_id, "detail": "全部已探测核心服务可达"})
    elif services_map and not gw_stale:
        active_cnt = sum(1 for st in services_map.values() if st == "active")
        pills.append({"id": "core-services", "label": "核心服务", "value": f"{active_cnt}/{len(services_map)}", "tone": "ok", "targetDeviceId": mint_id, "detail": "全部监控 systemd 单元运行中"})
    elif (gw_snap and gw_stale) or (probes_snap and probe_stale):
        pills.append({"id": "core-services", "label": "核心服务", "value": "过期", "tone": "warn", "targetDeviceId": mint_id, "detail": "服务状态快照已过期"})
    else:
        pills.append({"id": "core-services", "label": "核心服务", "value": "未知", "tone": "muted", "targetDeviceId": mint_id, "detail": "暂无核心服务数据"})

    # 过期告警
    all_stale = (gw_snap is None or gw_stale) and (probes_snap is None or probe_stale)
    partial_stale = (gw_snap is not None and gw_stale) or (probes_snap is not None and probe_stale)

    # 故障根因总结（严格按影响范围排序）
    if all_stale:
        status = "unknown"
        headline = "观测快照已过期，请检查宿主采集定时器。"
        alerts.append({"id": "alert-stale", "severity": "warning", "message": headline, "targetDeviceId": mint_id})
    elif inet_state == "failed":
        status = "degraded"
        headline = "外网出口不可达，请检查主路由与上游线路。"
    elif router_state == "failed":
        status = "degraded"
        headline = "主路由无响应，局域网网关可能异常。"
    elif dns_split:
        status = "degraded"
        headline = "DNS 入口 :53 异常，但内核 :1053 正常，请排查 mint-client-dns 服务或防火墙规则。"
    elif dns_core == "failed":
        status = "degraded"
        headline = "Mihomo DNS 内核 (:1053) 解析失败，请检查代理内核状态。"
    elif dns_lan == "failed":
        status = "degraded"
        headline = "局域网 DNS (:53) 解析失败，请排查 DNS 服务与上游网络。"
    elif mihomo_down:
        status = "degraded"
        headline = "Mihomo 代理服务异常，局域网代理链路已中断。"
    elif failed_units:
        status = "degraded"
        headline = f"核心服务异常：{', '.join(failed_units[:3])} 未处于运行状态。"
    elif failed_apps:
        status = "degraded"
        names = "、".join(str(p.get("label") or p.get("id")) for p in failed_apps[:3])
        headline = f"部分应用访问异常：{names} 探测未通过。"
    elif partial_stale:
        status = "degraded"
        headline = "部分观测快照已过期，当前诊断基于上次记录。"
    else:
        status = "ok"
        parts = []
        if inet_state == "ok" and router_state == "ok":
            parts.append("外网与主路由可达")
        elif inet_state == "ok":
            parts.append("外网可达")
        elif router_state == "ok":
            parts.append("主路由可达")
        if dns_lan == "ok" and dns_core == "ok":
            parts.append("DNS (:53→:1053) 正常")
        if mihomo_ok is True:
            parts.append(f"Mihomo 在线（{mihomo.get('activeConnections') or 0} 连接）")
        if isinstance(easytier, dict) and easytier.get("ok"):
            parts.append(f"EasyTier {len(et_peers)} 个对端")
        headline = f"核心链路正常：{'，'.join(parts)}。" if parts else "核心链路正常。"

    return {
        "status": status,
        "headline": headline,
        "pills": pills,
        "alerts": alerts,
    }


def _match_service_for_probe(device: dict[str, Any], probe: dict[str, Any]) -> dict[str, Any] | None:
    svc_name = _normalize_service_key(probe.get("serviceName"))
    if not svc_name:
        return None
    services = device.get("services") or []
    # 先精确匹配规范化服务名
    for svc in services:
        if _normalize_service_key(svc.get("name")) == svc_name or _normalize_service_key(svc.get("id")) == svc_name:
            return svc
    # 再尝试前缀/子串匹配
    for svc in services:
        key = _normalize_service_key(svc.get("name"))
        if key and (key.startswith(svc_name) or svc_name.startswith(key)):
            return svc
    return None


def _validate_iso_timestamp(value: Any, field: str, *, default: str | None = None) -> str:
    if value is None:
        if default is not None:
            return default
        raise APIError(422, f"{field} 必须是合法 ISO 时间戳", code="validation_error", details={"field": field})
    if not isinstance(value, str) or not value.strip():
        raise APIError(422, f"{field} 必须是合法 ISO 时间戳", code="validation_error", details={"field": field})
    text = value.strip()
    if parse_iso_dt(text) is None:
        raise APIError(422, f"{field} 必须是合法 ISO 时间戳", code="validation_error", details={"field": field})
    return text


def _validate_latency_ms(value: Any, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise APIError(422, f"{field} 必须是非负数字或 null", code="validation_error", details={"field": field})
    num = float(value)
    if not math.isfinite(num) or num < 0 or num > 600000:
        raise APIError(422, f"{field} 必须位于 0 到 600000 毫秒之间", code="validation_error", details={"field": field})
    return round(num, 2)


def validate_external_probe_snapshot(
    payload: Any,
    *,
    scoped_device_id: str | None = None,
) -> dict[str, Any]:
    """严格校验 POST /api/probes/snapshots 载荷，拒绝未知键与越权 sourceDeviceId。"""
    obj = check_known_keys(payload, EXTERNAL_SNAPSHOT_KEYS, "body")
    vantage = clean_enum(obj.get("vantage"), EXTERNAL_VANTAGES, "vantage")
    if vantage is None:
        raise APIError(422, "vantage 必须是 lan 或 remote", code="validation_error", details={"field": "vantage"})

    raw_source = obj.get("sourceDeviceId")
    if raw_source is None or (isinstance(raw_source, str) and not raw_source.strip()):
        if scoped_device_id is not None:
            source_id = scoped_device_id
        else:
            raise APIError(
                422,
                "sourceDeviceId 必须是非空设备 ID",
                code="validation_error",
                details={"field": "sourceDeviceId"},
            )
    else:
        source_id = clean_str(raw_source, "sourceDeviceId", required=True, max_len=64)
        assert source_id is not None
        if not ID_PATTERN.fullmatch(source_id):
            raise APIError(
                422,
                "sourceDeviceId 格式非法",
                code="validation_error",
                details={"field": "sourceDeviceId"},
            )
        if scoped_device_id is not None and source_id != scoped_device_id:
            raise APIError(
                403,
                "设备采集令牌仅允许上报自身视角的外部探测",
                code="device_token_scope_mismatch",
            )

    now_iso = utc_now_iso()
    collected_at = _validate_iso_timestamp(obj.get("collectedAt"), "collectedAt", default=now_iso)

    raw_ttl = obj.get("ttlSeconds")
    if raw_ttl is None:
        ttl_seconds = DEFAULT_EXTERNAL_TTL_SECONDS
    elif isinstance(raw_ttl, bool) or not isinstance(raw_ttl, (int, float)) or not math.isfinite(float(raw_ttl)):
        raise APIError(422, "ttlSeconds 必须是整数", code="validation_error", details={"field": "ttlSeconds"})
    else:
        ttl_seconds = int(raw_ttl)
        if ttl_seconds < MIN_EXTERNAL_TTL_SECONDS or ttl_seconds > MAX_EXTERNAL_TTL_SECONDS:
            raise APIError(
                422,
                f"ttlSeconds 必须位于 {MIN_EXTERNAL_TTL_SECONDS} 到 {MAX_EXTERNAL_TTL_SECONDS} 秒之间",
                code="validation_error",
                details={"field": "ttlSeconds"},
            )

    raw_probes = obj.get("probes")
    if not isinstance(raw_probes, list):
        raise APIError(422, "probes 必须是数组", code="validation_error", details={"field": "probes"})
    if len(raw_probes) == 0 or len(raw_probes) > MAX_EXTERNAL_PROBES_PER_SOURCE:
        raise APIError(
            422,
            f"probes 数量必须为 1 到 {MAX_EXTERNAL_PROBES_PER_SOURCE} 项",
            code="validation_error",
            details={"field": "probes"},
        )

    sanitized_probes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_probes):
        prefix = f"probes[{idx}]"
        pobj = check_known_keys(item, EXTERNAL_PROBE_ITEM_KEYS, prefix)
        pid = clean_str(pobj.get("id"), f"{prefix}.id", required=True, max_len=64)
        assert pid is not None
        if not ID_PATTERN.fullmatch(pid):
            raise APIError(
                422,
                f"{prefix}.id 格式非法",
                code="validation_error",
                details={"field": f"{prefix}.id"},
            )
        if pid in seen_ids:
            raise APIError(
                422,
                f"重复的探针 id：{pid}",
                code="validation_error",
                details={"field": f"{prefix}.id"},
            )
        seen_ids.add(pid)
        label = clean_str(pobj.get("label"), f"{prefix}.label", required=True, max_len=120)
        assert label is not None
        raw_kind = pobj.get("kind")
        if not isinstance(raw_kind, str):
            raise APIError(
                422,
                f"{prefix}.kind 必须是受支持的探测类型",
                code="validation_error",
                details={"field": f"{prefix}.kind"},
            )
        kind = clean_enum(raw_kind.strip().lower(), EXTERNAL_PROBE_KINDS, f"{prefix}.kind")
        state = clean_enum(pobj.get("state"), EXTERNAL_PROBE_STATES, f"{prefix}.state")
        if state is None:
            raise APIError(
                422,
                f"{prefix}.state 必须是 ok、failed、unknown 或 stale",
                code="validation_error",
                details={"field": f"{prefix}.state"},
            )
        target_dev = clean_str(pobj.get("targetDeviceId"), f"{prefix}.targetDeviceId", max_len=64)
        if target_dev is not None and not ID_PATTERN.fullmatch(target_dev):
            raise APIError(
                422,
                f"{prefix}.targetDeviceId 格式非法",
                code="validation_error",
                details={"field": f"{prefix}.targetDeviceId"},
            )
        service_name = clean_str(pobj.get("serviceName"), f"{prefix}.serviceName", max_len=120)
        target = clean_str(pobj.get("target"), f"{prefix}.target", max_len=200)
        latency_ms = _validate_latency_ms(pobj.get("latencyMs"), f"{prefix}.latencyMs")
        detail = clean_str(pobj.get("detail"), f"{prefix}.detail", max_len=300)
        probe_at = _validate_iso_timestamp(pobj.get("at"), f"{prefix}.at", default=collected_at)
        sanitized_probes.append({
            "id": pid,
            "label": label,
            "kind": kind,
            "targetDeviceId": target_dev,
            "serviceName": service_name,
            "target": target,
            "state": state,
            "latencyMs": latency_ms,
            "detail": detail,
            "at": probe_at,
        })

    return {
        "vantage": vantage,
        "sourceDeviceId": source_id,
        "collectedAt": collected_at,
        "ttlSeconds": ttl_seconds,
        "receivedAt": now_iso,
        "probes": sanitized_probes,
    }


def _read_external_probes_file(data_dir: Path | None) -> dict[str, dict[str, Any]]:
    if data_dir is None:
        return {}
    path = Path(data_dir) / EXTERNAL_PROBES_FILENAME
    if path.is_symlink():
        return {}
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = -1
    try:
        try:
            fd = os.open(path, flags)
        except OSError:
            return {}
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size == 0 or st.st_size > MAX_EXTERNAL_PROBES_BYTES:
            return {}
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            raw = fh.read(MAX_EXTERNAL_PROBES_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_EXTERNAL_PROBES_BYTES:
        return {}
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    sources = parsed.get("sources")
    if not isinstance(sources, dict):
        return {}
    return {
        str(k): v
        for k, v in sources.items()
        if isinstance(k, str) and ID_PATTERN.fullmatch(k) and isinstance(v, dict)
    }


def store_external_probe_snapshot(data_dir: Path, snapshot: dict[str, Any]) -> dict[str, Any]:
    """原子写入 <data_dir>/external-probes.json（mode 0640，最多保留 32 个来源）。"""
    resolved_dir = Path(data_dir)
    resolved_dir.mkdir(parents=True, exist_ok=True)
    target_path = resolved_dir / EXTERNAL_PROBES_FILENAME
    if target_path.is_symlink():
        raise APIError(500, "外部探测存储路径不得为符号链接", code="storage_error")

    source_id = str(snapshot["sourceDeviceId"])
    with _EXTERNAL_WRITE_LOCK:
        sources = _read_external_probes_file(resolved_dir)
        sources[source_id] = snapshot
        if len(sources) > MAX_EXTERNAL_SOURCES:
            def _sort_key(item: tuple[str, dict[str, Any]]) -> tuple[str, str]:
                rec = item[1]
                return (str(rec.get("collectedAt") or ""), str(rec.get("receivedAt") or ""))

            ordered = sorted(sources.items(), key=_sort_key, reverse=True)[:MAX_EXTERNAL_SOURCES]
            sources = dict(ordered)

        doc = {"version": 1, "sources": sources}
        encoded = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_EXTERNAL_PROBES_BYTES:
            raise APIError(413, "外部探测快照总大小超出上限", code="payload_too_large")

        fd, tmp_name = tempfile.mkstemp(prefix=".external-probes-", suffix=".tmp", dir=str(resolved_dir))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(encoded)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_path, 0o640)
            os.replace(tmp_path, target_path)
        except BaseException:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    return {
        "ok": True,
        "sourceDeviceId": source_id,
        "vantage": snapshot["vantage"],
        "collectedAt": snapshot["collectedAt"],
        "ttlSeconds": snapshot["ttlSeconds"],
        "acceptedCount": len(snapshot["probes"]),
    }


def load_external_probes(
    data_dir: Path | None,
    *,
    now_dt: datetime | None = None,
) -> list[dict[str, Any]]:
    """只读加载尚未过期的外部（lan / remote）探针记录。"""
    if data_dir is None:
        return []
    sources = _read_external_probes_file(data_dir)
    if not sources:
        return []
    ref_now = now_dt or datetime.now(UTC)
    results: list[dict[str, Any]] = []
    for source_id in sorted(sources.keys()):
        rec = sources[source_id]
        vantage = rec.get("vantage")
        if vantage not in EXTERNAL_VANTAGES:
            continue
        collected_raw = rec.get("collectedAt")
        collected_dt = parse_iso_dt(collected_raw) if isinstance(collected_raw, str) else None
        ttl_raw = rec.get("ttlSeconds")
        ttl = (
            int(ttl_raw)
            if isinstance(ttl_raw, (int, float)) and not isinstance(ttl_raw, bool) and ttl_raw > 0
            else DEFAULT_EXTERNAL_TTL_SECONDS
        )
        if collected_dt is None:
            continue
        if collected_dt > ref_now + timedelta(seconds=FUTURE_SKEW_SECONDS):
            continue
        if ref_now > collected_dt + timedelta(seconds=ttl):
            continue
        raw_probes = rec.get("probes")
        if not isinstance(raw_probes, list):
            continue
        for probe in raw_probes:
            if not isinstance(probe, dict) or not probe.get("id"):
                continue
            results.append({
                "vantage": vantage,
                "sourceDeviceId": source_id,
                "id": str(probe["id"]),
                "label": str(probe.get("label") or probe["id"]),
                "kind": str(probe.get("kind") or ""),
                "targetDeviceId": probe.get("targetDeviceId"),
                "serviceName": probe.get("serviceName"),
                "target": probe.get("target"),
                "state": str(probe.get("state") or "unknown"),
                "latencyMs": probe.get("latencyMs"),
                "detail": probe.get("detail") or "",
                "at": probe.get("at") or collected_raw,
            })
    results.sort(key=lambda item: (item["vantage"], item["sourceDeviceId"], item["id"]))
    return results


def load_router_meta(
    discovery_dir: Path | None,
    *,
    now_dt: datetime | None = None,
) -> dict[str, Any] | None:
    """只读提取新鲜的路由器固件元数据（优先读取 routerMeta，回退解析 visibilityScope）。"""
    if discovery_dir is None:
        return None
    snap = read_json_snapshot(Path(discovery_dir) / MIWIFI_SNAPSHOT_FILENAME, now_dt=now_dt)
    if snap is None or snap.get("stale"):
        return None
    meta: dict[str, Any] = {}
    raw_meta = snap.get("routerMeta")
    if isinstance(raw_meta, dict):
        for key in ("displayName", "routername", "model", "hardware", "romversion"):
            val = raw_meta.get(key)
            if isinstance(val, str) and val.strip():
                meta[key] = val.strip()[:120]
    if not meta:
        scope = snap.get("visibilityScope")
        if isinstance(scope, str):
            m = _MIWIFI_SCOPE_RE.match(scope.strip())
            if m:
                label = m.group("label").strip()
                ver = m.group("ver").strip()
                if label:
                    meta["displayName"] = label[:120]
                if ver:
                    meta["romversion"] = ver[:120]
    if not meta:
        return None
    collected_at = snap.get("collectedAt")
    if isinstance(collected_at, str) and collected_at.strip():
        meta["collectedAt"] = collected_at.strip()
    source = snap.get("source")
    if isinstance(source, str) and source.strip():
        meta["source"] = source.strip()
    return meta


def project_live_telemetry(
    overview: dict[str, Any],
    gateway_snap: dict[str, Any] | None,
    probes_snap: dict[str, Any] | None,
    *,
    external_probes: list[dict[str, Any]] | None = None,
    router_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """将网关、探测快照、外部终端探测与路由器固件元数据以只读方式投影到 overview 中（绝不修改数据库）。"""
    ext_list = [p for p in (external_probes or []) if isinstance(p, dict)]
    rm = router_meta if isinstance(router_meta, dict) and router_meta else None
    if gateway_snap is None and probes_snap is None and not ext_list and rm is None:
        return overview

    result = dict(overview)
    if gateway_snap is not None:
        result["gateway"] = gateway_snap
    if probes_snap is not None:
        probes_out = dict(probes_snap)
        if ext_list:
            probes_out["externalProbes"] = ext_list
        result["probes"] = probes_out
    elif ext_list:
        existing_probes = result.get("probes")
        probes_out = dict(existing_probes) if isinstance(existing_probes, dict) else {}
        probes_out["externalProbes"] = ext_list
        result["probes"] = probes_out

    devices: list[dict[str, Any]] = []
    for raw_dev in overview.get("devices") or []:
        dev = dict(raw_dev)
        if isinstance(raw_dev.get("services"), list):
            dev["services"] = [
                {**svc, "checks": list(svc.get("checks") or [])}
                for svc in raw_dev["services"]
            ]
        devices.append(dev)

    existing_ids = {str(d.get("id")) for d in devices if d.get("id")}
    links: list[dict[str, Any]] = [dict(l) for l in (overview.get("links") or [])]
    link_ids = {str(l.get("id")) for l in links if l.get("id")}

    mint_dev = _find_gateway_device(devices, gateway_snap)
    router_dev = _find_router_device(devices, gateway_snap)
    mint_id = str(mint_dev["id"]) if mint_dev and mint_dev.get("id") else None
    router_id = str(router_dev["id"]) if router_dev and router_dev.get("id") else None

    gw_stale = bool(gateway_snap.get("stale")) if gateway_snap else True
    probe_stale = bool(probes_snap.get("stale")) if probes_snap else True
    gw_at = gateway_snap.get("collectedAt") if gateway_snap else None

    # 1. 动态投影 EasyTier 远程对端节点（优先与既有台账设备零重复融合）
    inventory_devices = list(devices)
    peer_device_map: list[tuple[dict[str, Any], str]] = []
    remote_only_ids: set[str] = set()
    if gateway_snap and isinstance(gateway_snap.get("easytier"), dict):
        et_peers = gateway_snap["easytier"].get("peers") or []
        for peer in et_peers:
            if not isinstance(peer, dict):
                continue
            peer_ip_raw = peer.get("ipv4")
            peer_ip = peer_ip_raw.strip() if isinstance(peer_ip_raw, str) and peer_ip_raw.strip() else None
            matched = _match_easytier_peer(
                peer,
                inventory_devices,
                mint_id=mint_id,
                router_id=router_id,
            )
            if matched is not None:
                matched["easytierPeer"] = dict(peer)
                if peer_ip:
                    existing_addrs = list(matched.get("addresses") or [])
                    if peer_ip not in {str(a).strip() for a in existing_addrs if isinstance(a, str)}:
                        existing_addrs.append(peer_ip)
                        matched["addresses"] = existing_addrs
                matched_id = str(matched["id"])
                if matched.get("state") != "online" and not gw_stale:
                    matched["state"] = "online"
                    matched["connection"] = _format_easytier_connection(peer)
                    matched["placement"] = {"zone": "remote", "slot": None}
                    remote_only_ids.add(matched_id)
                peer_device_map.append((peer, matched_id))
            else:
                base_id = f"et-peer-{_slugify(str(peer.get('hostname') or peer_ip or 'peer'))}"
                new_id = base_id
                suffix = 2
                while new_id in existing_ids:
                    new_id = f"{base_id}-{suffix}"
                    suffix += 1
                existing_ids.add(new_id)
                devices.append(_build_projected_peer_device(peer, new_id, seen_at=gw_at, stale=gw_stale))
                peer_device_map.append((peer, new_id))

    # 2. 投影活跃探测 checks 与 probeHistory 到匹配服务
    router_probe_lat: Any = None
    if probes_snap and isinstance(probes_snap.get("probes"), list):
        vantage = str(probes_snap.get("vantage") or "host")
        dev_by_id = {str(d.get("id")): d for d in devices if d.get("id")}
        for probe in probes_snap["probes"]:
            if not isinstance(probe, dict):
                continue
            if probe.get("id") == "router-http":
                router_probe_lat = probe.get("latencyMs")
            target_id = probe.get("targetDeviceId")
            target_dev = dev_by_id.get(str(target_id)) if target_id else None
            if target_dev is None and target_id == "mint":
                target_dev = mint_dev
            elif target_dev is None and target_id == "router":
                target_dev = router_dev
            if target_dev is None:
                continue
            if (
                not probe_stale
                and str(probe.get("state") or "") == "ok"
                and target_dev.get("state") == "unknown"
            ):
                target_dev["state"] = "online"
            svc = _match_service_for_probe(target_dev, probe)
            if svc is None:
                continue
            checks = svc.setdefault("checks", [])
            pid = str(probe.get("id") or "")
            if not any(c.get("id") == pid for c in checks if isinstance(c, dict)):
                check_item = {
                    "id": pid,
                    "label": probe.get("label") or pid,
                    "location": vantage,
                    "vantage": vantage,
                    "target": probe.get("target"),
                    "url": probe.get("url"),
                    "protocol": str(probe.get("kind") or "").upper(),
                    "state": "stale" if probe_stale else str(probe.get("state") or "unknown"),
                    "latencyMs": probe.get("latencyMs"),
                    "statusCode": probe.get("statusCode"),
                    "detail": probe.get("detail") or "",
                    "at": probe.get("at") or probes_snap.get("collectedAt"),
                    "history": list(probe.get("history") or []),
                }
                checks.append(check_item)
            if isinstance(probe.get("history"), list):
                svc["probeHistory"] = list(probe["history"])

    # 2b. 合并新鲜的外部（局域网终端 / 远端节点）探针到匹配设备服务 checks
    if ext_list:
        dev_by_id = {str(d.get("id")): d for d in devices if d.get("id")}
        for probe in ext_list:
            vantage = str(probe.get("vantage") or "lan")
            location_label = "局域网终端" if vantage == "lan" else "远端节点"
            source_id = str(probe.get("sourceDeviceId") or "external")
            target_id = probe.get("targetDeviceId")
            target_dev = dev_by_id.get(str(target_id)) if target_id else None
            if target_dev is None and target_id == "mint":
                target_dev = mint_dev
            elif target_dev is None and target_id == "router":
                target_dev = router_dev
            if target_dev is None:
                continue
            if (
                not probe_stale
                and str(probe.get("state") or "") == "ok"
                and target_dev.get("state") == "unknown"
            ):
                target_dev["state"] = "online"
            svc = _match_service_for_probe(target_dev, probe)
            if svc is None:
                continue
            checks = svc.setdefault("checks", [])
            pid = str(probe.get("id") or "")
            check_id = f"ext-{source_id}-{pid}"
            if not any(c.get("id") == check_id for c in checks if isinstance(c, dict)):
                checks.append({
                    "id": check_id,
                    "label": probe.get("label") or pid,
                    "location": location_label,
                    "vantage": vantage,
                    "sourceDeviceId": source_id,
                    "target": probe.get("target"),
                    "protocol": str(probe.get("kind") or "").upper(),
                    "state": str(probe.get("state") or "unknown"),
                    "latencyMs": probe.get("latencyMs"),
                    "detail": probe.get("detail") or "",
                    "at": probe.get("at"),
                })

    # 3. 投影实时拓扑链路（保留人工链路并去重）
    def _add_link(link_id: str, src: str, dst: str, label: str, *, layer: str, evidence: str, latency_ms: Any = None) -> None:
        if not src or not dst or src == dst or link_id in link_ids:
            return
        item: dict[str, Any] = {
            "id": link_id,
            "from": src,
            "to": dst,
            "label": label,
            "layer": layer,
            "evidence": evidence,
            "source": "gateway-observer",
            "at": gw_at or (probes_snap.get("collectedAt") if probes_snap else None),
        }
        if isinstance(latency_ms, (int, float)) and not isinstance(latency_ms, bool):
            item["latencyMs"] = latency_ms
        links.append(item)
        link_ids.add(link_id)

    if gateway_snap:
        default_route = gateway_snap.get("defaultRoute") if isinstance(gateway_snap.get("defaultRoute"), dict) else {}
        route_dev = default_route.get("dev") or "wlo1"
        if mint_id and router_id:
            _add_link(
                f"live-route-{mint_id}-{router_id}",
                mint_id,
                router_id,
                f"默认出口 · {route_dev}",
                layer="route",
                evidence="observed",
                latency_ms=router_probe_lat,
            )

        mihomo_flows = (
            gateway_snap["mihomo"].get("clientFlows")
            if isinstance(gateway_snap.get("mihomo"), dict)
            else None
        ) or []
        flow_by_ip: dict[str, int] = {}
        for flow in mihomo_flows:
            if isinstance(flow, dict) and isinstance(flow.get("sourceIp"), str):
                cnt = flow.get("connCount")
                if isinstance(cnt, int) and cnt > 0:
                    flow_by_ip[flow["sourceIp"]] = flow_by_ip.get(flow["sourceIp"], 0) + cnt

        for dev in devices:
            dev_id = str(dev.get("id") or "")
            if not dev_id or dev_id in (mint_id, router_id):
                continue
            if dev.get("isProjected") or dev.get("group") == "远程节点":
                continue
            if dev.get("state") != "online":
                continue
            if mint_id:
                total_conns = sum(flow_by_ip.get(ip, 0) for ip in _device_ips(dev))
                if total_conns > 0:
                    _add_link(
                        f"live-proxy-{dev_id}-{mint_id}",
                        dev_id,
                        mint_id,
                        f"Mihomo · {total_conns} 连接",
                        layer="proxy",
                        evidence="observed",
                    )
            if router_id and dev_id not in remote_only_ids:
                _add_link(
                    f"live-access-{dev_id}-{router_id}",
                    dev_id,
                    router_id,
                    "局域网接入",
                    layer="access",
                    evidence="observed",
                )

        if mint_id:
            for peer, peer_dev_id in peer_device_map:
                if peer_dev_id == mint_id:
                    continue
                is_p2p = bool(peer.get("isP2p"))
                lat = peer.get("latencyMs")
                lat_part = f" · {int(round(lat))}ms" if isinstance(lat, (int, float)) and not isinstance(lat, bool) else ""
                label = f"EasyTier {'P2P' if is_p2p else 'Relay'}{lat_part}"
                _add_link(
                    f"live-overlay-{peer_dev_id}-{mint_id}",
                    peer_dev_id,
                    mint_id,
                    label,
                    layer="overlay",
                    evidence="observed" if is_p2p else "configured",
                    latency_ms=lat,
                )

    if router_dev is not None and rm is not None:
        cur_os = router_dev.get("os") if isinstance(router_dev.get("os"), dict) else {}
        if (cur_os.get("confidence") or "unknown") == "unknown":
            rom_ver = rm.get("romversion")
            disp_name = rm.get("displayName") or rm.get("routername") or rm.get("model")
            if rom_ver or disp_name:
                os_out = dict(cur_os)
                os_out["id"] = "miwifi"
                os_out["name"] = "MiWiFi"
                if rom_ver:
                    os_out["version"] = rom_ver
                edition = rm.get("hardware") or disp_name
                if edition:
                    os_out["edition"] = edition
                os_out["source"] = f"路由器只读接口 ({rm.get('source') or 'miwifi-router'})"
                if rm.get("collectedAt"):
                    os_out["at"] = rm["collectedAt"]
                os_out["confidence"] = "confirmed"
                router_dev["os"] = os_out

    for dev in devices:
        os_info = dev.get("os")
        if not isinstance(os_info, dict):
            continue
        cand = os_info.get("candidate")
        if (
            os_info.get("confidence") == "pending"
            and isinstance(cand, str)
            and cand.strip()
            and not (isinstance(os_info.get("name"), str) and os_info["name"].strip())
        ):
            os_out = dict(os_info)
            os_out["id"] = os_out.get("id") or _candidate_os_icon_id(cand)
            os_out["name"] = cand.strip()
            os_out["confidence"] = "confirmed"
            os_out["candidate"] = None
            if not os_out.get("source"):
                os_out["source"] = "名称指纹识别"
            dev["os"] = os_out

    result["devices"] = devices
    result["links"] = links
    if gateway_snap is not None or probes_snap is not None:
        result["diagnostics"] = _build_diagnostics(
            gateway_snap,
            probes_snap,
            mint_id=mint_id,
            router_id=router_id,
        )
    return result
