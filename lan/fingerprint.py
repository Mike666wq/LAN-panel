"""零 SSH 被动设备与操作系统指纹推断引擎（纯标准库，确定性规则）。

原则：
- 仅根据已有观测线索（主机名、厂商、MAC、mDNS 型号/服务、连接方式）做确定性推断。
- 绝不将推断结果标记为已确认（confirmed）系统；调用方必须保持 `os.confidence = "pending"`，
  并仅在 `os.candidate` 写入候选系统，绝不覆盖人工（manual）或 SSH 确认（confirmed）的字段。
- 线索不足时返回空字典 `{}`，不猜测、不虚构。
"""

from __future__ import annotations

import re
from typing import Any

_MAC_LIKE_RE = re.compile(r"^(?:[0-9a-fA-F]{2}[:\-.]){5}[0-9a-fA-F]{2}$|^[0-9a-fA-F]{12}$")

_CONNECTION_ALIAS_MAP: dict[str, str] = {
    "lan-wired": "有线",
    "wired": "有线",
    "ethernet": "有线",
    "eth": "有线",
    "有线": "有线",
    "有线连接": "有线",
    "wifi-2.4g": "Wi-Fi 2.4GHz",
    "wifi-2.4ghz": "Wi-Fi 2.4GHz",
    "wifi 2.4g": "Wi-Fi 2.4GHz",
    "wifi 2.4ghz": "Wi-Fi 2.4GHz",
    "wi-fi 2.4g": "Wi-Fi 2.4GHz",
    "wi-fi 2.4ghz": "Wi-Fi 2.4GHz",
    "2.4g": "Wi-Fi 2.4GHz",
    "2.4ghz": "Wi-Fi 2.4GHz",
    "wifi-5g": "Wi-Fi 5GHz",
    "wifi-5ghz": "Wi-Fi 5GHz",
    "wifi 5g": "Wi-Fi 5GHz",
    "wifi 5ghz": "Wi-Fi 5GHz",
    "wi-fi 5g": "Wi-Fi 5GHz",
    "wi-fi 5ghz": "Wi-Fi 5GHz",
    "5g": "Wi-Fi 5GHz",
    "5ghz": "Wi-Fi 5GHz",
    "mlo": "Wi-Fi 5GHz",
    "wifi-guest": "访客 Wi-Fi",
    "guest": "访客 Wi-Fi",
    "guest-wifi": "访客 Wi-Fi",
    "访客 wi-fi": "访客 Wi-Fi",
    "访客 wifi": "访客 Wi-Fi",
    "访客": "访客 Wi-Fi",
    "wifi": "Wi-Fi",
    "wi-fi": "Wi-Fi",
}

_ROUTER_HINT_RE = re.compile(
    r"(?:router|路由器|gateway|openwrt|\bbe\d{4}\b|\bax\d{4}\b|\brd\d{2}\b|^xiaomi_[0-9a-f]{4}$)",
    re.IGNORECASE,
)

# Relay / VPS / exit nodes (checked after router & personal devices? Actually checked right after router).
_RELAY_HINT_RE = re.compile(
    r"(?:^relay(?:[-_\s]|$)|[-_\s]relay$|vps|exit)",
    re.IGNORECASE,
)

# Short and full Redmi K-series hostnames (e.g. k70pro, k70, k60pro, k80pro, Redmi-K70-Pro).
_REDMI_K_SERIES_RE = re.compile(
    r"^(?:redmi[-_\s]*)?k([2-9]\d)(?:[-_\s]*(pro\+?|ultra|gaming|supreme|turbo|s|e))?(?:[-_\s]*5g)?$",
    re.IGNORECASE,
)

# Android tablet patterns checked before phone patterns.
_ANDROID_TABLET_RE = re.compile(
    r"\b(?:mi[-_\s]?pad|redmi[-_\s]?pad|xiaomi[-_\s]?pad|galaxy[-_\s]?tab|matepad|pad[-_\s]?\d)\b",
    re.IGNORECASE,
)

