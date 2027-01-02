#!/usr/bin/env sh
# LAN Panel 只读主机采集脚本（Linux）
# - 仅采集基础只读系统信息、局域网 IPv4 地址和监听 TCP 端口
# - 令牌仅允许通过 --token-file 或 LAN_DEVICE_TOKEN 环境变量提供（禁止放在 URL 或命令行参数中）
# - 不会输出令牌内容，也不会执行任何远程命令

set -eu

PANEL_URL="${LAN_PANEL_URL:-}"
DEVICE_ID="${LAN_DEVICE_ID:-}"
TOKEN_FILE=""
REVISION="1"
DRY_RUN="0"

usage() {
  cat <<'EOF'
用法:
  LAN_DEVICE_TOKEN="<lan_dev_...>" sh report-linux.sh --panel http://192.168.31.60:8765 --device my-linux
  sh report-linux.sh --panel http://192.168.31.60:8765 --device my-linux --token-file ~/.config/lan-panel/token

参数:
  --panel URL         LAN Panel 服务地址（如 http://192.168.31.60:8765）
  --device ID         目标设备 ID（小写字母/数字/连字符/下划线）
  --token-file FILE   从本地文件读取 lan_dev_* 采集令牌（建议权限 0600）
  --revision N        可选：设备当前 revision（默认 1；遇 409 会自动使用服务端返回版本重试一次）
  --dry-run           仅打印待上报 JSON（不含令牌），不发起网络请求
  -h, --help          显示帮助
EOF
}

while [ "$#" -gt 0 ]; do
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

if [ -z "$PANEL_URL" ] || [ -z "$DEVICE_ID" ]; then
  echo "错误: 必须指定 --panel 与 --device" >&2
  usage >&2
  exit 2
fi

case "$REVISION" in
  ''|*[!0-9]*|0)
    echo "错误: --revision 必须是正整数" >&2
    exit 2
    ;;
esac

if command -v python3 >/dev/null 2>&1; then
  export _LP_PANEL_URL="$PANEL_URL"
  export _LP_DEVICE_ID="$DEVICE_ID"
  export _LP_TOKEN_FILE="$TOKEN_FILE"
  export _LP_REVISION="$REVISION"
  export _LP_DRY_RUN="$DRY_RUN"

  exec python3 - <<'PY'
from datetime import UTC, datetime
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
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
    return f"{raw_url.strip().rstrip('/')}/api/devices/{device_id}/reports"


def parse_os_release() -> dict[str, str]:
    data: dict[str, str] = {}
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, _, v = line.partition("=")
                    v = v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                        v = v[1:-1]
                    if k in ("ID", "VERSION_ID", "PRETTY_NAME", "ID_LIKE", "BUILD_ID") and v:
                        data[k] = v[:120]
            if data:
                break
        except OSError:
            continue
    return data


def read_dmi_model() -> str | None:
    for path in ("/sys/class/dmi/id/product_name", "/proc/device-tree/model"):
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    val = fh.read().replace("\x00", "").strip()
                    if val and val.lower() not in ("default string", "to be filled by o.e.m.", "system product name"):
                        return val[:120]
        except OSError:
            continue
    return None


def collect_addresses() -> list[dict[str, str]]:
    out = run_cmd(["ip", "-4", "-o", "addr", "show", "scope", "global"])
    records: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[2] != "inet":
            continue
        iface = parts[1]
        if iface.startswith(("lo", "docker", "br-", "veth", "tun", "tap")):
            continue
        addr_part = parts[3].split("/", 1)[0]
        try:
            ip = ipaddress.IPv4Address(addr_part)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            continue
        key = (str(ip), iface)
        if key not in seen:
            seen.add(key)
            records.append({"address": str(ip), "kind": "ipv4", "interface": iface})
    return records


def collect_services() -> list[dict[str, object]]:
    out = run_cmd(["ss", "-tlpn"]) or run_cmd(["ss", "-tln"])
    if not out:
        return []
    services: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        local = parts[3]
        if ":" not in local:
            continue
        _, _, port_str = local.rpartition(":")
        if not port_str.isdigit():
            continue
        port = int(port_str)
        if not (1 <= port <= 65535):
            continue
        proc_name = f"tcp-{port}"
        if len(parts) >= 6:
            m = re.search(r'"([^"]+)"', " ".join(parts[5:]))
            if m:
                proc_name = m.group(1)[:80]
        key = (proc_name.lower(), str(port))
        if key in seen:
            continue
        seen.add(key)
        services.append({
            "name": proc_name,
            "type": "tcp-listen",
            "endpoint": local[:200],
            "state": "running",
        })
        if len(services) >= 64:
            break
    return services


