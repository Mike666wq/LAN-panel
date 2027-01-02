"""LAN Panel v2.3.0 后端单元测试：Xiaomi MiWiFi 只读采集器与零 SSH 被动指纹推断。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.parse import parse_qs

from lan.api import APIDispatcher
from lan.auth import RuntimeConfig
from lan.discovery import parse_discovery_snapshot
from lan.fingerprint import infer_device_fingerprint
from lan.miwifi_collector import (
    DEFAULT_CLIENT_MAC,
    MIWIFI_PUBLIC_KEY,
    _read_password_file,
    build_miwifi_discovery_snapshot,
    compute_miwifi_password_hash,
    fetch_devicelist,
    fetch_init_info,
    fetch_web_device_id,
    generate_miwifi_nonce,
    login_miwifi,
    main as miwifi_main,
)
from lan.schema import OS_ICON_WHITELIST

TEST_TOKEN = "test-v23-admin-token-0123456789abcdef"

REAL_BE3600_INIT_INFO = {
    "code": 0,
    "hardware": "RD16",
    "romversion": "1.0.47",
    "routername": "Xiaomi_1657",
    "displayName": "Xiaomi路由器BE3600",
    "model": "xiaomi.router.rd16",
    "newEncryptMode": 1,
}

REAL_BE3600_DEVICELIST = {
    "code": 0,
    "mac": "AA:BB:CC:DD:EE:00",
    "list": [
        {
            "mac": "10:22:33:44:55:01",
            "name": "LAPTOP-78V1DCUH",
            "oname": "LAPTOP-78V1DCUH",
            "type": 0,
            "online": 1,
            "ip": [{"ip": "192.168.31.201", "online": "3600", "downspeed": "120", "upspeed": "40", "active": 1}],
        },
        {
            "mac": "10:22:33:44:55:02",
            "name": "bbbendeMac-Mini",
            "oname": "bbbendeMac-Mini",
            "type": 0,
            "online": 1,
            "ip": [{"ip": "192.168.31.202", "online": "8200", "downspeed": "0", "upspeed": "0", "active": 1}],
        },
        {
            # Redmi-K70-Pro appears on both 2.4G and 5G (dual-band / MLO)
            "mac": "10:22:33:44:55:03",
            "name": "Redmi-K70-Pro",
            "oname": "Redmi-K70-Pro",
            "type": 1,
            "online": 1,
            "ip": [{"ip": "192.168.31.142", "online": "600", "downspeed": "10", "upspeed": "5", "active": 1}],
        },
        {
            "mac": "10:22:33:44:55:03",
            "name": "Redmi-K70-Pro",
            "oname": "Redmi-K70-Pro",
            "type": 2,
            "online": 1,
            "ip": [{"ip": "192.168.31.142", "online": "650", "downspeed": "500", "upspeed": "50", "active": 1}],
        },
        {
            "mac": "10:22:33:44:55:04",
            "name": "macbook",
            "oname": "macbook",
            "type": 2,
            "online": 1,
            "ip": [{"ip": "192.168.31.204", "online": "1800", "downspeed": "20", "upspeed": "10", "active": 1}],
        },
        {
            "mac": "10:22:33:44:55:05",
            "name": "bbben-Vivobook-Slate-T3300KA",
            "oname": "bbben-Vivobook-Slate-T3300KA",
            "type": 6,
            "online": 1,
            "ip": [{"ip": "192.168.31.205", "online": "900", "downspeed": "0", "upspeed": "0", "active": 1}],
        },
        {
            "mac": "00:A5:0A:00:55:06",
            "name": "00:A5:0A:00:55:06",
            "oname": "",
            "type": 2,
            "online": 1,
            "ip": [{"ip": "192.168.31.156", "online": "400", "downspeed": "0", "upspeed": "0", "active": 1}],
        },
        {
            "mac": "10:22:33:44:55:07",
            "name": "Guest-Phone",
            "oname": "Guest-Phone",
            "type": 3,
            "online": 0,
            "ip": [{"ip": "192.168.32.10", "online": "0", "downspeed": "0", "upspeed": "0", "active": 0}],
        },
    ],
}


def _make_dispatcher(data_dir: Path) -> APIDispatcher:
    cfg = RuntimeConfig(demo=False, data_dir=data_dir, admin_token=TEST_TOKEN)
    return APIDispatcher(cfg)


def _api(dispatcher: APIDispatcher, method: str, path: str, *, body=None):
    headers = {
        "host": "127.0.0.1:8765",
        "authorization": f"Bearer {TEST_TOKEN}",
    }
    if method in ("POST", "PUT", "DELETE"):
        headers["origin"] = "http://127.0.0.1:8765"
    raw = b""
    if body is not None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["content-type"] = "application/json"
    return dispatcher.handle(method=method, raw_path=path, query="", headers=headers, body=raw)


@contextmanager
def _mock_miwifi_server(
    *,
    expect_password: str = "s3cr3t-pw!",
    stok: str = "mock-stok-abcdef123456",
    web_device_id: str | None = None,
    require_device_id: bool = False,
):
    recorded: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_json(self, status: int, payload: dict):
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            recorded.append({"method": "GET", "path": self.path})
            if self.path == "/cgi-bin/luci/web" and web_device_id is not None:
                html = f"<script>var deviceId = '{web_device_id}';</script>".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            if self.path == "/cgi-bin/luci/api/xqsystem/init_info":
                self._send_json(200, REAL_BE3600_INIT_INFO)
                return
            if self.path == f"/cgi-bin/luci/;stok={stok}/api/misystem/devicelist":
                self._send_json(200, REAL_BE3600_DEVICELIST)
                return
            if self.path == "/cgi-bin/luci/;stok=redirect-tok/api/misystem/devicelist":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1/evil")
                self.end_headers()
                return
            self._send_json(404, {"code": 404, "msg": "not found"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8")
            form = {k: v[0] for k, v in parse_qs(raw_body).items()}
            recorded.append({"method": "POST", "path": self.path, "form": form})
            if self.path != "/cgi-bin/luci/api/xqsystem/login":
                self._send_json(404, {"code": 404})
                return
            nonce = form.get("nonce", "")
            if require_device_id and web_device_id and f"_{web_device_id.lower()}_" not in nonce.lower():
                self._send_json(200, {"code": 401, "msg": "bad deviceId in nonce"})
                return
            expected_hash = compute_miwifi_password_hash(expect_password, nonce, new_encrypt_mode=1)
            if form.get("username") == "admin" and form.get("logtype") == "2" and form.get("password") == expected_hash:
                self._send_json(200, {"code": 0, "token": stok})
            else:
                self._send_json(200, {"code": 401, "msg": "invalid password"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", recorded, stok
    finally:
        server.shutdown()
        server.server_close()


class TestMiWiFiCollector(unittest.TestCase):
    def test_password_hash_sha256_and_legacy_sha1(self):
        pw = "router-pass"
        nonce = generate_miwifi_nonce(timestamp=1700000000, rand_int=4321)
        self.assertEqual(nonce, "0_00:00:00:00:00:00_1700000000_4321")

        # newEncryptMode=1 -> SHA-256
        inner_256 = hashlib.sha256((pw + MIWIFI_PUBLIC_KEY).encode("utf-8")).hexdigest()
        expected_256 = hashlib.sha256((nonce + inner_256).encode("utf-8")).hexdigest()
        actual_256 = compute_miwifi_password_hash(pw, nonce, new_encrypt_mode=1)
        self.assertEqual(actual_256, expected_256)
        self.assertEqual(len(actual_256), 64)

        # legacy mode=0 -> SHA-1
        inner_1 = hashlib.sha1((pw + MIWIFI_PUBLIC_KEY).encode("utf-8")).hexdigest()
        expected_1 = hashlib.sha1((nonce + inner_1).encode("utf-8")).hexdigest()
        actual_1 = compute_miwifi_password_hash(pw, nonce, new_encrypt_mode=0)
        self.assertEqual(actual_1, expected_1)
        self.assertEqual(len(actual_1), 40)

    def test_http_client_flow_and_secret_redaction(self):
        secret_pw = "super-secret-miwifi-pw"
        with _mock_miwifi_server(expect_password=secret_pw) as (base_url, recorded, stok):
            info = fetch_init_info(base_url)
            self.assertEqual(info["newEncryptMode"], 1)
            self.assertEqual(info["displayName"], "Xiaomi路由器BE3600")
            self.assertEqual(info["romversion"], "1.0.47")
            self.assertEqual(info["hardware"], "RD16")
            self.assertEqual(info["routername"], "Xiaomi_1657")

            token = login_miwifi(base_url, secret_pw, new_encrypt_mode=info["newEncryptMode"])
            self.assertEqual(token, stok)
            # Ensure plaintext password was never transmitted
            login_req = next(r for r in recorded if r["method"] == "POST")
            self.assertNotEqual(login_req["form"]["password"], secret_pw)
            self.assertEqual(len(login_req["form"]["password"]), 64)

            dl = fetch_devicelist(base_url, token)
            self.assertEqual(dl["code"], 0)
            self.assertEqual(len(dl["list"]), len(REAL_BE3600_DEVICELIST["list"]))

            # Wrong password error never leaks password
            with self.assertRaises(RuntimeError) as ctx_pw:
                login_miwifi(base_url, "wrong-secret-xyz", new_encrypt_mode=1)
            self.assertNotIn("wrong-secret-xyz", str(ctx_pw.exception))

            # Bad token error never leaks token
            bad_tok = "ultra-sensitive-stok-99999"
            with self.assertRaises(RuntimeError) as ctx_tok:
                fetch_devicelist(base_url, bad_tok)
            self.assertNotIn(bad_tok, str(ctx_tok.exception))

            # Redirect refused without leaking token
            with self.assertRaises(RuntimeError) as ctx_redir:
                fetch_devicelist(base_url, "redirect-tok")
            self.assertNotIn("redirect-tok", str(ctx_redir.exception))
            self.assertIn("跳转", str(ctx_redir.exception))

    def test_fetch_web_device_id_and_login_nonce(self):
        secret_pw = "be3600-pw"
        caller_mac = "6C:94:66:1E:17:C0"
        with _mock_miwifi_server(
            expect_password=secret_pw,
            web_device_id=caller_mac,
            require_device_id=True,
        ) as (base_url, recorded, stok):
            self.assertEqual(fetch_web_device_id(base_url), caller_mac.lower())

            # Default client_mac=None auto-fetches deviceId
            tok = login_miwifi(base_url, secret_pw, new_encrypt_mode=1)
            self.assertEqual(tok, stok)
            login_req = next(r for r in recorded if r["method"] == "POST")
            self.assertTrue(login_req["form"]["nonce"].startswith(f"0_{caller_mac.lower()}_"))

            # Explicit DEFAULT_CLIENT_MAC also auto-fetches deviceId
            recorded.clear()
            tok2 = login_miwifi(base_url, secret_pw, new_encrypt_mode=1, client_mac=DEFAULT_CLIENT_MAC)
            self.assertEqual(tok2, stok)
            login_req2 = next(r for r in recorded if r["method"] == "POST")
            self.assertTrue(login_req2["form"]["nonce"].startswith(f"0_{caller_mac.lower()}_"))

            # Explicit non-default client_mac skips /cgi-bin/luci/web
            recorded.clear()
            with self.assertRaises(RuntimeError):
                login_miwifi(base_url, secret_pw, new_encrypt_mode=1, client_mac="aa:bb:cc:dd:ee:ff")
            self.assertFalse(any(r["path"] == "/cgi-bin/luci/web" for r in recorded))
            login_req3 = next(r for r in recorded if r["method"] == "POST")
            self.assertTrue(login_req3["form"]["nonce"].startswith("0_aa:bb:cc:dd:ee:ff_"))

        # Missing /cgi-bin/luci/web returns None cleanly
        with _mock_miwifi_server(expect_password=secret_pw) as (base_url, _, _):
            self.assertIsNone(fetch_web_device_id(base_url))

    def test_build_snapshot_dedups_dual_band_and_validates(self):
        collected_at = "2027-01-02T13:30:00+00:00"
        snap = build_miwifi_discovery_snapshot(
            REAL_BE3600_DEVICELIST,
            init_info=REAL_BE3600_INIT_INFO,
            source="miwifi-router",
            ttl_seconds=180,
            collected_at=collected_at,
        )
        parsed = parse_discovery_snapshot(snap)
        self.assertEqual(parsed["source"], "miwifi-router")
        self.assertEqual(parsed["sourceKind"], "router_clients")
        self.assertEqual(parsed["ttlSeconds"], 180)
        self.assertIn("Xiaomi路由器BE3600", parsed["visibilityScope"])
        self.assertIn("1.0.47", parsed["visibilityScope"])

        by_mac = {ob["mac"]: ob for ob in parsed["observations"]}
        # 8 raw entries -> 7 unique MACs (Redmi-K70-Pro deduped cleanly)
        self.assertEqual(len(by_mac), 7)

        laptop = by_mac["10:22:33:44:55:01"]
        self.assertEqual(laptop["hostname"], "LAPTOP-78V1DCUH")
        self.assertEqual(laptop["interface"], "lan-wired")
        self.assertEqual(laptop["connectionHint"], "有线")
        self.assertEqual(laptop["state"], "ONLINE")
        self.assertEqual(laptop["evidenceClass"], "active")

        mini = by_mac["10:22:33:44:55:02"]
        self.assertEqual(mini["hostname"], "bbbendeMac-Mini")
        self.assertEqual(mini["interface"], "lan-wired")
        self.assertEqual(mini["connectionHint"], "有线")

        redmi = by_mac["10:22:33:44:55:03"]
        self.assertEqual(redmi["hostname"], "Redmi-K70-Pro")
        self.assertEqual(redmi["interface"], "wifi-5g")
        self.assertEqual(redmi["connectionHint"], "Wi-Fi 5GHz")
        self.assertEqual(redmi["addresses"], ["192.168.31.142"])
        self.assertEqual(redmi["evidenceClass"], "active")

        mb = by_mac["10:22:33:44:55:04"]
        self.assertEqual(mb["hostname"], "macbook")
        self.assertEqual(mb["interface"], "wifi-5g")

        vivo = by_mac["10:22:33:44:55:05"]
        self.assertEqual(vivo["hostname"], "bbben-Vivobook-Slate-T3300KA")
        self.assertEqual(vivo["interface"], "wifi-5g")
        self.assertEqual(vivo["connectionHint"], "Wi-Fi 5GHz")

        unnamed = by_mac["00:a5:0a:00:55:06"]
        self.assertIsNone(unnamed["hostname"])
        self.assertEqual(unnamed["interface"], "wifi-5g")
        self.assertEqual(unnamed["addresses"], ["192.168.31.156"])

        guest = by_mac["10:22:33:44:55:07"]
        self.assertEqual(guest["interface"], "wifi-guest")
        self.assertEqual(guest["connectionHint"], "访客 Wi-Fi")
        self.assertEqual(guest["state"], "OFFLINE")
        self.assertEqual(guest["evidenceClass"], "unreachable")

    def test_cli_fixture_mode_and_password_file_symlink_rejected(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            dl_file = root / "devicelist.json"
            init_file = root / "init_info.json"
            out_file = root / "miwifi-router.json"
            dl_file.write_text(json.dumps(REAL_BE3600_DEVICELIST), encoding="utf-8")
            init_file.write_text(json.dumps(REAL_BE3600_INIT_INFO), encoding="utf-8")

            rc = miwifi_main([
                "--source", "miwifi-router",
                "--devicelist-fixture", str(dl_file),
                "--init-info-fixture", str(init_file),
                "--collected-at", "2027-01-02T13:30:00+00:00",
                "--out", str(out_file),
            ])
            self.assertEqual(rc, 0)
            payload = json.loads(out_file.read_text(encoding="utf-8"))
            parsed = parse_discovery_snapshot(payload)
            self.assertEqual(len(parsed["observations"]), 7)

            # Password file symlink rejection
            real_pw = root / "real.pw"
            real_pw.write_text("secret\n", encoding="utf-8")
            link_pw = root / "link.pw"
            os.symlink(real_pw, link_pw)
            with self.assertRaises(ValueError):
                _read_password_file(link_pw)
            self.assertEqual(_read_password_file(real_pw), "secret")


class TestFingerprintEngine(unittest.TestCase):
    def test_known_real_world_hostnames(self):
        cases = [
            (
                {"hostname": "Redmi-K70-Pro", "connection_hint": "wifi-5g"},
                {"group": "个人终端", "kind": "手机", "model": "Redmi K70 Pro", "osCandidate": "Android", "osIconHint": "android", "connection": "Wi-Fi 5GHz"},
            ),
            (
                {"hostname": "macbook", "connection_hint": "wifi-5g"},
                {"group": "个人终端", "kind": "笔记本", "osCandidate": "macOS", "osIconHint": "macos", "connection": "Wi-Fi 5GHz"},
            ),
            (
                {"hostname": "bbbendeMac-Mini", "connection_hint": "lan-wired"},
                {"group": "个人终端", "kind": "桌面主机", "model": "Mac mini", "osCandidate": "macOS", "osIconHint": "macos", "connection": "有线"},
            ),
            (
                {"hostname": "bbbendeMac-Mini", "model_hint": "Mac18,5", "connection_hint": "lan-wired"},
                {"group": "个人终端", "kind": "桌面主机", "model": "Mac mini M4", "osCandidate": "macOS", "osIconHint": "macos", "connection": "有线"},
            ),
            (
                {"hostname": "LAPTOP-78V1DCUH", "connection_hint": "lan-wired"},
                {"group": "个人终端", "kind": "笔记本", "osCandidate": "Windows", "osIconHint": "windows-11", "connection": "有线"},
            ),
            (
                {"hostname": "DESKTOP-AB12CD3"},
                {"group": "个人终端", "kind": "台式机", "osCandidate": "Windows", "osIconHint": "windows-11"},
            ),
            (
                {"hostname": "bbben-Vivobook-Slate-T3300KA", "connection_hint": "wifi-5g"},
                {"group": "个人终端", "kind": "笔记本", "model": "Vivobook Slate T3300KA", "connection": "Wi-Fi 5GHz"},
            ),
            (
                {"hostname": "iPhone"},
                {"group": "个人终端", "kind": "手机", "model": "iPhone", "osCandidate": "iOS", "osIconHint": "ios"},
            ),
            (
                {"hostname": "iPad-Air"},
                {"group": "个人终端", "kind": "平板", "model": "iPad Air", "osCandidate": "iPadOS", "osIconHint": "ios"},
            ),
            (
                {"hostname": "HomePod"},
                {"group": "智能设备", "kind": "智能音箱", "model": "HomePod"},
            ),
            (
                {"hostname": "ESP_A1B2C3", "connection_hint": "wifi-2.4g"},
                {"group": "智能设备", "kind": "物联网设备", "connection": "Wi-Fi 2.4GHz"},
            ),
            (
                {"hostname": "XiaoAi-Pro"},
                {"group": "智能设备", "kind": "智能音箱"},
            ),
            (
                {"hostname": "Tapo_P110"},
                {"group": "智能设备"},
            ),
            (
                {"hostname": "Xiaomi_1657"},
                {"group": "网络设备", "kind": "路由器"},
            ),
        ]
        for kwargs, expected in cases:
            with self.subTest(kwargs=kwargs):
                res = infer_device_fingerprint(**kwargs)
                for k, v in expected.items():
                    self.assertEqual(res.get(k), v, f"mismatch for {kwargs}: {res}")
                if "osIconHint" in res:
                    self.assertIn(res["osIconHint"], OS_ICON_WHITELIST)

    def test_empty_and_unknown_inputs(self):
        self.assertEqual(infer_device_fingerprint(), {})
        self.assertEqual(infer_device_fingerprint(hostname=None), {})
        self.assertEqual(infer_device_fingerprint(hostname="host-a-hint"), {})
        self.assertEqual(infer_device_fingerprint(hostname="00:A5:0A:00:55:06"), {})
        self.assertEqual(infer_device_fingerprint(hostname="random-box-99"), {})
        self.assertEqual(infer_device_fingerprint(hostname="unknown"), {})
        self.assertEqual(
            infer_device_fingerprint(hostname="00:A5:0A:00:55:06", connection_hint="wifi-5g"),
            {"connection": "Wi-Fi 5GHz"},
        )


class TestDiscoveryFingerprintIntegration(unittest.TestCase):
    def test_ingest_autopopulates_and_preserves_confirmed_os_and_revision(self):
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            dispatcher = _make_dispatcher(Path(tmp))
            st, _, _ = _api(dispatcher, "PUT", "/api/discovery/sources/miwifi-router", body={
                "sourceKind": "router_clients",
                "enabled": True,
                "allowedInterfaces": [],
                "visibilityScope": "BE3600 test",
                "completeness": "partial",
                "ttlSeconds": 180,
            })
            self.assertEqual(st, 200)

            snap = build_miwifi_discovery_snapshot(
                REAL_BE3600_DEVICELIST,
                init_info=REAL_BE3600_INIT_INFO,
                source="miwifi-router",
                ttl_seconds=180,
                collected_at=now_iso,
            )
            st, res, _ = _api(dispatcher, "POST", "/api/discovery/snapshots", body=snap)
            self.assertEqual(st, 200, res)
            assert dispatcher.store is not None
            devs_by_ip = {d["addresses"][0]: d for d in dispatcher.store.list_devices()}

            # Redmi-K70-Pro at .142 gets personal terminal fingerprint (overriding broad .100-.199 smart-device rule)
            redmi = devs_by_ip["192.168.31.142"]
            self.assertEqual(redmi["group"], "个人终端")
            self.assertEqual(redmi["kind"], "手机")
            self.assertEqual(redmi["model"], "Redmi K70 Pro")
            self.assertEqual(redmi["connection"], "Wi-Fi 5GHz")
            self.assertEqual(redmi["os"]["confidence"], "confirmed")
            self.assertEqual(redmi["os"]["id"], "android")
            self.assertEqual(redmi["os"]["name"], "Android")
            self.assertIsNone(redmi["os"].get("candidate"))
            self.assertEqual(redmi["os"]["source"], "名称指纹识别")
            self.assertEqual(redmi["revision"], 1)

            # Mac mini wired
            mini = devs_by_ip["192.168.31.202"]
            self.assertEqual(mini["group"], "个人终端")
            self.assertEqual(mini["kind"], "桌面主机")
            self.assertEqual(mini["model"], "Mac mini")
            self.assertEqual(mini["connection"], "有线")
            self.assertEqual(mini["os"]["confidence"], "confirmed")
            self.assertEqual(mini["os"]["id"], "macos")
            self.assertEqual(mini["os"]["name"], "macOS")
            self.assertIsNone(mini["os"].get("candidate"))
            self.assertEqual(mini["os"]["source"], "名称指纹识别")

            # LAPTOP-78V1DCUH wired
            laptop = devs_by_ip["192.168.31.201"]
            self.assertEqual(laptop["kind"], "笔记本")
            self.assertEqual(laptop["connection"], "有线")
            self.assertEqual(laptop["os"]["confidence"], "confirmed")
            self.assertEqual(laptop["os"]["id"], "windows-11")
            self.assertEqual(laptop["os"]["name"], "Windows")
            self.assertIsNone(laptop["os"].get("candidate"))
            self.assertEqual(laptop["os"]["source"], "名称指纹识别")

            # Vivobook Slate keeps OS unknown (could be Windows or Linux)
            vivo = devs_by_ip["192.168.31.205"]
            self.assertEqual(vivo["group"], "个人终端")
            self.assertEqual(vivo["kind"], "笔记本")
            self.assertEqual(vivo["model"], "Vivobook Slate T3300KA")
            self.assertEqual(vivo["connection"], "Wi-Fi 5GHz")
            self.assertEqual(vivo["os"]["confidence"], "unknown")

            # Unnamed device (MAC-only name) keeps OS unknown and fills connection
            unnamed = devs_by_ip["192.168.31.156"]
            self.assertEqual(unnamed["connection"], "Wi-Fi 5GHz")
            self.assertEqual(unnamed["os"]["confidence"], "unknown")
            self.assertTrue(unnamed["name"].startswith("未知终端"))

            # Pre-register a device with confirmed OS and bind its MAC -> later hostname update MUST NOT overwrite OS or bump revision
            st, created, _ = _api(dispatcher, "POST", "/api/devices", body={
                "id": "dev-confirmed-win",
                "name": "主力工作机",
                "group": "个人终端",
                "kind": "台式机",
                "addresses": ["192.168.31.210"],
                "os": {"id": "windows-11", "name": "Windows 11", "version": "24H2", "confidence": "confirmed"},
            })
            self.assertEqual(st, 201, created)
            st, bound, _ = _api(dispatcher, "POST", "/api/devices/dev-confirmed-win/bind-mac", body={
                "mac": "10:22:33:44:55:10",
            })
            self.assertEqual(st, 200, bound)
            rev_before = dispatcher.store.get_device_detail("dev-confirmed-win")["device"]["revision"]

            # Ensure strictly newer collected_at than previous snapshot (avoid same-second duplicate/stale ignore)
            snap2_ts = (datetime.now(UTC).replace(microsecond=0)).isoformat()
            if snap2_ts == now_iso:
                from datetime import timedelta
                snap2_ts = (datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=5)).isoformat()
            snap2 = {
                "schemaVersion": 1,
                "source": "miwifi-router",
                "sourceKind": "router_clients",
                "completeness": "partial",
                "collectedAt": snap2_ts,
                "ttlSeconds": 180,
                "observations": [
                    {
                        "mac": "10:22:33:44:55:10",
                        "ip": "192.168.31.210",
                        "hostname": "LAPTOP-NEWSAMPLE",
                        "interface": "lan-wired",
                        "connectionHint": "有线",
                        "state": "ONLINE",
                        "evidenceClass": "active",
                        "seenAt": snap2_ts,
                    },
                    {
                        # Previously unnamed device now reports hostname iPhone -> fills missing fields without bumping revision!
                        "mac": "00:a5:0a:00:55:06",
                        "ip": "192.168.31.156",
                        "hostname": "iPhone",
                        "interface": "wifi-5g",
                        "connectionHint": "Wi-Fi 5GHz",
                        "state": "ONLINE",
                        "evidenceClass": "active",
                        "seenAt": snap2_ts,
                    },
                ],
            }
            st, r2, _ = _api(dispatcher, "POST", "/api/discovery/snapshots", body=snap2)
            self.assertEqual(st, 200, r2)

            win_after = dispatcher.store.get_device_detail("dev-confirmed-win")["device"]
            self.assertEqual(win_after["os"]["confidence"], "confirmed")
            self.assertEqual(win_after["os"]["name"], "Windows 11")
            self.assertEqual(win_after["os"]["version"], "24H2")
            self.assertEqual(win_after["kind"], "台式机")
            self.assertEqual(win_after["connection"], "有线")
            self.assertEqual(win_after["revision"], rev_before)

            iphone_after = dispatcher.store.get_device_detail(unnamed["id"])["device"]
            self.assertEqual(iphone_after["group"], "个人终端")
            self.assertEqual(iphone_after["kind"], "手机")
            self.assertEqual(iphone_after["model"], "iPhone")
            self.assertEqual(iphone_after["os"]["confidence"], "confirmed")
            self.assertEqual(iphone_after["os"]["id"], "ios")
            self.assertEqual(iphone_after["os"]["name"], "iOS")
            self.assertIsNone(iphone_after["os"].get("candidate"))
            self.assertEqual(iphone_after["os"]["source"], "名称指纹识别")
            self.assertEqual(iphone_after["revision"], 1)


if __name__ == "__main__":
    unittest.main()
