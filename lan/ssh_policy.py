"""Linux SSH 只读采集的安全策略、输入校验、目标绑定、并发限制与脱敏工具。

本模块仅使用 Python 标准库，确保在不安装可选 SSH 依赖时也可安全导入和校验。
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field
import hmac
import ipaddress
import re
import threading
from typing import Any

from .schema import ID_PATTERN, clean_str

DEFAULT_SSH_PORT = 22
DEFAULT_SOURCE = "linux-ssh"

MAX_USERNAME_LEN = 32
MAX_PASSWORD_LEN = 512
MAX_PASSPHRASE_LEN = 512
MAX_PRIVATE_KEY_LEN = 32768
MAX_SOURCE_LEN = 120

USERNAME_PATTERN = re.compile(r"^[a-zA-Z_][a-zA-Z0-9._-]{0,31}$")
FINGERPRINT_SHA256_PATTERN = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}$")
HOST_KEY_TYPE_WHITELIST = frozenset({
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "rsa-sha2-256",
    "rsa-sha2-512",
    "ssh-rsa",
})
AUTH_METHODS = frozenset({"password", "private_key"})

# 仅允许明确的私有单播网段（RFC 1918 + IPv6 ULA），不依赖随 Python 版本变化的 is_private。
DEFAULT_ALLOWED_CIDRS: tuple[str, ...] = (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "fc00::/7",
)

# 即使上层显式放宽了 allowed_cidrs，也始终拒绝的危险地址段（元数据/链路本地/未指定/组播/保留/广播）。
ALWAYS_DENIED_CIDRS: tuple[str, ...] = (
    "0.0.0.0/8",
    "100.100.100.200/32",  # 阿里云元数据服务
    "169.254.0.0/16",      # IPv4 链路本地及 AWS/GCP/Azure 元数据服务
    "224.0.0.0/4",         # IPv4 组播
    "240.0.0.0/4",         # IPv4 保留及 255.255.255.255 广播
    "::/128",              # IPv6 未指定
    "fe80::/10",           # IPv6 链路本地
    "ff00::/8",            # IPv6 组播
)

REQUEST_ALLOWED_KEYS = frozenset({
    "deviceId",
    "host",
    "port",
    "username",
    "auth",
    "expectedFingerprint",
    "expectedHostKeyType",
    "revision",
    "source",
    "includeContainers",
})
AUTH_ALLOWED_KEYS = frozenset({"method", "password", "privateKey", "passphrase"})

FORBIDDEN_REQUEST_KEYS = frozenset({
    "command", "cmd", "exec", "shell", "script", "run", "sudo",
    "proxy", "proxycommand", "tunnel", "agent", "agentforwarding",
    "config", "knownhosts", "known_hosts", "strict_host_key_checking",
    "allow_loopback", "allowloopback", "url", "identityfile", "identity_file",
    "keypath", "key_path", "privatekeypath", "private_key_path", "passwordfile",
})

PRIVATE_KEY_HEADER_PATTERN = re.compile(
    r"-----BEGIN (?:OPENSSH|RSA|EC|ENCRYPTED|DSA)? ?PRIVATE KEY-----"
)
PRIVATE_KEY_FOOTER_PATTERN = re.compile(
    r"-----END (?:OPENSSH|RSA|EC|ENCRYPTED|DSA)? ?PRIVATE KEY-----"
)

_SECRET_KV_PATTERN = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:PASS(?:WORD|WD)?|SECRET|TOKEN|API[_-]?KEY|PRIVATE[_-]?KEY|CREDENTIAL|AUTH)[A-Z0-9_]*)\s*[:=]\s*([^\s,;'\"]+)"
)
_BEARER_PATTERN = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
_URL_CRED_PATTERN = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")
_PEM_BLOCK_PATTERN = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_ANSI_ESCAPE_PATTERN = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
_CONTROL_CHARS_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


class SSHCollectError(Exception):
    """可解释但不泄露任何敏感信息（凭据/密钥/原始命令/原始输出）的采集异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 422,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = dict(details) if details is not None else None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": self.message, "code": self.code}
        if self.details is not None:
            payload["details"] = self.details
        return payload