def build_payload(revision: int) -> dict[str, object]:
    os_rel = parse_os_release()
    kernel = run_cmd(["uname", "-r"]) or None
    arch = run_cmd(["uname", "-m"]) or None
    os_info: dict[str, object] = dict(os_rel)
    if kernel:
        os_info["kernel"] = kernel[:120]
    if arch:
        os_info["arch"] = arch[:64]
        os_info["cpuArch"] = arch[:64]

    report: dict[str, object] = {
        "platform": "linux",
        "hostname": socket.gethostname()[:120] or None,
        "addresses": collect_addresses(),
        "os": os_info,
    }
    hw_model = read_dmi_model()
    if hw_model:
        report["hardwareModel"] = hw_model
    services = collect_services()
    if services:
        # 不设置 servicesCollected=true，安全合并而不清空手工登记服务
        report["services"] = services

    return {
        "revision": revision,
        "provenance": "collected",
        "source": "report-linux.sh",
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


def main() -> int:
    panel_url = os.environ["_LP_PANEL_URL"]
    device_id = os.environ["_LP_DEVICE_ID"]
    token_file = os.environ["_LP_TOKEN_FILE"]
    revision = int(os.environ["_LP_REVISION"])
    dry_run = os.environ["_LP_DRY_RUN"] == "1"

    target_url = validate_panel_url(panel_url, device_id)
    payload = build_payload(revision)

    if dry_run:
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

    if 200 <= status < 300:
        print(f"上报成功（HTTP {status}，状态：{data.get('status', 'ok')}）")
        return 0
    err_msg = data.get("error", "未知错误") if isinstance(data, dict) else str(data)
    print(f"上报失败（HTTP {status}）：{err_msg}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        raise SystemExit(1)
PY
fi

# Fallback: pure sh + curl (no python3 installed)
if ! command -v curl >/dev/null 2>&1; then
  echo "错误: 需要 python3 或 curl" >&2
  exit 1
fi

case "$DEVICE_ID" in
  *[!a-z0-9_-]*|_*|-*)
    echo "错误: 非法的设备 ID: $DEVICE_ID" >&2
    exit 1
    ;;
esac

case "$PANEL_URL" in
  http://*|https://*) ;;
  *)
    echo "错误: panel URL 必须以 http:// 或 https:// 开头" >&2
    exit 1
    ;;
esac

json_esc() {
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g' | tr -d '\r\n'
}

OS_ID=""
OS_VERSION_ID=""
OS_PRETTY_NAME=""
if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  OS_ID="${ID:-}"
  OS_VERSION_ID="${VERSION_ID:-}"
  OS_PRETTY_NAME="${PRETTY_NAME:-}"
fi
KERNEL="$(uname -r 2>/dev/null || true)"
ARCH="$(uname -m 2>/dev/null || true)"
HOST="$(hostname 2>/dev/null || true)"
NOW_UTC="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

ADDR_JSON=""
if command -v ip >/dev/null 2>&1; then
  ADDR_LINES="$(ip -4 -o addr show scope global 2>/dev/null || true)"
  IFS_OLD="$IFS"
  IFS='
'
  for line in $ADDR_LINES; do
    IFACE="$(printf '%s' "$line" | awk '{print $2}')"
    IP="$(printf '%s' "$line" | awk '{print $4}' | cut -d/ -f1)"
    case "$IFACE" in lo*|docker*|br-*|veth*) continue ;; esac
    [ -z "$IP" ] && continue
    ENTRY="{\"address\":\"$(json_esc "$IP")\",\"kind\":\"ipv4\",\"interface\":\"$(json_esc "$IFACE")\"}"
    if [ -n "$ADDR_JSON" ]; then
      ADDR_JSON="${ADDR_JSON},${ENTRY}"
    else
      ADDR_JSON="$ENTRY"
    fi
  done
  IFS="$IFS_OLD"
fi

PAYLOAD="$(printf '{"revision":%s,"provenance":"collected","source":"report-linux.sh","reportedAt":"%s","report":{"platform":"linux","hostname":"%s","addresses":[%s],"os":{"ID":"%s","VERSION_ID":"%s","PRETTY_NAME":"%s","kernel":"%s","arch":"%s","cpuArch":"%s"}}}' \
  "$REVISION" "$(json_esc "$NOW_UTC")" "$(json_esc "$HOST")" "$ADDR_JSON" \
  "$(json_esc "$OS_ID")" "$(json_esc "$OS_VERSION_ID")" "$(json_esc "$OS_PRETTY_NAME")" \
  "$(json_esc "$KERNEL")" "$(json_esc "$ARCH")" "$(json_esc "$ARCH")")"

if [ "$DRY_RUN" = "1" ]; then
  printf '%s\n' "$PAYLOAD"
  exit 0
fi

if [ -n "$TOKEN_FILE" ]; then
  TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")"
else
  TOKEN="${LAN_DEVICE_TOKEN:-}"
fi
if [ -z "$TOKEN" ]; then
  echo "错误: 缺少采集令牌：请设置 LAN_DEVICE_TOKEN 环境变量或传入 --token-file" >&2
  exit 1
fi

TARGET_URL="${PANEL_URL%/}/api/devices/${DEVICE_ID}/reports"
# 使用 stdin 传入 curl --config，避免令牌出现在进程参数（ps）中
RESP_STATUS="$(printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" | \
  curl -sS --noproxy '*' --max-redirs 0 --connect-timeout 10 --max-time 15 \
    --config - \
    -o /dev/null -w '%{http_code}' \
    -H 'Accept: application/json' \
    -H 'Content-Type: application/json; charset=utf-8' \
    -X POST --data-binary "$PAYLOAD" "$TARGET_URL")"

case "$RESP_STATUS" in
  2*)
    echo "上报成功（HTTP $RESP_STATUS）"
    exit 0
    ;;
  *)
    echo "上报失败（HTTP $RESP_STATUS）" >&2
    exit 1
    ;;
esac
