"""服务 3 层分级与摘要统计（纯函数，无副作用）。

层级：
- "core": 置顶、容器/应用/网络功能/手工登记、异常 failed、带访问入口 endpoint、或命中核心基础设施白名单。
- "system": 其余未置顶、非 failed、无 endpoint 的底层系统服务。
"""

from __future__ import annotations

from typing import Any

CORE_SERVICE_TYPES = frozenset({"容器服务", "应用服务", "网络功能", "手工登记"})

CORE_INFRA_ALLOWLIST = frozenset({
    "mihomo",
    "mint-client-dns",
    "dnsmasq",
    "pac-proxy",
    "easytier",
    "ssh",
    "sshd",
    "docker",
    "samba",
    "smbd",
    "x11vnc",
    "caddy",
    "nginx",
    "tailscaled",
    "wireguard",
    "avahi-daemon",
    "ufw",
})


def _normalize_service_unit_name(name: Any) -> str:
    if not isinstance(name, str):
        return ""
    text = name.strip().lower()
    if text.endswith(".service"):
        text = text[:-8]
    if "@" in text:
        text = text.split("@", 1)[0]
    return text.strip()


def classify_service_tier(service: dict[str, Any]) -> str:
    """将单条服务分类为 'core' 或 'system'。"""
    if bool(service.get("pinned")):
        return "core"
    if service.get("type") in CORE_SERVICE_TYPES:
        return "core"
    if service.get("state") == "failed":
        return "core"
    endpoint = service.get("endpoint")
    if isinstance(endpoint, str) and endpoint.strip():
        return "core"
    if _normalize_service_unit_name(service.get("name")) in CORE_INFRA_ALLOWLIST:
        return "core"
    return "system"


def summarize_device_services(services: list[dict[str, Any]]) -> dict[str, int]:
    """统计设备服务的核心/系统数量及系统服务状态分布。"""
    core_count = 0
    system_count = 0
    system_failed_count = 0
    system_running_count = 0
    system_idle_count = 0
    system_completed_count = 0

    for svc in services:
        tier = svc.get("tier") or classify_service_tier(svc)
        if tier == "core":
            core_count += 1
        else:
            system_count += 1
            state = svc.get("state")
            if state == "failed":
                system_failed_count += 1
            elif state == "running":
                system_running_count += 1
            elif state == "idle":
                system_idle_count += 1
            elif state == "completed":
                system_completed_count += 1

    return {
        "coreCount": core_count,
        "systemCount": system_count,
        "systemFailedCount": system_failed_count,
        "systemRunningCount": system_running_count,
        "systemIdleCount": system_idle_count,
        "systemCompletedCount": system_completed_count,
    }
