"""轻量只读宿主采集器（无驻留扫描、无 Docker socket、无 host networking、无 root）。

用法示例：
  # 离线样本验证（推荐开发/CI 使用，不访问任何真实网卡或网段）：
  python3 -m lan.discovery_collector \\
    --source mint-neigh-eth0 --source-kind host_neighbor --interface eth0 \\
    --neigh-file tests/fixtures/ip_neigh.json \\
    --out ./data/discovery/mint-neigh-eth0.json

  # 在部署机（如 mint）由 systemd timer 显式调用，仅读取选定接口内核邻居缓存：
  python3 -m lan.discovery_collector \\
    --source mint-neigh-eth0 --source-kind host_neighbor --interface eth0 \\
    --exec-ip-neigh \\
    --out /srv/lan-discovery/mint-neigh-eth0.json

  # 或通过授权同源/回环 API 推送（令牌仅从环境变量读取，禁止命令行传令牌）：
  LAN_ADMIN_TOKEN=... python3 -m lan.discovery_collector \\
    --source mint-neigh-eth0 --source-kind host_neighbor --interface eth0 \\
    --neigh-file snapshot.txt \\
    --post-url http://127.0.0.1:8765/api/discovery/snapshots \\
    --token-env LAN_ADMIN_TOKEN
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .discovery import (
    build_snapshot,
    clean_interface_name,
    is_usable_observation_ip,
    normalize_hostname_hint,
    parse_ip_neigh_output,
    parse_router_clients_export,
)
from .schema import (
    APIError,
    DISCOVERY_COMPLETENESS,
    DISCOVERY_DEFAULT_TTL_SECONDS,
    DISCOVERY_SOURCE_KINDS,
)
from .ssh_policy import is_private_lan_ip


def _read_ip_neigh_live(interface: str) -> str:
    """仅对显式选择的单一接口执行只读 `ip -j neigh show dev <iface>`，不使用 shell。"""
    clean_interface_name(interface, "interface", required=True)
    proc = subprocess.run(
        ["ip", "-j", "neigh", "show", "dev", interface],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        shell=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ip neigh 读取失败（exit {proc.returncode}）：{(proc.stderr or '').strip()[:200]}")
    return proc.stdout


_AVAHI_ESC_RE = re.compile(r"\\(\d{3})")
_AVAHI_MAC_PREFIX_RE = re.compile(r"^[0-9A-Fa-f]{12}@")
_AVAHI_PAIR_SUFFIX_RE = re.compile(r"\s+\([0-9A-Za-z]{4}(?:-[0-9A-Za-z]{4})+\)$")
_AVAHI_TXT_QUOTE_RE = re.compile(r'"([^"]*)"')
_NOISY_MDNS_PREFIXES = ("nearby-presence", "_nearby-presence", "_googlecast", "_matter")
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_HEX_ONLY_LONG_RE = re.compile(r"^[0-9a-f]{16,}$", re.IGNORECASE)
_HEX_DASH_LONG_RE = re.compile(r"^[0-9a-f][0-9a-f-]{18,}[0-9a-f]$", re.IGNORECASE)


def _is_noisy_mdns_name(name: str | None) -> bool:
    """过滤无意义的内部 mDNS 服务实例名（如 nearby-presence*、_googlecast*、_matter*、纯 UUID/十六进制串）。"""
    if not name:
        return True
    cleaned = name.strip()
    if not cleaned:
        return True
    low = cleaned.lower()
    if any(low.startswith(prefix) for prefix in _NOISY_MDNS_PREFIXES):
        return True
    if low.startswith("_") and ("._tcp" in low or "._udp" in low):
        return True
    if _UUID_RE.fullmatch(cleaned) or _HEX_ONLY_LONG_RE.fullmatch(cleaned):
        return True
    if _HEX_DASH_LONG_RE.fullmatch(cleaned) and sum(c.isdigit() or c in "abcdef" for c in low) >= 12:
        return True
    return False


def _decode_avahi_escapes(text: str) -> str:
    """解码 avahi-browse -p 输出中的十进制字节转义（如 \\231\\154\\132 -> 的，\\032 -> 空格）。"""
    if not text or "\\" not in text:
        return text
    raw = bytearray()
    pos = 0
    for m in _AVAHI_ESC_RE.finditer(text):
        if m.start() > pos:
            raw.extend(text[pos:m.start()].encode("utf-8", errors="replace"))
        byte_val = int(m.group(1), 10)
        if 0 <= byte_val <= 255:
            raw.append(byte_val)
        else:
            raw.extend(m.group(0).encode("ascii"))
        pos = m.end()
    if pos < len(text):
        raw.extend(text[pos:].encode("utf-8", errors="replace"))
    return raw.decode("utf-8", errors="replace")


def _extract_mdns_friendly_name(instance_name: str, host: str, txt_field: str) -> tuple[str | None, int]:
    """从 mDNS 记录中提取最友好的主机名线索与优先级分数（3=TXT name, 2=实例名, 1=主机名）。"""
    if txt_field:
        for token in _AVAHI_TXT_QUOTE_RE.findall(txt_field):
            decoded = _decode_avahi_escapes(token).strip()
            if decoded.lower().startswith("name="):
                val = decoded.split("=", 1)[1].strip()
                cleaned = _AVAHI_PAIR_SUFFIX_RE.sub("", _AVAHI_MAC_PREFIX_RE.sub("", val)).strip()
                hint = normalize_hostname_hint(cleaned)
                if hint and not _is_noisy_mdns_name(hint):
                    return hint, 3

    if instance_name:
        decoded_inst = _decode_avahi_escapes(instance_name).strip()
        cleaned_inst = _AVAHI_PAIR_SUFFIX_RE.sub("", _AVAHI_MAC_PREFIX_RE.sub("", decoded_inst)).strip()
        hint = normalize_hostname_hint(cleaned_inst)
        if hint and not _is_noisy_mdns_name(hint):
            return hint, 2

    if host:
        decoded_host = _decode_avahi_escapes(host).strip().rstrip(".")
        if decoded_host.lower().endswith(".local"):
            decoded_host = decoded_host[:-6]
        hint = normalize_hostname_hint(decoded_host)
        if hint and not _is_noisy_mdns_name(hint):
            return hint, 1

    return None, 0


_AVAHI_SERVICE_LABELS: dict[str, str] = {
    "_ssh._tcp": "SSH",
    "_sftp-ssh._tcp": "SFTP",
    "_rfb._tcp": "VNC",
    "_airplay._tcp": "AirPlay",
    "_raop._tcp": "AirTunes",
    "_smb._tcp": "SMB",
    "_afpovertcp._tcp": "AFP",
    "_nfs._tcp": "NFS",
    "_http._tcp": "HTTP",
    "_https._tcp": "HTTPS",
    "_companion-link._tcp": "Companion",
    "_hap._tcp": "HomeKit",
    "_homekit._tcp": "HomeKit",
    "_googlecast._tcp": "Cast",
    "_ipp._tcp": "Printer",
    "_ipps._tcp": "Printer",
    "_printer._tcp": "Printer",
    "_pdl-datastream._tcp": "Printer",
    "_spotify-connect._tcp": "Spotify",
    "_adisk._tcp": "TimeMachine",
    "_rdp._tcp": "RDP",
    "_mqtt._tcp": "MQTT",
    "_esphomelib._tcp": "ESPHome",
    "_matter._tcp": "Matter",
}
_AVAHI_META_ONLY_SERVICES = frozenset({"_device-info._tcp", "_workstation._tcp"})


def _extract_mdns_model_hint(txt_field: str) -> str | None:
    """从 avahi TXT 字段提取硬件型号线索（优先 model=，其次 am=，如 Mac18,5）。"""
    if not txt_field:
        return None
    model_val: str | None = None
    am_val: str | None = None
    for token in _AVAHI_TXT_QUOTE_RE.findall(txt_field):
        decoded = _decode_avahi_escapes(token).strip()
        if "=" not in decoded:
            continue
        key, val = decoded.split("=", 1)
        key_l = key.strip().lower()
        val_c = val.strip()
        if not val_c or len(val_c) > 64:
            continue
        if key_l == "model" and model_val is None:
            model_val = val_c
        elif key_l == "am" and am_val is None:
            am_val = val_c
    return model_val or am_val


def _extract_mdns_service_label(service_type: str) -> str | None:
    st = (service_type or "").strip().lower().rstrip(".")
    if not st or st in _AVAHI_META_ONLY_SERVICES:
        return None
    if st in _AVAHI_SERVICE_LABELS:
        return _AVAHI_SERVICE_LABELS[st]
    if st.startswith("_"):
        base = st.split(".", 1)[0].lstrip("_").strip()
        if base:
            return base
    return None


def parse_avahi_metadata(text: str) -> dict[str, dict]:
    """解析 `avahi-browse -a -t -p -r` 输出，提取 {ip: {hostname, modelHint, mdnsServices}}。"""
    best_name: dict[str, tuple[tuple[int, int, int], str]] = {}
    models: dict[str, tuple[int, str]] = {}
    services: dict[str, set[str]] = {}
    all_ips: set[str] = set()

    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or not line.startswith("="):
            continue
        fields = line.split(";", 9)
        if len(fields) < 9:
            continue
        proto = fields[2].strip().upper()
        instance_name = fields[3].strip()
        service_type = fields[4].strip()
        host = fields[6].strip()
        ip_raw = fields[7].strip().split("%", 1)[0]
        txt_field = fields[9] if len(fields) > 9 else ""
        if not ip_raw or not is_usable_observation_ip(ip_raw):
            continue
        all_ips.add(ip_raw)
        is_ipv4 = 1 if proto == "IPV4" else 0

        hint, quality = _extract_mdns_friendly_name(instance_name, host, txt_field)
        if hint:
            rank = (quality, is_ipv4, len(hint))
            prev = best_name.get(ip_raw)
            if prev is None or rank > prev[0]:
                best_name[ip_raw] = (rank, hint)

        model_hint = _extract_mdns_model_hint(txt_field)
        if model_hint:
            # Prefer explicit model= (score 2) over am= (score 1)
            has_explicit_model = any(
                _decode_avahi_escapes(tok).strip().lower().startswith("model=")
                for tok in _AVAHI_TXT_QUOTE_RE.findall(txt_field)
            )
            m_rank = 2 if has_explicit_model else 1
            prev_m = models.get(ip_raw)
            if prev_m is None or m_rank > prev_m[0]:
                models[ip_raw] = (m_rank, model_hint)

        svc_label = _extract_mdns_service_label(service_type)
        if svc_label:
            services.setdefault(ip_raw, set()).add(svc_label)

    result: dict[str, dict] = {}
    for ip in all_ips:
        name = best_name[ip][1] if ip in best_name else None
        model = models[ip][1] if ip in models else None
        svc_list = sorted(services.get(ip, ()))
        if name or model or svc_list:
            result[ip] = {
                "hostname": name,
                "modelHint": model,
                "mdnsServices": svc_list,
            }
    return result


def parse_avahi_browse_output(text: str) -> dict[str, str]:
    """解析 `avahi-browse -a -t -p -r` 的分号分隔输出，返回 {ip: best_hostname}。"""
    meta = parse_avahi_metadata(text)
    return {ip: entry["hostname"] for ip, entry in meta.items() if entry.get("hostname")}


def enrich_observations_with_mdns(observations: list[dict], mdns_by_ip: dict[str, str]) -> list[dict]:
    """按 IP 为缺失 hostname 的观测补充 mDNS 主机名线索，不覆盖已有 hostname。"""
    if not mdns_by_ip:
        return observations
    enriched: list[dict] = []
    for ob in observations:
        if not isinstance(ob, dict):
            enriched.append(ob)
            continue
        existing = ob.get("hostname")
        if isinstance(existing, str) and existing.strip():
            enriched.append(ob)
            continue
        candidates: list[str] = []
        primary_ip = ob.get("ip")
        if isinstance(primary_ip, str) and primary_ip.strip():
            candidates.append(primary_ip.strip().split("%", 1)[0])
        for addr in ob.get("addresses") or []:
            if isinstance(addr, str) and addr.strip():
                a = addr.strip().split("%", 1)[0]
                if a not in candidates:
                    candidates.append(a)
        found = None
        for ip_addr in candidates:
            if ip_addr in mdns_by_ip:
                found = mdns_by_ip[ip_addr]
                break
        if found:
            updated = dict(ob)
            updated["hostname"] = found
            enriched.append(updated)
        else:
            enriched.append(ob)
    return enriched


def _read_avahi_browse_live() -> str:
    """只读调用 `avahi-browse -a -t -p -r` 获取局域网 mDNS 广播线索（不使用 shell）。"""
    try:
        proc = subprocess.run(
            ["avahi-browse", "-a", "-t", "-p", "-r"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            shell=False,
        )
    except FileNotFoundError:
        raise RuntimeError("未安装 avahi-browse") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError("avahi-browse 读取超时（5s）") from None
    if proc.returncode != 0:
        raise RuntimeError(f"avahi-browse 读取失败（exit {proc.returncode}）：{(proc.stderr or '').strip()[:200]}")
    return proc.stdout


def _atomic_write_json(path: Path, payload: dict) -> None:
    path = Path(path)
    if path.is_symlink():
        raise RuntimeError(f"拒绝写入符号链接路径：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".snap-", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, data)
        os.fsync(fd)
        os.close(fd)
        # 确保容器非特权用户（10001:10001）挂载只读目录时可读。
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


SNAPSHOT_POST_PATH = "/api/discovery/snapshots"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if fp is not None:
            fp.close()
        raise RuntimeError(f"拒绝 HTTP 跳转（{code}），避免凭据泄露或协议降级")


def _validate_post_url(url: str) -> str:
    if not isinstance(url, str) or not url or any(ch.isspace() for ch in url):
        raise RuntimeError("post-url 必须是合法的 http(s) URL（不含空白或内嵌凭据）")
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
        raise RuntimeError("post-url 必须是合法的 http(s) URL（不含内嵌凭据）")
    if parsed.query or parsed.fragment:
        raise RuntimeError("post-url 不允许携带查询参数或片段")
    try:
        _ = parsed.port
    except ValueError:
        raise RuntimeError("post-url 端口无效") from None
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise RuntimeError("post-url 缺少主机名")
    if parsed.path != SNAPSHOT_POST_PATH:
        raise RuntimeError(f"post-url 路径必须精确为 {SNAPSHOT_POST_PATH}（实际：{parsed.path}）")
    if scheme == "http" and hostname not in _LOOPBACK_HOSTS and not is_private_lan_ip(hostname):
        raise RuntimeError(
            "拒绝向非回环、非私有内网地址使用明文 HTTP 推送快照；请使用回环、私有 LAN IP（RFC 1918 / IPv6 ULA）或外部 HTTPS 反向代理"
        )
    return url


def _build_strict_opener():
    # 明确禁用环境变量代理并拒绝任何 3xx 跳转；https:// 仍按系统默认信任库校验。
    return build_opener(ProxyHandler({}), _NoRedirectHandler())


def _post_snapshot(url: str, payload: dict, *, token: str) -> dict:
    _validate_post_url(url)
    opener = _build_strict_opener()
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with opener.open(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"推送快照失败（HTTP {err.code}）：{detail}") from None
    except URLError as err:
        raise RuntimeError(f"推送快照网络失败：{err.reason}") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LAN 第一层轻量只读快照采集器（不主动扫描网段）")
    parser.add_argument("--source", required=True, help="已授权的采集源 ID（如 mint-neigh-eth0）")
    parser.add_argument(
        "--source-kind",
        choices=sorted(DISCOVERY_SOURCE_KINDS),
        default="host_neighbor",
        help="采集源类型",
    )
    parser.add_argument("--interface", default=None, help="显式选择的单一局域网接口（host_neighbor 必填）")
    parser.add_argument("--neigh-file", default=None, help="只读邻居表样本文件（ip -j neigh 或文本输出）")
    parser.add_argument(
        "--exec-ip-neigh",
        action="store_true",
        help="在 Linux 宿主上只读调用 `ip -j neigh show dev <interface>`（不扫描、不需 root）",
    )
    parser.add_argument("--router-clients-file", default=None, help="只读路由器客户端导出 JSON 文件")
    parser.add_argument(
        "--exec-avahi",
        action="store_true",
        help="只读调用 `avahi-browse -a -t -p -r` 为缺失主机名的观测补充 mDNS 线索（失败不阻塞主快照）",
    )
    parser.add_argument(
        "--avahi-file",
        default=None,
        help="只读 avahi-browse -a -t -p -r 离线输出文件，用于补充 mDNS 主机名线索",
    )
    parser.add_argument("--visibility-scope", default=None, help="该来源可见范围说明")
    parser.add_argument(
        "--completeness",
        choices=sorted(DISCOVERY_COMPLETENESS),
        default="partial",
        help="快照完整性声明（默认 partial，不假设全网）",
    )
    parser.add_argument(
        "--collected-at",
        default=None,
        help="显式 ISO 8601 观测时间（--exec-ip-neigh 默认当前 UTC；--neigh-file 默认文件 mtime；--router-clients-file 优先取源导出时间，缺省回退文件 mtime 并标 sourceTimestampPresent=false）",
    )
    parser.add_argument("--ttl-seconds", type=int, default=DISCOVERY_DEFAULT_TTL_SECONDS, help="快照有效期秒数")
    parser.add_argument("--out", default=None, help="原子写入 JSON 快照的文件路径")
    parser.add_argument("--post-url", default=None, help="推送快照的目标 API URL（HTTP 限回环或私有 LAN IP，亦兼容外部 HTTPS 反代；路径固定 /api/discovery/snapshots，禁用环境代理与跳转）")
    parser.add_argument("--token-env", default="LAN_ADMIN_TOKEN", help="存放 Bearer 令牌的环境变量名（禁止命令行直接传令牌）")
    args = parser.parse_args(argv)

    modes = [bool(args.neigh_file), bool(args.exec_ip_neigh), bool(args.router_clients_file)]
    if sum(modes) != 1:
        parser.error("请且仅请指定一种只读输入：--neigh-file、--exec-ip-neigh 或 --router-clients-file")
    if not args.out and not args.post_url:
        parser.error("请至少指定 --out 或 --post-url")
    if args.post_url:
        try:
            _validate_post_url(args.post_url)
        except RuntimeError as err:
            print(str(err), file=sys.stderr)
            return 2
    if args.source_kind == "host_neighbor" and not args.interface:
        parser.error("host_neighbor 类型必须显式指定 --interface")
    if args.exec_ip_neigh and not args.interface:
        parser.error("--exec-ip-neigh 必须显式指定 --interface")
    if args.exec_avahi and args.avahi_file:
        parser.error("--exec-avahi 与 --avahi-file 不能同时指定")

    errors: list[str] = []
    fatal_errors: list[str] = []
    observations: list[dict] = []
    collected_at = args.collected_at
    source_ts_present = True
    try:
        if args.neigh_file:
            nf = Path(args.neigh_file)
            text = nf.read_text(encoding="utf-8")
            observations = parse_ip_neigh_output(text, interface=args.interface)
            if not collected_at:
                # 重复读取同一离线缓存文件不得用当前时间刷新快照，始终锚定文件 mtime。
                mtime = nf.stat().st_mtime
                collected_at = datetime.fromtimestamp(mtime, tz=UTC).isoformat(timespec="seconds")
        elif args.exec_ip_neigh:
            text = _read_ip_neigh_live(args.interface)
            observations = parse_ip_neigh_output(text, interface=args.interface)
            if not collected_at:
                collected_at = datetime.now(UTC).isoformat(timespec="seconds")
        elif args.router_clients_file:
            rf = Path(args.router_clients_file)
            text = rf.read_text(encoding="utf-8")
            observations, src_ts, has_src_ts = parse_router_clients_export(text, interface=args.interface)
            if not collected_at:
                if src_ts:
                    collected_at = src_ts
                    source_ts_present = True
                else:
                    # 路由器导出无顶层时间戳：使用文件 mtime 且标记 sourceTimestampPresent=False，
                    # 防止重复读取同一无时间文件把旧/未知设备持续标成在线。
                    mtime = rf.stat().st_mtime
                    collected_at = datetime.fromtimestamp(mtime, tz=UTC).isoformat(timespec="seconds")
                    source_ts_present = False
            else:
                source_ts_present = has_src_ts
    except (OSError, ValueError, RuntimeError, APIError) as err:
        msg = str(err)
        errors.append(msg)
        fatal_errors.append(msg)

    if (args.exec_avahi or args.avahi_file) and observations:
        try:
            if args.avahi_file:
                avahi_text = Path(args.avahi_file).read_text(encoding="utf-8")
            else:
                avahi_text = _read_avahi_browse_live()
            mdns_map = parse_avahi_browse_output(avahi_text)
            observations = enrich_observations_with_mdns(observations, mdns_map)
        except (OSError, ValueError, RuntimeError) as err:
            errors.append(f"mDNS 线索跳过：{err}")

    try:
        snapshot = build_snapshot(
            source=args.source,
            source_kind=args.source_kind,
            interface=args.interface,
            observations=observations,
            collected_at=collected_at,
            source_timestamp_present=source_ts_present,
            ttl_seconds=args.ttl_seconds,
            completeness=args.completeness,
            visibility_scope=args.visibility_scope,
            errors=errors,
        )
    except APIError as err:
        print(f"快照校验失败：{err.message}", file=sys.stderr)
        return 2

    if args.out:
        try:
            _atomic_write_json(Path(args.out), snapshot)
        except (OSError, RuntimeError) as err:
            print(f"写入快照失败：{err}", file=sys.stderr)
            return 1

    if args.post_url:
        token = os.environ.get(args.token_env, "").strip()
        if not token:
            print(f"缺少环境变量 {args.token_env}，无法推送快照", file=sys.stderr)
            return 2
        try:
            res = _post_snapshot(args.post_url, snapshot, token=token)
            print(json.dumps({"ok": True, "status": res.get("status"), "applied": res.get("applied")}, ensure_ascii=False))
        except RuntimeError as err:
            print(str(err), file=sys.stderr)
            return 1
    else:
        print(json.dumps({
            "ok": not fatal_errors,
            "source": snapshot["source"],
            "observations": len(snapshot["observations"]),
            "errors": errors,
        }, ensure_ascii=False))

    return 1 if fatal_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
