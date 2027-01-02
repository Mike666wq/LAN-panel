"""独立可挂载的 Linux SSH 只读采集业务服务与路由分发模块。

路由契约（待下一阶段在 lan/api.py 中挂载）：
- GET    /api/devices/{id}/ssh-binding        读取非敏感 SSH 绑定元数据
- PUT    /api/devices/{id}/ssh-binding        登记/更新/异动后重新确认非敏感 SSH 绑定
- DELETE /api/devices/{id}/ssh-binding        解绑 SSH 绑定
- POST   /api/devices/{id}/collect/linux-ssh  使用服务器已登记绑定执行单次只读采集

核心安全保证：
- 默认禁用（SSHServiceConfig.enabled=False），须由部署配置显式启用。
- 服务器端强制校验 SSH 凭据端点来源边界：允许 direct HTTPS、真实回环或严格私有 LAN/Docker bridge 对端的 HTTP（Host 限回环/私有 LAN IP 字面量）；
  禁止公网/非受信对端或任意域名明文 HTTP 提交 SSH 凭据，不信任任意客户端伪造的 X-Forwarded-*/Forwarded；
  保留旧 trusted_proxy_https 分支仅限真实 TCP 回环对端（不扩大到所有私网/bridge；Docker bridge 反代若需 SSH 可将 Host 改写为回环或私有 IP）。
- 指纹、目标地址、端口、用户名、设备 ID 与报告来源均以服务器端 ssh_bindings 为唯一权威；
  客户端提交不一致的值直接拒绝（403/409），不得覆盖或跳转。
- 网络等待期间绝不持有 SQLite 写锁；连接前后两次复核设备存在性、binding_version、
  地址绑定、IP 复用与 OS 语义变化。
- 第一层周期更新 seen_at/state 递增 devices.revision 时不导致无意义的 409 冲突。
- 系统/宿主服务（linux-ssh-host）与 Docker 容器服务（linux-ssh-docker）完全独立；
  默认不要求 Docker（include_containers 默认 False）。
- 严格区分管理令牌 401（code='unauthorized'）与目标 SSH 401（code='auth_failed'/'invalid_credential'）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from .linux_ssh import (
    CollectLimits,
    ConcurrencyLimiter,
    DEFAULT_COLLECT_LIMITS,
    DEFAULT_CONCURRENCY_LIMITER,
    SSHAuth,
    SSHCollectError,
    SSHCollectRequest,
    SSHTransportProtocol,
    TargetPolicy,
    collect_linux_host_async,
)
from .schema import APIError, ID_PATTERN, parse_iso_dt
from .ssh_binding import (
    classify_device_os_status,
    delete_ssh_binding,
    get_ssh_binding,
    list_auto_poll_bindings,
    mark_binding_needs_reconfirm,
    record_auto_poll_failure,
    record_binding_collect_outcome,
    row_to_binding,
    save_ssh_binding,
)
from .ssh_parser import ParsedMultiOSProbe
from .ssh_parser import build_split_linux_host_reports
from .ssh_policy import (
    DEFAULT_ALLOWED_CIDRS,
    FORBIDDEN_REQUEST_KEYS,
    MAX_PRIVATE_KEY_LEN,
    fingerprints_match,
    is_private_lan_ip,
    normalize_ip_str,
)

DEVICE_SSH_BINDING_PATH = re.compile(r"^/api/devices/([^/]+)/ssh-binding$")
DEVICE_SSH_COLLECT_PATH = re.compile(r"^/api/devices/([^/]+)/collect/linux-ssh$")
DEVICE_SSH_COLLECT_ALIAS_PATH = re.compile(r"^/api/devices/([^/]+)/collect/ssh$")

AUTO_POLL_OFFLINE_THRESHOLD = 2
AUTO_POLL_TICK_SECONDS = 30

HOST_REPORT_SOURCE = "linux-ssh-host"
DOCKER_REPORT_SOURCE = "linux-ssh-docker"

COLLECT_ALLOWED_KEYS = frozenset({
    "deviceId",
    "revision",
    "bindingVersion",
    "host",
    "port",
    "username",
    "expectedFingerprint",
    "expectedHostKeyType",
    "includeContainers",
    "auth",
})
COLLECT_AUTH_ALLOWED_KEYS = frozenset({"method", "password", "privateKey", "passphrase"})
SSH_SENSITIVE_QUERY_KEYS = frozenset({
    "token", "access_token", "admin_token", "authorization", "api_key", "key",
    "password", "passwd", "passphrase", "private_key", "privatekey", "secret",
})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})


def _parse_cidrs_env(raw: str | None) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return DEFAULT_ALLOWED_CIDRS
    items = [part.strip() for part in raw.split(",") if part.strip()]
    if not items:
        return DEFAULT_ALLOWED_CIDRS
    # TargetPolicy.__post_init__ 会校验 CIDR 格式并始终叠加 ALWAYS_DENIED_CIDRS。
    return tuple(items)


@dataclass(frozen=True)
class SSHServiceConfig:
    """SSH 采集服务运行时配置（默认禁用，默认不信任任何反代转发头）。"""

    enabled: bool = False
    allowed_cidrs: tuple[str, ...] = DEFAULT_ALLOWED_CIDRS
    require_secure_transport: bool = True
    trusted_proxy_https: bool = False
    include_containers_default: bool = False
    allow_loopback_for_test: bool = False
    allow_multi_os: bool = False
    auto_poll_key_file: str | None = None
    auto_poll_interval_seconds: int = AUTO_POLL_TICK_SECONDS

    @property
    def policy(self) -> TargetPolicy:
        return TargetPolicy(
            allowed_cidrs=self.allowed_cidrs,
            allow_loopback=self.allow_loopback_for_test,
        )

    @classmethod
    def from_env(
        cls,
        *,
        enabled: bool | None = None,
        allowed_cidrs: str | tuple[str, ...] | None = None,
        trusted_proxy_https: bool | None = None,
        require_secure_transport: bool = True,
        allow_multi_os: bool = True,
        auto_poll_key_file: str | None = None,
    ) -> "SSHServiceConfig":
        is_enabled = os.environ.get("LAN_SSH_ENABLED") == "1" if enabled is None else bool(enabled)
        if isinstance(allowed_cidrs, tuple):
            parsed_cidrs = allowed_cidrs if allowed_cidrs else DEFAULT_ALLOWED_CIDRS
        else:
            raw_cidrs = os.environ.get("LAN_SSH_ALLOWED_CIDRS") if allowed_cidrs is None else allowed_cidrs
            parsed_cidrs = _parse_cidrs_env(raw_cidrs)
        is_trusted_proxy = (
            os.environ.get("LAN_SSH_TRUSTED_PROXY_HTTPS") == "1"
            if trusted_proxy_https is None
            else bool(trusted_proxy_https)
        )
        raw_key_file = (
            os.environ.get("LAN_SSH_AUTO_POLL_KEY_FILE")
            if auto_poll_key_file is None
            else auto_poll_key_file
        )
        key_file = raw_key_file.strip() if isinstance(raw_key_file, str) and raw_key_file.strip() else None
        return cls(
            enabled=is_enabled,
            allowed_cidrs=parsed_cidrs,
            require_secure_transport=require_secure_transport,
            trusted_proxy_https=is_trusted_proxy,
            include_containers_default=False,
            allow_loopback_for_test=False,
            allow_multi_os=allow_multi_os,
            auto_poll_key_file=key_file,
        )


def check_ssh_query_no_credentials(query: str) -> None:
    if not query:
        return
    for key, _ in parse_qsl(query, keep_blank_values=True):
        if key.lower() in SSH_SENSITIVE_QUERY_KEYS:
            raise SSHCollectError(
                "credential_in_url",
                "禁止通过 URL 查询参数传递凭据",
                http_status=400,
            )


def _is_loopback_peer_ip(client_ip: str | None) -> bool:
    """仅依据真实 TCP 对端 IP 判定本机回环，供旧 trusted_proxy_https 分支严格限制使用。"""
    if not client_ip or not isinstance(client_ip, str):
        return False
    text = client_ip.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    if "%" in text:
        return False
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def _is_loopback_or_private_peer_ip(client_ip: str | None) -> bool:
    """仅依据真实 TCP 对端 IP 判定回环或严格私有 LAN/Docker bridge 对端。

    绝不信任客户端可伪造的 Host / X-Forwarded-For / X-Forwarded-Proto / Forwarded。
    """
    if not client_ip or not isinstance(client_ip, str):
        return False
    text = client_ip.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    if "%" in text:
        return False
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback or is_private_lan_ip(str(ip))


def _parse_host_header(host_header: str) -> str | None:
    """严格解析 Host 头，拒绝空白、内嵌凭据、路径、查询串、片段或非法端口。"""
    cleaned = host_header.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return None
    try:
        parsed = urlsplit(f"http://{cleaned}")
        if (
            parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            return None
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError:
        return None
    return hostname.lower() if hostname else None


def _is_valid_host_header(host_header: str) -> bool:
    if not host_header:
        return True
    return _parse_host_header(host_header) is not None


def _is_loopback_or_private_host_header(host_header: str) -> bool:
    hostname = _parse_host_header(host_header)
    if not hostname:
        return False
    if hostname in _LOOPBACK_HOSTS:
        return True
    return is_private_lan_ip(hostname)


def verify_ssh_secure_transport(
    headers: dict[str, str],
    *,
    scheme: str,
    client_ip: str | None = None,
    allowed_origins: tuple[tuple[str, str, int], ...] = (),
    trusted_proxy_https: bool = False,
    require_secure: bool = True,
) -> None:
    """服务器端传输与来源校验（Fail-Closed，拒信任意客户端伪造头）。

    允许条件（满足其一）：
    1. 直接 TLS 请求（scheme == 'https'，例如外部反代或上游已终止 TLS）；
    2. 真实 TCP 对端 IP（client_ip）为本机回环或严格私有 LAN / Docker bridge 地址
       （RFC 1918 / IPv6 ULA），且 Host 为回环或私有 LAN IP 字面量；
    3. 服务端显式启用 trusted_proxy_https=True，且真实 TCP 对端 IP 为本机回环
       （不扩大到所有私网/bridge；Docker bridge 反代若需 SSH 可将 Host 改写为回环或私有 IP），
       且请求 Origin 精确匹配 LAN_ALLOWED_ORIGINS 中的 https:// 受信源。
    """
    host_header = headers.get("host", "")
    if not _is_valid_host_header(host_header):
        raise SSHCollectError("invalid_host_header", "请求 Host 头格式非法", http_status=403)
    if not require_secure:
        return
    if scheme.lower() == "https":
        return
    if _is_loopback_or_private_peer_ip(client_ip) and _is_loopback_or_private_host_header(host_header):
        return
    if trusted_proxy_https and _is_loopback_peer_ip(client_ip):
        origin = headers.get("origin", "").strip()
        if origin:
            try:
                parsed = urlsplit(origin)
                port = parsed.port if parsed.port is not None else 443
            except ValueError:
                parsed = None
                port = 0
            if (
                parsed is not None
                and parsed.scheme.lower() == "https"
                and parsed.hostname
                and parsed.path in ("", "/")
                and not parsed.query
                and not parsed.fragment
                and not parsed.username
                and not parsed.password
            ):
                if ("https", parsed.hostname.lower(), port) in allowed_origins:
                    return
    raise SSHCollectError(
        "insecure_transport",
        "禁止通过公网/非受信对端或非私有域名明文 HTTP 提交或管理 SSH 采集凭据；请使用回环、私有内网 IP（RFC 1918 / IPv6 ULA）或外部 HTTPS 反向代理",
        http_status=403,
    )


def _semantic_os_identity(os_obj: dict[str, Any]) -> tuple[Any, ...]:
    return (
        os_obj.get("id"),
        os_obj.get("name"),
        os_obj.get("version"),
        os_obj.get("build"),
        os_obj.get("kernel"),
        os_obj.get("cpuArch"),
        os_obj.get("productType"),
        tuple(str(c) for c in (os_obj.get("conflicts") or [])),
    )


def _load_device_addresses(raw_json: str | None) -> list[str]:
    try:
        items = json.loads(raw_json or "[]")
    except ValueError:
        return []
    result: list[str] = []
    for rec in items if isinstance(items, list) else []:
        if isinstance(rec, dict) and isinstance(rec.get("address"), str):
            norm = normalize_ip_str(rec["address"])
            if norm and norm not in result:
                result.append(norm)
        elif isinstance(rec, str):
            norm = normalize_ip_str(rec)
            if norm and norm not in result:
                result.append(norm)
    return result


def _parse_collect_body(body: Any, *, default_include_containers: bool) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise SSHCollectError("invalid_request", "采集请求必须是 JSON 对象", http_status=422)
    for k in body:
        if isinstance(k, str) and k.strip().lower() in FORBIDDEN_REQUEST_KEYS:
            raise SSHCollectError(
                "forbidden_field",
                f"只读采集请求禁止包含危险或未授权字段：{k}",
                http_status=422,
                details={"field": k},
            )
        if isinstance(k, str) and k.strip().lower() == "source":
            raise SSHCollectError(
                "source_override_forbidden",
                "报告来源由服务器端固定管理，不允许客户端指定",
                http_status=403,
                details={"field": "source"},
            )
    unknown = sorted(set(body.keys()) - COLLECT_ALLOWED_KEYS)
    if unknown:
        raise SSHCollectError(
            "unknown_field",
            f"采集请求包含不支持的字段：{', '.join(unknown)}",
            http_status=422,
            details={"unknown": unknown},
        )
    raw_auth = body.get("auth")
    if not isinstance(raw_auth, dict):
        raise SSHCollectError("invalid_credential", "必须提供 auth 鉴权对象（密码或私钥二选一）", http_status=422)
    unknown_auth = sorted(set(raw_auth.keys()) - COLLECT_AUTH_ALLOWED_KEYS)
    if unknown_auth:
        raise SSHCollectError(
            "unknown_field",
            f"auth 包含不支持的字段：{', '.join(unknown_auth)}",
            http_status=422,
            details={"unknown": unknown_auth},
        )
    method = raw_auth.get("method")
    auth = SSHAuth(
        method=method if isinstance(method, str) else "",
        password=raw_auth.get("password"),
        private_key=raw_auth.get("privateKey"),
        passphrase=raw_auth.get("passphrase"),
    )
    inc_ctr = body.get("includeContainers", default_include_containers)
    if not isinstance(inc_ctr, bool):
        raise SSHCollectError("invalid_request", "includeContainers 必须是布尔值", http_status=422)
    bver = body.get("bindingVersion")
    if bver is not None and (isinstance(bver, bool) or not isinstance(bver, int) or bver < 1):
        raise SSHCollectError("invalid_request", "bindingVersion 必须是正整数", http_status=422)
    rev = body.get("revision")
    if rev is not None and (isinstance(rev, bool) or not isinstance(rev, int) or rev < 1):
        raise SSHCollectError("invalid_request", "revision 必须是正整数", http_status=422)
    return {
        "deviceId": body.get("deviceId"),
        "revision": rev,
        "bindingVersion": bver,
        "host": body.get("host"),
        "port": body.get("port"),
        "username": body.get("username"),
        "expectedFingerprint": body.get("expectedFingerprint"),
        "expectedHostKeyType": body.get("expectedHostKeyType"),
        "includeContainers": inc_ctr,
        "auth": auth,
    }


def _verify_client_does_not_override_binding(
    parsed_body: dict[str, Any],
    device_id: str,
    binding: dict[str, Any],
) -> None:
    if parsed_body["deviceId"] is not None and parsed_body["deviceId"] != device_id:
        raise SSHCollectError(
            "binding_override_forbidden",
            "请求体 deviceId 与路由设备不一致，已拒绝",
            http_status=403,
        )
    if parsed_body["bindingVersion"] is not None and parsed_body["bindingVersion"] != binding["bindingVersion"]:
        raise SSHCollectError(
            "binding_version_conflict",
            "SSH 绑定版本已变化，请刷新设备详情后重新确认",
            http_status=409,
            details={"currentBindingVersion": binding["bindingVersion"]},
        )
    if parsed_body["host"] is not None:
        norm_req = normalize_ip_str(parsed_body["host"])
        if norm_req != binding["host"]:
            raise SSHCollectError(
                "binding_override_forbidden",
                "目标地址必须与服务器端已登记绑定一致，禁止客户端覆盖跳转",
                http_status=403,
            )
    if parsed_body["port"] is not None and parsed_body["port"] != binding["port"]:
        raise SSHCollectError(
            "binding_override_forbidden",
            "SSH 端口必须与服务器端已登记绑定一致，禁止客户端覆盖",
            http_status=403,
        )
    if parsed_body["username"] is not None and parsed_body["username"] != binding["username"]:
        raise SSHCollectError(
            "binding_override_forbidden",
            "SSH 用户名必须与服务器端已登记绑定一致，禁止客户端覆盖",
            http_status=403,
        )
    if parsed_body["expectedFingerprint"] is not None:
        req_fp = parsed_body["expectedFingerprint"]
        if not isinstance(req_fp, str) or not fingerprints_match(req_fp.strip(), binding["expectedFingerprint"]):
            raise SSHCollectError(
                "binding_override_forbidden",
                "SSH 指纹必须以服务器端已登记值为准；如指纹异动请先通过独立核对流程重新登记",
                http_status=409,
            )
    if parsed_body["expectedHostKeyType"] is not None and parsed_body["expectedHostKeyType"] != binding["expectedHostKeyType"]:
        raise SSHCollectError(
            "binding_override_forbidden",
            "主机密钥算法必须与服务器端已登记绑定一致",
            http_status=409,
        )


def _snapshot_pre_state(
    store: Any,
    device_id: str,
    policy: TargetPolicy,
    *,
    allow_multi_os: bool = False,
) -> dict[str, Any]:
    with store._read_conn() as conn:
        if conn is None:
            raise SSHCollectError("not_found", f"设备不存在：{device_id}", http_status=404)
        dev_row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
        if dev_row is None:
            raise SSHCollectError("not_found", f"设备不存在：{device_id}", http_status=404)
        tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ssh_bindings'").fetchone()
        if tbl is None:
            raise SSHCollectError("ssh_binding_not_found", "该设备尚未登记 SSH 绑定与预期指纹", http_status=404)
        b_row = conn.execute("SELECT * FROM ssh_bindings WHERE device_id = ?", (device_id,)).fetchone()
        if b_row is None:
            raise SSHCollectError("ssh_binding_not_found", "该设备尚未登记 SSH 绑定与预期指纹", http_status=404)

        binding = row_to_binding(b_row)
        if binding["status"] != "active":
            raise SSHCollectError(
                "host_key_reconfirm_required",
                "该设备 SSH 指纹发生异动，需管理员通过独立渠道重新核对登记后方可采集",
                http_status=409,
            )

        bound_addrs = _load_device_addresses(dev_row["addresses_json"])
        policy.validate(binding["host"], bound_addresses=bound_addrs)

        other_owners = []
        for r in conn.execute("SELECT id, addresses_json FROM devices WHERE id != ?", (device_id,)).fetchall():
            if binding["host"] in _load_device_addresses(r["addresses_json"]):
                other_owners.append(r["id"])
        if other_owners:
            raise SSHCollectError(
                "address_reuse_conflict",
                "该绑定 IP 已被其他设备复用，已拒绝 SSH 采集，请先核实地址归属",
                http_status=409,
                details={"otherDeviceIds": other_owners},
            )

        os_obj = json.loads(dev_row["os_json"] or "{}")
        os_status = classify_device_os_status(os_obj if isinstance(os_obj, dict) else {})
        if not allow_multi_os:
            if os_status == "non_linux":
                raise SSHCollectError("unsupported_os", "已知非 Linux 设备禁止执行 SSH 采集", http_status=422)
            if os_status == "unknown" and not binding["linuxVerified"]:
                raise SSHCollectError("linux_verification_required", "设备系统未知且未核实为 Linux", http_status=422)

        return {
            "deviceRevision": int(dev_row["revision"]),
            "addresses": tuple(sorted(bound_addrs)),
            "osIdentity": _semantic_os_identity(os_obj if isinstance(os_obj, dict) else {}),
            "binding": binding,
            "bindingTuple": (
                binding["bindingVersion"],
                binding["host"],
                binding["port"],
                binding["username"],
                binding["expectedFingerprint"],
                binding["expectedHostKeyType"],
                binding["status"],
            ),
        }


def _load_key_from_file(key_path: str | None) -> str | None:
    """安全只读读取服务器端非交互私钥文件（拒绝符号链接与超限文件，不落盘副本）。"""
    if not key_path:
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(key_path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > MAX_PRIVATE_KEY_LEN:
            return None
        raw = os.read(fd, MAX_PRIVATE_KEY_LEN + 1)
        if len(raw) > MAX_PRIVATE_KEY_LEN:
            return None
        return raw.decode("utf-8")
    except Exception:
        return None
    finally:
        os.close(fd)


class SSHServiceManager:
    """可挂载的跨平台 SSH 只读采集业务管理器。"""

    def __init__(
        self,
        *,
        config: SSHServiceConfig | None = None,
        limits: CollectLimits = DEFAULT_COLLECT_LIMITS,
        limiter: ConcurrencyLimiter | None = None,
        transport: SSHTransportProtocol | None = None,
        clock: Callable[[], str] | None = None,
        auto_poll_auth_factory: Callable[[dict[str, Any]], SSHAuth | None] | None = None,
    ):
        self.config = config or SSHServiceConfig()
        self.limits = limits
        self.limiter = limiter or DEFAULT_CONCURRENCY_LIMITER
        self.transport = transport
        self.clock = clock
        self.auto_poll_auth_factory = auto_poll_auth_factory

    def _require_enabled(self) -> None:
        if not self.config.enabled:
            raise SSHCollectError(
                "ssh_collect_disabled",
                "第二层 SSH 采集当前未启用（需显式配置 LAN_SSH_ENABLED=1）",
                http_status=403,
            )

    def get_binding(self, store: Any, device_id: str) -> dict[str, Any]:
        binding = get_ssh_binding(store, device_id)
        return {"deviceId": device_id, "binding": binding, "enabled": self.config.enabled}

    def put_binding(
        self,
        store: Any,
        device_id: str,
        payload: Any,
        *,
        headers: dict[str, str] | None = None,
        scheme: str = "http",
        client_ip: str | None = None,
        allowed_origins: tuple[tuple[str, str, int], ...] = (),
    ) -> dict[str, Any]:
        self._require_enabled()
        verify_ssh_secure_transport(
            headers or {},
            scheme=scheme,
            client_ip=client_ip,
            allowed_origins=allowed_origins,
            trusted_proxy_https=self.config.trusted_proxy_https,
            require_secure=self.config.require_secure_transport,
        )
        return save_ssh_binding(
            store,
            device_id,
            payload,
            policy=self.config.policy,
            allow_multi_os=self.config.allow_multi_os,
        )

    def delete_binding(
        self,
        store: Any,
        device_id: str,
        *,
        expected_binding_version: int | None = None,
    ) -> dict[str, Any]:
        return delete_ssh_binding(store, device_id, expected_binding_version=expected_binding_version)

    async def _execute_collect_with_auth_async(
        self,
        store: Any,
        device_id: str,
        auth: SSHAuth,
        *,
        parsed_body: dict[str, Any] | None = None,
        include_containers: bool = False,
        multi_os: bool = False,
        track_auto_poll_failures: bool = False,
    ) -> dict[str, Any]:
        # Phase A：短读事务校验并快照（不持锁进入网络 I/O）
        pre = _snapshot_pre_state(store, device_id, self.config.policy, allow_multi_os=multi_os)
        binding = pre["binding"]
        if parsed_body is not None:
            _verify_client_does_not_override_binding(parsed_body, device_id, binding)

        request = SSHCollectRequest(
            device_id=device_id,
            host=binding["host"],
            port=binding["port"],
            username=binding["username"],
            expected_fingerprint=binding["expectedFingerprint"],
            expected_host_key_type=binding["expectedHostKeyType"],
            auth=auth,
            revision=pre["deviceRevision"],
            source=HOST_REPORT_SOURCE,
            include_containers=include_containers,
            limits=self.limits,
        )

        # Phase B：网络采集（期间零 DB 锁）
        try:
            collect_result = await collect_linux_host_async(
                request,
                transport=self.transport,
                bound_addresses=list(pre["addresses"]),
                policy=self.config.policy,
                limiter=self.limiter,
                clock=self.clock,
                multi_os=multi_os,
            )
        except SSHCollectError as exc:
            obs_ts = self.clock() if self.clock is not None else None
            if exc.code in ("host_key_mismatch", "host_key_type_mismatch"):
                mark_binding_needs_reconfirm(
                    store,
                    device_id,
                    expected_binding_version=binding["bindingVersion"],
                    error_code=exc.code,
                    summary=exc.message,
                )
            elif track_auto_poll_failures and exc.code in ("timeout", "connect_failed"):
                failures = record_auto_poll_failure(
                    store,
                    device_id,
                    expected_binding_version=binding["bindingVersion"],
                    error_code=exc.code,
                    summary=exc.message,
                    observed_at=obs_ts,
                )
                if failures >= AUTO_POLL_OFFLINE_THRESHOLD and hasattr(store, "mark_device_ssh_offline"):
                    store.mark_device_ssh_offline(
                        device_id,
                        source="ssh-auto-poll",
                        reason=exc.code,
                        at=obs_ts,
                    )
            else:
                record_binding_collect_outcome(
                    store,
                    device_id,
                    expected_binding_version=binding["bindingVersion"],
                    status="failed",
                    code=exc.code,
                    summary=exc.message,
                    observed_at=obs_ts,
                )
            raise

        # Phase C：复核身份/绑定/IP 归属/语义 OS（允许第一层仅更新 seen_at/state 引起的 revision 推进）
        split_probe = ParsedMultiOSProbe(
            host_time=collect_result.host_time,
            remote_uid=None,
            hostname=collect_result.hostname,
            os_raw={
                k: v
                for k, v in (collect_result.parsed_report.get("os") or {}).items()
                if k in ("id", "name", "version", "release", "build", "kernel", "arch", "cpuArch", "productType") and v is not None
            },
            os_source_file=collect_result.os_source_file,
            service_manager=collect_result.service_manager,
            system_services_status=collect_result.system_services_status,
            container_services_status=collect_result.container_services_status,
            services_complete=collect_result.services_complete,
            services=collect_result.services,
            service_details=collect_result.service_details,
            listeners=collect_result.listeners,
            warnings=collect_result.warnings,
            limitations=collect_result.limitations,
            platform=collect_result.platform,
            hardware_model=collect_result.hardware_model,
            manufacturer=collect_result.manufacturer,
            addresses=list(collect_result.addresses),
        )

        host_outcome: dict[str, Any] | None = None
        docker_outcome: dict[str, Any] | None = None
        for attempt in range(2):
            post = _snapshot_pre_state(store, device_id, self.config.policy, allow_multi_os=multi_os)
            if post["bindingTuple"] != pre["bindingTuple"]:
                raise SSHCollectError(
                    "binding_changed",
                    "采集期间 SSH 绑定已变更或待重新确认，结果已丢弃未写入",
                    http_status=409,
                )
            if post["addresses"] != pre["addresses"]:
                raise SSHCollectError(
                    "revision_conflict",
                    "采集期间设备地址记录已变更，结果已丢弃，请刷新后重试",
                    http_status=409,
                )
            if post["osIdentity"] != pre["osIdentity"]:
                raise SSHCollectError(
                    "revision_conflict",
                    "采集期间设备系统信息已被其他操作修改，结果已丢弃，请刷新后重试",
                    http_status=409,
                )
            current_rev = post["deviceRevision"]
            host_payload, docker_payload = build_split_linux_host_reports(
                split_probe,
                revision=current_rev,
                observed_at=collect_result.observed_at,
                host_source=HOST_REPORT_SOURCE,
                docker_source=DOCKER_REPORT_SOURCE,
            )
            try:
                host_outcome = store.import_report(device_id, host_payload)
            except APIError as err:
                if err.code == "revision_conflict" and attempt == 0:
                    continue
                raise SSHCollectError(err.code, err.message, http_status=err.status, details=err.details) from None

            if docker_payload is not None and host_outcome.get("status") != "conflict":
                next_rev = int((host_outcome.get("device") or {}).get("revision") or current_rev)
                docker_payload["revision"] = next_rev
                try:
                    docker_outcome = store.import_report(device_id, docker_payload)
                except APIError as err:
                    if err.code == "revision_conflict":
                        docker_outcome = {"status": "skipped_revision_conflict", "applied": False, "warnings": [err.message]}
                    else:
                        raise SSHCollectError(err.code, err.message, http_status=err.status, details=err.details) from None
            break

        assert host_outcome is not None
        if host_outcome.get("status") != "conflict" and hasattr(store, "apply_ssh_probe_enrichment"):
            enrichment = store.apply_ssh_probe_enrichment(
                device_id,
                hostname=collect_result.hostname,
                hardware_model=collect_result.hardware_model,
                addresses=collect_result.addresses if multi_os else None,
                mark_online=True,
                observed_at=collect_result.observed_at,
                source=HOST_REPORT_SOURCE,
            )
            if enrichment.get("device") is not None:
                host_outcome = {**host_outcome, "device": enrichment["device"]}

        overall_status = (
            "conflict"
            if host_outcome.get("status") == "conflict" or (docker_outcome and docker_outcome.get("status") == "conflict")
            else ("complete" if collect_result.services_complete else (
                "uncollected" if collect_result.system_services_status == "unavailable" and not collect_result.services else "partial"
            ))
        )
        record_binding_collect_outcome(
            store,
            device_id,
            expected_binding_version=binding["bindingVersion"],
            status=overall_status,
            code=None,
            summary=f"platform={collect_result.platform}, host={host_outcome.get('status')}, sys={collect_result.system_services_status}, ctr={collect_result.container_services_status}",
            observed_at=collect_result.observed_at,
            reset_failures=True,
        )
        return {
            "collection": collect_result.to_summary(),
            "serviceDetails": collect_result.service_details,
            "import": host_outcome,
            "dockerImport": docker_outcome,
        }

    async def collect_async(
        self,
        store: Any,
        device_id: str,
        payload: Any,
        *,
        headers: dict[str, str] | None = None,
        scheme: str = "http",
        client_ip: str | None = None,
        allowed_origins: tuple[tuple[str, str, int], ...] = (),
        multi_os: bool | None = None,
    ) -> dict[str, Any]:
        parsed_body: dict[str, Any] | None = None
        auth: SSHAuth | None = None
        try:
            self._require_enabled()
            verify_ssh_secure_transport(
                headers or {},
                scheme=scheme,
                client_ip=client_ip,
                allowed_origins=allowed_origins,
                trusted_proxy_https=self.config.trusted_proxy_https,
                require_secure=self.config.require_secure_transport,
            )
            parsed_body = _parse_collect_body(
                payload,
                default_include_containers=self.config.include_containers_default,
            )
            auth = parsed_body["auth"]
            use_multi_os = self.config.allow_multi_os if multi_os is None else bool(multi_os)
            return await self._execute_collect_with_auth_async(
                store,
                device_id,
                auth,
                parsed_body=parsed_body,
                include_containers=parsed_body["includeContainers"],
                multi_os=use_multi_os,
                track_auto_poll_failures=False,
            )
        finally:
            if auth is not None:
                auth.clear()
            if parsed_body is not None:
                parsed_body["auth"] = None

    def collect(
        self,
        store: Any,
        device_id: str,
        payload: Any,
        *,
        headers: dict[str, str] | None = None,
        scheme: str = "http",
        client_ip: str | None = None,
        allowed_origins: tuple[tuple[str, str, int], ...] = (),
        multi_os: bool | None = None,
    ) -> dict[str, Any]:
        """同步包装函数，供标准库 HTTP / APIDispatcher / 同步测试调用。"""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(
                self.collect_async(
                    store,
                    device_id,
                    payload,
                    headers=headers,
                    scheme=scheme,
                    client_ip=client_ip,
                    allowed_origins=allowed_origins,
                    multi_os=multi_os,
                )
            )
        raise SSHCollectError(
            "invalid_context",
            "当前线程已有运行中的事件循环，请改用 await manager.collect_async()",
            http_status=500,
        )

    def _resolve_auto_poll_auth(self, binding: dict[str, Any]) -> SSHAuth | None:
        if self.auto_poll_auth_factory is not None:
            return self.auto_poll_auth_factory(binding)
        key_text = _load_key_from_file(self.config.auto_poll_key_file)
        if not key_text:
            return None
        return SSHAuth(method="private_key", private_key=key_text)

    async def auto_poll_once_async(self, store: Any, *, force: bool = False) -> dict[str, Any]:
        """执行一轮后台只读 SSH 自动轮询（仅限已启用且具备非交互私钥的绑定）。"""
        summary = {"polled": 0, "succeeded": 0, "failed": 0, "skipped": 0}
        if not self.config.enabled:
            return summary
        bindings = list_auto_poll_bindings(store)
        if not bindings:
            return summary
        now_iso = self.clock() if self.clock is not None else datetime.now(UTC).isoformat(timespec="seconds")
        now_dt = parse_iso_dt(now_iso) or datetime.now(UTC)

        for binding in bindings:
            interval = int(binding.get("autoPollSeconds") or 0)
            if interval < 60:
                summary["skipped"] += 1
                continue
            if not force:
                last_dt = parse_iso_dt(binding.get("lastCollectAt"))
                if last_dt is not None and (now_dt - last_dt).total_seconds() < interval:
                    summary["skipped"] += 1
                    continue
            auth = self._resolve_auto_poll_auth(binding)
            if auth is None:
                summary["skipped"] += 1
                continue
            summary["polled"] += 1
            try:
                await self._execute_collect_with_auth_async(
                    store,
                    binding["deviceId"],
                    auth,
                    include_containers=self.config.include_containers_default,
                    multi_os=True,
                    track_auto_poll_failures=True,
                )
                summary["succeeded"] += 1
            except SSHCollectError:
                summary["failed"] += 1
            except Exception:
                summary["failed"] += 1
            finally:
                auth.clear()
        return summary

    def auto_poll_once(self, store: Any, *, force: bool = False) -> dict[str, Any]:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.auto_poll_once_async(store, force=force))
        raise SSHCollectError(
            "invalid_context",
            "当前线程已有运行中的事件循环，请改用 await manager.auto_poll_once_async()",
            http_status=500,
        )


def match_ssh_route(raw_path: str) -> tuple[str | None, str | None, tuple[str, ...]]:
    """供 lan/api.py 路由分发复用。"""
    m = DEVICE_SSH_BINDING_PATH.fullmatch(raw_path)
    if m:
        return "ssh_binding", m.group(1), ("GET", "PUT", "DELETE")
    m = DEVICE_SSH_COLLECT_PATH.fullmatch(raw_path)
    if m:
        return "ssh_collect", m.group(1), ("POST",)
    m = DEVICE_SSH_COLLECT_ALIAS_PATH.fullmatch(raw_path)
    if m:
        return "ssh_collect", m.group(1), ("POST",)
    return None, None, ()


def dispatch_ssh_route(
    manager: SSHServiceManager,
    store: Any,
    *,
    route: str,
    raw_device_id: str,
    method: str,
    query: str,
    headers: dict[str, str],
    parsed_body: Any = None,
    scheme: str = "http",
    client_ip: str | None = None,
    allowed_origins: tuple[tuple[str, str, int], ...] = (),
) -> tuple[int, dict[str, Any]]:
    """统一执行 SSH 路由并返回 (http_status, json_payload)。"""
    try:
        check_ssh_query_no_credentials(query)
        if not ID_PATTERN.fullmatch(raw_device_id):
            raise SSHCollectError("not_found", "设备不存在", http_status=404)

        if route == "ssh_binding":
            if method == "GET":
                return 200, manager.get_binding(store, raw_device_id)
            if method == "PUT":
                return 200, manager.put_binding(
                    store, raw_device_id, parsed_body,
                    headers=headers, scheme=scheme, client_ip=client_ip, allowed_origins=allowed_origins,
                )
            if method == "DELETE":
                bver: int | None = None
                if query:
                    pairs = parse_qsl(query, keep_blank_values=True)
                    if len(pairs) != 1 or pairs[0][0] != "bindingVersion" or not pairs[0][1].isdigit() or int(pairs[0][1]) < 1:
                        raise SSHCollectError("invalid_query", "仅支持 ?bindingVersion=<正整数>", http_status=400)
                    bver = int(pairs[0][1])
                return 200, manager.delete_binding(store, raw_device_id, expected_binding_version=bver)

        if route == "ssh_collect" and method == "POST":
            return 200, manager.collect(
                store, raw_device_id, parsed_body,
                headers=headers, scheme=scheme, client_ip=client_ip, allowed_origins=allowed_origins,
            )

        return 405, {"error": "Method Not Allowed", "code": "method_not_allowed"}
    except SSHCollectError as exc:
        return exc.http_status, exc.to_payload()
    except APIError as exc:
        return exc.status, exc.to_payload()
