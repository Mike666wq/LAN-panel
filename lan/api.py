"""FastAPI 与标准库 HTTP 共用的路由、鉴权、校验与响应调度。"""

from datetime import UTC, datetime
import hashlib
import hmac
from http import HTTPStatus
import json
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qsl

from . import demo
from .auth import (
    RuntimeConfig,
    check_no_query_credentials,
    create_session_cookie_value,
    extract_bearer_token,
    format_clear_session_cookie,
    format_session_set_cookie,
    verify_admin_auth,
    verify_json_content_type,
    verify_same_origin,
)
from .classification import default_classification_rules
from .device_tokens import DEVICE_TOKEN_PREFIX
from .diagnostics import (
    EXTERNAL_PROBES_FILENAME,
    load_external_probes,
    load_router_meta,
    project_live_telemetry,
    read_json_snapshot,
    store_external_probe_snapshot,
    validate_external_probe_snapshot,
)
from .network_relations import build_network_summary, suggest_roles_for_device
from .schema import APIError, ID_PATTERN, MAX_BODY_BYTES, check_known_keys
from .self_liveness import apply_self_host_liveness_to_devices
from .ssh_service import (
    SSHServiceConfig,
    SSHServiceManager,
    dispatch_ssh_route,
    match_ssh_route,
)
from .store import InventoryStore

DEVICE_PATH = re.compile(r"^/api/devices/([^/]+)$")
DEVICE_HISTORY_PATH = re.compile(r"^/api/devices/([^/]+)/history$")
DEVICE_REPORTS_PATH = re.compile(r"^/api/devices/([^/]+)/reports$")
DEVICE_TOKENS_PATH = re.compile(r"^/api/devices/([^/]+)/tokens$")
DEVICE_TOKEN_PATH = re.compile(r"^/api/devices/([^/]+)/tokens/([^/]+)$")
DEVICE_CONFIRM_PATH = re.compile(r"^/api/devices/([^/]+)/confirm$")
DEVICE_LINK_PATH = re.compile(r"^/api/devices/([^/]+)/link$")
DEVICE_MERGE_PATH = re.compile(r"^/api/devices/([^/]+)/merge$")
DEVICE_MERGE_UNDO_PATH = re.compile(r"^/api/devices/merges/([^/]+)/undo$")
DEVICE_BIND_MAC_PATH = re.compile(r"^/api/devices/([^/]+)/bind-mac$")
DEVICE_NETWORK_ROLES_PATH = re.compile(r"^/api/devices/([^/]+)/network-roles$")
DEVICE_NETWORK_RELATIONS_PATH = re.compile(r"^/api/devices/([^/]+)/network-relations$")
NETWORK_RELATION_PATH = re.compile(r"^/api/network-relations/([^/]+)$")
DISCOVERY_SOURCE_PATH = re.compile(r"^/api/discovery/sources/([^/]+)$")
DISCOVERY_PENDING_RESOLVE_PATH = re.compile(r"^/api/discovery/pending/([^/]+)/resolve$")


def _parse_limit(query: str, default: int = 50) -> int:
    if not query:
        return default
    pairs = parse_qsl(query, keep_blank_values=True)
    if len(pairs) != 1 or pairs[0][0] != "limit":
        raise APIError(400, "仅支持单个 limit 查询参数", code="invalid_query")
    raw = pairs[0][1]
    if not raw.isdigit():
        raise APIError(400, "limit 必须是 1 到 200 的整数", code="invalid_query")
    val = int(raw)
    if not 1 <= val <= 200:
        raise APIError(400, "limit 必须是 1 到 200 的整数", code="invalid_query")
    return val


def _parse_network_relation_filters(query: str) -> dict[str, str | None]:
    filters: dict[str, str | None] = {"purpose": None, "mode": None, "deviceId": None, "scenario": None}
    if not query:
        return filters
    seen: set[str] = set()
    for key, val in parse_qsl(query, keep_blank_values=True):
        if key not in filters:
            raise APIError(400, f"不支持的查询参数：{key}", code="invalid_query")
        if key in seen:
            raise APIError(400, f"重复的查询参数：{key}", code="invalid_query")
        if not val.strip():
            raise APIError(400, f"查询参数 {key} 不能为空", code="invalid_query")
        seen.add(key)
        filters[key] = val.strip()
    return filters


