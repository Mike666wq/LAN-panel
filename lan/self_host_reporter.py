"""mint 宿主本机心跳写入与 5 分钟只读宿主报告自动刷新脚本（纯标准库，复用 lan.ssh_parser）。

安全与生产边界：
1. 现场心跳/采集必须指定 --interface（如 wlo1），通过 `ip -j -4 addr show dev <iface>` 实证接口处于
   active/UP 且确实持有精确配置的本机 IP（非 tentative/dadfailed/deprecated/link/host），缺失即拒绝。
   离线合成测试须显式走 --addr-file 分支。
2. 远程/本机面板 HTTPS 强制校验 TLS（支持 --ca-file 内网自签 CA），禁用环境代理，拒绝 3xx 跳转，
   限定目标 URL 为 https://<address>[:port]/api/devices/<device-id>/reports（非回环禁止 HTTP 明文，
   回环 127.0.0.1/::1/localhost 仅用于本机测试/同机回环）。
3. 提交前先 GET /api/devices/{id} 核对 id、登记地址与无 address_reuse 冲突；
   POST 仅当响应 status=="applied" 且 applied===True 才写入状态缓存；conflict / applied=false 必须报错退出。
4. 默认仅采集宿主系统服务（无 Docker socket）；如原设备存在同源容器记录，必须显式使用
   --include-containers（在受保护的 host-only systemd 单元内复用 READ_ONLY_LINUX_PROBE_COMMAND 与
   build_linux_host_report 同源合并），否则拒绝提交以防清掉容器或留下过期容器记录。
5. 管理令牌仅从受保护的 --token-file（0600/0400、拒符号链接）或 --token-env 读取，禁止命令行或 URL 传令牌。
6. 无变化刷新节流 --min-refresh-seconds 强制小于 REPORT_STALE_AFTER_SECONDS (900s)，默认 600s。
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import ssl
import stat
import subprocess
import sys
import tempfile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

from .discovery import clean_interface_name, is_usable_observation_ip
from .schema import APIError, REPORT_STALE_AFTER_SECONDS, clean_id, parse_iso_dt
from .self_liveness import (
    DEFAULT_SELF_HOST_TTL_SECONDS,
    HEARTBEAT_SCHEMA_VERSION,
    MAX_SELF_HOST_TTL_SECONDS,
    MIN_SELF_HOST_TTL_SECONDS,
)
from .ssh_parser import (
    READ_ONLY_LINUX_PROBE_COMMAND,
    READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND,
    build_linux_host_report,
    build_split_linux_host_reports,
    parse_probe_stdout,
)

DEFAULT_REPORT_SOURCE = "mint 宿主只读快照"
DEFAULT_MIN_REFRESH_SECONDS = 600  # 严格小于 900s
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise RuntimeError(f"拒绝 HTTP 跳转（{code}），避免凭据泄露或协议降级")


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _canonical_ip(raw: str) -> str:
    return str(ipaddress.ip_address(raw.split("%", 1)[0].strip()))


def _atomic_write_json(path: Path, payload: dict[str, Any], *, mode: int = 0o644) -> None:
    path = Path(path)
    if path.is_symlink():
        raise RuntimeError(f"拒绝写入符号链接路径：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".lan-", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, data)
        os.fsync(fd)
        os.close(fd)
        os.chmod(tmp_name, mode)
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


def _read_regular_file(
    path: Path,
    *,
    max_bytes: int,
    label: str,
    strict_mode: bool = False,
    allow_group_read: bool = False,
) -> bytes:
    if path.is_symlink():
        raise RuntimeError(f"拒绝读取符号链接{label}：{path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError(f"{label}路径不是常规文件")
        if strict_mode and (st.st_mode & 0o077):
            raise RuntimeError(f"{label}文件权限过宽，请设为 0600 或 0400")
        if allow_group_read and (st.st_mode & 0o027):
            raise RuntimeError(f"{label}凭据权限过宽（禁止组写或其他用户访问）")
        if st.st_size > max_bytes:
            raise RuntimeError(f"{label}超过大小上限（{max_bytes} 字节）")
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            data = fh.read(max_bytes + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > max_bytes:
        raise RuntimeError(f"{label}超过大小上限（{max_bytes} 字节）")
    return data


def _is_systemd_credential_path(path: Path) -> bool:
    """确认路径位于受保护的 systemd CREDENTIALS_DIRECTORY（%d）正下方且父目录无组写/全局位。"""
    cred_dir = os.environ.get("CREDENTIALS_DIRECTORY", "").strip()
    if not cred_dir:
        return False
    try:
        cred_root = Path(cred_dir).resolve(strict=True)
        if path.parent.resolve(strict=True) != cred_root:
            return False
        dir_st = os.stat(cred_root)
        return stat.S_ISDIR(dir_st.st_mode) and (dir_st.st_mode & 0o027) == 0
    except OSError:
        return False


def _read_token_file(path: Path) -> str:
    in_cred_dir = _is_systemd_credential_path(path)
    raw = _read_regular_file(
        path,
        max_bytes=4096,
        label="令牌",
        strict_mode=not in_cred_dir,
        allow_group_read=in_cred_dir,
    )
    token = raw.decode("utf-8").strip()
    if not token or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in token):
        raise RuntimeError("令牌文件内容为空或包含非法字符")
    return token


def _read_ip_addr_live(interface: str, *, ipv6: bool = False) -> str:
    """严格只读调用 `ip -j -4 addr show dev <iface>`（IPv6 时为 -6），不使用 shell。"""
    clean_interface_name(interface, "interface", required=True)
    family_flag = "-6" if ipv6 else "-4"
    proc = subprocess.run(
        ["ip", "-j", family_flag, "addr", "show", "dev", interface],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        shell=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"读取接口 {interface} 地址失败（exit {proc.returncode}）")
    return proc.stdout


def verify_host_interface_address(raw_ip_json: str, *, interface: str, address: str) -> None:
    """验证 `ip -j -4 addr show dev <iface>` 输出中接口 active/UP 且实际持有目标 IP。"""
    clean_iface = clean_interface_name(interface, "interface", required=True)
    assert clean_iface is not None
    target_ip_obj = ipaddress.ip_address(_canonical_ip(address))
    if not is_usable_observation_ip(str(target_ip_obj)):
        raise RuntimeError(f"address 必须是合法且非回环/链路本地/多播的本机地址：{address}")
    expected_family = "inet6" if target_ip_obj.version == 6 else "inet"

    try:
        entries = json.loads(raw_ip_json)
    except ValueError as err:
        raise RuntimeError(f"ip addr JSON 解析失败：{err}") from None
    if not isinstance(entries, list) or not entries:
        raise RuntimeError(f"接口 {clean_iface} 不存在或无地址输出")

    matched_iface = None
    for entry in entries:
        if isinstance(entry, dict) and entry.get("ifname") == clean_iface:
            matched_iface = entry
            break
    if matched_iface is None:
        raise RuntimeError(f"输出中未找到明确配置的接口 {clean_iface}")

    flags = {str(f).upper() for f in (matched_iface.get("flags") or [])}
    operstate = str(matched_iface.get("operstate") or "").upper()
    if "UP" not in flags or "NO-CARRIER" in flags or operstate != "UP":
        raise RuntimeError(
            f"接口 {clean_iface} 当前非 active/UP（operstate={operstate or 'UNKNOWN'}），已拒绝写入"
        )

    for info in matched_iface.get("addr_info") or []:
        if not isinstance(info, dict):
            continue
        if info.get("family") != expected_family:
            continue
        scope = str(info.get("scope") or "").lower()
        if scope in ("host", "link"):
            continue
        if info.get("tentative") or info.get("dadfailed") or info.get("deprecated"):
            continue
        local_raw = info.get("local")
        if not isinstance(local_raw, str):
            continue
        try:
            if ipaddress.ip_address(local_raw.strip()) == target_ip_obj:
                return
        except ValueError:
            continue

    raise RuntimeError(f"接口 {clean_iface} 当前未实际持有有效地址 {target_ip_obj}，已拒绝写入")


def _validate_target_report_url(url: str, *, device_id: str, expected_address: str) -> str:
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
        raise RuntimeError("post-report-url 必须是合法 http(s) URL（不含内嵌凭据）")
    if parsed.query or parsed.fragment:
        raise RuntimeError("post-report-url 不允许携带查询参数或片段")
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise RuntimeError("post-report-url 缺少主机名")

    expected_path = f"/api/devices/{device_id}/reports"
    if parsed.path != expected_path:
        raise RuntimeError(f"post-report-url 路径必须精确为 {expected_path}（实际：{parsed.path}）")

    is_loopback = hostname in _LOOPBACK_HOSTS
    if scheme == "http" and not is_loopback:
        raise RuntimeError("拒绝向非回环地址使用明文 HTTP 推送报告，请使用 HTTPS（可配合 --ca-file）")
    if not is_loopback:
        try:
            url_ip = _canonical_ip(hostname)
            exp_ip = _canonical_ip(expected_address)
        except ValueError:
            raise RuntimeError(f"HTTPS 目标主机（{hostname}）必须与配置本机地址（{expected_address}）精确匹配") from None
        if url_ip != exp_ip:
            raise RuntimeError(f"HTTPS 目标地址（{url_ip}）与配置本机地址（{exp_ip}）不一致")
    return url


def _build_strict_opener(*, ca_file: Path | None = None):
    ssl_ctx = ssl.create_default_context()
    if ca_file is not None:
        if ca_file.is_symlink() or not ca_file.is_file():
            raise RuntimeError(f"CA 文件必须是常规文件（拒绝符号链接）：{ca_file}")
        ssl_ctx = ssl.create_default_context(cafile=str(ca_file))
    ssl_ctx.check_hostname = True
    ssl_ctx.verify_mode = ssl.CERT_REQUIRED
    # 明确禁用环境变量代理并拒绝任何 3xx 跳转。
    return build_opener(ProxyHandler({}), HTTPSHandler(context=ssl_ctx), _NoRedirectHandler())


def _http_json(
    opener: Any,
    url: str,
    *,
    method: str = "GET",
    token: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }
    if body is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = Request(url, data=body, method=method, headers=headers)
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
        raise RuntimeError(f"请求接口失败：{err.reason}") from None


def _verify_remote_device_identity(device: dict[str, Any], *, device_id: str, address: str) -> None:
    if device.get("id") != device_id:
        raise RuntimeError(f"目标设备 ID 不匹配：期望 {device_id}，实际 {device.get('id')}")
    target_ip = _canonical_ip(address)
    addrs = device.get("addresses") or []
    matched = False
    for a in addrs:
        if not isinstance(a, str):
            continue
        try:
            if _canonical_ip(a) == target_ip:
                matched = True
                break
        except ValueError:
            continue
    if not matched:
        raise RuntimeError(f"目标设备 {device_id} 未登记配置地址 {target_ip}，已拒绝提交报告")
    for conflict in device.get("conflicts") or []:
        if isinstance(conflict, dict) and conflict.get("type") == "address_reuse":
            c_addr = conflict.get("address")
            if not c_addr:
                raise RuntimeError(f"目标设备 {device_id} 存在未解决地址复用冲突，已拒绝提交报告")
            try:
                if _canonical_ip(str(c_addr)) == target_ip:
                    raise RuntimeError(f"地址 {target_ip} 存在 address_reuse 冲突，已拒绝提交报告")
            except ValueError:
                raise RuntimeError(f"目标设备 {device_id} 存在地址冲突记录，已拒绝提交报告") from None


def build_heartbeat_payload(
    *,
    device_id: str,
    address: str,
    observed_at: str,
    ttl_seconds: int = DEFAULT_SELF_HOST_TTL_SECONDS,
    source: str = "host-self-heartbeat",
    interface: str | None = None,
    hostname: str | None = None,
) -> dict[str, Any]:
    clean_dev = clean_id(device_id, "device-id", required=True)
    assert clean_dev is not None
    ip_str = _canonical_ip(address)
    if not is_usable_observation_ip(ip_str):
        raise RuntimeError(f"address 必须是合法且非回环/链路本地/多播的本机地址：{address}")
    if ttl_seconds < MIN_SELF_HOST_TTL_SECONDS or ttl_seconds > MAX_SELF_HOST_TTL_SECONDS:
        raise RuntimeError(f"ttl-seconds 必须在 {MIN_SELF_HOST_TTL_SECONDS}–{MAX_SELF_HOST_TTL_SECONDS} 秒之间")
    payload: dict[str, Any] = {
        "schemaVersion": HEARTBEAT_SCHEMA_VERSION,
        "source": source,
        "deviceId": clean_dev,
        "address": ip_str,
        "state": "online",
        "observedAt": observed_at,
        "ttlSeconds": ttl_seconds,
    }
    if interface:
        clean_iface = clean_interface_name(interface, "interface", required=True)
        payload["interface"] = clean_iface
    if hostname:
        payload["hostname"] = hostname[:120]
    return payload


def report_content_fingerprint(report_body: dict[str, Any]) -> str:
    """对去除时间字段的报告实质内容求 SHA-256，用于避免无变化快照频繁刷事件。"""
    svcs_norm = []
    for svc in report_body.get("services") or []:
        svcs_norm.append({
            "id": svc.get("id"),
            "name": svc.get("name"),
            "type": svc.get("type"),
            "version": svc.get("version"),
            "environment": svc.get("environment"),
            "endpoint": svc.get("endpoint"),
            "state": svc.get("state"),
        })
    svcs_norm.sort(key=lambda x: str(x.get("id") or x.get("name") or ""))
    canon_obj = {
        "platform": report_body.get("platform"),
        "hostname": report_body.get("hostname"),
        "os": report_body.get("os"),
        "servicesCollected": report_body.get("servicesCollected"),
        "services": svcs_norm,
    }
    raw = json.dumps(canon_obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _read_local_probe_stdout(*, include_containers: bool) -> str:
    """在宿主本机执行固定只读 Linux 探测命令（无输入拼接、无 sudo）。"""
    cmd = READ_ONLY_LINUX_PROBE_COMMAND if include_containers else READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND
    proc = subprocess.run(
        ["/bin/sh", "-c", cmd],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        shell=False,
    )
    if proc.returncode != 0 and not proc.stdout.strip():
        raise RuntimeError(f"只读宿主探测失败（exit {proc.returncode}）")
    return proc.stdout


def _should_skip_report(
    state_file: Path | None,
    *,
    content_hash: str,
    now_iso: str,
    min_refresh_seconds: int,
    force: bool,
) -> bool:
    if force or state_file is None or not state_file.exists() or state_file.is_symlink():
        return False
    try:
        prev = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(prev, dict) or prev.get("contentHash") != content_hash:
        return False
    prev_dt = parse_iso_dt(prev.get("lastPostedAt"))
    now_dt = parse_iso_dt(now_iso)
    if prev_dt is None or now_dt is None:
        return False
    return (now_dt - prev_dt).total_seconds() < min_refresh_seconds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本机宿主心跳与只读宿主报告刷新脚本（复用 lan.ssh_parser）")
    parser.add_argument("--device-id", required=True, help="显式目标设备 ID（如 mint）")
    parser.add_argument("--address", required=True, help="已登记的准确本机 IP 地址")
    parser.add_argument("--interface", default=None, help="显式校验持有地址的本机接口名（如 wlo1）")
    parser.add_argument("--addr-file", default=None, help="仅离线合成测试使用：替代现场 `ip -j -4 addr show dev <iface>`")
    parser.add_argument("--heartbeat-out", default=None, help="原子写入独立本机心跳 JSON 路径")
    parser.add_argument("--heartbeat-source", default="host-self-heartbeat", help="独立本机心跳来源名")
    parser.add_argument("--ttl-seconds", type=int, default=DEFAULT_SELF_HOST_TTL_SECONDS, help="本机心跳 TTL 秒数（30–900）")
    parser.add_argument("--source", default=DEFAULT_REPORT_SOURCE, help="宿主报告 source（默认保持已有来源名）")
    parser.add_argument("--exec-local-probe", action="store_true", help="本机执行固定只读 Linux 探测")
    parser.add_argument("--include-containers", action="store_true", help="限定 host-only 模式：包含 Docker 只读容器记录（同源合并，绝不挂入面板容器）")
    parser.add_argument("--probe-file", default=None, help="离线合成探测输出文件（替代 --exec-local-probe）")
    parser.add_argument("--report-out", default=None, help="原子写入生成的宿主报告 JSON（用于离线校验/演练）")
    parser.add_argument("--post-report-url", default=None, help="报告接口 URL（如 https://192.168.31.60:8765/api/devices/mint/reports）")
    parser.add_argument("--ca-file", default=None, help="内网自签 CA 证书路径（严格 TLS 校验，禁用环境代理与跳转）")
    parser.add_argument("--token-file", default=None, help="0600 令牌文件路径（优先于 --token-env，禁止命令行传令牌）")
    parser.add_argument("--token-env", default="LAN_ADMIN_TOKEN", help="存放 Bearer 令牌的环境变量名")
    parser.add_argument("--state-file", default=None, help="记录上次成功应用指纹与时间的本地状态文件")
    parser.add_argument(
        "--min-refresh-seconds",
        type=int,
        default=DEFAULT_MIN_REFRESH_SECONDS,
        help="内容未变化时的最小刷新间隔秒数（默认 600s，必须严格小于 900s）",
    )
    parser.add_argument("--observed-at", default=None, help="显式 ISO 8601 观测时间（仅离线测试用）")
    parser.add_argument("--force", action="store_true", help="忽略状态节流强制提交报告")
    args = parser.parse_args(argv)

    want_report = bool(args.exec_local_probe or args.probe_file or args.report_out or args.post_report_url)
    if args.exec_local_probe and args.probe_file:
        parser.error("请勿同时指定 --exec-local-probe 与 --probe-file")
    if not args.heartbeat_out and not want_report:
        parser.error("请至少指定 --heartbeat-out 或宿主报告输出/推送参数")
    if (args.report_out or args.post_report_url) and not (args.exec_local_probe or args.probe_file):
        parser.error("生成或推送宿主报告时必须指定 --exec-local-probe 或 --probe-file")
    if args.min_refresh_seconds < 0 or args.min_refresh_seconds >= REPORT_STALE_AFTER_SECONDS:
        parser.error(f"--min-refresh-seconds 必须在 0–{REPORT_STALE_AFTER_SECONDS - 1} 秒之间（严格小于 900s 过期阈值）")

    # 现场心跳或现场采集必须显式配置 --interface 并实证宿主持有该 IP；离线合成测试必须走 --addr-file。
    is_live_mode = bool(args.exec_local_probe or (args.heartbeat_out and not args.probe_file))
    if not args.interface:
        if args.addr_file:
            parser.error("使用 --addr-file 时仍须指定 --interface 以校验接口名匹配")
        if is_live_mode:
            parser.error("现场心跳/采集必须显式指定 --interface（如 wlo1）以校验本机实际持有地址")
    else:
        clean_interface_name(args.interface, "interface", required=True)
        if args.addr_file:
            raw_addr_json = _read_regular_file(Path(args.addr_file), max_bytes=65536, label="地址样本").decode("utf-8")
        else:
            ip_obj = ipaddress.ip_address(_canonical_ip(args.address))
            raw_addr_json = _read_ip_addr_live(args.interface, ipv6=(ip_obj.version == 6))
        verify_host_interface_address(raw_addr_json, interface=args.interface, address=args.address)

    observed_at = args.observed_at or _utc_now_iso()
    if parse_iso_dt(observed_at) is None:
        raise RuntimeError("--observed-at 必须是带时区的合法 ISO 8601 时间")

    summary: dict[str, Any] = {"ok": True, "deviceId": args.device_id, "observedAt": observed_at}

    if args.heartbeat_out:
        hb = build_heartbeat_payload(
            device_id=args.device_id,
            address=args.address,
            observed_at=observed_at,
            ttl_seconds=args.ttl_seconds,
            source=args.heartbeat_source,
            interface=args.interface,
        )
        _atomic_write_json(Path(args.heartbeat_out), hb, mode=0o644)
        summary["heartbeat"] = {
            "written": True,
            "path": str(args.heartbeat_out),
            "interface": args.interface,
            "ttlSeconds": args.ttl_seconds,
        }

    if want_report:
        raw_stdout = (
            Path(args.probe_file).read_text(encoding="utf-8")
            if args.probe_file
            else _read_local_probe_stdout(include_containers=args.include_containers)
        )
        parsed = parse_probe_stdout(
            raw_stdout,
            device_id=args.device_id,
            host=args.address,
            source=args.source,
            observed_at=observed_at,
            include_containers=args.include_containers,
        )
        if args.include_containers:
            # 复用 build_linux_host_report 同源合并宿主与 Docker；若 Docker 不可用/受限则自动省略 servicesCollected 保旧记录。
            host_payload, _ = build_linux_host_report(
                parsed,
                revision=1,
                source=args.source,
                observed_at=observed_at,
            )
        else:
            host_payload, _ = build_split_linux_host_reports(
                parsed,
                revision=1,
                observed_at=observed_at,
                host_source=args.source,
            )
        content_hash = report_content_fingerprint(host_payload["report"])
        svc_count = len(host_payload["report"].get("services") or [])

        if args.report_out:
            _atomic_write_json(Path(args.report_out), host_payload, mode=0o600)
            summary["reportFile"] = {
                "written": True,
                "services": svc_count,
                "includeContainers": bool(args.include_containers),
                "contentHash": content_hash,
            }

        if args.post_report_url:
            url = _validate_target_report_url(
                args.post_report_url,
                device_id=args.device_id,
                expected_address=args.address,
            )
            state_path = Path(args.state_file) if args.state_file else None
            if _should_skip_report(
                state_path,
                content_hash=content_hash,
                now_iso=observed_at,
                min_refresh_seconds=args.min_refresh_seconds,
                force=args.force,
            ):
                summary["reportPost"] = {"status": "skipped_unchanged", "services": svc_count}
            else:
                if args.token_file:
                    token = _read_token_file(Path(args.token_file))
                else:
                    token = os.environ.get(args.token_env, "").strip()
                if not token:
                    raise RuntimeError(f"未提供管理令牌（请配置受保护的 --token-file 或环境变量 {args.token_env}）")
                ca_path = Path(args.ca_file) if args.ca_file else None
                opener = _build_strict_opener(ca_file=ca_path)
                device_url = url[: -len("/reports")]

                posted = False
                last_status = 0
                last_data: dict[str, Any] = {}
                for _attempt in range(2):
                    st_get, dev_resp = _http_json(opener, device_url, method="GET", token=token)
                    if st_get != 200 or not isinstance(dev_resp.get("device"), dict):
                        raise RuntimeError(f"读取目标设备信息失败（HTTP {st_get}）")
                    dev_obj = dev_resp["device"]
                    _verify_remote_device_identity(dev_obj, device_id=args.device_id, address=args.address)

                    # 若目标设备已存在同源容器记录，禁止未启用 --include-containers 的宿主报告清空或遗留过期容器。
                    if not args.include_containers:
                        same_src_ctrs = [
                            s for s in (dev_obj.get("services") or [])
                            if s.get("environment") == "容器"
                            and (s.get("managedSource") == args.source or s.get("source") == args.source)
                        ]
                        if same_src_ctrs:
                            raise RuntimeError(
                                f"目标设备存在 {len(same_src_ctrs)} 项同源（{args.source}）容器记录；"
                                "请使用受保护 host-only 模式的 --include-containers 同源刷新，避免清空或留下过期容器"
                            )

                    rev = int(dev_obj["revision"])
                    host_payload["revision"] = rev
                    last_status, last_data = _http_json(opener, url, method="POST", token=token, payload=host_payload)
                    if last_status == 409:
                        continue
                    if 200 <= last_status < 300:
                        if last_data.get("status") != "applied" or last_data.get("applied") is not True:
                            raise RuntimeError(
                                f"报告未被服务端应用（status={last_data.get('status')}, applied={last_data.get('applied')}），"
                                "未写入成功缓存"
                            )
                        posted = True
                        break
                    raise RuntimeError(f"提交宿主报告失败（HTTP {last_status}：{last_data.get('code') or 'error'}）")

                if not posted:
                    raise RuntimeError(f"提交宿主报告遇并发版本冲突，重试后仍失败（HTTP {last_status}）")
                if state_path is not None:
                    _atomic_write_json(
                        state_path,
                        {"contentHash": content_hash, "lastPostedAt": observed_at, "services": svc_count},
                        mode=0o600,
                    )
                summary["reportPost"] = {
                    "status": "applied",
                    "applied": True,
                    "services": svc_count,
                    "includeContainers": bool(args.include_containers),
                    "contentHash": content_hash,
                }

    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (APIError, RuntimeError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)
