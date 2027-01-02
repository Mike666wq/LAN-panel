#!/usr/bin/env bash
# LAN Panel 只读主机采集脚本（macOS）
# - 仅采集基础只读系统信息、局域网 IPv4 地址和监听 TCP 端口
# - 令牌仅允许通过 --token-file 或 LAN_DEVICE_TOKEN 环境变量提供（禁止放在 URL 或命令行参数中）
# - 不会输出令牌内容，也不会执行任何远程命令

set -euo pipefail

PANEL_URL="${LAN_PANEL_URL:-}"
DEVICE_ID="${LAN_DEVICE_ID:-}"
TOKEN_FILE=""
REVISION="1"
DRY_RUN="0"
WITH_LAN_PROBE="0"

usage() {
  cat <<'EOF'
用法:
  LAN_DEVICE_TOKEN="<lan_dev_...>" bash report-macos.sh --panel http://192.168.31.60:8765 --device my-mac
  bash report-macos.sh --panel http://192.168.31.60:8765 --device my-mac --token-file ~/.config/lan-panel/token

参数:
  --panel URL         LAN Panel 服务地址（如 http://192.168.31.60:8765）
  --device ID         目标设备 ID（小写字母/数字/连字符/下划线）
  --token-file FILE   从本地文件读取 lan_dev_* 采集令牌（建议权限 0600）
  --revision N        可选：设备当前 revision（默认 1；遇 409 会自动使用服务端返回版本重试一次）
  --with-lan-probe    可选：额外从局域网终端视角探测 DNS (:53) 与面板 HTTP 并上报 /api/probes/snapshots
  --dry-run           仅打印待上报 JSON（不含令牌），不发起网络请求
  -h, --help          显示帮助
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --panel)
      PANEL_URL="${2:-}"
      shift 2
      ;;
    --device)
      DEVICE_ID="${2:-}"
      shift 2
      ;;
    --token-file)
      TOKEN_FILE="${2:-}"
      shift 2
      ;;
    --revision)
      REVISION="${2:-}"
      shift 2
      ;;
    --with-lan-probe)
      WITH_LAN_PROBE="1"
      shift
      ;;
    --dry-run)
      DRY_RUN="1"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "错误: 不支持的参数: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$PANEL_URL" || -z "$DEVICE_ID" ]]; then
  echo "错误: 必须指定 --panel 与 --device" >&2
  usage >&2
  exit 2
fi

if ! [[ "$REVISION" =~ ^[1-9][0-9]*$ ]]; then
  echo "错误: --revision 必须是正整数" >&2
  exit 2
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "错误: 未找到 python3（macOS 可运行 xcode-select --install 或使用系统自带 python3）" >&2
  exit 1
fi

export _LP_PANEL_URL="$PANEL_URL"
export _LP_DEVICE_ID="$DEVICE_ID"
export _LP_TOKEN_FILE="$TOKEN_FILE"
export _LP_REVISION="$REVISION"
export _LP_DRY_RUN="$DRY_RUN"
export _LP_WITH_LAN_PROBE="$WITH_LAN_PROBE"

exec python3 - <<'PY'
from datetime import UTC, datetime
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, f"拒绝重定向（HTTP {code}）", headers, fp)


def run_cmd(args: list[str]) -> str:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=5, check=False)
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def read_token(token_file: str) -> str:
    if token_file:
        with open(token_file, "r", encoding="utf-8") as fh:
            token = fh.read().strip()
    else:
        token = os.environ.get("LAN_DEVICE_TOKEN", "").strip()
    if not token:
        raise RuntimeError("缺少采集令牌：请设置 LAN_DEVICE_TOKEN 环境变量或传入 --token-file")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in token):
        raise RuntimeError("采集令牌格式非法（包含空白或控制字符）")
    return token


