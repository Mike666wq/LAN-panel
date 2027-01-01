"""运行时配置、Bearer 鉴权、URL 凭据拦截与同源校验。"""

from dataclasses import dataclass
import hmac
import os
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from .schema import APIError, SENSITIVE_QUERY_KEYS

MIN_TOKEN_LENGTH = 16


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
    parsed = urlsplit(f"{scheme}://{netloc}")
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

    @property
    def auth_required(self) -> bool:
        return not self.demo and self.admin_token is not None

    @property
    def write_enabled(self) -> bool:
        return not self.demo and self.data_dir is not None and self.admin_token is not None

    @property
    def capabilities(self) -> dict[str, bool]:
        enabled = self.write_enabled
        return {"inventoryWrite": enabled, "reportImport": enabled}

    @classmethod
    def from_env(
        cls,
        *,
        demo: bool | None = None,
        data_dir: str | Path | None = None,
        admin_token: str | None = None,
        allowed_origins: str | None = None,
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
        return cls(
            demo=demo_enabled,
            data_dir=resolved_dir,
            admin_token=validated_token,
            allowed_origins=parsed_origins,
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
    parsed_origin = urlsplit(origin_text)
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