def strip_control_and_ansi(text: str) -> str:
    """移除 ANSI 转义与控制字符（保留换行与制表符），防日志/终端注入。"""
    cleaned = _ANSI_ESCAPE_PATTERN.sub("", text)
    return _CONTROL_CHARS_PATTERN.sub("", cleaned)


def redact_sensitive_text(text: str, *, extra_secrets: Iterable[str] = ()) -> str:
    """对显示文本做敏感模式脱敏，避免环境变量、口令、令牌或私钥片段进入报告/日志。"""
    result = _PEM_BLOCK_PATTERN.sub("[REDACTED_PRIVATE_KEY]", text)
    result = _URL_CRED_PATTERN.sub(r"\1[REDACTED]@", result)
    result = _BEARER_PATTERN.sub(r"\1 [REDACTED]", result)
    result = _SECRET_KV_PATTERN.sub(r"\1=[REDACTED]", result)
    for secret in extra_secrets:
        if secret and len(secret) >= 3:
            result = result.replace(secret, "[REDACTED]")
    return result


def parse_ip_literal(raw_host: Any, *, field: str = "host") -> IPAddress:
    """仅接受 IPv4/IPv6 字面量，绝不触发 DNS 解析，拒绝区域索引与空白。"""
    if not isinstance(raw_host, str):
        raise SSHCollectError("invalid_target", f"{field} 必须是 IP 地址字面量字符串", http_status=422)
    if not raw_host or any(ch.isspace() for ch in raw_host):
        raise SSHCollectError("invalid_target", f"{field} 不能为空且不得包含空白字符", http_status=422)
    text = raw_host
    if "%" in text:
        raise SSHCollectError("invalid_target", f"{field} 不允许包含网络接口区域索引（%）", http_status=422)
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        raise SSHCollectError(
            "hostname_not_allowed",
            "仅允许使用已核实的私有 IP 地址字面量，禁止域名解析以避免可变外域与 DNS 重绑定",
            http_status=422,
            details={"field": field},
        ) from None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def normalize_ip_str(raw_addr: str) -> str | None:
    try:
        return str(parse_ip_literal(raw_addr))
    except SSHCollectError:
        return None


def _compile_networks(cidrs: Iterable[str]) -> tuple[IPNetwork, ...]:
    nets: list[IPNetwork] = []
    for raw in cidrs:
        nets.append(ipaddress.ip_network(raw, strict=False))
    return tuple(nets)


_ALWAYS_DENIED_NETWORKS = _compile_networks(ALWAYS_DENIED_CIDRS)
_DEFAULT_ALLOWED_NETWORKS = _compile_networks(DEFAULT_ALLOWED_CIDRS)


def is_private_lan_ip(raw_host: str | None) -> bool:
    """判定是否为严格私有单播 LAN IP 字面量（RFC 1918 / IPv6 ULA）。

    复用 parse_ip_literal 与 DEFAULT_ALLOWED_CIDRS / ALWAYS_DENIED_CIDRS，
    不依赖随 Python 版本变化的 ip.is_private；拒绝域名、空白、区域索引、
    回环、未指定、链路本地、云元数据、CGNAT、组播、保留、广播与公网地址。
    """
    try:
        ip = parse_ip_literal(raw_host)
    except SSHCollectError:
        return False
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local or ip.is_reserved:
        return False
    if any(ip in net for net in _ALWAYS_DENIED_NETWORKS):
        return False
    return any(ip in net for net in _DEFAULT_ALLOWED_NETWORKS)


