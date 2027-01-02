"""固定只读 Linux 采集命令模板、分段安全解析器、稳定 ID 与主机报告构造函数。

本模块不包含任何动态 shell 拼接、用户输入插入、sudo、写入、环境读取或额外网络访问。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
import re
from typing import Any

from .reports import parse_host_report
from .schema import APIError, MAX_BODY_BYTES
from .ssh_policy import (
    SSHCollectError,
    redact_sensitive_text,
    strip_control_and_ansi,
)

SECTION_PREFIX = "===LAN_SSH_V1:"
SECTION_ORDER: tuple[str, ...] = (
    "META",
    "UNAME",
    "OS_RELEASE",
    "HARDWARE",
    "HOSTNAME",
    "ADDRESSES",
    "SW_VERS",
    "WIN_OS",
    "WIN_CS",
    "SYSTEMD",
    "FALLBACK",
    "LISTENERS",
    "CONTAINERS",
)
RC_MARKER = "__LAN_RC__="

# 固定、零插值的只读 POSIX 命令模板（不含 sudo、写文件、环境变量导出、后台进程或外部网络）。
_PROBE_BASE = (
    "LC_ALL=C; export LC_ALL; "
    "printf '===LAN_SSH_V1:META===\\n'; "
    "printf 'TIME=%s\\n' \"$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || printf '')\"; "
    "printf 'UID=%s\\n' \"$(id -u 2>/dev/null || printf '')\"; "
    "printf '===LAN_SSH_V1:UNAME===\\n'; "
    "printf 'SYSNAME=%s\\n' \"$(uname -s 2>/dev/null || printf '')\"; "
    "printf 'NODENAME=%s\\n' \"$(uname -n 2>/dev/null || printf '')\"; "
    "printf 'RELEASE=%s\\n' \"$(uname -r 2>/dev/null || printf '')\"; "
    "printf 'MACHINE=%s\\n' \"$(uname -m 2>/dev/null || printf '')\"; "
    "printf '===LAN_SSH_V1:OS_RELEASE===\\n'; "
    "if [ -r /etc/os-release ]; then "
    "printf 'FILE=/etc/os-release\\n'; "
    "head -n 100 /etc/os-release 2>/dev/null; "
    "printf '\\n__LAN_RC__=%d\\n' $?; "
    "elif [ -r /usr/lib/os-release ]; then "
    "printf 'FILE=/usr/lib/os-release\\n'; "
    "head -n 100 /usr/lib/os-release 2>/dev/null; "
    "printf '\\n__LAN_RC__=%d\\n' $?; "
    "else "
    "printf 'FILE=MISSING\\n__LAN_RC__=1\\n'; "
    "fi; "
    "printf '===LAN_SSH_V1:SYSTEMD===\\n'; "
    "if command -v systemctl >/dev/null 2>&1; then "
    "printf 'AVAILABLE=1\\n'; "
    "if [ -d /run/systemd/system ]; then "
    "printf 'ACTIVE=1\\n'; "
    "{ systemctl list-units --type=service --all --no-pager --no-legend --plain 2>/dev/null; "
    "printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
    "else "
    "printf 'ACTIVE=0\\n__LAN_RC__=3\\n'; "
    "fi; "
    "else "
    "printf 'AVAILABLE=0\\nACTIVE=0\\n__LAN_RC__=127\\n'; "
    "fi; "
    "printf '===LAN_SSH_V1:FALLBACK===\\n'; "
    "if [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; then "
    "printf 'MANAGER=SKIPPED_SYSTEMD\\n__LAN_RC__=0\\n'; "
    "elif command -v rc-status >/dev/null 2>&1; then "
    "printf 'MANAGER=openrc\\n'; "
    "{ rc-status -a 2>/dev/null; printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
    "elif command -v service >/dev/null 2>&1; then "
    "printf 'MANAGER=sysvinit\\n'; "
    "{ service --status-all 2>&1; printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
    "else "
    "printf 'MANAGER=none\\n__LAN_RC__=127\\n'; "
    "fi; "
    "printf '===LAN_SSH_V1:LISTENERS===\\n'; "
    "if command -v ss >/dev/null 2>&1; then "
    "printf 'AVAILABLE=1\\n'; "
    "{ ss -lntupH 2>/dev/null || ss -lntH 2>/dev/null; printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
    "else "
    "printf 'AVAILABLE=0\\n__LAN_RC__=127\\n'; "
    "fi; "
)

READ_ONLY_LINUX_PROBE_COMMAND: str = (
    _PROBE_BASE
    + "printf '===LAN_SSH_V1:CONTAINERS===\\n'; "
    + "if command -v docker >/dev/null 2>&1; then "
    + "printf 'AVAILABLE=1\\n'; "
    + "{ docker ps -a --no-trunc --format '{{.ID}}\\t{{.Names}}\\t{{.Image}}\\t{{.State}}\\t{{.Status}}\\t{{.Ports}}' 2>&1; "
    + "printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
    + "else "
    + "printf 'AVAILABLE=0\\n__LAN_RC__=127\\n'; "
    + "fi"
)

READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND: str = (
    _PROBE_BASE
    + "printf '===LAN_SSH_V1:CONTAINERS===\\nAVAILABLE=SKIPPED\\n__LAN_RC__=0\\n'"
)

_MULTI_OS_LINUX_EXTRA = (
    "printf '===LAN_SSH_V1:HARDWARE===\\n'; "
    "if [ -r /sys/class/dmi/id/product_name ]; then "
    "printf 'MODEL=%s\\n' \"$(head -n 1 /sys/class/dmi/id/product_name 2>/dev/null || printf '')\"; "
    "elif [ -r /proc/device-tree/model ]; then "
    "printf 'MODEL=%s\\n' \"$(head -n 1 /proc/device-tree/model 2>/dev/null | tr -d '\\000' || printf '')\"; "
    "fi; "
    "printf '===LAN_SSH_V1:HOSTNAME===\\n'; "
    "printf 'NAME=%s\\n' \"$(hostname 2>/dev/null || uname -n 2>/dev/null || printf '')\"; "
    "printf '===LAN_SSH_V1:ADDRESSES===\\n'; "
    "if command -v ip >/dev/null 2>&1; then "
    "ip -4 -o addr show scope global 2>/dev/null | head -n 64; "
    "fi; "
)

_MULTI_OS_DARWIN_BODY = (
    "printf '===LAN_SSH_V1:HARDWARE===\\n'; "
    "printf 'MODEL=%s\\n' \"$(sysctl -n hw.model 2>/dev/null || printf '')\"; "
    "printf '===LAN_SSH_V1:HOSTNAME===\\n'; "
    "printf 'NAME=%s\\n' \"$(scutil --get ComputerName 2>/dev/null || hostname 2>/dev/null || printf '')\"; "
    "printf '===LAN_SSH_V1:ADDRESSES===\\n'; "
    "if command -v ifconfig >/dev/null 2>&1; then "
    "ifconfig 2>/dev/null | head -n 256; "
    "fi; "
    "printf '===LAN_SSH_V1:SW_VERS===\\n'; "
    "if command -v sw_vers >/dev/null 2>&1; then "
    "sw_vers 2>/dev/null; printf '__LAN_RC__=%d\\n' $?; "
    "else printf '__LAN_RC__=127\\n'; fi; "
    "printf '===LAN_SSH_V1:LISTENERS===\\n'; "
    "if command -v lsof >/dev/null 2>&1; then "
    "printf 'FORMAT=lsof\\n'; "
    "{ lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null; printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
    "else printf 'AVAILABLE=0\\n__LAN_RC__=127\\n'; fi; "
)

_MULTI_OS_WIN_POWERSHELL = (
    "powershell -NoProfile -NonInteractive -Command "
    "\"$ErrorActionPreference='SilentlyContinue'; "
    "Write-Output '===LAN_SSH_V1:META==='; "
    "Write-Output ('TIME=' + [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')); "
    "$os = Get-CimInstance Win32_OperatingSystem; "
    "$cs = Get-CimInstance Win32_ComputerSystem; "
    "Write-Output '===LAN_SSH_V1:UNAME==='; "
    "Write-Output 'SYSNAME=Windows_NT'; "
    "Write-Output ('NODENAME=' + $cs.Name); "
    "Write-Output ('RELEASE=' + $os.Version); "
    "Write-Output ('MACHINE=' + $os.OSArchitecture); "
    "Write-Output '===LAN_SSH_V1:HARDWARE==='; "
    "Write-Output ('MODEL=' + $cs.Model); "
    "Write-Output ('MANUFACTURER=' + $cs.Manufacturer); "
    "Write-Output '===LAN_SSH_V1:HOSTNAME==='; "
    "Write-Output ('NAME=' + $cs.Name); "
    "Write-Output '===LAN_SSH_V1:ADDRESSES==='; "
    "Get-NetIPAddress -AddressFamily IPv4,IPv6 | Where-Object { $_.IPAddress -notmatch '^(127\\.|169\\.254\\.|::1$|fe80:)' } | Select-Object -First 64 | ForEach-Object { Write-Output ('IP=' + $_.IPAddress) }; "
    "Write-Output '===LAN_SSH_V1:WIN_OS==='; "
    "Write-Output ('Caption=' + $os.Caption); "
    "Write-Output ('ProductType=' + $os.ProductType); "
    "Write-Output ('Version=' + $os.Version); "
    "Write-Output ('BuildNumber=' + $os.BuildNumber); "
    "Write-Output ('OSArchitecture=' + $os.OSArchitecture); "
    "Write-Output '__LAN_RC__=0'; "
    "Write-Output '===LAN_SSH_V1:WIN_CS==='; "
    "Write-Output ('Model=' + $cs.Model); "
    "Write-Output ('Manufacturer=' + $cs.Manufacturer); "
    "Write-Output ('Name=' + $cs.Name); "
    "Write-Output '__LAN_RC__=0'; "
    "Write-Output '===LAN_SSH_V1:LISTENERS==='; "
    "Write-Output 'FORMAT=win'; "
    "Get-NetTCPConnection -State Listen | Select-Object -First 200 | ForEach-Object { Write-Output ('TCP=' + $_.LocalAddress + ':' + $_.LocalPort + ' PID=' + $_.OwningProcess) }; "
    "Write-Output '__LAN_RC__=0'\""
)


def _build_multi_os_probe_command(*, include_containers: bool) -> str:
    # Avoid nested double quotes inside sh -c "..." so BOTH POSIX shells AND Windows cmd.exe
    # treat the entire POSIX script as one opaque token before falling back to || powershell.
    # Escape $ as \$ and ` as \` for the outer POSIX shell; inner sh expands them normally.
    ctr_block = (
        "printf '===LAN_SSH_V1:CONTAINERS===\\n'; "
        "if command -v docker >/dev/null 2>&1; then "
        "printf 'AVAILABLE=1\\n'; "
        "{ docker ps -a --no-trunc --format '{{.ID}}\\t{{.Names}}\\t{{.Image}}\\t{{.State}}\\t{{.Status}}\\t{{.Ports}}' 2>&1; "
        "printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
        "else "
        "printf 'AVAILABLE=0\\n__LAN_RC__=127\\n'; "
        "fi"
        if include_containers
        else "printf '===LAN_SSH_V1:CONTAINERS===\\nAVAILABLE=SKIPPED\\n__LAN_RC__=0\\n'"
    )
    posix_script = (
        "LC_ALL=C; export LC_ALL; "
        "printf '===LAN_SSH_V1:META===\\n'; "
        "printf 'TIME=%s\\n' $(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || printf ''); "
        "printf 'UID=%s\\n' $(id -u 2>/dev/null || printf ''); "
        "_OS=$(uname -s 2>/dev/null || printf ''); "
        "printf '===LAN_SSH_V1:UNAME===\\n'; "
        "printf 'SYSNAME=%s\\n' $_OS; "
        "printf 'NODENAME=%s\\n' $(uname -n 2>/dev/null || printf ''); "
        "printf 'RELEASE=%s\\n' $(uname -r 2>/dev/null || printf ''); "
        "printf 'MACHINE=%s\\n' $(uname -m 2>/dev/null || printf ''); "
        "if [ x$_OS = xDarwin ]; then "
        "printf '===LAN_SSH_V1:HARDWARE===\\n'; "
        "printf 'MODEL=%s\\n' $(sysctl -n hw.model 2>/dev/null || printf ''); "
        "printf '===LAN_SSH_V1:HOSTNAME===\\n'; "
        "scutil --get ComputerName 2>/dev/null | sed 's/^/NAME=/' || hostname 2>/dev/null | sed 's/^/NAME=/'; "
        "printf '===LAN_SSH_V1:ADDRESSES===\\n'; "
        "if command -v ifconfig >/dev/null 2>&1; then ifconfig 2>/dev/null | head -n 256; fi; "
        "printf '===LAN_SSH_V1:SW_VERS===\\n'; "
        "if command -v sw_vers >/dev/null 2>&1; then sw_vers 2>/dev/null; printf '__LAN_RC__=%d\\n' $?; "
        "else printf '__LAN_RC__=127\\n'; fi; "
        "printf '===LAN_SSH_V1:LISTENERS===\\n'; "
        "if command -v lsof >/dev/null 2>&1; then printf 'FORMAT=lsof\\n'; "
        "{ lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null; printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
        "else printf 'AVAILABLE=0\\n__LAN_RC__=127\\n'; fi; "
        "else "
        "printf '===LAN_SSH_V1:OS_RELEASE===\\n'; "
        "if [ -r /etc/os-release ]; then printf 'FILE=/etc/os-release\\n'; "
        "head -n 100 /etc/os-release 2>/dev/null; printf '\\n__LAN_RC__=%d\\n' $?; "
        "elif [ -r /usr/lib/os-release ]; then printf 'FILE=/usr/lib/os-release\\n'; "
        "head -n 100 /usr/lib/os-release 2>/dev/null; printf '\\n__LAN_RC__=%d\\n' $?; "
        "else printf 'FILE=MISSING\\n__LAN_RC__=1\\n'; fi; "
        "printf '===LAN_SSH_V1:HARDWARE===\\n'; "
        "if [ -r /sys/class/dmi/id/product_name ]; then "
        "head -n 1 /sys/class/dmi/id/product_name 2>/dev/null | sed 's/^/MODEL=/'; "
        "elif [ -r /proc/device-tree/model ]; then "
        "head -n 1 /proc/device-tree/model 2>/dev/null | tr -d '\\000' | sed 's/^/MODEL=/'; "
        "fi; "
        "printf '===LAN_SSH_V1:HOSTNAME===\\n'; "
        "hostname 2>/dev/null | sed 's/^/NAME=/' || uname -n 2>/dev/null | sed 's/^/NAME=/'; "
        "printf '===LAN_SSH_V1:ADDRESSES===\\n'; "
        "if command -v ip >/dev/null 2>&1; then ip -4 -o addr show scope global 2>/dev/null | head -n 64; fi; "
        "printf '===LAN_SSH_V1:SYSTEMD===\\n'; "
        "if command -v systemctl >/dev/null 2>&1; then printf 'AVAILABLE=1\\n'; "
        "if [ -d /run/systemd/system ]; then printf 'ACTIVE=1\\n'; "
        "{ systemctl list-units --type=service --all --no-pager --no-legend --plain 2>/dev/null; "
        "printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
        "else printf 'ACTIVE=0\\n__LAN_RC__=3\\n'; fi; "
        "else printf 'AVAILABLE=0\\nACTIVE=0\\n__LAN_RC__=127\\n'; fi; "
        "printf '===LAN_SSH_V1:FALLBACK===\\n'; "
        "if [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; then "
        "printf 'MANAGER=SKIPPED_SYSTEMD\\n__LAN_RC__=0\\n'; "
        "elif command -v rc-status >/dev/null 2>&1; then printf 'MANAGER=openrc\\n'; "
        "{ rc-status -a 2>/dev/null; printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
        "elif command -v service >/dev/null 2>&1; then printf 'MANAGER=sysvinit\\n'; "
        "{ service --status-all 2>&1; printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
        "else printf 'MANAGER=none\\n__LAN_RC__=127\\n'; fi; "
        "printf '===LAN_SSH_V1:LISTENERS===\\n'; "
        "if command -v ss >/dev/null 2>&1; then printf 'AVAILABLE=1\\n'; "
        "{ ss -lntupH 2>/dev/null || ss -lntH 2>/dev/null; printf '__LAN_RC__=%d\\n' $?; } | head -n 202; "
        "else printf 'AVAILABLE=0\\n__LAN_RC__=127\\n'; fi; "
        + ctr_block
        + "; fi"
    )
    escaped_posix = posix_script.replace("$", "\\$")
    return f'sh -c "{escaped_posix}" || {_MULTI_OS_WIN_POWERSHELL}'


READ_ONLY_MULTI_OS_PROBE_COMMAND: str = _build_multi_os_probe_command(include_containers=True)
READ_ONLY_MULTI_OS_PROBE_NO_CONTAINER_COMMAND: str = _build_multi_os_probe_command(include_containers=False)

_UNIT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.@:-]{1,120}$")
_SAFE_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_.:@/+=-]{1,120}$")
_HOST_PORT_PATTERN = re.compile(
    r"(?:(?P<ip>\[?[0-9a-fA-F:.]*\]?):)?(?P<port>[0-9]{1,5})->(?P<target>[0-9]+)/(?P<proto>tcp|udp)"
)
_SS_USER_PATTERN = re.compile(r'users:\(\("([^"]{1,64})"')
_OPENRC_LINE_PATTERN = re.compile(r"^\s*([A-Za-z0-9_.@-]+)\s+\[\s*([A-Za-z]+)\s*\]")
_SYSV_LINE_PATTERN = re.compile(r"^\s*\[\s*([+\-?])\s*\]\s+([A-Za-z0-9_.@-]+)")
_DOCKER_EXIT_ZERO_PATTERN = re.compile(r"^exited \(0\)(?:\s|$)", re.IGNORECASE)
_DOCKER_EXIT_NONZERO_PATTERN = re.compile(r"^exited \(([1-9][0-9]*)\)(?:\s|$)", re.IGNORECASE)
_HOST_TIME_SKEW_WARN_SECONDS = 300


@dataclass(frozen=True)
class ParsedLinuxProbe:
    """从固定只读命令输出解析出的结构化中间结果。"""

    host_time: str | None
    remote_uid: int | None
    hostname: str | None
    os_raw: dict[str, str]
    os_source_file: str | None
    service_manager: str | None
    system_services_status: str   # "complete" | "partial" | "unavailable"
    container_services_status: str  # "complete" | "partial" | "unavailable" | "permission_denied" | "not_installed" | "skipped"
    services_complete: bool
    services: list[dict[str, Any]]
    service_details: dict[str, dict[str, Any]]
    listeners: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ParsedMultiOSProbe(ParsedLinuxProbe):
    """跨平台（Linux / macOS / Windows）只读 SSH 探测解析结果。"""

    platform: str = "linux"
    hardware_model: str | None = None
    manufacturer: str | None = None
    addresses: list[str] = field(default_factory=list)


_IP4_CIDR_IN_LINE = re.compile(r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})(?:/\d+)?\b")
_IP6_IN_IFCONFIG = re.compile(r"\binet6\s+([0-9a-fA-F:]+)(?:%[A-Za-z0-9_.-]+)?(?:\s+prefixlen|\s|$)")
_GENERIC_HW_MODELS = frozenset({
    "to be filled by o.e.m.",
    "default string",
    "system product name",
    "not specified",
    "unknown",
    "none",
    "n/a",
})


def _clean_hardware_model(raw: str | None, *, secrets: tuple[str, ...]) -> str | None:
    cleaned = _clip_clean(raw, 120, secrets=secrets)
    if not cleaned:
        return None
    if cleaned.strip().lower() in _GENERIC_HW_MODELS:
        return None
    return cleaned


def _parse_hardware_section(lines: list[str], *, secrets: tuple[str, ...]) -> tuple[str | None, str | None]:
    kv = _parse_kv_lines(lines)
    model = _clean_hardware_model(kv.get("MODEL") or kv.get("Model"), secrets=secrets)
    manufacturer = _clean_hardware_model(kv.get("MANUFACTURER") or kv.get("Manufacturer"), secrets=secrets)
    return model, manufacturer


def _parse_hostname_section(lines: list[str], *, secrets: tuple[str, ...]) -> str | None:
    kv = _parse_kv_lines(lines)
    raw = kv.get("NAME") or kv.get("HOSTNAME") or kv.get("Name")
    if not raw and lines:
        for ln in lines:
            st = ln.strip()
            if st and not st.startswith("__LAN_RC__="):
                raw = st
                break
    return _clip_clean(raw, 120, secrets=secrets)


def _is_usable_probe_ip(candidate: str) -> str | None:
    import ipaddress

    text = candidate.strip()
    if not text or "%" in text:
        return None
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return None
    return str(ip)


def _parse_addresses_section(lines: list[str]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def _add(raw_ip: str) -> None:
        norm = _is_usable_probe_ip(raw_ip)
        if norm and norm not in seen and len(found) < 32:
            seen.add(norm)
            found.append(norm)

    for line in lines:
        st = line.strip()
        if not st or st.startswith("__LAN_RC__="):
            continue
        if st.startswith("IP="):
            _add(st[3:])
            continue
        m4 = _IP4_CIDR_IN_LINE.search(st)
        if m4:
            _add(m4.group(1))
            continue
        m6 = _IP6_IN_IFCONFIG.search(st)
        if m6:
            _add(m6.group(1))
            continue
        # Plain IP literal line fallback
        _add(st.split()[0].split("/", 1)[0])
    return found


def _parse_sw_vers_section(lines: list[str], *, secrets: tuple[str, ...]) -> tuple[dict[str, str], int | None]:
    body, rc, _ = _extract_rc(lines)
    raw: dict[str, str] = {}
    for line in body:
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        key = k.strip().lower()
        val = _clip_clean(v, 120, secrets=secrets)
        if not val:
            continue
        if key == "productname":
            raw["productName"] = val
        elif key == "productversion":
            raw["productVersion"] = val
        elif key == "buildversion":
            raw["buildVersion"] = val
    return raw, rc


def _parse_win_os_section(lines: list[str], *, secrets: tuple[str, ...]) -> tuple[dict[str, Any], int | None]:
    body, rc, _ = _extract_rc(lines)
    kv = _parse_kv_lines(body)
    out: dict[str, Any] = {}
    for src_key, dst_key in (
        ("Caption", "caption"),
        ("caption", "caption"),
        ("Version", "version"),
        ("version", "version"),
        ("DisplayVersion", "displayVersion"),
        ("displayVersion", "displayVersion"),
        ("BuildNumber", "buildNumber"),
        ("buildNumber", "buildNumber"),
        ("OSArchitecture", "osArchitecture"),
        ("osArchitecture", "osArchitecture"),
    ):
        val = _clip_clean(kv.get(src_key), 120, secrets=secrets)
        if val and dst_key not in out:
            out[dst_key] = val
    pt_raw = (kv.get("ProductType") or kv.get("productType") or "").strip()
    if pt_raw.isdigit() and int(pt_raw) >= 1:
        out["productType"] = int(pt_raw)
    return out, rc


def _parse_win_cs_section(lines: list[str], *, secrets: tuple[str, ...]) -> tuple[str | None, str | None, str | None]:
    body, _, _ = _extract_rc(lines)
    kv = _parse_kv_lines(body)
    model = _clean_hardware_model(kv.get("Model") or kv.get("model"), secrets=secrets)
    manufacturer = _clean_hardware_model(kv.get("Manufacturer") or kv.get("manufacturer"), secrets=secrets)
    name = _clip_clean(kv.get("Name") or kv.get("name"), 120, secrets=secrets)
    return model, manufacturer, name


def _parse_macos_listeners(lines: list[str]) -> list[dict[str, Any]]:
    body, rc, truncated = _extract_rc(lines)
    if rc not in (0, None) and not truncated:
        return []
    listeners: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for line in body:
        st = line.strip()
        if not st or st.startswith("FORMAT=") or st.startswith("COMMAND "):
            continue
        parts = st.split()
        if len(parts) < 9:
            continue
        prog = parts[0][:64].lower()
        name_field = parts[8]
        if ":" not in name_field:
            continue
        key = ("tcp", name_field[:120])
        if key in seen:
            continue
        seen.add(key)
        listeners.append({
            "protocol": "tcp",
            "local": name_field[:120],
            "program": prog,
        })
        if len(listeners) >= 200:
            break
    return listeners


def _parse_windows_listeners(lines: list[str]) -> list[dict[str, Any]]:
    body, rc, truncated = _extract_rc(lines)
    if rc not in (0, None) and not truncated:
        return []
    listeners: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in body:
        st = line.strip()
        if not st or st.startswith("FORMAT="):
            continue
        if st.startswith("TCP="):
            addr_part = st[4:].split()[0].strip()
            if ":" in addr_part and addr_part not in seen:
                seen.add(addr_part)
                listeners.append({
                    "protocol": "tcp",
                    "local": addr_part[:120],
                    "program": None,
                })
        if len(listeners) >= 200:
            break
    return listeners


def stable_service_id(device_id: str, scope: str, identifier: str) -> str:
    """为每台主机上的每个服务生成跨重试稳定且全局唯一的 ID。

    满足 lan/schema.py ID_PATTERN（^[a-z0-9][a-z0-9_-]{0,63}$）。
    """
    prefix_map = {
        "systemd": "sys",
        "openrc": "rc",
        "sysvinit": "init",
        "docker": "ctr",
    }
    prefix = prefix_map.get(scope, "svc")
    norm = f"{device_id}|{scope}|{identifier.strip().lower()}"
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    return f"svc-{prefix}-{digest}"


def _clip_clean(text: str | None, max_len: int, *, secrets: tuple[str, ...] = ()) -> str | None:
    if text is None:
        return None
    cleaned = strip_control_and_ansi(text).strip()
    if not cleaned:
        return None
    cleaned = redact_sensitive_text(cleaned, extra_secrets=secrets)
    cleaned = cleaned.replace("\n", " ").replace("\r", " ").strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _parse_sections(raw_stdout: str) -> dict[str, list[str]]:
    """按严格单调顺序切分协议段，防止服务描述伪造段标记覆盖前面的元数据。"""
    cleaned = strip_control_and_ansi(raw_stdout).replace("\r\n", "\n").replace("\r", "\n")
    sections: dict[str, list[str]] = {}
    current: str | None = None
    expected_idx = 0

    for line in cleaned.split("\n"):
        if line.startswith(SECTION_PREFIX) and line.endswith("==="):
            name = line[len(SECTION_PREFIX):-3]
            if name in SECTION_ORDER:
                idx = SECTION_ORDER.index(name)
                if idx >= expected_idx and name not in sections:
                    current = name
                    expected_idx = idx + 1
                    sections[current] = []
                    continue
        if current is not None:
            sections[current].append(line)
    return sections


def _extract_rc(lines: list[str]) -> tuple[list[str], int | None, bool]:
    """拆分段正文与 __LAN_RC__=<code>。缺失 RC 视为被 head 截断或异常。"""
    body: list[str] = []
    rc: int | None = None
    for line in lines:
        if line.startswith(RC_MARKER):
            raw = line[len(RC_MARKER):].strip()
            if raw.isdigit():
                rc = int(raw)
                break
        body.append(line)
    # 忽略尾部空行
    while body and not body[-1].strip():
        body.pop()
    truncated = rc is None
    return body, rc, truncated


def _parse_kv_lines(lines: list[str]) -> dict[str, str]:
    data: dict[str, str] = {}
    for line in lines:
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        key = k.strip()
        if key:
            data[key] = v.strip()
    return data


def _unquote_os_release(value: str) -> str:
    val = value.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        quote = val[0]
        inner = val[1:-1]
        if quote == '"':
            inner = inner.replace(r"\"", '"').replace(r"\\", "\\").replace(r"\$", "$").replace(r"\`", "`")
        return inner
    return val


def _parse_os_release(lines: list[str], *, secrets: tuple[str, ...]) -> tuple[str | None, dict[str, str], int | None]:
    body, rc, _ = _extract_rc(lines)
    source_file: str | None = None
    fields: dict[str, str] = {}
    allowed_keys = {
        "ID": "ID",
        "VERSION_ID": "VERSION_ID",
        "PRETTY_NAME": "PRETTY_NAME",
        "NAME": "PRETTY_NAME",
        "ID_LIKE": "ID_LIKE",
        "BUILD_ID": "BUILD_ID",
    }
    for line in body:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("FILE="):
            val = stripped[5:].strip()
            source_file = None if val == "MISSING" else _clip_clean(val, 64, secrets=secrets)
            continue
        if "=" not in stripped:
            continue
        key, _, raw_val = stripped.partition("=")
        key = key.strip()
        if key not in allowed_keys:
            continue
        target_key = allowed_keys[key]
        if key == "NAME" and "PRETTY_NAME" in fields:
            continue
        cleaned = _clip_clean(_unquote_os_release(raw_val), 120, secrets=secrets)
        if cleaned is not None:
            fields[target_key] = cleaned
    return source_file, fields, rc


def _map_systemd_state(active: str, sub: str, load: str) -> str:
    act = active.lower()
    sub_l = sub.lower()
    load_l = load.lower()
    if act == "failed" or sub_l == "failed":
        return "failed"
    if load_l == "masked":
        return "idle"
    if act == "active":
        if sub_l == "running":
            return "running"
        if sub_l == "exited":
            return "completed"
        if sub_l in ("waiting", "listening"):
            return "registered"
        return "unknown"
    if act == "inactive":
        return "idle"
    return "unknown"


def _parse_listeners(lines: list[str]) -> tuple[list[dict[str, Any]], dict[str, list[str]], bool]:
    body, rc, truncated = _extract_rc(lines)
    meta = _parse_kv_lines(body[:1]) if body and body[0].startswith("AVAILABLE=") else {}
    if meta.get("AVAILABLE") == "0":
        return [], {}, False
    content = body[1:] if meta else body
    listeners: list[dict[str, Any]] = []
    by_proc: dict[str, list[str]] = {}
    if rc != 0 and not truncated:
        return [], {}, False
    for line in content:
        parts = line.split()
        if len(parts) < 5:
            continue
        proto_or_state = parts[0].lower()
        if proto_or_state in ("tcp", "udp"):
            if len(parts) < 6:
                continue
            proto = proto_or_state
            local_addr = parts[4]
        elif proto_or_state in ("listen", "unconn"):
            proto = "tcp" if proto_or_state == "listen" else "udp"
            local_addr = parts[3]
        else:
            continue
        if len(local_addr) > 120 or ":" not in local_addr:
            continue
        prog_match = _SS_USER_PATTERN.search(line)
        prog_name = prog_match.group(1).lower() if prog_match else None
        listeners.append({
            "protocol": proto,
            "local": local_addr,
            "program": prog_name,
        })
        if prog_name:
            endpoints = by_proc.setdefault(prog_name, [])
            if local_addr not in endpoints:
                endpoints.append(local_addr)
    return listeners[:200], by_proc, truncated or len(listeners) > 200


def _match_unit_endpoint(unit_name: str, listeners_by_proc: dict[str, list[str]]) -> str | None:
    """仅在 ss 明确返回同进程名监听时关联服务入口，不做端口猜测。"""
    if not listeners_by_proc:
        return None
    base = unit_name.lower()
    if base.endswith(".service"):
        base = base[:-8]
    if "@" in base:
        base = base.split("@", 1)[0]
    candidates = [base]
    if base == "ssh":
        candidates.append("sshd")
    elif base == "sshd":
        candidates.append("ssh")
    for cand in candidates:
        eps = listeners_by_proc.get(cand)
        if eps:
            return eps[0][:240]
    return None


def _parse_docker_ports(raw_ports: str, target_host: str) -> str | None:
    if not raw_ports:
        return None
    for match in _HOST_PORT_PATTERN.finditer(raw_ports):
        port = match.group("port")
        raw_ip = match.group("ip") or ""
        if raw_ip in ("0.0.0.0", "[::]", "::", ""):
            return f"{target_host}:{port}"
        if raw_ip.startswith("[") and raw_ip.endswith("]"):
            return f"{raw_ip}:{port}"
        if ":" in raw_ip:
            return f"[{raw_ip}]:{port}"
        return f"{raw_ip}:{port}"
    return None


def _parse_systemd_section(
    lines: list[str],
    *,
    device_id: str,
    source: str,
    observed_at: str,
    max_services: int,
    listeners_by_proc: dict[str, list[str]],
    secrets: tuple[str, ...],
) -> tuple[str, str, list[dict[str, Any]], dict[str, dict[str, Any]], list[str], list[str]]:
    """返回 (manager_name, status, services, details, warnings, limitations)。"""
    body, rc, truncated = _extract_rc(lines)
    kv = _parse_kv_lines(body[:2])
    available = kv.get("AVAILABLE") == "1"
    active = kv.get("ACTIVE") == "1"
    if not available or not active:
        return "", "unavailable", [], {}, [], ["目标主机未运行 systemd（或当前用户无法探测 /run/systemd/system）"]

    data_lines = [ln for ln in body if not (ln.startswith("AVAILABLE=") or ln.startswith("ACTIVE="))]
    if not truncated and rc not in (0, None):
        return "systemd", "unavailable", [], {}, [], ["当前用户执行 systemctl 只读查询失败（可能权限受限或 D-Bus 不可用）"]
    if rc is None and not truncated:
        return "systemd", "unavailable", [], {}, [], ["systemd 输出缺少结束标记，未将其视为空服务清单"]

    services: list[dict[str, Any]] = []
    details: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    limitations: list[str] = []
    seen_ids: set[str] = set()
    skipped_not_found = 0
    partial = truncated

    for raw_line in data_lines:
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 4)
        if len(parts) < 4:
            warnings.append("忽略了一条格式异常的 systemd 输出行")
            partial = True
            continue
        unit, load, active_s, sub = parts[0], parts[1], parts[2], parts[3]
        if not _UNIT_NAME_PATTERN.fullmatch(unit):
            warnings.append("忽略了一个包含非法字符的 systemd 单位名")
            partial = True
            continue
        if load.lower() == "not-found":
            skipped_not_found += 1
            continue
        if len(services) >= max_services:
            partial = True
            break
        sid = stable_service_id(device_id, "systemd", unit)
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        desc = _clip_clean(parts[4] if len(parts) > 4 else None, 160, secrets=secrets)
        endpoint = _match_unit_endpoint(unit, listeners_by_proc)
        state = _map_systemd_state(active_s, sub, load)
        services.append({
            "id": sid,
            "name": unit[:120],
            "type": "系统服务",
            "version": None,
            "environment": "宿主",
            "endpoint": endpoint,
            "source": source,
            "at": observed_at,
            "pinned": False,
            "state": state,
            "confirmation": "confirmed",
            "checks": [],
        })
        details[sid] = {
            "scope": "systemd",
            "unit": unit,
            "load": load.lower()[:32],
            "active": active_s.lower()[:32],
            "sub": sub.lower()[:32],
            "description": desc,
        }

    if skipped_not_found:
        warnings.append(f"已忽略 {skipped_not_found} 个 not-found 占位 systemd 单位")
    if partial:
        limitations.append("systemd 服务清单超过上限或存在异常行，本次结果标记为部分采集（不会删除已有服务）")
        return "systemd", "partial", services, details, warnings, limitations
    return "systemd", "complete", services, details, warnings, limitations


def _parse_fallback_section(
    lines: list[str],
    *,
    device_id: str,
    source: str,
    observed_at: str,
    max_services: int,
) -> tuple[str | None, str, list[dict[str, Any]], dict[str, dict[str, Any]], list[str], list[str]]:
    body, rc, truncated = _extract_rc(lines)
    kv = _parse_kv_lines(body[:1])
    manager = kv.get("MANAGER", "none")
    if manager == "SKIPPED_SYSTEMD":
        return None, "unavailable", [], {}, [], []
    if manager == "none":
        return None, "unavailable", [], {}, [], ["目标主机无可用 systemd、OpenRC 或 SysVinit 服务管理器，无法采集系统服务"]

    data_lines = [ln for ln in body if not ln.startswith("MANAGER=")]
    services: list[dict[str, Any]] = []
    details: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    limitations: list[str] = []
    seen_ids: set[str] = set()
    partial = truncated

    if manager == "openrc":
        if not truncated and rc not in (0, None):
            return "openrc", "unavailable", [], {}, [], ["OpenRC rc-status 执行失败（可能权限受限）"]
        for raw_line in data_lines:
            m = _OPENRC_LINE_PATTERN.match(raw_line)
            if not m:
                continue
            name, raw_state = m.group(1), m.group(2).lower()
            if len(services) >= max_services:
                partial = True
                break
            state = (
                "running" if raw_state == "started"
                else "failed" if raw_state == "crashed"
                else "stopped" if raw_state in ("stopped", "inactive")
                else "unknown"
            )
            sid = stable_service_id(device_id, "openrc", name)
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            services.append({
                "id": sid,
                "name": name[:120],
                "type": "系统服务",
                "version": None,
                "environment": "宿主",
                "endpoint": None,
                "source": source,
                "at": observed_at,
                "pinned": False,
                "state": state,
                "confirmation": "confirmed",
                "checks": [],
            })
            details[sid] = {"scope": "openrc", "rawState": raw_state}
    elif manager == "sysvinit":
        if not truncated and rc not in (0, None):
            return "sysvinit", "unavailable", [], {}, [], ["SysVinit service --status-all 执行失败（可能权限受限）"]
        for raw_line in data_lines:
            m = _SYSV_LINE_PATTERN.match(raw_line)
            if not m:
                continue
            symbol, name = m.group(1), m.group(2)
            if len(services) >= max_services:
                partial = True
                break
            state = "running" if symbol == "+" else ("stopped" if symbol == "-" else "unknown")
            sid = stable_service_id(device_id, "sysvinit", name)
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            services.append({
                "id": sid,
                "name": name[:120],
                "type": "系统服务",
                "version": None,
                "environment": "宿主",
                "endpoint": None,
                "source": source,
                "at": observed_at,
                "pinned": False,
                "state": state,
                "confirmation": "confirmed",
                "checks": [],
            })
            details[sid] = {"scope": "sysvinit", "rawState": symbol}
    else:
        return None, "unavailable", [], {}, [], [f"未识别的服务管理器：{manager}"]

    if not services and not truncated:
        # 降级路径下空结果保持保守，不误标为完整 0 项。
        limitations.append(f"使用降级只读来源 {manager} 未解析到服务条目，已保留为不可用/未确认")
        return manager, "unavailable", [], {}, warnings, limitations
    if partial:
        limitations.append(f"{manager} 服务清单超过上限，本次结果标记为部分采集")
        return manager, "partial", services, details, warnings, limitations
    warnings.append(f"主机无 systemd，已通过只读降级来源 {manager} 采集系统服务")
    return manager, "partial", services, details, warnings, limitations


def _map_container_state(raw_state: str, raw_status: str) -> str:
    """仅基于 Docker 明确状态与退出码映射容器状态，不按容器名称猜测。

    - running -> running
    - exited 且 Status 明确为 Exited (0) -> completed
    - exited 且 Status 明确为 Exited (非零正整数) -> failed
    - dead（Docker 运行/移除失败语义，区别于 systemd 的 inactive/dead 空闲）-> failed
    - exited（缺失、前导零或无法确认退出码）-> stopped（无明确失败/成功证据）
    - created -> registered
    - 其他/未知状态 -> unknown
    """
    st = raw_state.strip().lower()
    if st == "running":
        return "running"
    if st == "exited":
        status_clean = strip_control_and_ansi(raw_status).strip()
        if _DOCKER_EXIT_ZERO_PATTERN.match(status_clean):
            return "completed"
        if _DOCKER_EXIT_NONZERO_PATTERN.match(status_clean):
            return "failed"
        return "stopped"
    if st == "dead":
        return "failed"
    if st == "created":
        return "registered"
    return "unknown"


def _parse_containers_section(
    lines: list[str],
    *,
    device_id: str,
    host: str,
    source: str,
    observed_at: str,
    max_services: int,
    include_containers: bool,
    secrets: tuple[str, ...],
) -> tuple[str, list[dict[str, Any]], dict[str, dict[str, Any]], list[str], list[str]]:
    if not include_containers:
        return "skipped", [], {}, [], []
    body, rc, truncated = _extract_rc(lines)
    kv = _parse_kv_lines(body[:1])
    avail = kv.get("AVAILABLE", "0")
    if avail == "SKIPPED":
        return "skipped", [], {}, [], []
    if avail == "0":
        return "not_installed", [], {}, [], []

    data_lines = [ln for ln in body if not ln.startswith("AVAILABLE=")]
    if not truncated and rc not in (0, None):
        lower_joined = "\n".join(data_lines).lower()
        if "permission denied" in lower_joined or "got permission denied" in lower_joined:
            return (
                "permission_denied",
                [],
                {},
                [],
                ["当前 SSH 用户无权限读取 Docker（容器归属已标记为不可用，未创建假服务，也无需授予 root 或 Docker socket）"],
            )
        if "cannot connect" in lower_joined or "no such file or directory" in lower_joined or "is the docker daemon running" in lower_joined:
            return (
                "unavailable",
                [],
                {},
                [],
                ["Docker 守护进程不可达或未运行（容器归属已标记为不可用）"],
            )
        return (
            "unavailable",
            [],
            {},
            [],
            ["Docker 只读查询失败（容器归属已标记为不可用）"],
        )

    services: list[dict[str, Any]] = []
    details: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    limitations: list[str] = []
    seen_ids: set[str] = set()
    partial = truncated

    for raw_line in data_lines:
        if not raw_line.strip():
            continue
        cols = raw_line.split("\t")
        if len(cols) < 5:
            partial = True
            warnings.append("忽略了一条格式异常的容器输出行")
            continue
        cid, cname, image, raw_state, raw_status = cols[0], cols[1], cols[2], cols[3], cols[4]
        raw_ports = cols[5] if len(cols) > 5 else ""
        if len(services) >= max_services:
            partial = True
            break
        safe_name = _clip_clean(cname, 120, secrets=secrets) or _clip_clean(cid[:12], 120, secrets=secrets)
        if not safe_name:
            continue
        ident = safe_name.lstrip("/")
        sid = stable_service_id(device_id, "docker", ident)
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        st = raw_state.strip().lower()
        state = _map_container_state(raw_state, raw_status)
        safe_image = _clip_clean(image, 80, secrets=secrets)
        endpoint = _parse_docker_ports(raw_ports, host)
        services.append({
            "id": sid,
            "name": ident[:120],
            "type": "容器服务",
            "version": safe_image,
            "environment": "容器",
            "endpoint": endpoint,
            "source": source,
            "at": observed_at,
            "pinned": False,
            "state": state,
            "confirmation": "confirmed",
            "checks": [],
        })
        details[sid] = {
            "scope": "docker",
            "containerId": _clip_clean(cid[:16], 32, secrets=secrets),
            "image": safe_image,
            "state": st[:32],
            "status": _clip_clean(raw_status, 80, secrets=secrets),
        }

    if partial:
        limitations.append("容器服务清单超过上限或存在异常行，本次结果标记为部分采集")
        return "partial", services, details, warnings, limitations
    return "complete", services, details, warnings, limitations


def parse_probe_stdout(
    raw_stdout: str,
    *,
    device_id: str,
    host: str,
    source: str,
    observed_at: str,
    max_services: int = 200,
    include_containers: bool = True,
    extra_secrets: tuple[str, ...] = (),
    allow_multi_os: bool = False,
) -> ParsedLinuxProbe:
    """解析固定只读探测输出为结构化主机信息与服务清单。

    allow_multi_os=False（默认）时保持严格 Linux-only 契约，非 Linux 抛出 unsupported_os；
    allow_multi_os=True 时自动识别 Linux、macOS（Darwin）与 Windows（OpenSSH），返回 ParsedMultiOSProbe。
    """
    if not isinstance(raw_stdout, str) or not raw_stdout.strip():
        raise SSHCollectError("malformed_output", "目标主机返回空输出，无法解析系统信息", http_status=502)

    sections = _parse_sections(raw_stdout)
    has_win_os = "WIN_OS" in sections
    has_sw_vers = "SW_VERS" in sections
    if "UNAME" not in sections and not (allow_multi_os and has_win_os):
        raise SSHCollectError(
            "malformed_output",
            "目标主机输出缺少必要的协议分段（UNAME/OS_RELEASE）",
            http_status=502,
        )
    if not allow_multi_os and "OS_RELEASE" not in sections:
        raise SSHCollectError(
            "malformed_output",
            "目标主机输出缺少必要的协议分段（UNAME/OS_RELEASE）",
            http_status=502,
        )

    warnings: list[str] = []
    limitations: list[str] = []

    meta = _parse_kv_lines(sections.get("META", []))
    host_time = _clip_clean(meta.get("TIME"), 40, secrets=extra_secrets)
    remote_uid: int | None = None
    if meta.get("UID", "").isdigit():
        remote_uid = int(meta["UID"])

    if host_time:
        try:
            host_dt = datetime.fromisoformat(host_time[:-1] + "+00:00" if host_time.endswith("Z") else host_time)
            obs_dt = datetime.fromisoformat(observed_at[:-1] + "+00:00" if observed_at.endswith("Z") else observed_at)
            if host_dt.tzinfo is not None and obs_dt.tzinfo is not None:
                skew = abs((host_dt.astimezone(UTC) - obs_dt.astimezone(UTC)).total_seconds())
                if skew > _HOST_TIME_SKEW_WARN_SECONDS:
                    warnings.append(f"目标主机时钟与采集端偏差约 {int(skew)} 秒，报告已使用采集端 UTC 时间")
        except ValueError:
            warnings.append("目标主机返回的时间格式无法解析，已使用采集端 UTC 时间")

    uname = _parse_kv_lines(sections.get("UNAME", []))
    sysname = _clip_clean(uname.get("SYSNAME"), 64, secrets=extra_secrets)
    if not sysname and allow_multi_os and has_win_os:
        sysname = "Windows_NT"
    if not sysname:
        raise SSHCollectError("malformed_output", "无法读取 uname -s 系统类型", http_status=502)

    sys_lower = sysname.lower()
    is_darwin = sys_lower == "darwin" or (allow_multi_os and has_sw_vers and sys_lower != "linux")
    is_windows = sys_lower in ("windows_nt", "windows") or sys_lower.startswith(("cygwin", "mingw", "msys")) or (allow_multi_os and has_win_os)

    if sys_lower != "linux" and not (allow_multi_os and (is_darwin or is_windows)):
        raise SSHCollectError(
            "unsupported_os",
            f"目标主机系统不是 Linux（uname -s={sysname}），其他操作系统仅需第一层在线观测",
            http_status=422,
            details={"sysname": sysname},
        )

    if allow_multi_os and is_darwin:
        hw_model, manufacturer = _parse_hardware_section(sections.get("HARDWARE", []), secrets=extra_secrets)
        comp_name = _parse_hostname_section(sections.get("HOSTNAME", []), secrets=extra_secrets)
        hostname = comp_name or _clip_clean(uname.get("NODENAME"), 120, secrets=extra_secrets)
        kernel = _clip_clean(uname.get("RELEASE"), 120, secrets=extra_secrets)
        machine = _clip_clean(uname.get("MACHINE"), 120, secrets=extra_secrets)
        sw_vers, sw_rc = _parse_sw_vers_section(sections.get("SW_VERS", []), secrets=extra_secrets)
        os_raw_mac: dict[str, Any] = dict(sw_vers)
        if not os_raw_mac or sw_rc not in (0, None):
            warnings.append("未能完整读取 macOS sw_vers 信息，仅保留内核与架构")
            os_raw_mac.setdefault("productName", "macOS")
        if kernel:
            os_raw_mac["kernel"] = kernel
        if machine:
            os_raw_mac["cpuArch"] = machine
            os_raw_mac["arch"] = machine
        addresses = _parse_addresses_section(sections.get("ADDRESSES", []))
        listeners = _parse_macos_listeners(sections.get("LISTENERS", []))
        return ParsedMultiOSProbe(
            host_time=host_time,
            remote_uid=remote_uid,
            hostname=hostname,
            os_raw=os_raw_mac,
            os_source_file="sw_vers" if sw_vers else None,
            service_manager=None,
            system_services_status="unavailable",
            container_services_status="not_installed",
            services_complete=False,
            services=[],
            service_details={},
            listeners=listeners,
            warnings=warnings,
            limitations=["macOS 只读 SSH 探测已采集系统与硬件信息；系统服务列表暂不自动采集"],
            platform="macos",
            hardware_model=hw_model,
            manufacturer=manufacturer or "Apple",
            addresses=addresses,
        )

    if allow_multi_os and is_windows:
        hw_model, manufacturer = _parse_hardware_section(sections.get("HARDWARE", []), secrets=extra_secrets)
        cs_model, cs_mfg, cs_name = _parse_win_cs_section(sections.get("WIN_CS", []), secrets=extra_secrets)
        hw_model = hw_model or cs_model
        manufacturer = manufacturer or cs_mfg
        comp_name = _parse_hostname_section(sections.get("HOSTNAME", []), secrets=extra_secrets)
        hostname = comp_name or cs_name or _clip_clean(uname.get("NODENAME"), 120, secrets=extra_secrets)
        win_os, win_rc = _parse_win_os_section(sections.get("WIN_OS", []), secrets=extra_secrets)
        if not win_os or win_rc not in (0, None):
            warnings.append("未能完整读取 Windows Win32_OperatingSystem 信息")
            win_os.setdefault("caption", "Windows")
        machine = _clip_clean(uname.get("MACHINE"), 120, secrets=extra_secrets)
        if machine and "osArchitecture" not in win_os:
            win_os["osArchitecture"] = machine
        addresses = _parse_addresses_section(sections.get("ADDRESSES", []))
        listeners = _parse_windows_listeners(sections.get("LISTENERS", []))
        return ParsedMultiOSProbe(
            host_time=host_time,
            remote_uid=remote_uid,
            hostname=hostname,
            os_raw=win_os,
            os_source_file="Win32_OperatingSystem" if win_os else None,
            service_manager=None,
            system_services_status="unavailable",
            container_services_status="not_installed",
            services_complete=False,
            services=[],
            service_details={},
            listeners=listeners,
            warnings=warnings,
            limitations=["Windows OpenSSH 只读探测已采集系统与硬件信息；系统服务列表暂不自动采集"],
            platform="windows",
            hardware_model=hw_model,
            manufacturer=manufacturer,
            addresses=addresses,
        )

    if allow_multi_os and "OS_RELEASE" not in sections:
        raise SSHCollectError(
            "malformed_output",
            "目标主机输出缺少必要的协议分段（UNAME/OS_RELEASE）",
            http_status=502,
        )

    hostname = _clip_clean(uname.get("NODENAME"), 120, secrets=extra_secrets)
    if allow_multi_os:
        explicit_hostname = _parse_hostname_section(sections.get("HOSTNAME", []), secrets=extra_secrets)
        if explicit_hostname:
            hostname = explicit_hostname
    kernel = _clip_clean(uname.get("RELEASE"), 120, secrets=extra_secrets)
    machine = _clip_clean(uname.get("MACHINE"), 120, secrets=extra_secrets)

    os_file, os_raw, os_rc = _parse_os_release(sections.get("OS_RELEASE", []), secrets=extra_secrets)
    if os_rc not in (0, None) or not os_raw:
        warnings.append("未能从 /etc/os-release 或 /usr/lib/os-release 读取发行版详情，仅保留内核与架构")
    if kernel:
        os_raw["kernel"] = kernel
    if machine:
        os_raw["cpuArch"] = machine
        os_raw["arch"] = machine

    listeners, listeners_by_proc, listeners_truncated = _parse_listeners(sections.get("LISTENERS", []))
    if listeners_truncated:
        warnings.append("监听端口列表超过 200 项，已截断仅作参考")

    manager, sys_status, sys_services, sys_details, sys_w, sys_l = _parse_systemd_section(
        sections.get("SYSTEMD", []),
        device_id=device_id,
        source=source,
        observed_at=observed_at,
        max_services=max_services,
        listeners_by_proc=listeners_by_proc,
        secrets=extra_secrets,
    )
    warnings.extend(sys_w)
    limitations.extend(sys_l)

    if sys_status == "unavailable" and not manager:
        fb_manager, fb_status, fb_services, fb_details, fb_w, fb_l = _parse_fallback_section(
            sections.get("FALLBACK", []),
            device_id=device_id,
            source=source,
            observed_at=observed_at,
            max_services=max_services,
        )
        if fb_manager:
            manager = fb_manager
            sys_status = fb_status
            sys_services = fb_services
            sys_details = fb_details
            # 替换 systemd 不可用提示为更准确的降级说明
            limitations = [m for m in limitations if "未运行 systemd" not in m]
        warnings.extend(fb_w)
        limitations.extend(fb_l)

    remaining_budget = max(0, max_services - len(sys_services))
    ctr_status, ctr_services, ctr_details, ctr_w, ctr_l = _parse_containers_section(
        sections.get("CONTAINERS", []),
        device_id=device_id,
        host=host,
        source=source,
        observed_at=observed_at,
        max_services=remaining_budget if remaining_budget > 0 else 0,
        include_containers=include_containers,
        secrets=extra_secrets,
    )
    if remaining_budget == 0 and ctr_services:
        ctr_status = "partial"
        ctr_l.append("系统与容器服务总数已达 200 项上限，部分容器服务未纳入")
    warnings.extend(ctr_w)
    limitations.extend(ctr_l)

    combined_services = sys_services + ctr_services
    combined_details = {**sys_details, **ctr_details}

    # 只有在系统服务完整且容器未处于部分/权限受限/异常状态时，才允许声明 servicesCollected=true。
    services_complete = (
        sys_status == "complete"
        and ctr_status in ("complete", "not_installed", "skipped")
    )

    if allow_multi_os:
        hw_model, manufacturer = _parse_hardware_section(sections.get("HARDWARE", []), secrets=extra_secrets)
        addresses = _parse_addresses_section(sections.get("ADDRESSES", []))
        return ParsedMultiOSProbe(
            host_time=host_time,
            remote_uid=remote_uid,
            hostname=hostname,
            os_raw=os_raw,
            os_source_file=os_file,
            service_manager=manager or None,
            system_services_status=sys_status,
            container_services_status=ctr_status,
            services_complete=services_complete,
            services=combined_services,
            service_details=combined_details,
            listeners=listeners,
            warnings=warnings,
            limitations=limitations,
            platform="linux",
            hardware_model=hw_model,
            manufacturer=manufacturer,
            addresses=addresses,
        )

    return ParsedLinuxProbe(
        host_time=host_time,
        remote_uid=remote_uid,
        hostname=hostname,
        os_raw=os_raw,
        os_source_file=os_file,
        service_manager=manager or None,
        system_services_status=sys_status,
        container_services_status=ctr_status,
        services_complete=services_complete,
        services=combined_services,
        service_details=combined_details,
        listeners=listeners,
        warnings=warnings,
        limitations=limitations,
    )


def parse_multi_os_probe_stdout(
    raw_stdout: str,
    *,
    device_id: str,
    host: str,
    source: str,
    observed_at: str,
    max_services: int = 200,
    include_containers: bool = True,
    extra_secrets: tuple[str, ...] = (),
) -> ParsedMultiOSProbe:
    """跨平台（Linux / macOS / Windows）解析入口，返回 ParsedMultiOSProbe。"""
    parsed = parse_probe_stdout(
        raw_stdout,
        device_id=device_id,
        host=host,
        source=source,
        observed_at=observed_at,
        max_services=max_services,
        include_containers=include_containers,
        extra_secrets=extra_secrets,
        allow_multi_os=True,
    )
    assert isinstance(parsed, ParsedMultiOSProbe)
    return parsed


def build_multi_os_host_report(
    parsed: ParsedLinuxProbe,
    *,
    revision: int,
    source: str,
    observed_at: str,
    include_addresses: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """按 lan/reports.py 规范构造跨平台（Linux / macOS / Windows）只读主机报告。"""
    platform = str(getattr(parsed, "platform", "linux") or "linux").lower()
    if platform not in ("linux", "macos", "windows"):
        platform = "linux"
    hw_model = getattr(parsed, "hardware_model", None)
    addresses = list(getattr(parsed, "addresses", []) or [])

    report_body: dict[str, Any] = {
        "platform": platform,
        "os": dict(parsed.os_raw),
    }
    if parsed.hostname:
        report_body["hostname"] = parsed.hostname
    if hw_model:
        report_body["hardwareModel"] = hw_model
    if include_addresses and addresses:
        report_body["addresses"] = addresses

    if parsed.services_complete:
        report_body["servicesCollected"] = True
        report_body["services"] = list(parsed.services)
    elif parsed.services:
        report_body["services"] = list(parsed.services)
    else:
        report_body["servicesCollected"] = False

    note_parts = [p for p in parsed.limitations if p]
    if note_parts:
        report_body["notes"] = "；".join(note_parts)[:1000]

    payload: dict[str, Any] = {
        "revision": revision,
        "provenance": "collected",
        "source": source,
        "reportedAt": observed_at,
        "report": report_body,
    }

    import json

    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_BODY_BYTES and "notes" in report_body:
        report_body.pop("notes", None)
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_BODY_BYTES:
        raise SSHCollectError(
            "output_limit_exceeded",
            "生成的结构化报告超出接口请求体大小上限（256 KiB）",
            http_status=502,
        )

    try:
        validated = parse_host_report(payload)
    except APIError as err:
        raise SSHCollectError(
            "report_validation_failed",
            f"生成的跨平台主机报告未通过契约校验：{err.message}",
            http_status=500,
            details={"apiCode": err.code},
        ) from None
    return payload, validated


def build_linux_host_report(
    parsed: ParsedLinuxProbe,
    *,
    revision: int,
    source: str,
    observed_at: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """按 lan/reports.py 规范构造带时区的只读 Linux 主机报告，并用 parse_host_report 校验。

    关键约束：
    1. 不包含 ``addresses``，避免覆盖设备已登记的多地址/Overlay 地址记录。
    2. 完整采集（services_complete=True）时才显式写入 ``servicesCollected=True``。
    3. 部分采集且有服务时省略 ``servicesCollected``，促使 store 使用 source_merge，绝不误删旧服务。
    4. 无法获取且无服务时写入 ``servicesCollected=False`` 并省略 ``services``，绝不伪造已采集 0 项。
    """
    report_body: dict[str, Any] = {
        "platform": "linux",
        "os": dict(parsed.os_raw),
    }
    if parsed.hostname:
        report_body["hostname"] = parsed.hostname

    if parsed.services_complete:
        report_body["servicesCollected"] = True
        report_body["services"] = list(parsed.services)
    elif parsed.services:
        # 部分清单：不设 servicesCollected，触发 store.import_report 的 source_merge（只增改不删除）。
        report_body["services"] = list(parsed.services)
    else:
        report_body["servicesCollected"] = False

    note_parts = [p for p in parsed.limitations if p]
    if note_parts:
        report_body["notes"] = "；".join(note_parts)[:1000]

    payload: dict[str, Any] = {
        "revision": revision,
        "provenance": "collected",
        "source": source,
        "reportedAt": observed_at,
        "report": report_body,
    }

    import json

    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_BODY_BYTES and "notes" in report_body:
        report_body.pop("notes", None)
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_BODY_BYTES:
        raise SSHCollectError(
            "output_limit_exceeded",
            "生成的结构化报告超出接口请求体大小上限（256 KiB）",
            http_status=502,
        )

    try:
        validated = parse_host_report(payload)
    except APIError as err:
        raise SSHCollectError(
            "report_validation_failed",
            f"生成的 Linux 主机报告未通过契约校验：{err.message}",
            http_status=500,
            details={"apiCode": err.code},
        ) from None
    return payload, validated


def build_split_linux_host_reports(
    parsed: ParsedLinuxProbe,
    *,
    revision: int,
    observed_at: str,
    host_source: str = "linux-ssh-host",
    docker_source: str = "linux-ssh-docker",
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """拆分构造宿主系统报告（linux-ssh-host）与独立容器报告（linux-ssh-docker）。

    关键保障：
    - 宿主与容器独立生命周期，互不覆盖，也绝不影响手工登记或其他来源服务。
    - system_services_status == "unavailable" 时省略 servicesCollected 与 services（仅更新 OS 证据），
      避免把现有 devices.services_collected 误重置为 0 或把错误当已采集空清单。
    - 仅当 Docker 显式返回 complete/partial 时才生成容器报告；无权限/未安装/不可用时不返回容器报告，
      确保已有容器清单与历史完整保留。
    - 均省略 addresses，避免覆盖设备已登记的多地址记录。
    """
    host_services: list[dict[str, Any]] = []
    docker_services: list[dict[str, Any]] = []
    for svc in parsed.services:
        if svc.get("environment") == "容器":
            docker_services.append({**svc, "source": docker_source})
        else:
            host_services.append({**svc, "source": host_source})

    platform = str(getattr(parsed, "platform", "linux") or "linux").lower()
    if platform not in ("linux", "macos", "windows"):
        platform = "linux"
    hw_model = getattr(parsed, "hardware_model", None)

    host_body: dict[str, Any] = {
        "platform": platform,
        "os": dict(parsed.os_raw),
    }
    if parsed.hostname:
        host_body["hostname"] = parsed.hostname
    if hw_model:
        host_body["hardwareModel"] = hw_model

    if parsed.system_services_status == "complete":
        host_body["servicesCollected"] = True
        host_body["services"] = host_services
    elif parsed.system_services_status == "partial" and host_services:
        # 部分采集：省略 servicesCollected，触发 source_merge（只增改不删除）。
        host_body["services"] = host_services
    # unavailable：同时省略 servicesCollected 与 services，仅保留 OS 信息，绝不重置既有采集状态。

    limitation_notes = [m for m in parsed.limitations if m]
    if limitation_notes:
        host_body["notes"] = "；".join(limitation_notes)[:1000]

    host_payload: dict[str, Any] = {
        "revision": revision,
        "provenance": "collected",
        "source": host_source,
        "reportedAt": observed_at,
        "report": host_body,
    }
    parse_host_report(host_payload)

    docker_payload: dict[str, Any] | None = None
    if parsed.container_services_status in ("complete", "partial"):
        docker_body: dict[str, Any] = {
            "platform": "linux",
        }
        if parsed.hostname:
            docker_body["hostname"] = parsed.hostname
        if parsed.container_services_status == "complete":
            docker_body["servicesCollected"] = True
            docker_body["services"] = docker_services
        elif docker_services:
            docker_body["services"] = docker_services
        else:
            docker_body = {}
        if docker_body:
            docker_payload = {
                "revision": revision,
                "provenance": "collected",
                "source": docker_source,
                "reportedAt": observed_at,
                "report": docker_body,
            }
            parse_host_report(docker_payload)

    return host_payload, docker_payload