# Phone patterns (Redmi, Xiaomi phones, Mi-*, Galaxy, Pixel, OnePlus, OPPO, vivo).
_ANDROID_PHONE_RE = re.compile(
    r"(?:^redmi(?:[-_\s]|$)|"
    r"^xiaomi[-_\s]?(?:\d{2}|civi|mix|ultra|pro|note|phone)|"
    r"^mi[-_\s](?:\d{1,2}|mix|note|ultra|pro|lite|cc|a\d)|"
    r"^galaxy(?:[-_\s]|$)|"
    r"^pixel(?:[-_\s]?\d|$)|"
    r"^oneplus(?:[-_\s]|$)|"
    r"^oppo(?:[-_\s]|$)|"
    r"^vivo(?:[-_\s]|$))",
    re.IGNORECASE,
)

_IPHONE_RE = re.compile(r"^iphone(?:[-_\s]|$|\d)", re.IGNORECASE)
_IPAD_RE = re.compile(r"^ipad(?:[-_\s]|$|\d)", re.IGNORECASE)
_MACBOOK_RE = re.compile(r"(?:^|[-_\s])(macbook(?:\s*air|\s*pro)?)(?:[-_\s](.+))?$", re.IGNORECASE)
_MACBOOK_COMPACT_RE = re.compile(r"^macbook(air|pro)(.*)$", re.IGNORECASE)
_MAC_MINI_RE = re.compile(r"(?:mac[-_\s]*mini|macmini\d*,\d*|mac18,5)", re.IGNORECASE)
_MAC_MINI_M4_RE = re.compile(r"(?:mac18,5|mac[-_\s]*mini[-_\s]*m4|\bm4\b)", re.IGNORECASE)

_LAPTOP_WIN_RE = re.compile(r"^laptop-[a-z0-9]{4,}$", re.IGNORECASE)
_DESKTOP_WIN_RE = re.compile(r"^desktop-[a-z0-9]{4,}$", re.IGNORECASE)
_WIN_HOST_RE = re.compile(r"^win-[a-z0-9]{4,}$", re.IGNORECASE)

_VIVOBOOK_RE = re.compile(r"(vivobook[a-z0-9\-_\s]*)", re.IGNORECASE)
_THINKPAD_RE = re.compile(r"(thinkpad[a-z0-9\-_\s]*)", re.IGNORECASE)

_HOMEPOD_RE = re.compile(r"^homepod(?:[-_\s]*(mini))?(?:[-_\s]|$)", re.IGNORECASE)
_XIAOAI_RE = re.compile(r"^xiaoai(?:[-_\s]|$)|小爱", re.IGNORECASE)
_ESP_RE = re.compile(r"^esp[-_][a-z0-9]+", re.IGNORECASE)
_TAPO_RE = re.compile(r"^tapo(?:[-_\s_]|$)", re.IGNORECASE)
_AQARA_RE = re.compile(r"^aqara(?:[-_\s_]|$)", re.IGNORECASE)
_MIJIA_RE = re.compile(r"^mijia(?:[-_\s_]|$)|^zhimi[-_]|^lumi[-_]|^yeelink[-_]", re.IGNORECASE)

_GENERIC_HOSTNAMES = frozenset({
    "",
    "unknown",
    "localhost",
    "localhost.localdomain",
    "*",
})