@dataclass(frozen=True)
class TargetPolicy:
    """SSH 目标地址访问策略。

    默认仅允许 RFC 1918 与 IPv6 ULA 私有单播地址，拒绝回环/链路本地/元数据/组播/广播/公网。
    ``allow_loopback`` 仅用于本机隔离回环测试，不得通过外部请求参数开启。
    """

    allowed_cidrs: tuple[str, ...] = DEFAULT_ALLOWED_CIDRS
    allow_loopback: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "_allowed_nets", _compile_networks(self.allowed_cidrs))

    def validate(self, raw_host: Any, *, bound_addresses: Iterable[str] | None = None) -> IPAddress:
        ip = parse_ip_literal(raw_host)

        if ip.is_loopback:
            if not self.allow_loopback:
                raise SSHCollectError(
                    "target_not_allowed",
                    "禁止连接回环或本机地址",
                    http_status=403,
                    details={"reason": "loopback_forbidden"},
                )
        else:
            if ip.is_unspecified or ip.is_multicast or ip.is_link_local or ip.is_reserved:
                raise SSHCollectError(
                    "target_not_allowed",
                    "禁止连接未指定、链路本地、元数据、组播、保留或广播地址",
                    http_status=403,
                    details={"reason": "reserved_or_non_unicast"},
                )
            if any(ip in net for net in _ALWAYS_DENIED_NETWORKS):
                raise SSHCollectError(
                    "target_not_allowed",
                    "目标地址处于禁连网段（元数据/链路本地/组播/广播/未指定）",
                    http_status=403,
                    details={"reason": "denied_cidr"},
                )
            allowed_nets: tuple[IPNetwork, ...] = getattr(self, "_allowed_nets")
            if not any(ip in net for net in allowed_nets):
                raise SSHCollectError(
                    "target_not_allowed",
                    "目标地址不在授权私有网段白名单内",
                    http_status=403,
                    details={"reason": "outside_allowed_private_cidrs"},
                )

        if isinstance(ip, ipaddress.IPv4Address) and str(ip).endswith(".255"):
            # 常见 /24 广播地址保护；即使落入 RFC1918 也拒绝。
            if str(ip) == "255.255.255.255":
                raise SSHCollectError(
                    "target_not_allowed",
                    "禁止连接广播地址",
                    http_status=403,
                    details={"reason": "broadcast_forbidden"},
                )

        if bound_addresses is not None:
            normalized_bound = {
                norm for addr in bound_addresses if isinstance(addr, str) and (norm := normalize_ip_str(addr))
            }
            if str(ip) not in normalized_bound:
                raise SSHCollectError(
                    "target_not_bound",
                    "目标地址未绑定到所选设备，已拒绝任意地址跳转",
                    http_status=403,
                    details={"reason": "address_not_bound_to_device"},
                )
        return ip


DEFAULT_TARGET_POLICY = TargetPolicy()


