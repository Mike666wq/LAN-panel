"""宿主侧只读网关与组网采集器（Mihomo / EasyTier / 默认路由 / 核心服务状态）。

严格只读、纯标准库、无 shell=True、不将 Mihomo secret 或认证头写入日志或输出 JSON。
写入输出文件采用原子替换并设为 0644，供非 root 容器通过只读挂载读取。

用法示例：
  python3 -m lan.gateway_collector \\
    --mihomo-url http://127.0.0.1:9090 \\
    --mihomo-config /etc/mihomo/config.yaml \\
    --exec-easytier \\
    --exec-route \\
    --check-units mihomo.service,mint-client-dns.service,pac-proxy.service,easytier@default.service \\
    --out /opt/lan-panel/gateway/snapshot.json
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import UTC, datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

SCHEMA_VERSION = 1
DEFAULT_TTL_SECONDS = 180
DEFAULT_MIHOMO_URL = "http://127.0.0.1:9090"
HTTP_TIMEOUT_SECONDS = 3.0
CMD_TIMEOUT_SECONDS = 4.0
MAX_SECRET_FILE_BYTES = 4096
MAX_CONFIG_FILE_BYTES = 262144
MAX_POLICY_GROUPS = 16
MAX_CLIENT_FLOWS = 64
MAX_TOP_ITEMS = 5

_POLICY_GROUP_TYPES = frozenset({"selector", "urltest", "fallback"})
_SECRET_LINE_RE = re.compile(r"^secret\s*:\s*(.*)$")
_UNIT_NAME_RE = re.compile(r"^[A-Za-z0-9_.@:-]+$")
_TABLE_BORDER_RE = re.compile(r"^[\s|+\-┌┐└┘├┤┬┴┼─═│]+$")
_RFC1918_NETS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, f"refused redirect ({code})", headers, fp)


def _atomic_write_json(path: Path, data: dict[str, Any], *, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = fh.name
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _redact_secret(text: str, secret: str | None) -> str:
    if not text:
        return ""
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _read_regular_text(path: Path, max_bytes: int, label: str) -> str:
    if path.is_symlink():
        raise ValueError(f"{label} 不能为符号链接")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{label} 不是常规文件")
        if st.st_size > max_bytes:
            raise ValueError(f"{label} 超过大小上限（{max_bytes} 字节）")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            return fh.read(max_bytes + 1)
    finally:
        if fd >= 0:
            os.close(fd)


def read_mihomo_secret_file(path: Path) -> str | None:
    raw = _read_regular_text(path, MAX_SECRET_FILE_BYTES, "secret 文件")
    secret = raw.strip()
    return secret or None


def extract_mihomo_secret_from_config(path: Path) -> str | None:
    """仅从 Mihomo config.yaml 提取顶层 secret 字段，绝不打印或返回其它配置项。"""
    text = _read_regular_text(path, MAX_CONFIG_FILE_BYTES, "Mihomo 配置")
    for line in text.splitlines():
        # 仅匹配顶层（无前导缩进）secret: 行
        m = _SECRET_LINE_RE.match(line)
        if not m:
            continue
        val = m.group(1).strip()
        if not val:
            return None
        if val[0] in ("'", '"'):
            quote_char = val[0]
            if quote_char == "'":
                mq = re.match(r"^'((?:[^']|'')*)'(?:\s+#.*)?$", val)
                if mq:
                    return mq.group(1).replace("''", "'").strip() or None
            else:
                mq = re.match(r'^"((?:[^"\\]|\\.)*)"(?:\s+#.*)?$', val)
                if mq:
                    return mq.group(1).replace('\\"', '"').replace("\\\\", "\\").strip() or None
            return None
        # 去掉未加引号时的行尾注释
        val = re.split(r"\s+#", val, maxsplit=1)[0].strip()
        return val or None
    return None


def _is_rfc1918_ipv4(raw_ip: Any) -> str | None:
    if not isinstance(raw_ip, str):
        return None
    text = raw_ip.strip()
    if not text:
        return None
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    if not isinstance(addr, ipaddress.IPv4Address):
        return None
    if any(addr in net for net in _RFC1918_NETS):
        return str(addr)
    return None


def _extract_delay_ms(entry: dict[str, Any], proxies_map: dict[str, Any]) -> int | float | None:
    def _from_hist(item: Any) -> int | float | None:
        if not isinstance(item, dict):
            return None
        hist = item.get("history")
        if not isinstance(hist, list):
            return None
        for rec in reversed(hist):
            if isinstance(rec, dict):
                delay = rec.get("delay")
                if isinstance(delay, (int, float)) and not isinstance(delay, bool) and delay > 0:
                    return delay
        return None

    direct = _from_hist(entry)
    if direct is not None:
        return direct
    now_name = entry.get("now")
    if isinstance(now_name, str) and now_name in proxies_map:
        return _from_hist(proxies_map[now_name])
    return None


def summarize_mihomo(
    version_data: dict[str, Any] | None,
    configs_data: dict[str, Any] | None,
    proxies_data: dict[str, Any] | None,
    connections_data: dict[str, Any] | None,
) -> dict[str, Any]:
    """将 Mihomo REST 响应汇总为不含任何凭据的只读摘要。"""
    v = version_data if isinstance(version_data, dict) else {}
    c = configs_data if isinstance(configs_data, dict) else {}
    p = proxies_data if isinstance(proxies_data, dict) else {}
    conn_obj = connections_data if isinstance(connections_data, dict) else {}

    mixed_port = c.get("mixed-port")
    if mixed_port is None:
        mixed_port = c.get("mixedPort")
    if isinstance(mixed_port, bool) or not isinstance(mixed_port, int):
        mixed_port = None

    allow_lan = c.get("allow-lan")
    if allow_lan is None:
        allow_lan = c.get("allowLan")

    proxies_map = p.get("proxies") if isinstance(p.get("proxies"), dict) else {}
    groups: list[dict[str, Any]] = []
    global_group: dict[str, Any] | None = None
    for name, entry in proxies_map.items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            continue
        gtype = str(entry.get("type") or "").strip()
        if gtype.lower() not in _POLICY_GROUP_TYPES:
            continue
        now_val = entry.get("now")
        item = {
            "name": name,
            "type": gtype,
            "now": str(now_val) if isinstance(now_val, str) and now_val else None,
            "delayMs": _extract_delay_ms(entry, proxies_map),
        }
        if name.upper() == "GLOBAL":
            global_group = item
        else:
            groups.append(item)
    groups.sort(key=lambda g: g["name"])
    if global_group is not None and len(groups) < MAX_POLICY_GROUPS:
        groups.append(global_group)
    groups = groups[:MAX_POLICY_GROUPS]

    raw_conns = conn_obj.get("connections")
    conns = raw_conns if isinstance(raw_conns, list) else []
    flow_counts: Counter[str] = Counter()
    flow_chains: dict[str, Counter[str]] = defaultdict(Counter)
    flow_rules: dict[str, Counter[str]] = defaultdict(Counter)

    for conn in conns:
        if not isinstance(conn, dict):
            continue
        meta = conn.get("metadata") if isinstance(conn.get("metadata"), dict) else {}
        src_ip = _is_rfc1918_ipv4(meta.get("sourceIP") or meta.get("sourceIp"))
        if src_ip is None:
            continue
        flow_counts[src_ip] += 1
        chains = conn.get("chains")
        if isinstance(chains, list) and chains:
            chain_parts = [str(ch).strip() for ch in chains[:3] if str(ch).strip()]
            if chain_parts:
                flow_chains[src_ip][" → ".join(chain_parts)] += 1
        rule = str(conn.get("rule") or "").strip()
        rule_payload = str(conn.get("rulePayload") or "").strip()
        if rule:
            rule_label = f"{rule}:{rule_payload}" if rule_payload else rule
            flow_rules[src_ip][rule_label[:80]] += 1

    client_flows: list[dict[str, Any]] = []
    for src_ip, count in sorted(flow_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_CLIENT_FLOWS]:
        top_chains = [name for name, _ in flow_chains[src_ip].most_common(MAX_TOP_ITEMS)]
        top_rules = [name for name, _ in flow_rules[src_ip].most_common(MAX_TOP_ITEMS)]
        client_flows.append({
            "sourceIp": src_ip,
            "connCount": count,
            "topChains": top_chains,
            "topRules": top_rules,
        })

    upload_total = conn_obj.get("uploadTotal")
    download_total = conn_obj.get("downloadTotal")
    version_str = v.get("version")

    return {
        "ok": True,
        "version": str(version_str) if isinstance(version_str, str) and version_str else None,
        "mode": str(c.get("mode")) if isinstance(c.get("mode"), str) and c.get("mode") else None,
        "mixedPort": mixed_port,
        "allowLan": bool(allow_lan) if isinstance(allow_lan, bool) else False,
        "activeConnections": len(conns),
        "uploadTotal": int(upload_total) if isinstance(upload_total, (int, float)) and not isinstance(upload_total, bool) else 0,
        "downloadTotal": int(download_total) if isinstance(download_total, (int, float)) and not isinstance(download_total, bool) else 0,
        "policyGroups": groups,
        "clientFlows": client_flows,
    }


def _validate_mihomo_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Mihomo URL 非法：{url}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Mihomo URL 禁止内嵌凭据")
    return url.rstrip("/")


def _http_get_json(url: str, *, secret: str | None = None, timeout: float = HTTP_TIMEOUT_SECONDS) -> dict[str, Any]:
    headers = {"Accept": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    req = Request(url, headers=headers, method="GET")
    opener = build_opener(ProxyHandler({}), _NoRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        body = resp.read(2 * 1024 * 1024)
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"响应不是 JSON 对象：{urlsplit(url).path}")
    return data


def collect_mihomo_live(base_url: str, *, secret: str | None = None, timeout: float = HTTP_TIMEOUT_SECONDS) -> dict[str, Any]:
    clean_url = _validate_mihomo_url(base_url)
    version_data = _http_get_json(f"{clean_url}/version", secret=secret, timeout=timeout)
    configs_data = _http_get_json(f"{clean_url}/configs", secret=secret, timeout=timeout)
    proxies_data = _http_get_json(f"{clean_url}/proxies", secret=secret, timeout=timeout)
    connections_data = _http_get_json(f"{clean_url}/connections", secret=secret, timeout=timeout)
    return summarize_mihomo(version_data, configs_data, proxies_data, connections_data)


def load_mihomo_fixture(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Mihomo fixture 必须是 JSON 对象")
    return summarize_mihomo(
        raw.get("version"),
        raw.get("configs"),
        raw.get("proxies"),
        raw.get("connections"),
    )


def _strip_cidr(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.strip()
    if not text or text == "-":
        return None
    return text.split("/", 1)[0].strip() or None


def _parse_float_token(raw: str | None, *, strip_suffixes: tuple[str, ...] = ()) -> float | None:
    if not raw:
        return None
    text = raw.strip()
    for sfx in strip_suffixes:
        if text.lower().endswith(sfx):
            text = text[: -len(sfx)].strip()
    if not text or text == "-":
        return None
    try:
        val = float(text)
    except ValueError:
        return None
    return val if val >= 0 else None


def _clean_cell(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = raw.strip()
    return text if text and text != "-" else None


def _split_table_row(line: str) -> list[str] | None:
    stripped = line.strip()
    if not stripped or _TABLE_BORDER_RE.match(stripped):
        return None
    sep = "│" if "│" in stripped else "|"
    if sep not in stripped:
        return None
    if stripped.startswith(sep):
        stripped = stripped[1:]
    if stripped.endswith(sep):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split(sep)]


def _normalize_col_name(name: str) -> str:
    low = name.strip().lower().replace(" ", "")
    if "ipv4" in low or low == "ip":
        return "ipv4"
    if "hostname" in low or low == "host":
        return "hostname"
    if low == "cost":
        return "cost"
    if low.startswith("lat"):
        return "latencyMs"
    if low.startswith("loss"):
        return "lossPct"
    if low == "rx":
        return "rx"
    if low == "tx":
        return "tx"
    if low.startswith("tunnel"):
        return "tunnel"
    if low == "nat":
        return "natType"
    if low.startswith("ver"):
        return "version"
    return low


def parse_easytier_peer_table(text: str) -> dict[str, Any]:
    """解析 `easytier-cli peer` ASCII/Unicode 表格输出。"""
    headers: list[str] | None = None
    local: dict[str, Any] | None = None
    peers: list[dict[str, Any]] = []

    for line in text.splitlines():
        cells = _split_table_row(line)
        if cells is None:
            continue
        if headers is None:
            norm = [_normalize_col_name(c) for c in cells]
            if "hostname" in norm and ("ipv4" in norm or "cost" in norm):
                headers = norm
            continue
        if len(cells) < len(headers):
            cells.extend([""] * (len(headers) - len(cells)))
        row = {headers[idx]: cells[idx] for idx in range(len(headers))}
        cost_raw = _clean_cell(row.get("cost")) or ""
        cost_low = cost_raw.lower()
        clean_ip = _strip_cidr(row.get("ipv4"))
        hostname = _clean_cell(row.get("hostname"))
        nat_type = _clean_cell(row.get("natType"))
        version = _clean_cell(row.get("version"))

        if cost_low == "local":
            local = {
                "hostname": hostname,
                "virtualIp": clean_ip,
                "natType": nat_type,
                "version": version,
            }
            continue

        if not hostname and not clean_ip:
            continue
        peers.append({
            "ipv4": clean_ip,
            "hostname": hostname or clean_ip,
            "cost": cost_raw or None,
            "isP2p": cost_low == "p2p",
            "isRelay": cost_low.startswith("relay"),
            "latencyMs": _parse_float_token(row.get("latencyMs"), strip_suffixes=("ms",)),
            "lossPct": _parse_float_token(row.get("lossPct"), strip_suffixes=("%",)),
            "rx": _clean_cell(row.get("rx")),
            "tx": _clean_cell(row.get("tx")),
            "tunnel": _clean_cell(row.get("tunnel")),
            "natType": nat_type,
            "version": version,
        })

    return {"ok": True, "local": local, "peers": peers}


def parse_easytier_node_output(text: str) -> dict[str, Any]:
    """尽力解析 `easytier-cli node` 键值输出（仅保留安全非公网字段）。"""
    info: dict[str, Any] = {}
    for line in text.splitlines():
        if "|" in line or "│" in line:
            cells = _split_table_row(line)
            if not cells or len(cells) < 2:
                continue
            key, val = cells[0].strip().lower(), cells[1].strip()
        elif ":" in line:
            key, _, val = line.partition(":")
            key, val = key.strip().lower(), val.strip()
        else:
            continue
        if not val or val == "-":
            continue
        if key in ("virtual ipv4", "virtual ip", "ipv4"):
            info["virtualIp"] = _strip_cidr(val)
        elif key == "hostname":
            info["hostname"] = val
        elif key in ("nat type", "stun info", "nat"):
            info["natType"] = val
        elif key == "version":
            info["version"] = val
    return info


def collect_easytier_live() -> dict[str, Any]:
    proc_peer = subprocess.run(
        ["easytier-cli", "peer"],
        capture_output=True,
        text=True,
        timeout=CMD_TIMEOUT_SECONDS,
        check=False,
        shell=False,
    )
    if proc_peer.returncode != 0:
        raise RuntimeError(f"easytier-cli peer 失败（exit {proc_peer.returncode}）")
    result = parse_easytier_peer_table(proc_peer.stdout)

    try:
        proc_node = subprocess.run(
            ["easytier-cli", "node"],
            capture_output=True,
            text=True,
            timeout=CMD_TIMEOUT_SECONDS,
            check=False,
            shell=False,
        )
        if proc_node.returncode == 0:
            node_info = parse_easytier_node_output(proc_node.stdout)
            if node_info:
                local = dict(result.get("local") or {})
                for k in ("hostname", "virtualIp", "natType", "version"):
                    if not local.get(k) and node_info.get(k):
                        local[k] = node_info[k]
                result["local"] = local
    except (OSError, subprocess.SubprocessError):
        pass
    return result


def collect_default_route() -> dict[str, Any] | None:
    proc = subprocess.run(
        ["ip", "-j", "route", "show", "default"],
        capture_output=True,
        text=True,
        timeout=CMD_TIMEOUT_SECONDS,
        check=False,
        shell=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ip route 读取失败（exit {proc.returncode}）")
    routes = json.loads(proc.stdout or "[]")
    if not isinstance(routes, list) or not routes:
        return None
    entry = routes[0]
    if not isinstance(entry, dict):
        return None
    return {
        "gateway": entry.get("gateway"),
        "dev": entry.get("dev"),
        "src": entry.get("prefsrc"),
        "metric": entry.get("metric"),
    }


def check_systemd_units(units: list[str]) -> dict[str, str]:
    statuses: dict[str, str] = {}
    for raw_unit in units:
        unit = raw_unit.strip()
        if not unit:
            continue
        if not _UNIT_NAME_RE.fullmatch(unit):
            statuses[unit] = "invalid"
            continue
        try:
            proc = subprocess.run(
                ["systemctl", "is-active", unit],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
                shell=False,
            )
            state = (proc.stdout or "").strip() or (proc.stderr or "").strip() or "unknown"
            statuses[unit] = state.splitlines()[0][:32]
        except (OSError, subprocess.SubprocessError):
            statuses[unit] = "unknown"
    return statuses


def build_gateway_snapshot(
    *,
    mihomo: dict[str, Any] | None = None,
    easytier: dict[str, Any] | None = None,
    default_route: dict[str, Any] | None = None,
    services: dict[str, str] | None = None,
    errors: list[str] | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    collected_at: str | None = None,
) -> dict[str, Any]:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "collectedAt": collected_at or datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "ttlSeconds": int(ttl_seconds),
        "errors": list(errors or []),
        "mihomo": mihomo,
        "easytier": easytier,
        "defaultRoute": default_route,
        "services": services if services is not None else {},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LAN Panel v0.4 只读网关与组网采集器")
    parser.add_argument("--mihomo-url", default=DEFAULT_MIHOMO_URL, help="Mihomo 控制接口地址（默认 http://127.0.0.1:9090）")
    parser.add_argument("--mihomo-secret-file", default=None, help="只读 Mihomo secret 文件路径（建议 0600/0400）")
    parser.add_argument("--mihomo-config", default=None, help="只读 Mihomo config.yaml 路径（仅提取 secret 行，绝不回显）")
    parser.add_argument("--mihomo-fixture", default=None, help="离线 Mihomo JSON fixture 文件（供单元测试）")
    parser.add_argument("--skip-mihomo", action="store_true", help="跳过 Mihomo 采集")
    parser.add_argument("--exec-easytier", action="store_true", help="调用 easytier-cli peer/node（无 shell）")
    parser.add_argument("--easytier-peer-file", default=None, help="离线 easytier-cli peer 文本 fixture")
    parser.add_argument("--easytier-node-file", default=None, help="离线 easytier-cli node 文本 fixture")
    parser.add_argument("--exec-route", action="store_true", help="调用 ip -j route show default")
    parser.add_argument("--check-units", default=None, help="逗号分隔的 systemd unit 名称列表")
    parser.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS, help="快照 TTL 秒数（默认 180）")
    parser.add_argument("--collected-at", default=None, help="显式 ISO 8601 采集时间戳")
    parser.add_argument("--out", required=True, help="原子输出 JSON 快照路径（chmod 0644）")
    args = parser.parse_args(argv)

    if args.mihomo_secret_file and args.mihomo_config:
        parser.error("--mihomo-secret-file 与 --mihomo-config 不能同时指定")
    if args.exec_easytier and args.easytier_peer_file:
        parser.error("--exec-easytier 与 --easytier-peer-file 不能同时指定")

    errors: list[str] = []
    secret: str | None = None
    mihomo_summary: dict[str, Any] | None = None
    easytier_summary: dict[str, Any] | None = None
    default_route: dict[str, Any] | None = None
    services: dict[str, str] = {}

    if not args.skip_mihomo:
        if args.mihomo_fixture:
            try:
                mihomo_summary = load_mihomo_fixture(Path(args.mihomo_fixture))
            except (OSError, ValueError) as err:
                msg = f"mihomo fixture 读取失败：{err}"
                errors.append(msg)
                mihomo_summary = {"ok": False, "error": msg}
        else:
            try:
                if args.mihomo_secret_file:
                    secret = read_mihomo_secret_file(Path(args.mihomo_secret_file))
                elif args.mihomo_config:
                    secret = extract_mihomo_secret_from_config(Path(args.mihomo_config))
            except (OSError, ValueError) as err:
                msg = f"mihomo secret 读取失败：{type(err).__name__}"
                errors.append(msg)
                mihomo_summary = {"ok": False, "error": msg}
            else:
                try:
                    mihomo_summary = collect_mihomo_live(args.mihomo_url, secret=secret)
                except HTTPError as err:
                    msg = f"mihomo HTTP {err.code}"
                    errors.append(msg)
                    mihomo_summary = {"ok": False, "error": msg}
                except (URLError, OSError, ValueError, TimeoutError) as err:
                    msg = _redact_secret(f"mihomo 采集失败：{err}", secret)
                    errors.append(msg)
                    mihomo_summary = {"ok": False, "error": msg}

    if args.easytier_peer_file:
        try:
            peer_text = Path(args.easytier_peer_file).read_text(encoding="utf-8")
            easytier_summary = parse_easytier_peer_table(peer_text)
            if args.easytier_node_file:
                node_info = parse_easytier_node_output(Path(args.easytier_node_file).read_text(encoding="utf-8"))
                if node_info:
                    local = dict(easytier_summary.get("local") or {})
                    for k in ("hostname", "virtualIp", "natType", "version"):
                        if not local.get(k) and node_info.get(k):
                            local[k] = node_info[k]
                    easytier_summary["local"] = local
        except (OSError, ValueError) as err:
            msg = f"easytier fixture 读取失败：{err}"
            errors.append(msg)
            easytier_summary = {"ok": False, "error": msg, "local": None, "peers": []}
    elif args.exec_easytier:
        try:
            easytier_summary = collect_easytier_live()
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as err:
            msg = f"easytier 采集失败：{err}"
            errors.append(msg)
            easytier_summary = {"ok": False, "error": msg, "local": None, "peers": []}

    if args.exec_route:
        try:
            default_route = collect_default_route()
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as err:
            errors.append(f"默认路由读取失败：{err}")

    if args.check_units:
        units = [u.strip() for u in args.check_units.split(",") if u.strip()]
        services = check_systemd_units(units)

    snapshot = build_gateway_snapshot(
        mihomo=mihomo_summary,
        easytier=easytier_summary,
        default_route=default_route,
        services=services,
        errors=errors,
        ttl_seconds=args.ttl_seconds,
        collected_at=args.collected_at,
    )
    _atomic_write_json(Path(args.out), snapshot, mode=0o644)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