def _parse_revision_query(query: str, headers: dict[str, str]) -> int:
    if_match = headers.get("if-match")
    if if_match:
        cleaned = if_match.strip().strip('"')
        if cleaned.startswith("W/"):
            cleaned = cleaned[2:].strip().strip('"')
        if cleaned.isdigit() and int(cleaned) >= 1:
            return int(cleaned)
        raise APIError(422, "If-Match 必须是正整数 revision", code="validation_error")
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        if len(pairs) == 1 and pairs[0][0] == "revision" and pairs[0][1].isdigit() and int(pairs[0][1]) >= 1:
            return int(pairs[0][1])
        raise APIError(400, "删除设备请通过 If-Match 或 ?revision=<正整数> 指定版本", code="invalid_query")
    raise APIError(422, "删除设备必须显式提供 revision（If-Match 或 ?revision=N）", code="missing_revision")


def _parse_json_body(body: bytes, headers: dict[str, str]) -> Any:
    verify_json_content_type(headers)
    if len(body) > MAX_BODY_BYTES:
        raise APIError(413, f"请求体超出大小上限（{MAX_BODY_BYTES} 字节）", code="payload_too_large")
    if not body:
        raise APIError(400, "请求体不能为空", code="invalid_json")
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise APIError(400, "请求体不是合法的 UTF-8 JSON", code="invalid_json") from None


def _parse_events_max(query: str) -> int | None:
    if not query:
        return None
    pairs = parse_qsl(query, keep_blank_values=True)
    if len(pairs) != 1 or pairs[0][0] != "max_events":
        raise APIError(400, "仅支持单个 max_events 查询参数", code="invalid_query")
    raw = pairs[0][1]
    if not raw.isascii() or not raw.isdigit():
        raise APIError(400, "max_events 必须是 1 到 1000 的整数", code="invalid_query")
    val = int(raw)
    if not 1 <= val <= 1000:
        raise APIError(400, "max_events 必须是 1 到 1000 的整数", code="invalid_query")
    return val