@dataclass(frozen=True)
class CollectLimits:
    """单次采集的超时、输出上限与并发边界。"""

    connect_timeout: float = 5.0
    auth_timeout: float = 5.0
    command_timeout: float = 10.0
    total_timeout: float = 15.0
    max_stdout_bytes: int = 262144  # 256 KiB，与 API 请求体上限一致
    max_stderr_bytes: int = 16384   # 16 KiB
    max_services: int = 200         # 与 lan/schema.py validate_services 上限一致
    max_global_concurrency: int = 4
    max_per_device_concurrency: int = 1

    def __post_init__(self) -> None:
        self._check_range("connect_timeout", self.connect_timeout, 0.5, 30.0)
        self._check_range("auth_timeout", self.auth_timeout, 0.5, 30.0)
        self._check_range("command_timeout", self.command_timeout, 1.0, 60.0)
        self._check_range("total_timeout", self.total_timeout, 1.0, 90.0)
        self._check_int_range("max_stdout_bytes", self.max_stdout_bytes, 1024, 1048576)
        self._check_int_range("max_stderr_bytes", self.max_stderr_bytes, 256, 65536)
        self._check_int_range("max_services", self.max_services, 1, 200)
        self._check_int_range("max_global_concurrency", self.max_global_concurrency, 1, 32)
        self._check_int_range("max_per_device_concurrency", self.max_per_device_concurrency, 1, 4)

    @staticmethod
    def _check_range(name: str, value: Any, low: float, high: float) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not (low <= float(value) <= high):
            raise SSHCollectError("invalid_limits", f"限制参数 {name} 超出允许范围 [{low}, {high}]", http_status=422)

    @staticmethod
    def _check_int_range(name: str, value: Any, low: int, high: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or not (low <= value <= high):
            raise SSHCollectError("invalid_limits", f"限制参数 {name} 超出允许范围 [{low}, {high}]", http_status=422)


DEFAULT_COLLECT_LIMITS = CollectLimits()


class ConcurrencyLimiter:
    """线程安全的全局与单设备并发限流器（立即失败，不堆积等待连接）。"""

    def __init__(self, *, max_global: int = 4, max_per_device: int = 1):
        if max_global < 1 or max_per_device < 1:
            raise ValueError("并发上限必须为正整数")
        self.max_global = max_global
        self.max_per_device = max_per_device
        self._lock = threading.Lock()
        self._global_active = 0
        self._device_active: dict[str, int] = {}

    @contextmanager
    def acquire(self, device_id: str):
        with self._lock:
            dev_count = self._device_active.get(device_id, 0)
            if dev_count >= self.max_per_device:
                raise SSHCollectError(
                    "concurrency_limited",
                    "该设备正在执行另一次采集，请稍后重试",
                    http_status=429,
                    details={"scope": "device", "deviceId": device_id},
                )
            if self._global_active >= self.max_global:
                raise SSHCollectError(
                    "concurrency_limited",
                    "当前并发 SSH 采集数已达上限，请稍后重试",
                    http_status=429,
                    details={"scope": "global", "limit": self.max_global},
                )
            self._global_active += 1
            self._device_active[device_id] = dev_count + 1
        try:
            yield
        finally:
            with self._lock:
                self._global_active = max(0, self._global_active - 1)
                remaining = self._device_active.get(device_id, 1) - 1
                if remaining <= 0:
                    self._device_active.pop(device_id, None)
                else:
                    self._device_active[device_id] = remaining


DEFAULT_CONCURRENCY_LIMITER = ConcurrencyLimiter(
    max_global=DEFAULT_COLLECT_LIMITS.max_global_concurrency,
    max_per_device=DEFAULT_COLLECT_LIMITS.max_per_device_concurrency,
)


class SSHAuth:
    """仅内存持有的单次鉴权材料；密码与私钥严格互斥，禁止在 repr/str/异常中输出。"""

    __slots__ = ("method", "_password", "_private_key", "_passphrase")

    def __init__(
        self,
        *,
        method: str,
        password: str | None = None,
        private_key: str | None = None,
        passphrase: str | None = None,
    ):
        if method not in AUTH_METHODS:
            raise SSHCollectError("invalid_credential", "鉴权方式仅支持 password 或 private_key", http_status=422)
        if method == "password":
            if private_key is not None or passphrase is not None:
                raise SSHCollectError(
                    "invalid_credential",
                    "密码与密钥鉴权严格互斥，不得同时提供",
                    http_status=422,
                )
            if not isinstance(password, str) or not password:
                raise SSHCollectError("invalid_credential", "密码不能为空", http_status=422)
            if len(password) > MAX_PASSWORD_LEN:
                raise SSHCollectError("invalid_credential", f"密码长度不能超过 {MAX_PASSWORD_LEN}", http_status=422)
            if "\x00" in password:
                raise SSHCollectError("invalid_credential", "密码包含非法字符", http_status=422)
            self.method = "password"
            self._password: str | None = password
            self._private_key: str | None = None
            self._passphrase: str | None = None
        else:
            if password is not None:
                raise SSHCollectError(
                    "invalid_credential",
                    "密钥与密码鉴权严格互斥，不得同时提供",
                    http_status=422,
                )
            if not isinstance(private_key, str) or not private_key.strip():
                raise SSHCollectError("invalid_credential", "私钥内容不能为空", http_status=422)
            if len(private_key) > MAX_PRIVATE_KEY_LEN:
                raise SSHCollectError("invalid_credential", "私钥内容超出大小上限", http_status=422)
            if "\x00" in private_key:
                raise SSHCollectError("invalid_credential", "私钥内容包含非法字符", http_status=422)
            stripped_key = private_key.strip()
            # 拒绝路径输入，避免误把本机文件路径当作内存密钥读取。
            if not (
                PRIVATE_KEY_HEADER_PATTERN.search(stripped_key)
                and PRIVATE_KEY_FOOTER_PATTERN.search(stripped_key)
            ):
                raise SSHCollectError(
                    "invalid_credential",
                    "仅接受内存 PEM/OpenSSH 私钥文本，不接受文件路径或非法格式",
                    http_status=422,
                )
            if passphrase is not None:
                if not isinstance(passphrase, str):
                    raise SSHCollectError("invalid_credential", "密钥口令必须是字符串", http_status=422)
                if len(passphrase) > MAX_PASSPHRASE_LEN or "\x00" in passphrase:
                    raise SSHCollectError("invalid_credential", "密钥口令长度或字符非法", http_status=422)
                if passphrase == "":
                    passphrase = None
            self.method = "private_key"
            self._password = None
            self._private_key = stripped_key + "\n"
            self._passphrase = passphrase

    @classmethod
    def with_password(cls, password: str) -> "SSHAuth":
        return cls(method="password", password=password)

    @classmethod
    def with_private_key(cls, private_key: str, *, passphrase: str | None = None) -> "SSHAuth":
        return cls(method="private_key", private_key=private_key, passphrase=passphrase)

    @property
    def password(self) -> str | None:
        return self._password

    @property
    def private_key(self) -> str | None:
        return self._private_key

    @property
    def passphrase(self) -> str | None:
        return self._passphrase

    def secret_values(self) -> tuple[str, ...]:
        items: list[str] = []
        if self._password:
            items.append(self._password)
        if self._passphrase:
            items.append(self._passphrase)
        return tuple(items)

    def clear(self) -> None:
        """解除本次请求持有的凭据引用（CPython 中 str 不可原地覆写）。"""
        self._password = None
        self._private_key = None
        self._passphrase = None

    def __repr__(self) -> str:
        return f"SSHAuth(method={self.method!r}, secret=<redacted>)"

    def __str__(self) -> str:
        return self.__repr__()


def validate_device_id(raw: Any) -> str:
    if not isinstance(raw, str):
        raise SSHCollectError("invalid_request", "deviceId 必须是字符串", http_status=422)
    text = raw.strip()
    if not ID_PATTERN.fullmatch(text):
        raise SSHCollectError(
            "invalid_request",
            "deviceId 格式非法（仅允许小写字母、数字、连字符和下划线，长度 1–64）",
            http_status=422,
        )
    return text


def validate_port(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise SSHCollectError("invalid_request", "port 必须是 1–65535 的整数", http_status=422)
    if not 1 <= raw <= 65535:
        raise SSHCollectError("invalid_request", "port 必须在 1–65535 之间", http_status=422)
    return raw


def validate_username(raw: Any) -> str:
    if not isinstance(raw, str):
        raise SSHCollectError("invalid_request", "username 必须是字符串", http_status=422)
    text = raw.strip()
    if not text or len(text) > MAX_USERNAME_LEN or not USERNAME_PATTERN.fullmatch(text):
        raise SSHCollectError(
            "invalid_request",
            "username 格式非法（仅允许字母/下划线开头，含字母、数字、点、连字符或下划线，长度 1–32）",
            http_status=422,
        )
    return text


def validate_fingerprint(raw: Any) -> str:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise SSHCollectError(
            "fingerprint_required",
            "必须提供经独立渠道核对的预期 SSH 主机指纹（SHA256:<base64>），禁止静默信任未知主机",
            http_status=422,
        )
    if not isinstance(raw, str):
        raise SSHCollectError("invalid_fingerprint", "expectedFingerprint 必须是字符串", http_status=422)
    text = raw.strip()
    if not FINGERPRINT_SHA256_PATTERN.fullmatch(text):
        raise SSHCollectError(
            "invalid_fingerprint",
            "expectedFingerprint 必须是标准 OpenSSH SHA-256 指纹（格式：SHA256:<43位无填充Base64>）",
            http_status=422,
        )
    return text


def validate_host_key_type(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise SSHCollectError("invalid_request", "expectedHostKeyType 必须是字符串", http_status=422)
    text = raw.strip()
    if not text:
        return None
    if text not in HOST_KEY_TYPE_WHITELIST:
        raise SSHCollectError(
            "invalid_request",
            f"不支持的 expectedHostKeyType：{text}",
            http_status=422,
        )
    return text


def validate_source_label(raw: Any) -> str:
    if raw is None:
        return DEFAULT_SOURCE
    try:
        cleaned = clean_str(raw, "source", required=True, max_len=MAX_SOURCE_LEN)
    except Exception:
        raise SSHCollectError("invalid_request", "source 格式非法", http_status=422) from None
    assert cleaned is not None
    return cleaned


def fingerprints_match(observed: str, expected: str) -> bool:
    return hmac.compare_digest(observed.encode("ascii"), expected.encode("ascii"))


@dataclass
class SSHCollectRequest:
    """经过校验的单次 Linux SSH 只读采集请求（repr/str 不输出凭据）。"""

    device_id: str
    host: str
    port: int = DEFAULT_SSH_PORT
    username: str = ""
    expected_fingerprint: str = ""
    auth: SSHAuth = field(repr=False, default=None)  # type: ignore[assignment]
    expected_host_key_type: str | None = None
    revision: int = 1
    source: str = DEFAULT_SOURCE
    include_containers: bool = True
    limits: CollectLimits = field(default_factory=CollectLimits)

    def __post_init__(self) -> None:
        self.device_id = validate_device_id(self.device_id)
        self.host = str(parse_ip_literal(self.host))
        self.port = validate_port(self.port)
        self.username = validate_username(self.username)
        self.expected_fingerprint = validate_fingerprint(self.expected_fingerprint)
        self.expected_host_key_type = validate_host_key_type(self.expected_host_key_type)
        if not isinstance(self.auth, SSHAuth):
            raise SSHCollectError("invalid_credential", "必须提供合法的 SSHAuth 鉴权对象", http_status=422)
        if isinstance(self.revision, bool) or not isinstance(self.revision, int) or self.revision < 1:
            raise SSHCollectError("invalid_request", "revision 必须是正整数", http_status=422)
        self.source = validate_source_label(self.source)
        if not isinstance(self.include_containers, bool):
            raise SSHCollectError("invalid_request", "includeContainers 必须是布尔值", http_status=422)
        if not isinstance(self.limits, CollectLimits):
            raise SSHCollectError("invalid_limits", "limits 必须是 CollectLimits 实例", http_status=422)

    def clear_secrets(self) -> None:
        if isinstance(self.auth, SSHAuth):
            self.auth.clear()

    def __repr__(self) -> str:
        return (
            f"SSHCollectRequest(device_id={self.device_id!r}, host={self.host!r}, "
            f"port={self.port!r}, username={self.username!r}, "
            f"auth_method={self.auth.method!r}, source={self.source!r}, "
            f"revision={self.revision!r})"
        )

    def __str__(self) -> str:
        return self.__repr__()


def _reject_forbidden_keys(obj: dict[str, Any], path: str = "body") -> None:
    for key in obj:
        if isinstance(key, str) and key.strip().lower() in FORBIDDEN_REQUEST_KEYS:
            raise SSHCollectError(
                "forbidden_field",
                f"只读 SSH 采集请求禁止包含危险或未授权字段：{path}.{key}",
                http_status=422,
                details={"field": f"{path}.{key}"},
            )


def parse_collect_request(
    payload: Any,
    *,
    bound_addresses: Iterable[str] | None = None,
    policy: TargetPolicy | None = None,
    limits: CollectLimits | None = None,
) -> SSHCollectRequest:
    """校验并构造采集请求字典（绝不接受命令行、代理、agent、配置路径或 loopback 开关）。"""
    if not isinstance(payload, dict):
        raise SSHCollectError("invalid_request", "采集请求必须是 JSON 对象", http_status=422)
    _reject_forbidden_keys(payload, "body")
    unknown = sorted(set(payload.keys()) - REQUEST_ALLOWED_KEYS)
    if unknown:
        raise SSHCollectError(
            "unknown_field",
            f"采集请求包含不支持的字段：{', '.join(unknown)}",
            http_status=422,
            details={"unknown": unknown},
        )

    raw_auth = payload.get("auth")
    if not isinstance(raw_auth, dict):
        raise SSHCollectError("invalid_credential", "auth 必须是对象", http_status=422)
    _reject_forbidden_keys(raw_auth, "auth")
    unknown_auth = sorted(set(raw_auth.keys()) - AUTH_ALLOWED_KEYS)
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

    active_policy = policy or DEFAULT_TARGET_POLICY
    validated_ip = active_policy.validate(payload.get("host"), bound_addresses=bound_addresses)

    return SSHCollectRequest(
        device_id=payload.get("deviceId"),
        host=str(validated_ip),
        port=payload.get("port", DEFAULT_SSH_PORT),
        username=payload.get("username"),
        expected_fingerprint=payload.get("expectedFingerprint"),
        expected_host_key_type=payload.get("expectedHostKeyType"),
        auth=auth,
        revision=payload.get("revision", 1),
        source=payload.get("source", DEFAULT_SOURCE),
        include_containers=payload.get("includeContainers", True),
        limits=limits or DEFAULT_COLLECT_LIMITS,
    )
