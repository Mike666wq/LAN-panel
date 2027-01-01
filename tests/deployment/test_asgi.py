import asyncio
from http import HTTPStatus
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import unquote

from lan.asgi import create_app


async def request(app, target, method="GET"):
    raw, _, query = target.partition("?")
    messages = []
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1", "method": method, "scheme": "http",
        "path": unquote(raw), "raw_path": raw.encode(), "query_string": query.encode(),
        "root_path": "", "headers": [],
    }

    async def receive():
        return {"type": "http.request"}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    status = messages[0]["status"]
    headers = {k.decode(): v.decode() for k, v in messages[0]["headers"]}
    body = b"".join(message.get("body", b"") for message in messages[1:])
    return status, headers, body


class ASGITests(unittest.TestCase):
    def request(self, app, target, status=200, method="GET"):
        actual, headers, body = asyncio.run(request(app, target, method))
        self.assertEqual(actual, status, target)
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(int(headers["content-length"]), len(body))
        return headers, body

    def get_json(self, app, target, status=200, method="GET"):
        headers, body = self.request(app, target, status, method)
        self.assertEqual(headers["content-type"], "application/json; charset=utf-8")
        self.assertEqual(headers["cache-control"], "no-store")
        return headers, json.loads(body)

    def test_health_and_live_default(self):
        for value in (None, "0", "true"):
            with self.subTest(value=value), patch.dict(os.environ, {}, clear=True):
                if value is not None:
                    os.environ["LAN_DEMO"] = value
                app = create_app()
                self.assertEqual(self.get_json(app, "/healthz")[1], {"status": "ok"})
                _, data = self.get_json(app, "/api/overview")
                self.assertEqual((data["mode"], data["scenario"]), ("live", None))
                for field in ("devices", "links", "paths", "events"):
                    self.assertEqual(data[field], [])
                self.get_json(app, "/api/overview?scenario=dns", 400)

    def test_explicit_demo_and_scenarios(self):
        with patch.dict(os.environ, {"LAN_DEMO": "1"}):
            app = create_app()
        for query, scenario in (("", "dns"), ("?scenario=dns", "dns"), ("?scenario=normal", "normal"),
                                ("?scenario=remote", "remote"), ("?scenario=stale", "stale")):
            with self.subTest(query=query):
                _, data = self.get_json(app, "/api/overview" + query)
                self.assertEqual((data["mode"], data["scenario"]), ("demo", scenario))
                self.assertTrue(data["devices"])
        for query in ("scenario=", "scenario=other", "scenario=dns&scenario=normal", "extra=1"):
            self.get_json(app, "/api/overview?" + query, 400)

    def test_methods_and_exact_routes(self):
        app = create_app(demo=False)
        for method in ("HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"):
            with self.subTest(method=method):
                headers, data = self.get_json(app, "/api/overview", 405, method)
                self.assertEqual(headers["allow"], "GET")
                self.assertEqual(data, {"error": HTTPStatus.METHOD_NOT_ALLOWED.phrase})
        for target in ("/api/overview/", "/%61pi/overview", "/api/other", "/healthz/", "/%68ealthz",
                       "/docs", "/redoc", "/openapi.json"):
            self.get_json(app, target, 404)

    def test_static_files_and_boundaries(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            web = root / "web"
            models = web / "assets" / "models"
            models.mkdir(parents=True)
            js = web / "vendor" / "three"
            js.mkdir(parents=True)
            public = {
                "/index.html": (b"<h1>LAN</h1>", "text/html; charset=utf-8"),
                "/assets/manifest.json": (b"{}", "application/json; charset=utf-8"),
                "/assets/models/manifest.json": (b'{}\n', "application/json; charset=utf-8"),
                "/assets/models/mac-mini-m4.glb": (b"glTF" * 40000, "model/gltf-binary"),
                "/assets/models/mac-mini-m4.png": (b"\x89PNG\r\n\x1a\n", "image/png"),
                "/vendor/three/three.module.js": (b"export {}", "text/javascript; charset=utf-8"),
            }
            for path, (content, _) in public.items():
                (web / path[1:]).write_bytes(content)
            (web / "secret.json").write_bytes(b"{}")
            (web / ".hidden.js").write_bytes(b"hidden")
            (root / "outside.js").write_bytes(b"private")
            (web / "link.js").symlink_to(root / "outside.js")
            (web / "linked").symlink_to(root, target_is_directory=True)
            app = create_app(web=web, demo=False)
            for url, (expected, content_type) in {"/?q=1": public["/index.html"], **public}.items():
                with self.subTest(url=url):
                    headers, body = self.request(app, url)
                    self.assertEqual(headers["content-type"], content_type)
                    self.assertEqual(body, expected)
                    if url.endswith(".json"):
                        self.assertEqual(headers["cache-control"], "no-store")
            for url in ("/assets", "/assets/", "/.hidden.js", "/secret.json", "/link.js", "/linked/outside.js",
                        "/%2e%2e/outside.js", "/%252e%252e/outside.js", "/..%5coutside.js", "/%00.js",
                        "/assets//manifest.json", "/assets/models/Manifest.json", "/assets/models/mac-mini-m4.GLB",
                        "/assets/models/../models/mac-mini-m4.glb", "/.git/config"):
                self.get_json(app, url, 404)
            self.get_json(app, "/%ff.js", 400)
