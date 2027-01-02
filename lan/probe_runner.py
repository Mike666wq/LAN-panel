"""宿主侧只读主动探测执行器（DNS / HTTP / TCP，纯标准库）。

每次探测独立设置 2.5s 超时，不跟随 HTTP 重定向，不使用系统代理环境变量。
支持通过 --state-file 持久化每个探针最近 20 条心跳历史。
输出文件原子替换并设为 0644，供非 root 容器只读挂载。
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import struct
import sys
import tempfile
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

SCHEMA_VERSION = 1
DEFAULT_TTL_SECONDS = 180
DEFAULT_TIMEOUT_SECONDS = 2.5
DEFAULT_VANTAGE = "host"
HISTORY_LIMIT = 20
DEFAULT_DNS_QUERY_NAME = "example.com"


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 拦截重定向并返回 HTTPError（保留真实 3xx 状态码）。
        raise HTTPError(req.full_url, code, msg, headers, fp)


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


def mint_preset_targets() -> list[dict[str, Any]]:
    """内置 mint 宿主视角（vantage='host'）核心探测清单。"""
    return [
        {
            "id": "router-http",
            "label": "主路由 Web",
            "kind": "http",
            "targetDeviceId": "router",
            "serviceName": None,
            "url": "http://192.168.31.1/",
        },
        {
            "id": "dns-lan",
            "label": "DNS 入口 (:53)",
            "kind": "dns",
            "targetDeviceId": "mint",
            "serviceName": "mint-client-dns",
            "host": "192.168.31.60",
            "port": 53,
        },
        {
            "id": "dns-core",
            "label": "Mihomo DNS (:1053)",
            "kind": "dns",
            "targetDeviceId": "mint",
            "serviceName": "mihomo",
            "host": "127.0.0.1",
            "port": 1053,
        },
        {
            "id": "pac-http",
            "label": "PAC 规则服务",
            "kind": "http",
            "targetDeviceId": "mint",
            "serviceName": "pac-proxy",
            "url": "http://192.168.31.60:8080/proxy.pac",
        },
        {
            "id": "mihomo-proxy",
            "label": "Mihomo 混合端口",
            "kind": "tcp",
            "targetDeviceId": "mint",
            "serviceName": "mihomo",
            "host": "192.168.31.60",
            "port": 7897,
        },
        {
            "id": "app-lan-panel",
            "label": "LAN Panel",
            "kind": "http",
            "targetDeviceId": "mint",
            "serviceName": "lan-panel",
            "url": "http://192.168.31.60:8765/healthz",
        },
        {
            "id": "app-open-webui",
            "label": "Open WebUI",
            "kind": "http",
            "targetDeviceId": "mint",
            "serviceName": "open-webui",
            "url": "http://192.168.31.60:3000/",
        },
        {
            "id": "app-magpie",
            "label": "Magpie",
            "kind": "tcp",
            "targetDeviceId": "mint",
            "serviceName": "magpie",
            "host": "192.168.31.60",
            "port": 3425,
        },
        {
            "id": "app-samba",
            "label": "Samba 文件共享",
            "kind": "tcp",
            "targetDeviceId": "mint",
            "serviceName": "samba",
            "host": "192.168.31.60",
            "port": 445,
        },
        {
            "id": "internet-exit",
            "label": "外网出口探测",
            "kind": "tcp",
            "targetDeviceId": None,
            "serviceName": None,
            "host": "223.5.5.5",
            "port": 53,
        },
    ]


def _encode_dns_query(query_name: str, txid: int) -> bytes:
    header = struct.pack("!HHHHHH", txid, 0x0100, 1, 0, 0, 0)
    labels = []
    for label in query_name.strip(".").split("."):
        encoded = label.encode("ascii")
        if not (1 <= len(encoded) <= 63):
            raise ValueError(f"非法 DNS 域名标签：{label}")
        labels.append(bytes([len(encoded)]) + encoded)
    return header + b"".join(labels) + b"\x00" + struct.pack("!HH", 1, 1)


def _skip_dns_name(packet: bytes, offset: int) -> int:
    seen = 0
    while offset < len(packet) and seen < 128:
        length = packet[offset]
        if length == 0:
            return offset + 1
        if (length & 0xC0) == 0xC0:
            return offset + 2
        offset += 1 + length
        seen += 1
    return len(packet)


def _extract_first_a_record(packet: bytes, qdcount: int, ancount: int) -> str | None:
    if ancount <= 0 or len(packet) < 12:
        return None
    offset = 12
    for _ in range(qdcount):
        offset = _skip_dns_name(packet, offset) + 4
        if offset > len(packet):
            return None
    for _ in range(ancount):
        offset = _skip_dns_name(packet, offset)
        if offset + 10 > len(packet):
            return None
        rtype, _rclass, _ttl, rdlen = struct.unpack("!HHIH", packet[offset : offset + 10])
        offset += 10
        if offset + rdlen > len(packet):
            return None
        if rtype == 1 and rdlen == 4:
            return str(ipaddress.IPv4Address(packet[offset : offset + 4]))
        offset += rdlen
    return None


def probe_dns(
    host: str,
    port: int,
    *,
    query_name: str = DEFAULT_DNS_QUERY_NAME,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    txid = secrets.randbelow(65536)
    packet = _encode_dns_query(query_name, txid)
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    start = time.monotonic()
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(packet, (host, port))
            resp, _ = sock.recvfrom(4096)
        latency_ms = round((time.monotonic() - start) * 1000.0, 2)
    except TimeoutError:
        return {"state": "failed", "latencyMs": None, "detail": f"{query_name} A 查询超时"}
    except OSError as err:
        return {"state": "failed", "latencyMs": None, "detail": f"DNS 网络错误：{err.strerror or err}"}

    if len(resp) < 12:
        return {"state": "failed", "latencyMs": latency_ms, "detail": "DNS 响应报文过短"}
    r_txid, flags, qdcount, ancount, _nscount, _arcount = struct.unpack("!HHHHHH", resp[:12])
    if r_txid != txid:
        return {"state": "failed", "latencyMs": latency_ms, "detail": "DNS 响应事务 ID 不匹配"}
    if (flags & 0x8000) == 0:
        return {"state": "failed", "latencyMs": latency_ms, "detail": "DNS 响应 QR 标志异常"}
    rcode = flags & 0x000F
    if rcode != 0:
        return {"state": "failed", "latencyMs": latency_ms, "detail": f"DNS 返回错误 RCODE={rcode}"}
    first_ip = _extract_first_a_record(resp, qdcount, ancount)
    detail = f"{query_name} A → {first_ip}" if first_ip else f"{query_name} A 应答（{ancount} 条记录）"
    return {"state": "ok", "latencyMs": latency_ms, "detail": detail}


def probe_tcp(host: str, port: int, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        return {"state": "ok", "latencyMs": latency_ms, "detail": f"TCP 连通（{latency_ms}ms）"}
    except TimeoutError:
        return {"state": "failed", "latencyMs": None, "detail": "TCP 连接超时"}
    except OSError as err:
        return {"state": "failed", "latencyMs": None, "detail": f"TCP 连接失败：{err.strerror or err}"}


def probe_http(
    url: str,
    *,
    ok_statuses: set[int] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    opener = build_opener(ProxyHandler({}), _NoRedirectHandler())
    req = Request(url, headers={"User-Agent": "lan-panel-probe/0.4"}, method="GET")
    start = time.monotonic()
    status_code: int | None = None
    try:
        with opener.open(req, timeout=timeout) as resp:
            status_code = int(getattr(resp, "status", resp.getcode()))
            # 读取极少量字节确保响应完整到达但不浪费内存
            resp.read(256)
        latency_ms = round((time.monotonic() - start) * 1000.0, 2)
    except HTTPError as err:
        latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        status_code = int(err.code)
        try:
            err.close()
        except OSError:
            pass
    except TimeoutError:
        return {"state": "failed", "latencyMs": None, "statusCode": None, "detail": "HTTP 请求超时"}
    except (URLError, OSError) as err:
        reason = getattr(err, "reason", err)
        return {"state": "failed", "latencyMs": None, "statusCode": None, "detail": f"HTTP 失败：{reason}"}

    if ok_statuses is not None:
        is_ok = status_code in ok_statuses
    else:
        is_ok = (200 <= status_code < 400) or status_code in (401, 403)
    return {
        "state": "ok" if is_ok else "failed",
        "latencyMs": latency_ms,
        "statusCode": status_code,
        "detail": f"HTTP {status_code}" + ("" if is_ok else "（异常状态）"),
    }


def _load_state(path: Path | None) -> dict[str, list[dict[str, Any]]]:
    if path is None or not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        cleaned: dict[str, list[dict[str, Any]]] = {}
        for k, v in raw.items():
            if isinstance(k, str) and isinstance(v, list):
                cleaned[k] = [item for item in v if isinstance(item, dict)][-HISTORY_LIMIT:]
        return cleaned
    except (OSError, ValueError):
        return {}


def _run_single_probe(target_def: dict[str, Any], *, timeout: float) -> tuple[str, dict[str, Any]]:
    kind = str(target_def.get("kind") or "").lower()
    if kind == "dns":
        host = str(target_def["host"])
        port = int(target_def.get("port", 53))
        qname = str(target_def.get("queryName") or DEFAULT_DNS_QUERY_NAME)
        return f"{host}:{port}", probe_dns(host, port, query_name=qname, timeout=timeout)
    if kind == "tcp":
        host = str(target_def["host"])
        port = int(target_def["port"])
        return f"{host}:{port}", probe_tcp(host, port, timeout=timeout)
    if kind == "http":
        url = str(target_def["url"])
        raw_ok = target_def.get("okStatuses")
        ok_set = {int(s) for s in raw_ok} if isinstance(raw_ok, list) else None
        return url, probe_http(url, ok_statuses=ok_set, timeout=timeout)
    raise ValueError(f"不支持的探针类型：{kind}")


def run_probes(
    targets: list[dict[str, Any]],
    *,
    vantage: str = DEFAULT_VANTAGE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    state_file: Path | None = None,
    collected_at: str | None = None,
) -> dict[str, Any]:
    at = collected_at or datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    history_map = _load_state(state_file)
    results: list[dict[str, Any]] = []

    for t in targets:
        pid = str(t["id"])
        kind = str(t["kind"]).lower()
        target_str, outcome = _run_single_probe(t, timeout=timeout)
        hist = list(history_map.get(pid, []))
        hist.append({
            "at": at,
            "ok": outcome["state"] == "ok",
            "latencyMs": outcome.get("latencyMs"),
        })
        hist = hist[-HISTORY_LIMIT:]
        history_map[pid] = hist

        entry: dict[str, Any] = {
            "id": pid,
            "label": str(t.get("label") or pid),
            "kind": kind,
            "targetDeviceId": t.get("targetDeviceId"),
            "serviceName": t.get("serviceName"),
            "target": target_str,
            "state": outcome["state"],
            "latencyMs": outcome.get("latencyMs"),
            "detail": outcome.get("detail") or "",
            "at": at,
            "history": hist,
        }
        if kind == "http":
            entry["url"] = str(t["url"])
            if "statusCode" in outcome:
                entry["statusCode"] = outcome["statusCode"]
        results.append(entry)

    if state_file is not None:
        _atomic_write_json(state_file, history_map, mode=0o644)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "collectedAt": at,
        "ttlSeconds": int(ttl_seconds),
        "vantage": vantage,
        "probes": results,
    }


def _load_targets_config(path: Path) -> list[dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("probes"), list):
        items = raw["probes"]
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError("probe 配置文件必须是目标数组或含 probes 数组的对象")
    return [item for item in items if isinstance(item, dict)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LAN Panel v0.4 只读主动探测执行器")
    parser.add_argument("--config", default=None, help="探测目标 JSON 配置文件")
    parser.add_argument("--mint-preset", action="store_true", help="使用内置 mint 宿主探测清单")
    parser.add_argument("--vantage", default=DEFAULT_VANTAGE, help="探测视角标签（默认 host）")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS, help="单次探测超时秒数（默认 2.5）")
    parser.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS, help="快照 TTL 秒数（默认 180）")
    parser.add_argument("--state-file", default=None, help="持久化滚动 20 点历史的状态 JSON 文件")
    parser.add_argument("--out", required=True, help="原子输出 JSON 快照路径（chmod 0644）")
    args = parser.parse_args(argv)

    if bool(args.config) == bool(args.mint_preset):
        parser.error("请且仅请指定 --config 或 --mint-preset")

    if args.mint_preset:
        targets = mint_preset_targets()
    else:
        try:
            targets = _load_targets_config(Path(args.config))
        except (OSError, ValueError) as err:
            print(f"读取探测配置失败：{err}", file=sys.stderr)
            return 2

    state_path = Path(args.state_file) if args.state_file else None
    snapshot = run_probes(
        targets,
        vantage=args.vantage,
        timeout=args.timeout,
        ttl_seconds=args.ttl_seconds,
        state_file=state_path,
    )
    _atomic_write_json(Path(args.out), snapshot, mode=0o644)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