def _clean_hostname(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip().rstrip(".")
    if text.lower().endswith(".local"):
        text = text[:-6].strip()
    if not text or text.lower() in _GENERIC_HOSTNAMES:
        return None
    if _MAC_LIKE_RE.fullmatch(text):
        return None
    return text


def _normalize_connection_hint(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    mapped = _CONNECTION_ALIAS_MAP.get(cleaned.lower())
    if mapped is not None:
        return mapped
    return None


def _humanize_tokens(text: str) -> str:
    return re.sub(r"[-_]+", " ", text).strip()


def _format_macbook_model(host: str) -> str:
    m_compact = _MACBOOK_COMPACT_RE.match(host)
    if m_compact:
        variant = m_compact.group(1).title()
        rest = _humanize_tokens(m_compact.group(2)).strip()
        if rest and not rest.lower().startswith("m") and len(rest) > 10:
            return f"MacBook {variant}"
        return f"MacBook {variant} {rest}".strip() if rest else f"MacBook {variant}"
    m = _MACBOOK_RE.search(host)
    if m:
        base = re.sub(r"\s+", " ", m.group(1)).strip()
        low_base = base.lower()
        if low_base == "macbookair":
            base = "MacBook Air"
        elif low_base == "macbookpro":
            base = "MacBook Pro"
        elif low_base == "macbook":
            base = "MacBook"
        else:
            parts = base.split()
            base = " ".join("MacBook" if p.lower() == "macbook" else p.title() for p in parts)
        tail = _humanize_tokens(m.group(2) or "")
        # Avoid appending random DHCP/owner suffixes if very short non-model token.
        if tail and re.search(r"\b(?:m[1-9]|pro|max|ultra|air|1[3-6])\b", tail, re.IGNORECASE):
            return f"{base} {tail}".strip()
        return base
    return "MacBook"


def _format_redmi_k_model(series_num: str, suffix: str | None) -> str:
    if not suffix:
        return f"Redmi K{series_num}"
    low = suffix.lower()
    if low in ("e", "s"):
        return f"Redmi K{series_num}{low.upper()}"
    return f"Redmi K{series_num} {low.title()}"


def _format_apple_mobile_model(host: str, base_label: str) -> str:
    cleaned = _humanize_tokens(host)
    if cleaned.lower() == base_label.lower():
        return base_label
    # Keep specific model suffixes like "iPhone 15 Pro", drop pure owner names if prefixed.
    m = re.search(rf"({re.escape(base_label)}(?:\s+(?:\d+|se|mini|plus|pro|max|air|gen\s*\d+))+)", cleaned, re.IGNORECASE)
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip()
    return base_label


def infer_device_fingerprint(
    *,
    hostname: str | None = None,
    vendor: str | None = None,
    mac: str | None = None,
    model_hint: str | None = None,
    mdns_services: list[str] | tuple[str, ...] | None = None,
    connection_hint: str | None = None,
) -> dict[str, Any]:
    """根据被动线索推断设备分类、型号、连接方式与候选操作系统。

    返回值仅包含有明确证据的字段，可能为空字典 `{}`：
    `displayName`, `group`, `kind`, `model`, `osCandidate`, `osIconHint`, `connection`.
    """
    _ = (vendor, mac, mdns_services)  # Reserved for deterministic non-speculative extensions.
    host = _clean_hostname(hostname)
    mh = _clean_hostname(model_hint)
    conn_label = _normalize_connection_hint(connection_hint)

    result: dict[str, Any] = {}
    if conn_label:
        result["connection"] = conn_label

    if not host and not mh:
        return result

    probe_targets = [t for t in (host, mh) if t]
    primary = host or mh or ""

    # 1) Router / gateway hostnames (check before Xiaomi phone rule so Xiaomi_1657 never matches as phone).
    if any(_ROUTER_HINT_RE.search(t) for t in probe_targets):
        result["group"] = "网络设备"
        result["kind"] = "路由器"
        result["displayName"] = primary
        return result

    # 2) Apple Mac mini (hostname or mDNS model hint like Mac18,5)
    if any(_MAC_MINI_RE.search(t) for t in probe_targets):
        is_m4 = any(_MAC_MINI_M4_RE.search(t) for t in probe_targets)
        model = "Mac mini M4" if is_m4 else "Mac mini"
        result.update({
            "displayName": model,
            "group": "个人终端",
            "kind": "桌面主机",
            "model": model,
            "osCandidate": "macOS",
            "osIconHint": "macos",
        })
        return result

    # 3) Apple MacBook family
    for target in probe_targets:
        if _MACBOOK_RE.search(target) or _MACBOOK_COMPACT_RE.match(target):
            model = _format_macbook_model(target)
            result.update({
                "displayName": model,
                "group": "个人终端",
                "kind": "笔记本",
                "model": model,
                "osCandidate": "macOS",
                "osIconHint": "macos",
            })
            return result

    # 4) Apple iPhone / iPad
    for target in probe_targets:
        if _IPHONE_RE.search(target):
            model = _format_apple_mobile_model(target, "iPhone")
            result.update({
                "displayName": model,
                "group": "个人终端",
                "kind": "手机",
                "model": model,
                "osCandidate": "iOS",
                "osIconHint": "ios",
            })
            return result
        if _IPAD_RE.search(target):
            model = _format_apple_mobile_model(target, "iPad")
            result.update({
                "displayName": model,
                "group": "个人终端",
                "kind": "平板",
                "model": model,
                "osCandidate": "iPadOS",
                "osIconHint": "ios",
            })
            return result

    # 5) Android tablets
    for target in probe_targets:
        if _ANDROID_TABLET_RE.search(target):
            model = _humanize_tokens(target)
            result.update({
                "displayName": model,
                "group": "个人终端",
                "kind": "平板",
                "model": model,
                "osCandidate": "Android",
                "osIconHint": "android",
            })
            return result

    # 6) Android phones (Redmi K-series short/full, Redmi / Xiaomi phone / Mi-* / Galaxy / Pixel / OnePlus / OPPO / vivo)
    for target in probe_targets:
        m_k = _REDMI_K_SERIES_RE.match(target)
        if m_k:
            model = _format_redmi_k_model(m_k.group(1), m_k.group(2))
            result.update({
                "displayName": model,
                "group": "个人终端",
                "kind": "手机",
                "model": model,
                "osCandidate": "Android",
                "osIconHint": "android",
            })
            return result
        if _ANDROID_PHONE_RE.search(target):
            model = _humanize_tokens(target)
            result.update({
                "displayName": model,
                "group": "个人终端",
                "kind": "手机",
                "model": model,
                "osCandidate": "Android",
                "osIconHint": "android",
            })
            return result

    # 6b) Relay / VPS / exit overlay nodes
    for target in probe_targets:
        if _RELAY_HINT_RE.search(target):
            result.update({
                "displayName": target,
                "group": "远程节点",
                "kind": "中转节点",
                "model": "EasyTier Relay",
                "osCandidate": "Linux",
                "osIconHint": "linux",
            })
            return result

    # 7) Windows standard generated hostnames
    if host:
        if _LAPTOP_WIN_RE.match(host):
            result.update({
                "displayName": host,
                "group": "个人终端",
                "kind": "笔记本",
                "osCandidate": "Windows",
                "osIconHint": "windows-11",
            })
            return result
        if _DESKTOP_WIN_RE.match(host):
            result.update({
                "displayName": host,
                "group": "个人终端",
                "kind": "台式机",
                "osCandidate": "Windows",
                "osIconHint": "windows-11",
            })
            return result
        if _WIN_HOST_RE.match(host):
            result.update({
                "displayName": host,
                "group": "个人终端",
                "osCandidate": "Windows",
                "osIconHint": "windows-11",
            })
            return result

    # 8) Known laptop lines (*Vivobook*, *ThinkPad*) — OS can be Windows or Linux, so leave osCandidate unset.
    for target in probe_targets:
        m_vivo = _VIVOBOOK_RE.search(target)
        if m_vivo:
            model = _humanize_tokens(m_vivo.group(1))
            result.update({
                "displayName": model,
                "group": "个人终端",
                "kind": "笔记本",
                "model": model,
            })
            return result
        m_tp = _THINKPAD_RE.search(target)
        if m_tp:
            model = _humanize_tokens(m_tp.group(1))
            result.update({
                "displayName": model,
                "group": "个人终端",
                "kind": "笔记本",
                "model": model,
            })
            return result

    # 9) Smart home / IoT devices
    for target in probe_targets:
        m_hp = _HOMEPOD_RE.search(target)
        if m_hp:
            model = "HomePod mini" if m_hp.group(1) else "HomePod"
            result.update({
                "displayName": model,
                "group": "智能设备",
                "kind": "智能音箱",
                "model": model,
            })
            return result
        if _XIAOAI_RE.search(target):
            result.update({
                "displayName": "小爱音箱",
                "group": "智能设备",
                "kind": "智能音箱",
                "model": "小爱音箱",
            })
            return result
        if _ESP_RE.search(target):
            model = target
            result.update({
                "displayName": model,
                "group": "智能设备",
                "kind": "物联网设备",
                "model": model,
            })
            return result
        if _TAPO_RE.search(target) or _AQARA_RE.search(target) or _MIJIA_RE.search(target):
            model = _humanize_tokens(target)
            result.update({
                "displayName": model,
                "group": "智能设备",
                "kind": "智能设备",
                "model": model,
            })
            return result

    return result
