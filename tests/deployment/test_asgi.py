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


async def request(app, target, method="GET", *, headers=None, body=b""):
    raw, _, query = target.partition("?")
    messages = []
    hdr_list = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1", "method": method, "scheme": "http",
        "path": unquote(raw), "raw_path": raw.encode(), "query_string": query.encode(),
        "root_path": "", "headers": hdr_list,
    }
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    status = messages[0]["status"]
    resp_headers = {k.decode(): v.decode() for k, v in messages[0]["headers"]}
    resp_body = b"".join(message.get("body", b"") for message in messages[1:])
    return status, resp_headers, resp_body


class ASGITests(unittest.TestCase):
    def request(self, app, target, status=200, method="GET", *, headers=None, body=b""):
        actual, resp_headers, resp_body = asyncio.run(request(app, target, method, headers=headers, body=body))
        self.assertEqual(actual, status, target)
        self.assertEqual(resp_headers["x-content-type-options"], "nosniff")
        self.assertEqual(int(resp_headers["content-length"]), len(resp_body))
        return resp_headers, resp_body

    def get_json(self, app, target, status=200, method="GET", *, headers=None, body=b""):
        resp_headers, resp_body = self.request(app, target, status, method, headers=headers, body=body)
        self.assertEqual(resp_headers["content-type"], "application/json; charset=utf-8")
        self.assertEqual(resp_headers["cache-control"], "no-store")
        return resp_headers, json.loads(resp_body)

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

    def test_configured_live_auth_persistence_and_reports(self):
        token = "asgi-synthetic-token-0123456789abcdef"
        auth = {"Authorization": f"Bearer {token}"}
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            data_dir = Path(tmp) / "data"
            with patch.dict(os.environ, {"LAN_DATA_DIR": str(data_dir), "LAN_ADMIN_TOKEN": token}, clear=True):
                app = create_app()
            self.assertEqual(self.get_json(app, "/healthz")[1], {"status": "ok"})
            self.get_json(app, "/api/overview", 401)
            self.get_json(app, "/api/overview?token=x", 400, headers=auth)

            _, ov = self.get_json(app, "/api/overview", headers=auth)
            self.assertEqual(ov["capabilities"], {"inventoryWrite": True, "reportImport": True, "sshCollect": False})
            self.assertEqual(ov["devices"], [])

            # 跨站写入被拒。
            self.get_json(
                app, "/api/devices", 403, method="POST",
                headers={**auth, "Host": "127.0.0.1:8080", "Origin": "https://other.example",
                         "Content-Type": "application/json"},
                body=json.dumps({"name": "cross"}).encode(),
            )

            # 同源新建 + 报告导入。
            _, created = self.get_json(
                app, "/api/devices", 201, method="POST",
                headers={**auth, "Host": "127.0.0.1:8080", "Origin": "http://127.0.0.1:8080",
                         "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
                body=json.dumps({"id": "dev-asgi", "name": "ASGI 合成主机"}).encode(),
            )
            self.assertEqual(created["device"]["revision"], 1)

            # 模拟重启：新建 app 实例读取同一数据目录。
            with patch.dict(os.environ, {"LAN_DATA_DIR": str(data_dir), "LAN_ADMIN_TOKEN": token}, clear=True):
                app2 = create_app()
            _, ov2 = self.get_json(app2, "/api/overview", headers=auth)
            self.assertEqual([d["id"] for d in ov2["devices"]], ["dev-asgi"])

            # 漏配令牌重启：不泄露已有设备/历史/报告，不清库，恢复配置后可读。
            with patch.dict(os.environ, {"LAN_DATA_DIR": str(data_dir)}, clear=True):
                app_notoken = create_app()
            self.assertEqual(self.get_json(app_notoken, "/healthz")[1], {"status": "ok"})
            _, ov_empty = self.get_json(app_notoken, "/api/overview")
            self.assertEqual(ov_empty["devices"], [])
            self.assertEqual(ov_empty["events"], [])
            self.assertEqual(ov_empty["capabilities"], {"inventoryWrite": False, "reportImport": False, "sshCollect": False})
            for path in ("/api/devices", "/api/devices/dev-asgi",
                         "/api/devices/dev-asgi/history", "/api/devices/dev-asgi/reports"):
                self.get_json(app_notoken, path, 403)
            self.get_json(
                app_notoken, "/api/devices", 403, method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps({"name": "no-token"}).encode(),
            )

            # HTTPS 反向代理同源：不信任伪造 X-Forwarded-*，仅放行 LAN_ALLOWED_ORIGINS。
            self.get_json(
                app2, "/api/devices", 403, method="POST",
                headers={**auth, "Host": "127.0.0.1:8080", "Origin": "https://lan.example",
                         "Sec-Fetch-Site": "same-origin", "X-Forwarded-Proto": "https",
                         "X-Forwarded-Host": "lan.example", "Content-Type": "application/json"},
                body=json.dumps({"name": "forged"}).encode(),
            )
            with patch.dict(
                os.environ,
                {"LAN_DATA_DIR": str(data_dir), "LAN_ADMIN_TOKEN": token,
                 "LAN_ALLOWED_ORIGINS": "https://lan.example"},
                clear=True,
            ):
                app_proxy = create_app()
            self.get_json(
                app_proxy, "/api/devices", 201, method="POST",
                headers={**auth, "Host": "127.0.0.1:8080", "Origin": "https://lan.example",
                         "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
                body=json.dumps({"id": "dev-proxy", "name": "代理同源主机"}).encode(),
            )
            self.get_json(
                app_proxy, "/api/devices", 403, method="POST",
                headers={**auth, "Host": "127.0.0.1:8080", "Origin": "https://evil.example",
                         "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
                body=json.dumps({"name": "evil"}).encode(),
            )
            self.get_json(
                app_proxy, "/api/devices", 403, method="POST",
                headers={**auth, "Host": "127.0.0.1:8080", "Origin": "https://lan.example",
                         "Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"},
                body=json.dumps({"name": "cross"}).encode(),
            )
            # 恢复配置后原数据完整可读。
            _, ov3 = self.get_json(app_proxy, "/api/overview", headers=auth)
            self.assertEqual(sorted(d["id"] for d in ov3["devices"]), ["dev-asgi", "dev-proxy"])

            # 版本冲突返回 409。
            self.get_json(
                app2, "/api/devices/dev-asgi", 409, method="PUT",
                headers={**auth, "Content-Type": "application/json"},
                body=json.dumps({"revision": 9, "name": "conflict"}).encode(),
            )
            # 超大请求体返回 413。
            self.get_json(
                app2, "/api/devices", 413, method="POST",
                headers={**auth, "Content-Type": "application/json"},
                body=b" " * (262144 + 1),
            )
            # 删除设备需要 revision。
            self.get_json(app2, "/api/devices/dev-asgi", 422, method="DELETE", headers=auth)
            _, deleted = self.get_json(
                app2, "/api/devices/dev-asgi?revision=1", 200, method="DELETE", headers=auth,
            )
            self.assertTrue(deleted["deleted"])
