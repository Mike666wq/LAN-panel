"""面板与总览共用本机 HTTP 入口。"""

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

WEB = Path(__file__).resolve().parents[1] / "web"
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


def overview_data(query, *, demo_enabled):
    if demo_enabled:
        key, _, scenario = (query or "scenario=dns").partition("=")
        if key != "scenario" or scenario not in demo.SCENARIOS:
            return 400, {"error": "请指定一个场景：dns、normal、remote 或 stale"}
        return 200, demo.overview(scenario)
    if query:
        return 400, {"error": "场景参数仅限演示模式"}
    return 200, dict(mode="live", scenario=None, updatedAt=datetime.now(UTC).isoformat(),
                     devices=[], links=[], paths=[], events=[])


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, content_type, size):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        if content_type.startswith("application/json"):
            self.send_header("Cache-Control", "no-store")
        if status == 405:
            self.send_header("Allow", "GET")
        self.end_headers()

    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.respond(status, TYPES[".json"], len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        # BaseHTTPRequestHandler 对未实现的方法默认返回 501。
        if code == 501:
            code = 405
        self.send_json(code, {"error": self.responses[code][0]})

    def do_GET(self):
        raw, _, query = self.path.partition("?")
        if raw == "/api/overview":
            status, data = overview_data(query, demo_enabled=self.server.demo)
            self.send_json(status, data)
            return
        status, content_type, stream = public_file(self.server.web, raw)
        if stream is None:
            self.send_error(status)
            return
        with stream:
            self.respond(status, content_type, os.fstat(stream.fileno()).st_size)
            shutil.copyfileobj(stream, self.wfile)


class Server(ThreadingHTTPServer):
    def __init__(self, port, *, demo=False, web=WEB):
        self.demo = demo
        self.web = web
        super().__init__(("127.0.0.1", port), Handler)

    def server_bind(self):
        # 固定回环地址，无需 HTTPServer 默认的主机名反查。
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address
