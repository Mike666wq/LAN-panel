"""运行时配置、Bearer 鉴权、URL 凭据拦截与同源校验。"""

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import hmac
import os
from pathlib import Path
import time
from urllib.parse import parse_qsl, urlsplit

from .schema import APIError, SENSITIVE_QUERY_KEYS
from .self_liveness import SelfHostLivenessConfig, parse_self_host_liveness_config

MIN_TOKEN_LENGTH = 16
MIN_DISCOVERY_INTERVAL = 15
MAX_DISCOVERY_INTERVAL = 3600
SESSION_COOKIE_NAME = "lan_panel_session"
SESSION_TTL_SECONDS = 2592000  # 30 days
SESSION_VERSION = "v1"
_HEX_CHARS = frozenset("0123456789abcdef")


def parse_discovery_interval(raw: str | int | None) -> int:
    if raw is None or raw == "":
        return 0
    if isinstance(raw, bool):
        raise ValueError("LAN_DISCOVERY_INTERVAL 必须是非负整数秒数")
    val = int(str(raw).strip())
    if val == 0:
        return 0
    if val < MIN_DISCOVERY_INTERVAL or val > MAX_DISCOVERY_INTERVAL:
        raise ValueError(
            f"LAN_DISCOVERY_INTERVAL 必须为 0（关闭自动同步）或 {MIN_DISCOVERY_INTERVAL}–{MAX_DISCOVERY_INTERVAL} 秒"
        )
    return val


def validate_admin_token(raw: str | None) -> str | None:
    if raw is None or raw == "":
        return None
    if len(raw) < MIN_TOKEN_LENGTH:
        raise ValueError(f"LAN_ADMIN_TOKEN 长度至少需要 {MIN_TOKEN_LENGTH} 个字符")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError("LAN_ADMIN_TOKEN 不得包含空白或控制字符")
    return raw


def _normalize_origin_tuple(scheme: str, netloc: str) -> tuple[str, str, int] | None:
    scheme = scheme.lower()
    if scheme not in ("http", "https") or not netloc:
        return None
    try:
        parsed = urlsplit(f"{scheme}://{netloc}")
    except ValueError:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    host = parsed.hostname
    if not host:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        port = 80 if scheme == "http" else 443
    return scheme, host.lower(), port


