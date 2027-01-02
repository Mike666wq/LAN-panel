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
import ssl
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

from .discovery import (
    build_snapshot,
    clean_interface_name,
    parse_ip_neigh_output,
    parse_router_clients_export,
)
from .schema import (
    APIError,
    DISCOVERY_COMPLETENESS,
    DISCOVERY_DEFAULT_TTL_SECONDS,
    DISCOVERY_SOURCE_KINDS,
)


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
    if scheme == "http" and hostname not in _LOOPBACK_HOSTS:
        raise RuntimeError("拒绝向非回环地址使用明文 HTTP 推送快照，请使用 HTTPS（可配合 --ca-file）")
    return url


def _build_strict_opener(*, ca_file: Path | None = None):
    try:
        if ca_file is not None:
            if ca_file.is_symlink() or not ca_file.is_file():
                raise RuntimeError(f"CA 文件必须是常规文件（拒绝符号链接）：{ca_file}")
            ssl_ctx = ssl.create_default_context(cafile=str(ca_file))
        else:
            ssl_ctx = ssl.create_default_context()
    except (OSError, ssl.SSLError) as err:
        raise RuntimeError(f"无法加载 CA 证书文件：{err}") from None
    ssl_ctx.check_hostname = True
    ssl_ctx.verify_mode = ssl.CERT_REQUIRED
    # 明确禁用环境变量代理并拒绝任何 3xx 跳转。
    return build_opener(ProxyHandler({}), HTTPSHandler(context=ssl_ctx), _NoRedirectHandler())


def _post_snapshot(url: str, payload: dict, *, token: str, ca_file: Path | None = None) -> dict:
    _validate_post_url(url)
    opener = _build_strict_opener(ca_file=ca_file)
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
    parser.add_argument("--post-url", default=None, help="推送快照的目标 API URL（仅限 HTTPS 或回环 HTTP，路径固定 /api/discovery/snapshots）")
    parser.add_argument("--ca-file", default=None, help="内网自签 CA 证书路径（严格 TLS 校验，禁用环境代理与跳转）")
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

    errors: list[str] = []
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
        errors.append(str(err))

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
            ca_file = Path(args.ca_file) if args.ca_file else None
            res = _post_snapshot(args.post_url, snapshot, token=token, ca_file=ca_file)
            print(json.dumps({"ok": True, "status": res.get("status"), "applied": res.get("applied")}, ensure_ascii=False))
        except RuntimeError as err:
            print(str(err), file=sys.stderr)
            return 1
    else:
        print(json.dumps({
            "ok": not errors,
            "source": snapshot["source"],
            "observations": len(snapshot["observations"]),
            "errors": errors,
        }, ensure_ascii=False))

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