def validate_panel_url(raw_url: str, device_id: str) -> str:
    if not ID_RE.fullmatch(device_id):
        raise RuntimeError(f"非法的设备 ID：{device_id}")
    parsed = urlsplit(raw_url.strip())
    if (
        parsed.scheme.lower() not in ("http", "https")
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError("panel URL 必须是无凭据、无查询串的 http(s)://host[:port] 地址")
    base = raw_url.strip().rstrip("/")
    return f"{base}/api/devices/{device_id}/reports"


def collect_addresses() -> list[dict[str, str]]:
    out = run_cmd(["ifconfig"])
    records: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    current_iface = ""
    for line in out.splitlines():
        m_iface = re.match(r"^([a-zA-Z0-9._-]+):\s", line)
        if m_iface:
            current_iface = m_iface.group(1)
            continue
        m_ip = re.match(r"^\s+inet\s+([0-9.]+)\s", line)
        if not m_ip or not current_iface:
            continue
        if current_iface.startswith(("lo", "utun", "awdl", "llw", "bridge")):
            continue
        raw_ip = m_ip.group(1)
        try:
            ip = ipaddress.IPv4Address(raw_ip)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            continue
        key = (str(ip), current_iface)
        if key not in seen:
            seen.add(key)
            records.append({"address": str(ip), "kind": "ipv4", "interface": current_iface})
    return records


def collect_services() -> list[dict[str, object]]:
    out = run_cmd(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"])
    if not out:
        return []
    services: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 9:
            continue
        proc_name = parts[0][:80]
        endpoint = parts[8]
        if endpoint == "(LISTEN)" and len(parts) >= 10:
            endpoint = parts[9]
        if ":" not in endpoint:
            continue
        _, _, port_str = endpoint.rpartition(":")
        if not port_str.isdigit():
            continue
        port = int(port_str)
        if not (1 <= port <= 65535):
            continue
        # 跳过纯随机高位临时端口过多噪音
        key = (proc_name.lower(), str(port))
        if key in seen:
            continue
        seen.add(key)
        services.append({
            "name": proc_name,
            "type": "tcp-listen",
            "endpoint": endpoint[:200],
            "state": "running",
        })
        if len(services) >= 64:
            break
    return services


def build_payload(revision: int) -> dict[str, object]:
    product_name = run_cmd(["sw_vers", "-productName"]) or "macOS"
    product_version = run_cmd(["sw_vers", "-productVersion"]) or None
    build_version = run_cmd(["sw_vers", "-buildVersion"]) or None
    kernel = run_cmd(["uname", "-r"]) or None
    process_arch = run_cmd(["uname", "-m"]) or None
    hw_model = run_cmd(["sysctl", "-n", "hw.model"]) or None
    proc_translated = run_cmd(["sysctl", "-n", "sysctl.proc_translated"])
    has_arm64 = run_cmd(["sysctl", "-n", "hw.optional.arm64"])

    cpu_arch = process_arch
    if proc_translated == "1" and process_arch == "x86_64":
        cpu_arch = "arm64"
    elif has_arm64 == "1" and process_arch == "x86_64":
        cpu_arch = "arm64"

    os_info: dict[str, object] = {
        "productName": product_name,
        "productVersion": product_version,
        "buildVersion": build_version,
        "kernel": kernel,
        "arch": cpu_arch,
        "cpuArch": cpu_arch,
        "processArch": process_arch,
    }
    report: dict[str, object] = {
        "platform": "macos",
        "hostname": socket.gethostname()[:120] or None,
        "hardwareModel": hw_model[:120] if hw_model else None,
        "addresses": collect_addresses(),
        "os": {k: v for k, v in os_info.items() if v is not None},
    }
    services = collect_services()
    if services:
        # 不设置 servicesCollected=true，安全合并而不清空手工登记服务
        report["services"] = services

    return {
        "revision": revision,
        "provenance": "collected",
        "source": "report-macos.sh",
        "reportedAt": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "report": report,
    }


def post_report(url: str, token: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        url,
        data=body,
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {token}",
        },
    )
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {"error": raw[:200]}
        return err.code, data
    except URLError as err:
        raise RuntimeError(f"请求 LAN Panel 失败：{err.reason}") from None


def _resolve_dns_probe_host(panel_url: str) -> str:
    parsed = urlsplit(panel_url.strip())
    host = (parsed.hostname or "").strip()
    if not host or host in ("127.0.0.1", "localhost", "::1"):
        return "192.168.31.60"
    return host


def _probe_dns_udp(host: str, port: int = 53, domain: str = "example.com", timeout: float = 3.0) -> dict[str, object]:
    now_iso = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    tx_id = int(time.time() * 1000) & 0xFFFF
    header = struct.pack("!HHHHHH", tx_id, 0x0100, 1, 0, 0, 0)
    qname = b"".join(bytes([len(p)]) + p.encode("ascii") for p in domain.split(".")) + b"\x00"
    query = header + qname + struct.pack("!HH", 1, 1)  # A IN
    start = time.monotonic()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(query, (host, port))
        resp, _ = sock.recvfrom(512)
        latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        if len(resp) < 12:
            return {
                "id": "lan-dns-53",
                "label": "LAN DNS (:53)",
                "kind": "dns",
                "targetDeviceId": "mint",
                "serviceName": "mint-client-dns",
                "target": f"{host}:{port}",
                "state": "failed",
                "latencyMs": latency_ms,
                "detail": "DNS 响应过短",
                "at": now_iso,
            }
        resp_id, flags, _, ancount, _, _ = struct.unpack("!HHHHHH", resp[:12])
        rcode = flags & 0x0F
        if resp_id != tx_id or rcode != 0:
            return {
                "id": "lan-dns-53",
                "label": "LAN DNS (:53)",
                "kind": "dns",
                "targetDeviceId": "mint",
                "serviceName": "mint-client-dns",
                "target": f"{host}:{port}",
                "state": "failed",
                "latencyMs": latency_ms,
                "detail": f"DNS rcode={rcode}",
                "at": now_iso,
            }
        return {
            "id": "lan-dns-53",
            "label": "LAN DNS (:53)",
            "kind": "dns",
            "targetDeviceId": "mint",
            "serviceName": "mint-client-dns",
            "target": f"{host}:{port}",
            "state": "ok",
            "latencyMs": latency_ms,
            "detail": f"应答 {ancount} 条记录",
            "at": now_iso,
        }
    except OSError as exc:
        latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        return {
            "id": "lan-dns-53",
            "label": "LAN DNS (:53)",
            "kind": "dns",
            "targetDeviceId": "mint",
            "serviceName": "mint-client-dns",
            "target": f"{host}:{port}",
            "state": "failed",
            "latencyMs": latency_ms,
            "detail": str(exc)[:200],
            "at": now_iso,
        }
    finally:
        sock.close()


def _probe_panel_http(panel_url: str, timeout: float = 5.0) -> dict[str, object]:
    now_iso = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    target = panel_url.strip().rstrip("/") + "/healthz"
    req = Request(target, method="GET", headers={"Accept": "application/json"})
    opener = build_opener(ProxyHandler({}), NoRedirect())
    start = time.monotonic()
    try:
        with opener.open(req, timeout=timeout) as resp:
            latency_ms = round((time.monotonic() - start) * 1000.0, 2)
            ok = 200 <= resp.status < 300
            return {
                "id": "lan-panel-http",
                "label": "LAN Panel HTTP",
                "kind": "http",
                "targetDeviceId": "mint",
                "serviceName": "lan-panel",
                "target": target[:200],
                "state": "ok" if ok else "failed",
                "latencyMs": latency_ms,
                "detail": f"HTTP {resp.status}",
                "at": now_iso,
            }
    except HTTPError as err:
        latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        return {
            "id": "lan-panel-http",
            "label": "LAN Panel HTTP",
            "kind": "http",
            "targetDeviceId": "mint",
            "serviceName": "lan-panel",
            "target": target[:200],
            "state": "failed",
            "latencyMs": latency_ms,
            "detail": f"HTTP {err.code}",
            "at": now_iso,
        }
    except URLError as err:
        latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        return {
            "id": "lan-panel-http",
            "label": "LAN Panel HTTP",
            "kind": "http",
            "targetDeviceId": "mint",
            "serviceName": "lan-panel",
            "target": target[:200],
            "state": "failed",
            "latencyMs": latency_ms,
            "detail": str(err.reason)[:200],
            "at": now_iso,
        }


def build_lan_probe_snapshot(panel_url: str, device_id: str) -> dict[str, object]:
    dns_host = _resolve_dns_probe_host(panel_url)
    probes = [
        _probe_dns_udp(dns_host, 53),
        _probe_panel_http(panel_url),
    ]
    return {
        "vantage": "lan",
        "sourceDeviceId": device_id,
        "collectedAt": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "ttlSeconds": 300,
        "probes": probes,
    }


def main() -> int:
    panel_url = os.environ["_LP_PANEL_URL"]
    device_id = os.environ["_LP_DEVICE_ID"]
    token_file = os.environ["_LP_TOKEN_FILE"]
    revision = int(os.environ["_LP_REVISION"])
    dry_run = os.environ["_LP_DRY_RUN"] == "1"
    with_lan_probe = os.environ.get("_LP_WITH_LAN_PROBE") == "1"

    target_url = validate_panel_url(panel_url, device_id)
    payload = build_payload(revision)
    probe_snapshot = build_lan_probe_snapshot(panel_url, device_id) if with_lan_probe else None

    if dry_run:
        if probe_snapshot is not None:
            print(json.dumps({"report": payload, "lanProbeSnapshot": probe_snapshot}, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    token = read_token(token_file)
    status, data = post_report(target_url, token, payload)
    if status == 409:
        details = data.get("details") if isinstance(data, dict) else None
        current_rev = details.get("currentRevision") if isinstance(details, dict) else None
        if isinstance(current_rev, int) and not isinstance(current_rev, bool) and current_rev >= 1 and current_rev != revision:
            payload["revision"] = current_rev
            status, data = post_report(target_url, token, payload)

    if not (200 <= status < 300):
        err_msg = data.get("error", "未知错误") if isinstance(data, dict) else str(data)
        print(f"上报失败（HTTP {status}）：{err_msg}", file=sys.stderr)
        return 1

    print(f"上报成功（HTTP {status}，状态：{data.get('status', 'ok')}）")
    if probe_snapshot is not None:
        probe_url = panel_url.strip().rstrip("/") + "/api/probes/snapshots"
        p_status, p_data = post_report(probe_url, token, probe_snapshot)
        if 200 <= p_status < 300:
            print(f"局域网探测上报成功（HTTP {p_status}，数量：{p_data.get('acceptedCount', len(probe_snapshot['probes']))}）")
        else:
            err_msg = p_data.get("error", "未知错误") if isinstance(p_data, dict) else str(p_data)
            print(f"局域网探测上报失败（HTTP {p_status}）：{err_msg}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        raise SystemExit(1)
PY
