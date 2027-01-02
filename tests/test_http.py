from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from lan.server import Server


@contextmanager
def serving(*, demo=False, web=None):
    options = {"web": web} if web else {}
    with Server(0, demo=demo, **options) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            thread.join()


class HTTPTests(unittest.TestCase):
    def request(self, address, target, method="GET", status=200):
        conn = HTTPConnection(*address, timeout=3)
        try:
            conn.request(method, target)
            response = conn.getresponse()
            body = response.read()
            self.assertEqual(response.status, status, target)
            if method != "HEAD":
                self.assertEqual(int(response.getheader("Content-Length")), len(body))
            return response, body
        finally:
            conn.close()

    def get_json(self, address, target, status=200):
        response, body = self.request(address, target, status=status)
        self.assertEqual(response.getheader("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        return json.loads(body.decode("utf-8"))

    def test_scenarios(self):
        with serving(demo=True) as address:
            self.assertEqual(address[0], "127.0.0.1")
            self.assertGreater(address[1], 0)
            for query, scenario, failed in (("", "dns", ["dns-lan"]), ("?scenario=dns", "dns", ["dns-lan"]),
                                            ("?scenario=normal", "normal", []), ("?scenario=remote", "remote", ["docker-remote"]),
                                            ("?scenario=stale", "stale", [])):
                with self.subTest(query=query):
                    data = self.get_json(address, "/api/overview" + query)
                    self.assertEqual((data["mode"], data["scenario"]), ("demo", scenario))
                    self.assertEqual([p["id"] for p in data["paths"] if p["state"] == "failed"], failed)
                    if scenario == "stale":
                        self.assertTrue(all(p["state"] == "stale" for p in data["paths"]))

    def test_live_empty(self):
        with serving() as address:
            data = self.get_json(address, "/api/overview")
            self.assertEqual((data["mode"], data["scenario"]), ("live", None))
            for field in ("devices", "links", "paths", "events"):
                self.assertEqual(data[field], [])
            self.get_json(address, "/api/overview?scenario=normal", 400)

    def test_unsupported_requests(self):
        with serving(demo=True) as address:
            for query in ("scenario=", "scenario=other", "scenario=dns&scenario=normal", "extra=1", "normal"):
                self.assertIn("error", self.get_json(address, "/api/overview?" + query, 400))
            for target in ("/api", "/api/overview/", "/api/other", "/missing.js"):
                self.get_json(address, target, 404)
            for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE", "CONNECT"):
                response, _ = self.request(address, "/api/overview", method, 405)
                self.assertEqual(response.getheader("Allow"), "GET")

    def test_public_files_and_boundaries(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            web = root / "web"
            web.mkdir()
            (web / "index.html").write_bytes(b"<h1>LAN</h1>")
            (web / "assets").mkdir()
            (web / "assets" / "manifest.json").write_bytes(b"{}")
            (web / "assets" / "app.js").write_bytes(b"export {}")
            (web / ".hidden.js").write_bytes(b"private")
            (web / "private.json").write_bytes(b"private")
            (web / "readme.md").write_bytes(b"private")
            (root / "outside.js").write_bytes(b"private")
            (web / "file.js").symlink_to(root / "outside.js")
            (web / "folder").symlink_to(root, target_is_directory=True)
            with serving(web=web) as address:
                for target in ("/", "/index.html", "/?scenario=dns"):
                    response, body = self.request(address, target)
                    self.assertEqual(body, b"<h1>LAN</h1>")
                    self.assertEqual(response.getheader("Content-Type"), "text/html; charset=utf-8")
                response, body = self.request(address, "/assets/app.js?v=1")
                self.assertEqual(body, b"export {}")
                self.assertIn("javascript", response.getheader("Content-Type"))
                self.assertEqual(self.get_json(address, "/assets/manifest.json"), {})
                for target in ("/assets", "/assets/", "/.hidden.js", "/private.json", "/readme.md",
                               "/../outside.js", "/%2e%2e/outside.js", "/..%2foutside.js", "/..%5coutside.js",
                               "/%252e%252e/outside.js", "/assets/../index.html", "/%00.js", "/file.js",
                               "/folder/outside.js", "/assets//app.js", "/.git/config"):
                    with self.subTest(target=target):
                        self.get_json(address, target, 404)
                self.get_json(address, "/%ff.js", 400)
        self.assertFalse(root.exists())

    def test_model_files_and_boundaries(self):
        prefix = "/assets/models/"
        manifest_url = prefix + "manifest.json"
        glb = b"glTF\x02\x00\x00\x00\x0c\x00\x00\x00"
        png = b"\x89PNG\r\n\x1a\n"
        manifest = '{"glbs": ["mac-mini-m4"], "pngs": ["mac-mini-m4"], "note": "本地"}\n'.encode("utf-8")
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            web = root / "web"
            models = web / "assets" / "models"
            models.mkdir(parents=True)
            (models / "mac-mini-m4.glb").write_bytes(glb)
            (models / "mac-mini-m4.png").write_bytes(png)
            (models / "upper.GLB").write_bytes(glb)
            (models / "bad key.glb").write_bytes(glb)
            (models / "other.json").write_bytes(manifest)
            (models.parent / "outside.glb").write_bytes(glb)
            (models / "nested").mkdir()
            (models / "nested" / "inside.glb").write_bytes(glb)
            (models / "folder.glb").mkdir()
            (models / "linked.glb").symlink_to(models.parent / "outside.glb")
            (root / "manifest.json").write_bytes(manifest)
            manifest_file = models / "manifest.json"

            with serving(web=web) as address:
                self.get_json(address, manifest_url, 404)
                (models / "Manifest.json").write_bytes(manifest)
                self.get_json(address, manifest_url, 404)
                (models / "Manifest.json").unlink()
                manifest_file.write_bytes(manifest)
                for target, content_type, expected in (
                    (prefix + "mac-mini-m4.glb", "model/gltf-binary", glb),
                    (prefix + "mac-mini-m4.png", "image/png", png),
                    (manifest_url, "application/json; charset=utf-8", manifest),
                ):
                    with self.subTest(target=target):
                        response, body = self.request(address, target)
                        self.assertEqual(response.getheader("Content-Type"), content_type)
                        self.assertEqual(body, expected)
                data = self.get_json(address, manifest_url)
                self.assertEqual(data["glbs"], ["mac-mini-m4"])
                self.assertEqual(data["pngs"], ["mac-mini-m4"])

                self.get_json(address, "/assets/outside.glb", 404)
                self.get_json(address, "/assets/Models/mac-mini-m4.glb", 404)
                for name in (
                    "missing.glb", "mac-mini-m4.GLB", "upper.glb", "bad%20key.glb",
                    "nested/inside.glb", "folder.glb", "linked.glb", "Manifest.json",
                    "manifest.JSON", "other.json", "%2e%2e/outside.glb",
                ):
                    with self.subTest(name=name):
                        self.get_json(address, prefix + name, 404)
                manifest_file.unlink()
                manifest_file.symlink_to(root / "manifest.json")
                self.get_json(address, manifest_url, 404)
                moved_models = models.rename(root / "moved-models")
                models.symlink_to(moved_models, target_is_directory=True)
                self.get_json(address, prefix + "mac-mini-m4.glb", 404)
        self.assertFalse(root.exists())

    def test_concurrent_asset_burst_backlog(self):
        self.assertGreaterEqual(Server.request_queue_size, 64)
        web_root = Path(__file__).resolve().parents[1] / "web"
        targets = ["/assets/models/manifest.json"]
        manifest = json.loads((web_root / "assets" / "models" / "manifest.json").read_text(encoding="utf-8"))
        targets.extend(f"/assets/models/{key}.png" for key in manifest["pngs"])
        targets.extend(
            f"/assets/icons/flow-ui/{p.name}"
            for p in sorted((web_root / "assets" / "icons" / "flow-ui").glob("*.png"))
        )
        # Ensure we truly exercise well over the old stdlib default backlog=5
        self.assertGreater(len(targets), 20)

        with serving(demo=True) as address:
            def fetch(target):
                conn = HTTPConnection(*address, timeout=5)
                try:
                    conn.request("GET", target)
                    resp = conn.getresponse()
                    body = resp.read()
                    return target, resp.status, len(body)
                finally:
                    conn.close()

            with ThreadPoolExecutor(max_workers=len(targets)) as pool:
                results = list(pool.map(fetch, targets))

        for target, status, size in results:
            with self.subTest(target=target):
                self.assertEqual(status, 200)
                self.assertGreater(size, 0)