def _stat_signature(path: Path | None) -> tuple[str, int, int] | None:
    if path is None:
        return None
    try:
        st = os.stat(path)
        return (str(path), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (str(path), -1, -1)


def _check_device_id(raw_id: str) -> str:
    if not ID_PATTERN.fullmatch(raw_id):
        raise APIError(404, "设备不存在", code="not_found")
    return raw_id


class APIDispatcher:
    def __init__(self, config: RuntimeConfig, *, ssh_service_manager: SSHServiceManager | None = None):
        self.config = config
        self.store: InventoryStore | None = None
        if ssh_service_manager is not None:
            self.ssh_manager = ssh_service_manager
        else:
            self.ssh_manager = SSHServiceManager(
                config=SSHServiceConfig.from_env(
                    enabled=bool(config.ssh_enabled and config.write_enabled and not config.demo),
                    allowed_cidrs=config.ssh_allowed_cidrs,
                    trusted_proxy_https=config.ssh_trusted_proxy_https,
                    require_secure_transport=True,
                )
            )
        # 安全边界：只有同时配置 LAN_DATA_DIR 与 LAN_ADMIN_TOKEN 且非演示模式时，才打开真实数据库。
        # 避免生产重启漏配令牌时匿名暴露已有设备、历史或报告数据，也避免误修改/清空原库。
        if not config.demo and config.write_enabled and config.data_dir is not None:
            self.store = InventoryStore(config.data_dir, read_only=False)

    def _require_configured_store(self) -> InventoryStore:
        if self.config.demo:
            raise APIError(403, "演示模式为只读，不支持写入或导入主机报告", code="demo_read_only")
        if not self.config.write_enabled or self.store is None:
            raise APIError(
                403,
                "未同时配置 LAN_DATA_DIR 与 LAN_ADMIN_TOKEN，真实清单读写已禁用",
                code="inventory_not_configured",
            )
        return self.store

    def _require_writable(self) -> InventoryStore:
        return self._require_configured_store()

    def overview(self, query: str) -> tuple[int, dict[str, Any]]:
        if self.config.demo:
            key, _, scenario = (query or "scenario=dns").partition("=")
            if key != "scenario" or scenario not in demo.SCENARIOS:
                return 400, {"error": "请指定一个场景：dns、normal、remote 或 stale"}
            return 200, demo.overview(scenario)
        if query:
            return 400, {"error": "场景参数仅限演示模式"}
        if self.store is not None:
            data = self.store.overview(
                capabilities=self.config.capabilities,
                discovery_dir=self.config.discovery_dir,
                discovery_interval=self.config.discovery_interval,
            )
            if self.config.self_host_liveness is not None and isinstance(data.get("devices"), list):
                apply_self_host_liveness_to_devices(data["devices"], self.config.self_host_liveness)
                # Recompute discoverySummary from projected devices so stale/unknown/online never double-count
                # and always stay identical to GET /api/discovery/status.
                data["discoverySummary"] = self.store.discovery_status(
                    devices=data["devices"],
                    discovery_dir=self.config.discovery_dir,
                    discovery_interval=self.config.discovery_interval,
                )
            ext_probes = load_external_probes(self.config.data_dir)
            router_meta = load_router_meta(self.config.discovery_dir)
            if (
                self.config.gateway_file is not None
                or self.config.probes_file is not None
                or ext_probes
                or router_meta is not None
            ):
                gw_snap = read_json_snapshot(self.config.gateway_file)
                probes_snap = read_json_snapshot(self.config.probes_file)
                data = project_live_telemetry(
                    data,
                    gw_snap,
                    probes_snap,
                    external_probes=ext_probes,
                    router_meta=router_meta,
                )
            return 200, data
        return 200, {
            "mode": "live",
            "scenario": None,
            "updatedAt": datetime.now(UTC).isoformat(),
            "capabilities": self.config.capabilities,
            "networkSummary": build_network_summary([], [], []),
            "networkPaths": [],
            "devices": [],
            "links": [],
            "paths": [],
            "events": [],
        }

    def authorize_events_stream(
        self,
        *,
        headers: dict[str, str],
        query: str,
    ) -> int | None:
        """校验 SSE GET /api/events 权限与查询参数，返回可选 max_events。"""
        check_no_query_credentials(query)
        max_events = _parse_events_max(query)
        if self.config.auth_required:
            bearer_candidate = extract_bearer_token(headers)
            admin_matched = (
                bearer_candidate is not None
                and self.config.admin_token is not None
                and hmac.compare_digest(
                    bearer_candidate.encode("utf-8"),
                    self.config.admin_token.encode("utf-8"),
                )
            )
            if (
                bearer_candidate is not None
                and not admin_matched
                and bearer_candidate.startswith(DEVICE_TOKEN_PREFIX)
            ):
                store = self._require_configured_store()
                store.verify_device_token_exists_active(bearer_candidate)
                raise APIError(
                    403,
                    "设备采集令牌无权订阅实时事件流",
                    code="insufficient_scope",
                )
            verify_admin_auth(headers, self.config.admin_token)
        return max_events

    def compute_state_fingerprint(self) -> str:
        """计算轻量只读版本指纹（DB 行统计 + 遥测/发现/外部探测文件 mtime_ns）。"""
        parts: list[Any] = []
        if self.config.demo:
            parts.append(("demo", True))
        if self.store is not None:
            try:
                with self.store._read_conn() as conn:
                    if conn is not None:
                        ev_max = conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM history_events").fetchone()[0]
                        dev_row = conn.execute(
                            "SELECT COUNT(*), COALESCE(SUM(revision), 0) FROM devices"
                        ).fetchone()
                        parts.append(("db", int(ev_max), int(dev_row[0]), int(dev_row[1])))
                    else:
                        parts.append(("db", 0, 0, 0))
            except Exception:
                parts.append(("db", "err"))
        parts.append(("gw", _stat_signature(self.config.gateway_file)))
        parts.append(("pb", _stat_signature(self.config.probes_file)))
        hb_file = self.config.self_host_liveness.heartbeat_file if self.config.self_host_liveness is not None else None
        parts.append(("hb", _stat_signature(hb_file)))
        ext_file = (self.config.data_dir / EXTERNAL_PROBES_FILENAME) if self.config.data_dir is not None else None
        parts.append(("ext", _stat_signature(ext_file)))
        disc_dir = self.config.discovery_dir
        if disc_dir is not None:
            disc_sigs: list[tuple[str, int, int]] = []
            try:
                for entry in sorted(os.scandir(disc_dir), key=lambda e: e.name):
                    if entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        disc_sigs.append((entry.name, int(st.st_mtime_ns), int(st.st_size)))
            except OSError:
                pass
            parts.append(("disc", disc_sigs))
        raw = json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:16]

    def match_api_route(self, raw_path: str) -> tuple[str | None, str | None, tuple[str, ...]]:
        """返回 (route_kind, device_id, allowed_methods)。未匹配返回 (None, None, ())。"""
        if raw_path == "/api/overview":
            return "overview", None, ("GET",)
        if raw_path == "/api/events":
            return "events", None, ("GET",)
        if raw_path == "/api/probes/snapshots":
            return "probes_snapshots", None, ("POST",)
        if raw_path == "/api/auth/check":
            return "auth_check", None, ("GET",)
        if raw_path == "/api/auth/session":
            return "auth_session", None, ("POST", "DELETE")
        if raw_path == "/api/devices":
            return "devices", None, ("GET", "POST")
        m = DEVICE_PATH.fullmatch(raw_path)
        if m:
            return "device", m.group(1), ("GET", "PUT", "DELETE")
        if raw_path == "/api/discovery/status":
            return "discovery_status", None, ("GET",)
        if raw_path == "/api/classification/rules":
            return "classification_rules", None, ("GET", "PUT")
        if raw_path == "/api/classification/apply":
            return "classification_apply", None, ("POST",)
        if raw_path == "/api/discovery/sync":
            return "discovery_sync", None, ("POST",)
        if raw_path == "/api/discovery/sources":
            return "discovery_sources", None, ("GET",)
        m = DISCOVERY_SOURCE_PATH.fullmatch(raw_path)
        if m:
            return "discovery_source", m.group(1), ("PUT", "DELETE")
        if raw_path == "/api/discovery/snapshots":
            return "discovery_snapshots", None, ("POST",)
        if raw_path == "/api/discovery/pending":
            return "discovery_pending", None, ("GET",)
        m = DISCOVERY_PENDING_RESOLVE_PATH.fullmatch(raw_path)
        if m:
            return "discovery_pending_resolve", m.group(1), ("POST",)
        if raw_path == "/api/network-relations":
            return "network_relations", None, ("GET",)
        m = NETWORK_RELATION_PATH.fullmatch(raw_path)
        if m:
            return "network_relation", m.group(1), ("PUT", "DELETE")
        m = DEVICE_NETWORK_ROLES_PATH.fullmatch(raw_path)
        if m:
            return "device_network_roles", m.group(1), ("PUT",)
        m = DEVICE_NETWORK_RELATIONS_PATH.fullmatch(raw_path)
        if m:
            return "device_network_relations", m.group(1), ("GET", "POST", "PUT")
        m = DEVICE_HISTORY_PATH.fullmatch(raw_path)
        if m:
            return "device_history", m.group(1), ("GET",)
        m = DEVICE_REPORTS_PATH.fullmatch(raw_path)
        if m:
            return "device_reports", m.group(1), ("GET", "POST")
        m = DEVICE_TOKENS_PATH.fullmatch(raw_path)
        if m:
            return "device_tokens", m.group(1), ("GET", "POST")
        m = DEVICE_TOKEN_PATH.fullmatch(raw_path)
        if m:
            return "device_token", m.group(1), ("DELETE",)
        m = DEVICE_MERGE_UNDO_PATH.fullmatch(raw_path)
        if m:
            return "device_merge_undo", m.group(1), ("POST",)
        m = DEVICE_MERGE_PATH.fullmatch(raw_path)
        if m:
            return "device_merge", m.group(1), ("POST",)
        m = DEVICE_BIND_MAC_PATH.fullmatch(raw_path)
        if m:
            return "device_bind_mac", m.group(1), ("POST",)
        m = DEVICE_CONFIRM_PATH.fullmatch(raw_path)
        if m:
            return "device_confirm", m.group(1), ("POST",)
        m = DEVICE_LINK_PATH.fullmatch(raw_path)
        if m:
            return "device_link", m.group(1), ("POST",)
        ssh_route, ssh_dev_id, ssh_methods = match_ssh_route(raw_path)
        if ssh_route is not None:
            return ssh_route, ssh_dev_id, ssh_methods
        return None, None, ()

    def handle(
        self,
        *,
        method: str,
        raw_path: str,
        query: str,
        headers: dict[str, str],
        body: bytes = b"",
        scheme: str = "http",
        client_ip: str | None = None,
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        """统一处理所有 /api/* 请求，返回 (status, json_payload, extra_headers)。"""
        route, raw_id, allowed = self.match_api_route(raw_path)
        if route is None:
            return 404, {"error": HTTPStatus.NOT_FOUND.phrase}, {}
        if method not in allowed:
            return 405, {"error": HTTPStatus.METHOD_NOT_ALLOWED.phrase}, {"Allow": ", ".join(allowed)}

        try:
            check_no_query_credentials(query)

            if route == "auth_session":
                verify_same_origin(headers, scheme=scheme, allowed_origins=self.config.allowed_origins)
                secure_cookie = scheme.lower() == "https"
                if method == "DELETE":
                    return 200, {"ok": True, "authenticated": False}, {
                        "Set-Cookie": format_clear_session_cookie(secure=secure_cookie),
                    }
                if self.config.demo:
                    raise APIError(403, "演示模式无需登录", code="demo_read_only")
                if self.config.admin_token is None:
                    raise APIError(403, "未配置 LAN_ADMIN_TOKEN，管理员会话登录已禁用", code="auth_not_configured")
                payload = _parse_json_body(body, headers)
                obj = check_known_keys(payload, frozenset({"token"}), "body")
                candidate = obj.get("token")
                if not isinstance(candidate, str) or not candidate:
                    raise APIError(422, "token 必须是非空字符串", code="validation_error", details={"field": "token"})
                if not hmac.compare_digest(candidate.encode("utf-8"), self.config.admin_token.encode("utf-8")):
                    raise APIError(401, "管理员令牌无效", code="unauthorized")
                cookie_val, expires_at = create_session_cookie_value(self.config.admin_token)
                return 200, {"ok": True, "authenticated": True, "expiresAt": expires_at}, {
                    "Set-Cookie": format_session_set_cookie(cookie_val, secure=secure_cookie),
                }

            used_device_token = False
            scoped_device_id: str | None = None
            scoped_token_raw: str | None = None
            if self.config.auth_required:
                bearer_candidate = extract_bearer_token(headers)
                admin_matched = (
                    bearer_candidate is not None
                    and self.config.admin_token is not None
                    and hmac.compare_digest(
                        bearer_candidate.encode("utf-8"),
                        self.config.admin_token.encode("utf-8"),
                    )
                )
                if (
                    bearer_candidate is not None
                    and not admin_matched
                    and bearer_candidate.startswith(DEVICE_TOKEN_PREFIX)
                ):
                    if route == "device_reports" and method == "POST":
                        verify_same_origin(headers, scheme=scheme, allowed_origins=self.config.allowed_origins)
                        store = self._require_writable()
                        device_id = _check_device_id(raw_id or "")
                        store.verify_and_touch_device_token(bearer_candidate, device_id)
                        used_device_token = True
                    elif route == "probes_snapshots" and method == "POST":
                        verify_same_origin(headers, scheme=scheme, allowed_origins=self.config.allowed_origins)
                        store = self._require_writable()
                        tok_rec = store.verify_device_token_exists_active(bearer_candidate)
                        scoped_device_id = str(tok_rec["deviceId"])
                        scoped_token_raw = bearer_candidate
                        used_device_token = True
                    else:
                        store = self._require_configured_store()
                        store.verify_device_token_exists_active(bearer_candidate)
                        raise APIError(
                            403,
                            "设备采集令牌仅允许向所属设备提交主机报告或外部探测",
                            code="insufficient_scope",
                        )
                else:
                    verify_admin_auth(headers, self.config.admin_token)
            if not used_device_token and method in ("POST", "PUT", "DELETE"):
                verify_same_origin(headers, scheme=scheme, allowed_origins=self.config.allowed_origins)

            if route == "overview":
                status, data = self.overview(query)
                return status, data, {}

            if route == "events":
                # 正常情况下 ASGI 与 stdlib HTTP 入口会直接流式响应 /api/events；此处保底返回单次快照元数据。
                _parse_events_max(query)
                return 200, {
                    "fingerprint": self.compute_state_fingerprint(),
                    "at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                }, {}

            if route == "probes_snapshots":
                store = self._require_writable()
                assert self.config.data_dir is not None
                payload = _parse_json_body(body, headers)
                sanitized = validate_external_probe_snapshot(payload, scoped_device_id=scoped_device_id)
                if used_device_token and scoped_token_raw is not None and scoped_device_id is not None:
                    store.verify_and_touch_device_token(scoped_token_raw, scoped_device_id)
                return 200, store_external_probe_snapshot(self.config.data_dir, sanitized), {}

            if route == "auth_check":
                return 200, {
                    "ok": True,
                    "mode": "demo" if self.config.demo else "live",
                    "authRequired": self.config.auth_required,
                    "capabilities": self.config.capabilities,
                }, {}

            if route == "classification_rules":
                if method == "GET":
                    if query:
                        raise APIError(400, "该接口不接受查询参数", code="invalid_query")
                    if self.config.demo:
                        return 200, {"rules": default_classification_rules()}, {}
                    store = self._require_configured_store()
                    return 200, {"rules": store.list_classification_rules()}, {}
                store = self._require_writable()
                payload = _parse_json_body(body, headers)
                return 200, store.save_classification_rules(payload), {}

            if route == "classification_apply":
                store = self._require_writable()
                payload = _parse_json_body(body, headers) if body else {}
                return 200, store.apply_classification_rules(payload), {}

            if route == "discovery_status":
                if self.config.demo:
                    return 200, {
                        "configured": False,
                        "directoryConfigured": False,
                        "intervalSeconds": 0,
                        "sources": [],
                        "pendingCount": 0,
                        "pendingDeviceCount": 0,
                        "counts": {"total": 0, "online": 0, "pending": 0, "departed": 0, "stale": 0, "unknown": 0},
                        "lastSyncedAt": None,
                        "lastError": None,
                    }, {}
                store = self._require_configured_store()
                devices = store.list_devices()
                if self.config.self_host_liveness is not None:
                    apply_self_host_liveness_to_devices(devices, self.config.self_host_liveness)
                return 200, store.discovery_status(
                    devices=devices,
                    discovery_dir=self.config.discovery_dir,
                    discovery_interval=self.config.discovery_interval,
                ), {}

            if route == "discovery_sync":
                store = self._require_writable()
                return 200, store.sync_discovery_dir(self.config.discovery_dir), {}

            if route == "discovery_sources":
                if self.config.demo:
                    return 200, {"sources": []}, {}
                store = self._require_configured_store()
                return 200, {"sources": store.list_discovery_sources()}, {}

            if route == "discovery_source":
                store = self._require_writable()
                src_id = _check_device_id(raw_id or "")
                if method == "PUT":
                    payload = _parse_json_body(body, headers)
                    return 200, store.configure_discovery_source(src_id, payload), {}
                return 200, store.delete_discovery_source(src_id), {}

            if route == "discovery_snapshots":
                store = self._require_writable()
                payload = _parse_json_body(body, headers)
                return 200, store.ingest_discovery_snapshot(payload), {}

            if route == "discovery_pending":
                status_filter = "open"
                if query:
                    pairs = parse_qsl(query, keep_blank_values=True)
                    if len(pairs) != 1 or pairs[0][0] != "status":
                        raise APIError(400, "仅支持单个 status 查询参数", code="invalid_query")
                    status_filter = pairs[0][1]
                if self.config.demo:
                    return 200, {"pending": []}, {}
                store = self._require_configured_store()
                return 200, {"pending": store.list_discovery_pending(status=status_filter)}, {}

            if route == "discovery_pending_resolve":
                store = self._require_writable()
                pid = _check_device_id(raw_id or "")
                payload = _parse_json_body(body, headers)
                return 200, store.resolve_discovery_pending(pid, payload), {}

            if route == "network_relations":
                filters = _parse_network_relation_filters(query)
                if self.config.demo:
                    scenario = filters["scenario"] or "dns"
                    if scenario not in demo.SCENARIOS:
                        raise APIError(400, "请指定一个场景：dns、normal、remote 或 stale", code="invalid_query")
                    data = demo.overview(scenario)
                    devices = data["devices"]
                    roles = [r for d in devices for r in (d.get("networkRoles") or [])]
                    rels = [r for d in devices for r in (d.get("networkRelations") or [])]
                    paths = data.get("networkPaths") or []
                    summary = build_network_summary(devices, rels, paths, purpose=filters["purpose"])
                    if filters["deviceId"]:
                        roles = [r for r in roles if r["deviceId"] == filters["deviceId"]]
                        rels = [r for r in rels if r["deviceId"] == filters["deviceId"]]
                        paths = [p for p in paths if p["deviceId"] == filters["deviceId"]]
                    if filters["purpose"]:
                        rels = [r for r in rels if r["purpose"] == filters["purpose"]]
                        paths = [p for p in paths if p["purpose"] == filters["purpose"]]
                    if filters["mode"]:
                        rels = [r for r in rels if r["mode"] == filters["mode"]]
                        paths = [p for p in paths if p["mode"] == filters["mode"]]
                    return 200, {
                        "mode": "demo",
                        "scenario": scenario,
                        "updatedAt": data["updatedAt"],
                        "roles": roles,
                        "relations": rels,
                        "paths": paths,
                        "summary": summary,
                    }, {}
                if filters["scenario"] is not None:
                    raise APIError(400, "场景参数仅限演示模式", code="invalid_query")
                store = self._require_configured_store()
                return 200, store.list_network_relations(
                    purpose=filters["purpose"],
                    mode=filters["mode"],
                    device_id=filters["deviceId"],
                ), {}

            if route == "network_relation":
                store = self._require_writable()
                rel_id = _check_device_id(raw_id or "")
                if method == "PUT":
                    payload = _parse_json_body(body, headers)
                    return 200, store.update_network_relation(rel_id, payload), {}
                rev = _parse_revision_query(query, headers)
                return 200, store.delete_network_relation(rel_id, rev), {}

            if route == "devices":
                if method == "GET":
                    if query:
                        raise APIError(400, "该接口不接受查询参数", code="invalid_query")
                    if self.config.demo:
                        data = demo.overview("dns")
                        return 200, {"devices": data["devices"], "capabilities": self.config.capabilities}, {}
                    store = self._require_configured_store()
                    devices = store.list_devices()
                    if self.config.self_host_liveness is not None:
                        apply_self_host_liveness_to_devices(devices, self.config.self_host_liveness)
                    return 200, {"devices": devices, "capabilities": self.config.capabilities}, {}
                # POST
                store = self._require_writable()
                payload = _parse_json_body(body, headers)
                result = store.create_device(payload)
                return 201, result, {}

            if route == "device_merge_undo":
                store = self._require_writable()
                merge_id = _check_device_id(raw_id or "")
                return 200, store.undo_device_merge(merge_id), {}

            device_id = _check_device_id(raw_id or "")

            if route == "device":
                if method == "GET":
                    if self.config.demo:
                        data = demo.overview("dns")
                        dev = next((d for d in data["devices"] if d["id"] == device_id), None)
                        if dev is None:
                            raise APIError(404, f"设备不存在：{device_id}", code="not_found")
                        links = [l for l in data["links"] if device_id in (l["from"], l["to"])]
                        return 200, {"device": dev, "links": links, "history": [], "reports": []}, {}
                    store = self._require_configured_store()
                    detail = store.get_device_detail(device_id)
                    if (
                        self.config.self_host_liveness is not None
                        and isinstance(detail.get("device"), dict)
                        and device_id == self.config.self_host_liveness.device_id
                    ):
                        # Validate against full device list so detail GET can never bypass global address conflict.
                        all_devices = store.list_devices()
                        matched = next((d for d in all_devices if d.get("id") == device_id), detail["device"])
                        apply_self_host_liveness_to_devices(all_devices, self.config.self_host_liveness)
                        if "selfLiveness" in matched:
                            detail["device"] = matched
                    return 200, detail, {}
                if method == "PUT":
                    store = self._require_writable()
                    payload = _parse_json_body(body, headers)
                    return 200, store.update_device(device_id, payload), {}
                # DELETE
                store = self._require_writable()
                rev = _parse_revision_query(query, headers)
                return 200, store.delete_device(device_id, rev), {}

            if route == "device_network_roles":
                store = self._require_writable()
                payload = _parse_json_body(body, headers)
                return 200, store.replace_device_network_roles(device_id, payload), {}

            if route == "device_network_relations":
                if method == "GET":
                    if self.config.demo:
                        data = demo.overview("dns")
                        dev = next((d for d in data["devices"] if d["id"] == device_id), None)
                        if dev is None:
                            raise APIError(404, f"设备不存在：{device_id}", code="not_found")
                        paths = [p for p in (data.get("networkPaths") or []) if p["deviceId"] == device_id]
                        return 200, {
                            "deviceId": device_id,
                            "revision": dev["revision"],
                            "roles": dev.get("networkRoles") or [],
                            "relations": dev.get("networkRelations") or [],
                            "paths": paths,
                            "conflicts": [],
                            "suggestedRoles": suggest_roles_for_device(dev),
                        }, {}
                    store = self._require_configured_store()
                    return 200, store.get_device_network_relations(device_id), {}
                store = self._require_writable()
                payload = _parse_json_body(body, headers)
                if method == "POST":
                    return 201, store.create_network_relation(device_id, payload), {}
                return 200, store.replace_device_network_relations(device_id, payload), {}

            if route == "device_history":
                limit = _parse_limit(query)
                if self.config.demo:
                    raise APIError(404, f"设备不存在：{device_id}", code="not_found")
                store = self._require_configured_store()
                return 200, {"deviceId": device_id, "history": store.get_device_history(device_id, limit=limit)}, {}

            if route == "device_confirm":
                store = self._require_writable()
                payload = _parse_json_body(body, headers) if body else {}
                return 200, store.confirm_discovered_device(device_id, payload), {}

            if route == "device_merge":
                store = self._require_writable()
                payload = _parse_json_body(body, headers)
                return 200, store.merge_devices(device_id, payload), {}

            if route == "device_bind_mac":
                store = self._require_writable()
                payload = _parse_json_body(body, headers)
                return 200, store.bind_device_mac(device_id, payload), {}

            if route == "device_link":
                store = self._require_writable()
                payload = _parse_json_body(body, headers)
                return 200, store.link_discovered_device(device_id, payload), {}

            if route in ("ssh_binding", "ssh_collect"):
                store = self._require_configured_store()
                parsed_body = _parse_json_body(body, headers) if method in ("POST", "PUT") else None
                status, data = dispatch_ssh_route(
                    self.ssh_manager,
                    store,
                    route=route,
                    raw_device_id=device_id,
                    method=method,
                    query=query,
                    headers=headers,
                    parsed_body=parsed_body,
                    scheme=scheme,
                    client_ip=client_ip,
                    allowed_origins=self.config.allowed_origins,
                )
                return status, data, {}

            if route == "device_tokens":
                if method == "GET":
                    if query:
                        raise APIError(400, "该接口不接受查询参数", code="invalid_query")
                    if self.config.demo:
                        return 200, {"tokens": []}, {}
                    store = self._require_configured_store()
                    return 200, {"tokens": store.list_device_tokens(device_id)}, {}
                store = self._require_writable()
                payload = _parse_json_body(body, headers)
                return 201, store.create_device_token(device_id, payload), {}

            if route == "device_token":
                store = self._require_writable()
                token_match = DEVICE_TOKEN_PATH.fullmatch(raw_path)
                token_id = _check_device_id(token_match.group(2) if token_match else "")
                return 200, store.revoke_device_token(device_id, token_id), {}

            # device_reports
            if method == "GET":
                limit = _parse_limit(query)
                if self.config.demo:
                    raise APIError(404, f"设备不存在：{device_id}", code="not_found")
                store = self._require_configured_store()
                return 200, {"deviceId": device_id, "reports": store.get_device_reports(device_id, limit=limit)}, {}
            store = self._require_writable()
            payload = _parse_json_body(body, headers)
            return 200, store.import_report(device_id, payload), {}
        except APIError as err:
            return err.status, err.to_payload(), err.headers
