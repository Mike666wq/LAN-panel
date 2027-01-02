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

    def test_v05_session_cookie_device_tokens_and_scripts(self):
        token = "asgi-v05-admin-token-0123456789abcdef"
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            data_dir = Path(tmp) / "data"
            with patch.dict(os.environ, {"LAN_DATA_DIR": str(data_dir), "LAN_ADMIN_TOKEN": token}, clear=True):
                app = create_app()

            # POST /api/auth/session forwards Set-Cookie cleanly in ASGI
            same_origin = {
                "Host": "127.0.0.1:8080",
                "Origin": "http://127.0.0.1:8080",
                "Sec-Fetch-Site": "same-origin",
                "Content-Type": "application/json",
            }
            self.get_json(
                app, "/api/auth/session", 401, method="POST",
                headers=same_origin,
                body=json.dumps({"token": "wrong"}).encode(),
            )
            hdrs, sess = self.get_json(
                app, "/api/auth/session", 200, method="POST",
                headers=same_origin,
                body=json.dumps({"token": token}).encode(),
            )
            self.assertTrue(sess["ok"])
            self.assertTrue(sess["authenticated"])
            self.assertIn("expiresAt", sess)
            set_cookie = hdrs["set-cookie"]
            self.assertIn("lan_panel_session=v1.", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=Strict", set_cookie)
            self.assertIn("Path=/", set_cookie)
            self.assertIn("Max-Age=2592000", set_cookie)
            cookie_hdr = {"Cookie": set_cookie.split(";", 1)[0]}

            # Cookie auth works without Authorization header
            _, ov = self.get_json(app, "/api/overview", headers=cookie_hdr)
            self.assertTrue(ov["capabilities"]["inventoryWrite"])
            _, d1 = self.get_json(
                app, "/api/devices", 201, method="POST",
                headers={**cookie_hdr, **same_origin},
                body=json.dumps({"id": "dev-a", "name": "Dev A"}).encode(),
            )
            self.get_json(
                app, "/api/devices", 201, method="POST",
                headers={**cookie_hdr, **same_origin},
                body=json.dumps({"id": "dev-b", "name": "Dev B"}).encode(),
            )

            # Create scoped device token via cookie auth
            _, tok = self.get_json(
                app, "/api/devices/dev-a/tokens", 201, method="POST",
                headers={**cookie_hdr, **same_origin},
                body=json.dumps({"label": "Collector A"}).encode(),
            )
            dev_token = tok["token"]
            self.assertTrue(dev_token.startswith("lan_dev_"))
            dev_auth = {"Authorization": f"Bearer {dev_token}", "Content-Type": "application/json"}

            # Scoped token blocked from overview (403) and other device report (403)
            self.get_json(app, "/api/overview", 403, headers=dev_auth)
            report_body = json.dumps({
                "revision": d1["device"]["revision"],
                "provenance": "collected",
                "source": "report-linux.sh",
                "reportedAt": "2027-01-02T07:00:00Z",
                "report": {
                    "platform": "linux",
                    "os": {"ID": "debian", "VERSION_ID": "12", "PRETTY_NAME": "Debian 12"},
                },
            }).encode()
            self.get_json(app, "/api/devices/dev-b/reports", 403, method="POST", headers=dev_auth, body=report_body)
            _, imp = self.get_json(app, "/api/devices/dev-a/reports", 200, method="POST", headers=dev_auth, body=report_body)
            self.assertTrue(imp["applied"])

            # Revoke via cookie auth
            _, rev = self.get_json(
                app, f"/api/devices/dev-a/tokens/{tok['record']['id']}", 200, method="DELETE",
                headers={**cookie_hdr, **same_origin},
            )
            self.assertTrue(rev["revoked"])
            self.get_json(app, "/api/devices/dev-a/reports", 401, method="POST", headers=dev_auth, body=report_body)

            # DELETE /api/auth/session clears cookie
            clr_hdrs, clr = self.get_json(
                app, "/api/auth/session", 200, method="DELETE",
                headers={**cookie_hdr, **same_origin},
            )
            self.assertEqual(clr, {"ok": True, "authenticated": False})
            self.assertIn("Max-Age=0", clr_hdrs["set-cookie"])
            self.assertIn("HttpOnly", clr_hdrs["set-cookie"])
            self.assertIn("SameSite=Strict", clr_hdrs["set-cookie"])

            # HTTPS scheme appends Secure attribute
            https_scope = {
                "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                "http_version": "1.1", "method": "POST", "scheme": "https",
                "path": "/api/auth/session", "raw_path": b"/api/auth/session", "query_string": b"",
                "root_path": "",
                "headers": [
                    (b"host", b"lan.example"),
                    (b"origin", b"https://lan.example"),
                    (b"content-type", b"application/json"),
                ],
            }
            msgs = []
            sent = False

            async def _recv():
                nonlocal sent
                if sent:
                    return {"type": "http.request", "body": b"", "more_body": False}
                sent = True
                return {"type": "http.request", "body": json.dumps({"token": token}).encode(), "more_body": False}

            async def _send(m):
                msgs.append(m)

            asyncio.run(app(https_scope, _recv, _send))
            self.assertEqual(msgs[0]["status"], 200)
            https_hdrs = {k.decode(): v.decode() for k, v in msgs[0]["headers"]}
            self.assertIn("; Secure", https_hdrs["set-cookie"])

            # Scripts allowlist and traversal rejection
            for name in ("report-macos.sh", "report-windows.ps1", "report-linux.sh"):
                s_hdrs, s_body = self.request(app, f"/scripts/{name}", 200)
                self.assertEqual(s_hdrs["content-type"], "text/plain; charset=utf-8")
                self.assertTrue(len(s_body) > 100)
            for bad in ("/scripts/../lan/api.py", "/scripts/%2e%2e/lan/api.py", "/scripts/nope.sh"):
                self.get_json(app, bad, 404)
            self.get_json(app, "/scripts/report-macos.sh", 405, method="POST")

    def test_v10_sse_events_stream(self):
        token = "asgi-v10-sse-token-0123456789abcdef"
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            data_dir = Path(tmp) / "data"
            with patch.dict(os.environ, {"LAN_DATA_DIR": str(data_dir), "LAN_ADMIN_TOKEN": token}, clear=True):
                app = create_app()

            # Unauthenticated -> 401
            self.get_json(app, "/api/events", 401)
            # Query credentials forbidden -> 400
            self.get_json(app, "/api/events?token=abc", 400)
            # Wrong method -> 405
            hdrs_405, _ = self.get_json(app, "/api/events", 405, method="POST")
            self.assertEqual(hdrs_405["allow"], "GET")

            # Obtain session cookie
            same_origin = {
                "Host": "127.0.0.1:8080",
                "Origin": "http://127.0.0.1:8080",
                "Sec-Fetch-Site": "same-origin",
                "Content-Type": "application/json",
            }
            login_hdrs, _ = self.get_json(
                app, "/api/auth/session", 200, method="POST",
                headers=same_origin,
                body=json.dumps({"token": token}).encode(),
            )
            cookie_hdr = {"Cookie": login_hdrs["set-cookie"].split(";", 1)[0]}

            # Create device and scoped token -> device token blocked from SSE (403)
            self.get_json(
                app, "/api/devices", 201, method="POST",
                headers={**cookie_hdr, **same_origin},
                body=json.dumps({"id": "dev-sse", "name": "SSE Host"}).encode(),
            )
            _, tok = self.get_json(
                app, "/api/devices/dev-sse/tokens", 201, method="POST",
                headers={**cookie_hdr, **same_origin},
                body=json.dumps({"label": "Collector"}).encode(),
            )
            self.get_json(app, "/api/events", 403, headers={"Authorization": f"Bearer {tok['token']}"})

            # Invalid query parameter -> 400
            self.get_json(app, "/api/events?max_events=0", 400, headers=cookie_hdr)

            # Cookie-authenticated SSE stream with max_events=1
            status, resp_hdrs, resp_body = asyncio.run(
                request(app, "/api/events?max_events=1", headers=cookie_hdr)
            )
            self.assertEqual(status, 200)
            self.assertEqual(resp_hdrs["content-type"], "text/event-stream; charset=utf-8")
            self.assertEqual(resp_hdrs["cache-control"], "no-cache, no-store")
            self.assertEqual(resp_hdrs["x-accel-buffering"], "no")
            self.assertEqual(resp_hdrs["x-content-type-options"], "nosniff")
            text = resp_body.decode("utf-8")
            self.assertIn("event: refresh\n", text)
            data_line = next(line for line in text.splitlines() if line.startswith("data: "))
            payload = json.loads(data_line[6:])
            self.assertIsInstance(payload.get("fingerprint"), str)
            self.assertEqual(len(payload["fingerprint"]), 16)
            self.assertIn("at", payload)

            # Bearer-authenticated SSE stream with max_events=1
            status2, _, body2 = asyncio.run(
                request(app, "/api/events?max_events=1", headers={"Authorization": f"Bearer {token}"})
            )
            self.assertEqual(status2, 200)
            self.assertIn(b"event: refresh\n", body2)