def parse_allowed_origins(raw: str | None) -> tuple[tuple[str, str, int], ...]:
    """解析逗号分隔的显式外部同源列表（LAN_ALLOWED_ORIGINS）。禁止通配符、路径、查询串和凭据。"""
    if raw is None or raw.strip() == "":
        return ()
    result: list[tuple[str, str, int]] = []
    seen: set[tuple[str, str, int]] = set()
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        if "*" in item:
            raise ValueError("LAN_ALLOWED_ORIGINS 禁止使用通配符")
        parsed = urlsplit(item)
        if (
            parsed.scheme.lower() not in ("http", "https")
            or not parsed.netloc
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("LAN_ALLOWED_ORIGINS 每项必须是形如 https://host[:port] 的完整源")
        origin_tuple = _normalize_origin_tuple(parsed.scheme, parsed.netloc)
        if origin_tuple is None:
            raise ValueError("LAN_ALLOWED_ORIGINS 包含非法源地址")
        if origin_tuple not in seen:
            seen.add(origin_tuple)
            result.append(origin_tuple)
    return tuple(result)


@dataclass(frozen=True)
class RuntimeConfig:
    demo: bool
    data_dir: Path | None
    admin_token: str | None
    allowed_origins: tuple[tuple[str, str, int], ...] = ()
    discovery_dir: Path | None = None
    discovery_interval: int = 0
    ssh_enabled: bool = False
    ssh_allowed_cidrs: tuple[str, ...] | None = None
    ssh_trusted_proxy_https: bool = False
    self_host_liveness: SelfHostLivenessConfig | None = None
    gateway_file: Path | None = None
    probes_file: Path | None = None

    @property
    def auth_required(self) -> bool:
        return not self.demo and self.admin_token is not None

    @property
    def write_enabled(self) -> bool:
        return not self.demo and self.data_dir is not None and self.admin_token is not None

    @property
    def capabilities(self) -> dict[str, bool]:
        enabled = self.write_enabled
        return {
            "inventoryWrite": enabled,
            "reportImport": enabled,
            "sshCollect": bool(enabled and self.ssh_enabled),
        }

    @classmethod
    def from_env(
        cls,
        *,
        demo: bool | None = None,
        data_dir: str | Path | None = None,
        admin_token: str | None = None,
        allowed_origins: str | None = None,
        discovery_dir: str | Path | None = None,
        discovery_interval: int | str | None = None,
        ssh_enabled: bool | None = None,
        ssh_allowed_cidrs: str | None = None,
        ssh_trusted_proxy_https: bool | None = None,
        self_host_device_id: str | None = None,
        self_host_address: str | None = None,
        self_host_heartbeat_file: str | Path | None = None,
        self_host_ttl_seconds: int | str | None = None,
        self_host_interface: str | None = None,
        gateway_file: str | Path | None = None,
        probes_file: str | Path | None = None,
    ) -> "RuntimeConfig":
        demo_enabled = os.environ.get("LAN_DEMO") == "1" if demo is None else bool(demo)
        raw_dir = os.environ.get("LAN_DATA_DIR") if data_dir is None else str(data_dir)
        resolved_dir: Path | None = None
        if raw_dir is not None and raw_dir.strip() != "":
            resolved_dir = Path(raw_dir.strip()).expanduser()
        raw_token = os.environ.get("LAN_ADMIN_TOKEN") if admin_token is None else admin_token
        validated_token = None if demo_enabled else validate_admin_token(raw_token)
        raw_origins = os.environ.get("LAN_ALLOWED_ORIGINS") if allowed_origins is None else allowed_origins
        parsed_origins = () if demo_enabled else parse_allowed_origins(raw_origins)
        raw_disc_dir = os.environ.get("LAN_DISCOVERY_DIR") if discovery_dir is None else str(discovery_dir)
        resolved_disc_dir: Path | None = None
        if not demo_enabled and raw_disc_dir is not None and raw_disc_dir.strip() != "":
            resolved_disc_dir = Path(raw_disc_dir.strip()).expanduser()
        raw_interval = os.environ.get("LAN_DISCOVERY_INTERVAL") if discovery_interval is None else discovery_interval
        parsed_interval = 0 if demo_enabled else parse_discovery_interval(raw_interval)
        eff_ssh_enabled = False
        if not demo_enabled:
            eff_ssh_enabled = (os.environ.get("LAN_SSH_ENABLED") == "1") if ssh_enabled is None else bool(ssh_enabled)
        raw_ssh_cidrs = os.environ.get("LAN_SSH_ALLOWED_CIDRS") if ssh_allowed_cidrs is None else ssh_allowed_cidrs
        parsed_ssh_cidrs: tuple[str, ...] | None = None
        if not demo_enabled and raw_ssh_cidrs is not None and raw_ssh_cidrs.strip() != "":
            items = [p.strip() for p in raw_ssh_cidrs.split(",") if p.strip()]
            if items:
                import ipaddress
                for item in items:
                    ipaddress.ip_network(item, strict=False)
                parsed_ssh_cidrs = tuple(items)
        eff_trusted_proxy = False
        if not demo_enabled:
            eff_trusted_proxy = (
                (os.environ.get("LAN_SSH_TRUSTED_PROXY_HTTPS") == "1")
                if ssh_trusted_proxy_https is None
                else bool(ssh_trusted_proxy_https)
            )
        self_liveness = parse_self_host_liveness_config(
            demo_enabled=demo_enabled,
            device_id=self_host_device_id,
            address=self_host_address,
            heartbeat_file=self_host_heartbeat_file,
            ttl_seconds=self_host_ttl_seconds,
            interface=self_host_interface,
        )
        raw_gateway_file = os.environ.get("LAN_GATEWAY_FILE") if gateway_file is None else str(gateway_file)
        resolved_gateway_file: Path | None = None
        if not demo_enabled and raw_gateway_file is not None and raw_gateway_file.strip() != "":
            resolved_gateway_file = Path(raw_gateway_file.strip()).expanduser()
        raw_probes_file = os.environ.get("LAN_PROBES_FILE") if probes_file is None else str(probes_file)
        resolved_probes_file: Path | None = None
        if not demo_enabled and raw_probes_file is not None and raw_probes_file.strip() != "":
            resolved_probes_file = Path(raw_probes_file.strip()).expanduser()
        return cls(
            demo=demo_enabled,
            data_dir=resolved_dir,
            admin_token=validated_token,
            allowed_origins=parsed_origins,
            discovery_dir=resolved_disc_dir,
            discovery_interval=parsed_interval,
            ssh_enabled=eff_ssh_enabled,
            ssh_allowed_cidrs=parsed_ssh_cidrs,
            ssh_trusted_proxy_https=eff_trusted_proxy,
            self_host_liveness=self_liveness,
            gateway_file=resolved_gateway_file,
            probes_file=resolved_probes_file,
        )


def check_no_query_credentials(query: str) -> None:
    if not query:
        return
    for key, _ in parse_qsl(query, keep_blank_values=True):
        if key.lower() in SENSITIVE_QUERY_KEYS:
            raise APIError(400, "禁止通过 URL 查询参数传递凭据", code="credential_in_url")


def sanitize_log_target(raw_path: str) -> str:
    """日志只输出路径部分，绝不输出查询串以免意外泄露凭据。"""
    path, _, _ = raw_path.partition("?")
    return path


def _session_signature(admin_token: str, expires_unix: int) -> str:
    msg = f"lan-panel-session:{SESSION_VERSION}:{expires_unix}".encode("utf-8")
    return hmac.new(admin_token.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def create_session_cookie_value(
    admin_token: str,
    *,
    ttl_seconds: int = SESSION_TTL_SECONDS,
    now: float | None = None,
) -> tuple[str, str]:
    """签发无状态 HMAC-SHA256 会话 Cookie 值，返回 (value, expires_at_iso)。"""
    current = int(time.time() if now is None else now)
    expires_unix = current + int(ttl_seconds)
    sig_hex = _session_signature(admin_token, expires_unix)
    expires_at = datetime.fromtimestamp(expires_unix, UTC).isoformat().replace("+00:00", "Z")
    return f"{SESSION_VERSION}.{expires_unix}.{sig_hex}", expires_at


def format_session_set_cookie(
    value: str,
    *,
    max_age: int = SESSION_TTL_SECONDS,
    secure: bool = False,
) -> str:
    cookie = f"{SESSION_COOKIE_NAME}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={int(max_age)}"
    if secure:
        cookie += "; Secure"
    return cookie


def format_clear_session_cookie(*, secure: bool = False) -> str:
    cookie = f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
    if secure:
        cookie += "; Secure"
    return cookie


def extract_cookie_value(headers: dict[str, str], name: str) -> str | None:
    """从 Cookie 请求头提取单个同名 Cookie；存在冲突重复项时返回 None。"""
    raw = headers.get("cookie")
    if not raw:
        return None
    matches: list[str] = []
    for part in raw.split(";"):
        item = part.strip()
        if not item or "=" not in item:
            continue
        k, _, v = item.partition("=")
        if k.strip() == name:
            val = v.strip()
            if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
                val = val[1:-1]
            matches.append(val)
    if not matches:
        return None
    if len(set(matches)) != 1:
        return None
    return matches[0]


def verify_session_cookie(
    cookie_value: str | None,
    expected_token: str | None,
    *,
    now: float | None = None,
) -> bool:
    """常数时间验证无状态会话 Cookie；过期或 LAN_ADMIN_TOKEN 变更后自动失效。"""
    if not cookie_value or expected_token is None:
        return False
    parts = cookie_value.split(".")
    if len(parts) != 3:
        return False
    version, exp_str, sig_hex = parts
    if version != SESSION_VERSION:
        return False
    if not exp_str or not exp_str.isascii() or not exp_str.isdigit():
        return False
    if len(sig_hex) != 64 or not all(ch in _HEX_CHARS for ch in sig_hex):
        return False
    expires_unix = int(exp_str)
    current = int(time.time() if now is None else now)
    if expires_unix <= current:
        return False
    expected_hex = _session_signature(expected_token, expires_unix)
    return hmac.compare_digest(sig_hex.encode("ascii"), expected_hex.encode("ascii"))


def extract_bearer_token(headers: dict[str, str]) -> str | None:
    """如果请求头包含合法格式的 Authorization: Bearer <token>，返回 token；否则返回 None。"""
    auth = headers.get("authorization")
    if auth is None:
        return None
    scheme, sep, candidate = auth.partition(" ")
    if not sep or scheme.lower() != "bearer" or not candidate or " " in candidate:
        return None
    return candidate


def verify_bearer(headers: dict[str, str], expected_token: str | None) -> None:
    if expected_token is None:
        return
    auth = headers.get("authorization", "")
    scheme, sep, candidate = auth.partition(" ")
    if not sep or scheme.lower() != "bearer" or not candidate or " " in candidate:
        raise APIError(
            401,
            "需要有效的管理员令牌",
            code="unauthorized",
            headers={"WWW-Authenticate": 'Bearer realm="lan-panel"'},
        )
    if not hmac.compare_digest(candidate.encode("utf-8"), expected_token.encode("utf-8")):
        raise APIError(
            401,
            "管理员令牌无效",
            code="unauthorized",
            headers={"WWW-Authenticate": 'Bearer realm="lan-panel"'},
        )


def verify_admin_auth(headers: dict[str, str], expected_token: str | None) -> str:
    """校验管理员鉴权：支持 Authorization: Bearer 或有效的 lan_panel_session HttpOnly Cookie。

    显式携带 Authorization 请求头时不会回退到 Cookie，避免掩盖无效令牌错误。
    """
    if expected_token is None:
        return "none"
    if "authorization" in headers:
        verify_bearer(headers, expected_token)
        return "bearer"
    cookie_val = extract_cookie_value(headers, SESSION_COOKIE_NAME)
    if verify_session_cookie(cookie_val, expected_token):
        return "session"
    raise APIError(
        401,
        "需要有效的管理员令牌或登录会话",
        code="unauthorized",
        headers={"WWW-Authenticate": 'Bearer realm="lan-panel"'},
    )


def verify_same_origin(
    headers: dict[str, str],
    *,
    scheme: str = "http",
    allowed_origins: tuple[tuple[str, str, int], ...] = (),
) -> None:
    """阻止跨站写请求（CSRF 防护）。

    不信任任意客户端提供的 X-Forwarded-Proto/Host 等转发头。
    HTTPS 反向代理场景请通过 LAN_ALLOWED_ORIGINS 显式配置可信外部源。
    """
    fetch_site = headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site.strip().lower() not in ("same-origin", "none"):
        raise APIError(403, "拒绝跨站写入请求", code="cross_origin_forbidden")

    origin = headers.get("origin")
    if origin is None:
        return
    origin_text = origin.strip()
    if not origin_text or origin_text.lower() == "null":
        raise APIError(403, "拒绝来源不明的写入请求", code="cross_origin_forbidden")
    try:
        parsed_origin = urlsplit(origin_text)
    except ValueError:
        raise APIError(403, "请求 Origin 格式非法，已拒绝写入", code="cross_origin_forbidden") from None
    if (
        parsed_origin.path not in ("", "/")
        or parsed_origin.query
        or parsed_origin.fragment
        or parsed_origin.username is not None
        or parsed_origin.password is not None
    ):
        raise APIError(403, "请求 Origin 格式非法，已拒绝写入", code="cross_origin_forbidden")
    origin_tuple = _normalize_origin_tuple(parsed_origin.scheme, parsed_origin.netloc)
    if origin_tuple is None:
        raise APIError(403, "请求 Origin 格式非法，已拒绝写入", code="cross_origin_forbidden")
    if origin_tuple in allowed_origins:
        return
    host_header = headers.get("host", "").strip()
    target_tuple = _normalize_origin_tuple(scheme, host_header)
    if target_tuple is None or origin_tuple != target_tuple:
        raise APIError(403, "请求 Origin 与面板源不一致，已拒绝写入", code="cross_origin_forbidden")


def verify_json_content_type(headers: dict[str, str]) -> None:
    raw = headers.get("content-type", "")
    media_type = raw.split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise APIError(415, "请求体 Content-Type 必须是 application/json", code="unsupported_media_type")
