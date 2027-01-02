"""面板与总览共用本机 HTTP 入口（纯标准库）。"""

from contextlib import ExitStack
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
import json
import os
from pathlib import Path
import re
import shutil
import stat
from urllib.parse import unquote

from . import demo
from .api import APIDispatcher
from .auth import RuntimeConfig, sanitize_log_target
from .schema import APIError, MAX_BODY_BYTES

WEB = Path(__file__).resolve().parents[1] / "web"
SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
ALLOWED_SCRIPTS = frozenset({
    "report-macos.sh",
    "report-windows.ps1",
    "report-linux.sh",
})
SCRIPT_PATH = re.compile(r"^/scripts/([^/]+)$")
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".png": "image/png",
    ".glb": "model/gltf-binary",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".sh": "text/plain; charset=utf-8",
    ".ps1": "text/plain; charset=utf-8",
}


def open_public(root, parts, *, exact_names=False):
    """逐级相对目录描述符打开，避免符号链接和检查后替换目录。

    模型资源核对磁盘目录项的原始拼写，以兼容大小写不敏感的文件系统。
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with ExitStack() as directories:
        directory = os.open(root, flags | os.O_DIRECTORY)
        directories.callback(os.close, directory)
        for name in parts[:-1]:
            if exact_names and name not in os.listdir(directory):
                raise FileNotFoundError(name)
            directory = os.open(name, flags | os.O_DIRECTORY, dir_fd=directory)
            directories.callback(os.close, directory)
        if exact_names and parts[-1] not in os.listdir(directory):
            raise FileNotFoundError(parts[-1])
        fd = os.open(parts[-1], flags, dir_fd=directory)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise FileNotFoundError
        return os.fdopen(fd, "rb")


def public_file(root, raw):
    """返回静态文件状态、类型和已安全打开的文件。调用者负责关闭文件。"""
    if raw == "/":
        raw = "/index.html"
    try:
        path = unquote(raw, errors="strict")
    except UnicodeDecodeError:
        return 400, None, None
    parts = path[1:].split("/")
    if (not path.startswith("/") or parts[0] == "api" or "\\" in path or "%" in path
            or any(not part or part.startswith(".") for part in parts)
            or any(ord(char) < 32 or ord(char) == 127 for char in path)):
        return 404, None, None
    suffix = Path(parts[-1]).suffix.lower()
    model_manifest = path == "/assets/models/manifest.json"
    if suffix == ".glb":
        allowed = (
            parts[:-1] == ["assets", "models"]
            and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*\.glb", parts[-1]) is not None
        )
    elif suffix == ".json":
        allowed = model_manifest or path == "/assets/manifest.json"
    else:
        allowed = suffix in TYPES
    if not allowed:
        return 404, None, None
    try:
        stream = open_public(root, parts, exact_names=suffix == ".glb" or model_manifest)
    except OSError:
        return 404, None, None
    return 200, TYPES[suffix], stream


def public_script(root, raw):
    """严格按白名单只读返回主机采集脚本，禁止任何路径穿越或编码绕过。"""
    if "\\" in raw or "%" in raw or any(ord(char) < 32 or ord(char) == 127 for char in raw):
        return 404, None, None
    match = SCRIPT_PATH.fullmatch(raw)
    if not match:
        return 404, None, None
    name = match.group(1)
    if name not in ALLOWED_SCRIPTS:
        return 404, None, None
    try:
        stream = open_public(root, [name], exact_names=True)
    except OSError:
        return 404, None, None
    return 200, "text/plain; charset=utf-8", stream


def overview_data(query, *, demo_enabled):
    if demo_enabled:
        key, _, scenario = (query or "scenario=dns").partition("=")
        if key != "scenario" or scenario not in demo.SCENARIOS:
            return 400, {"error": "请指定一个场景：dns、normal、remote 或 stale"}
        return 200, demo.overview(scenario)
    if query:
        return 400, {"error": "场景参数仅限演示模式"}
    return 200, dict(
        mode="live",
        scenario=None,
        updatedAt=datetime.now(UTC).isoformat(),
        capabilities={"inventoryWrite": False, "reportImport": False, "sshCollect": False},
        networkSummary=None, networkPaths=[],
        devices=[], links=[], paths=[], events=[],
    )


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        # 剥离查询参数，避免意外在控制台日志中暴露凭据。
        raw = getattr(self, "path", "")
        safe_target = sanitize_log_target(raw)
        cmd = getattr(self, "command", "-")
        self.log_message('"%s %s %s" %s %s', cmd, safe_target, self.request_version, str(code), str(size))

    def respond(self, status, content_type, size, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        if content_type.startswith("application/json"):
            self.send_header("Cache-Control", "no-store")
        if status == 405 and not (extra_headers and "Allow" in extra_headers):
            self.send_header("Allow", "GET")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def send_json(self, status, data, extra_headers=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.respond(status, TYPES[".json"], len(body), extra_headers=extra_headers)
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        # BaseHTTPRequestHandler 对未实现的方法默认返回 501。
        if code == 501:
            code = 405
        self.send_json(code, {"error": self.responses[code][0]})

    def _headers_lower(self):
        return {k.lower(): v for k, v in self.headers.items()}

    def _read_body(self):
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return b"", None
        if not raw_len.strip().isdigit():
            return b"", (400, {"error": "无效的 Content-Length", "code": "invalid_header"})
        length = int(raw_len.strip())
        if length > MAX_BODY_BYTES:
            return b"", (413, {"error": f"请求体超出大小上限（{MAX_BODY_BYTES} 字节）", "code": "payload_too_large"})
        return self.rfile.read(length), None

    def _dispatch_api(self, raw, query):
        headers = self._headers_lower()
        body = b""
        if self.command in ("POST", "PUT"):
            body, err = self._read_body()
            if err is not None:
                self.send_json(err[0], err[1])
                return
        status, data, extra_headers = self.server.dispatcher.handle(
            method=self.command,
            raw_path=raw,
            query=query,
            headers=headers,
            body=body,
            scheme="http",
            client_ip=self.client_address[0] if self.client_address else None,
        )
        self.send_json(status, data, extra_headers=extra_headers)

    def _handle_events_sse(self, query):
        headers = self._headers_lower()
        try:
            self.server.dispatcher.authorize_events_stream(headers=headers, query=query)
        except APIError as err:
            self.send_json(err.status, err.to_payload(), extra_headers=err.headers)
            return
        fp = self.server.dispatcher.compute_state_fingerprint()
        now_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        payload = json.dumps({"fingerprint": fp, "at": now_iso}, separators=(",", ":"))
        body = f"retry: 5000\nevent: refresh\ndata: {payload}\n\n".encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def do_GET(self):
        raw, _, query = self.path.partition("?")
        if raw == "/healthz":
            self.send_json(200, {"status": "ok"})
            return
        if raw == "/api/events":
            self._handle_events_sse(query)
            return
        if raw.startswith("/api/"):
            self._dispatch_api(raw, query)
            return
        if raw.startswith("/scripts/"):
            status, content_type, stream = public_script(self.server.scripts, raw)
            if stream is None:
                self.send_error(status)
                return
            with stream:
                self.respond(status, content_type, os.fstat(stream.fileno()).st_size)
                shutil.copyfileobj(stream, self.wfile)
            return
        status, content_type, stream = public_file(self.server.web, raw)
        if stream is None:
            self.send_error(status)
            return
        with stream:
            self.respond(status, content_type, os.fstat(stream.fileno()).st_size)
            shutil.copyfileobj(stream, self.wfile)

    def do_POST(self):
        raw, _, query = self.path.partition("?")
        if raw.startswith("/api/"):
            self._dispatch_api(raw, query)
            return
        self.send_error(405)

    def do_PUT(self):
        raw, _, query = self.path.partition("?")
        if raw.startswith("/api/"):
            self._dispatch_api(raw, query)
            return
        self.send_error(405)

    def do_DELETE(self):
        raw, _, query = self.path.partition("?")
        if raw.startswith("/api/"):
            self._dispatch_api(raw, query)
            return
        self.send_error(405)


class Server(ThreadingHTTPServer):
    # 默认 backlog=5 在无 WebGL/SVG 等并发拉取数十张本地资源时易触发回环连接重置。
    request_queue_size = 128

    def __init__(self, port, *, demo=False, web=WEB, scripts=SCRIPTS_DIR, data_dir=None, admin_token=None, allowed_origins=None,
                 discovery_dir=None, discovery_interval=None, ssh_enabled=None,
                 ssh_allowed_cidrs=None, ssh_trusted_proxy_https=None,
                 gateway_file=None, probes_file=None, ssh_service_manager=None):
        self.demo = demo
        self.web = web
        self.scripts = scripts
        self.config = RuntimeConfig.from_env(
            demo=demo, data_dir=data_dir, admin_token=admin_token, allowed_origins=allowed_origins,
            discovery_dir=discovery_dir, discovery_interval=discovery_interval,
            ssh_enabled=ssh_enabled, ssh_allowed_cidrs=ssh_allowed_cidrs,
            ssh_trusted_proxy_https=ssh_trusted_proxy_https,
            gateway_file=gateway_file, probes_file=probes_file,
        )
        self.dispatcher = APIDispatcher(self.config, ssh_service_manager=ssh_service_manager)
        self._sync_stop = None
        self._sync_thread = None
        self._ssh_poll_stop = None
        self._ssh_poll_thread = None
        super().__init__(("127.0.0.1", port), Handler)
        if (
            self.dispatcher.store is not None
            and self.config.discovery_dir is not None
            and self.config.discovery_interval > 0
        ):
            from threading import Event, Thread
            stop = Event()
            self._sync_stop = stop
            interval = self.config.discovery_interval
            store = self.dispatcher.store
            disc_dir = self.config.discovery_dir

            def _loop():
                while not stop.wait(interval):
                    try:
                        store.sync_discovery_dir(disc_dir)
                    except Exception:
                        pass

            t = Thread(target=_loop, name="lan-discovery-sync", daemon=True)
            t.start()
            self._sync_thread = t

        if (
            self.dispatcher.store is not None
            and self.dispatcher.ssh_manager.config.enabled
            and (
                self.dispatcher.ssh_manager.config.auto_poll_key_file
                or self.dispatcher.ssh_manager.auto_poll_auth_factory is not None
            )
        ):
            from threading import Event, Thread
            poll_stop = Event()
            self._ssh_poll_stop = poll_stop
            poll_interval = max(1, int(self.dispatcher.ssh_manager.config.auto_poll_interval_seconds))
            store = self.dispatcher.store
            ssh_mgr = self.dispatcher.ssh_manager

            def _ssh_poll_loop():
                while not poll_stop.wait(poll_interval):
                    try:
                        ssh_mgr.auto_poll_once(store)
                    except Exception:
                        pass

            pt = Thread(target=_ssh_poll_loop, name="lan-ssh-auto-poll", daemon=True)
            pt.start()
            self._ssh_poll_thread = pt

    def server_close(self):
        if self._sync_stop is not None:
            self._sync_stop.set()
        if self._sync_thread is not None:
            self._sync_thread.join(timeout=1.0)
        if self._ssh_poll_stop is not None:
            self._ssh_poll_stop.set()
        if self._ssh_poll_thread is not None:
            self._ssh_poll_thread.join(timeout=1.0)
        super().server_close()

    def server_bind(self):
        # 固定回环地址，无需 HTTPServer 默认的主机名反查。
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address
