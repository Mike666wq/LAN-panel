"""v0.5.0 后端单元测试：持久化会话 Cookie、Schema v5 设备采集令牌与静态采集脚本服务。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest

from lan.auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_cookie_value,
    extract_cookie_value,
    verify_session_cookie,
)
from lan.device_tokens import (
    DEVICE_TOKEN_PREFIX,
    generate_device_token,
    hash_device_token,
    verify_device_token_hash,
)
from lan.reports import parse_host_report
from lan.schema import SCHEMA_VERSION
from lan.server import ALLOWED_SCRIPTS, Server
from lan.store import (
    InventoryStore,
    SCHEMA_V1,
    ensure_device_merges_schema,
)
from lan.discovery_store import ensure_discovery_schema
from lan.network_relations_store import (
    ensure_network_relations_schema,
    ensure_network_relations_v4_columns,
)

ADMIN_TOKEN = "v05-admin-secret-token-0123456789abcdef"
ALT_ADMIN_TOKEN = "v05-rotated-admin-token-fedcba9876543210"
REPO_ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def serving(*, data_dir: Path | None = None, admin_token: str | None = ADMIN_TOKEN, demo: bool = False):
    with Server(0, demo=demo, data_dir=data_dir, admin_token=admin_token) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            thread.join()


def req(addr, method: str, target: str, *, headers=None, body=None):
    hdrs = dict(headers or {})
    raw_body = body
    if isinstance(body, (dict, list)):
        raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    conn = HTTPConnection(*addr, timeout=5)
    try:
        conn.request(method, target, body=raw_body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


def req_json(addr, method: str, target: str, *, headers=None, body=None):
    status, resp_headers, raw = req(addr, method, target, headers=headers, body=body)
    return status, resp_headers, json.loads(raw.decode("utf-8"))


def _cookie_pair(set_cookie_header: str) -> str:
    return set_cookie_header.split(";", 1)[0].strip()


class SessionAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def test_hmac_session_cookie_format_expiry_and_rotation(self):
        now = 1_700_000_000
        val, expires_at = create_session_cookie_value(ADMIN_TOKEN, ttl_seconds=3600, now=now)
        self.assertTrue(val.startswith(f"v1.{now + 3600}."))
        self.assertTrue(expires_at.endswith("Z"))
        self.assertTrue(verify_session_cookie(val, ADMIN_TOKEN, now=now + 3599))
        # Expired
        self.assertFalse(verify_session_cookie(val, ADMIN_TOKEN, now=now + 3600))
        # Rotated token invalidates immediately
        self.assertFalse(verify_session_cookie(val, ALT_ADMIN_TOKEN, now=now + 10))
        # Tampered value / wrong version / uppercase hex rejected
        self.assertFalse(verify_session_cookie(val.replace("v1.", "v2."), ADMIN_TOKEN, now=now))
        self.assertFalse(verify_session_cookie(val[:-1] + ("0" if val[-1] != "0" else "1"), ADMIN_TOKEN, now=now))
        self.assertFalse(verify_session_cookie(val.upper(), ADMIN_TOKEN, now=now))
        self.assertFalse(verify_session_cookie("bad-format", ADMIN_TOKEN, now=now))
        # Duplicate conflicting cookie rejected
        self.assertIsNone(extract_cookie_value(
            {"cookie": f"{SESSION_COOKIE_NAME}=a; {SESSION_COOKIE_NAME}=b"},
            SESSION_COOKIE_NAME,
        ))
        self.assertEqual(
            extract_cookie_value(
                {"cookie": f"other=1; {SESSION_COOKIE_NAME}={val}; foo=bar"},
                SESSION_COOKIE_NAME,
            ),
            val,
        )

    def test_session_lifecycle_cookie_auth_csrf_and_rotation(self):
        with serving(data_dir=self.data_dir, admin_token=ADMIN_TOKEN) as addr:
            host = f"{addr[0]}:{addr[1]}"
            same_origin = {"Host": host, "Origin": f"http://{host}", "Sec-Fetch-Site": "same-origin"}

            # Unauthenticated fails
            st, _, _ = req_json(addr, "GET", "/api/overview")
            self.assertEqual(st, 401)

            # Invalid token -> 401, no cookie set
            st, hdrs, data = req_json(
                addr, "POST", "/api/auth/session",
                headers=same_origin, body={"token": "wrong-token-value"},
            )
            self.assertEqual(st, 401)
            self.assertNotIn("set-cookie", hdrs)
            self.assertEqual(data["code"], "unauthorized")

            # Cross-origin login rejected -> 403
            st, hdrs, _ = req_json(
                addr, "POST", "/api/auth/session",
                headers={"Host": host, "Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
                body={"token": ADMIN_TOKEN},
            )
            self.assertEqual(st, 403)
            self.assertNotIn("set-cookie", hdrs)

            # Missing/non-string token -> 422
            st, _, _ = req_json(addr, "POST", "/api/auth/session", headers=same_origin, body={})
            self.assertEqual(st, 422)

            # Valid login sets HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000 cookie
            st, hdrs, data = req_json(
                addr, "POST", "/api/auth/session",
                headers=same_origin, body={"token": ADMIN_TOKEN},
            )
            self.assertEqual(st, 200)
            self.assertTrue(data["ok"])
            self.assertTrue(data["authenticated"])
            self.assertIn("expiresAt", data)
            set_cookie = hdrs["set-cookie"]
            self.assertIn(f"{SESSION_COOKIE_NAME}=v1.", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=Strict", set_cookie)
            self.assertIn("Path=/", set_cookie)
            self.assertIn(f"Max-Age={SESSION_TTL_SECONDS}", set_cookie)
            self.assertNotIn("Secure", set_cookie)  # plain HTTP

            cookie_hdr = {"Cookie": _cookie_pair(set_cookie)}

            # GET /api/overview works using Cookie ONLY (no Authorization header)
            st, _, ov = req_json(addr, "GET", "/api/overview", headers=cookie_hdr)
            self.assertEqual(st, 200)
            self.assertEqual(ov["mode"], "live")
            self.assertTrue(ov["capabilities"]["inventoryWrite"])

            # Write endpoint works using Cookie + same-origin
            st, _, created = req_json(
                addr, "POST", "/api/devices",
                headers={**cookie_hdr, **same_origin},
                body={"id": "mac-mini", "name": "Mac mini"},
            )
            self.assertEqual(st, 201)
            self.assertEqual(created["device"]["id"], "mac-mini")

            # Cross-origin write WITH valid Cookie MUST be blocked (CSRF protection)
            st, _, _ = req_json(
                addr, "POST", "/api/devices",
                headers={**cookie_hdr, "Host": host, "Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
                body={"id": "csrf-dev", "name": "CSRF"},
            )
            self.assertEqual(st, 403)

            # Explicit invalid Bearer does NOT silently fall back to valid Cookie
            st, _, _ = req_json(
                addr, "GET", "/api/overview",
                headers={**cookie_hdr, "Authorization": "Bearer totally-wrong-token"},
            )
            self.assertEqual(st, 401)

            # Cross-origin logout rejected
            st, _, _ = req_json(
                addr, "DELETE", "/api/auth/session",
                headers={**cookie_hdr, "Host": host, "Origin": "https://evil.example"},
            )
            self.assertEqual(st, 403)

            # Logout clears cookie
            st, hdrs, data = req_json(
                addr, "DELETE", "/api/auth/session",
                headers={**cookie_hdr, **same_origin},
            )
            self.assertEqual(st, 200)
            self.assertEqual(data, {"ok": True, "authenticated": False})
            cleared = hdrs["set-cookie"]
            self.assertIn(f"{SESSION_COOKIE_NAME}=;", cleared)
            self.assertIn("HttpOnly", cleared)
            self.assertIn("SameSite=Strict", cleared)
            self.assertIn("Path=/", cleared)
            self.assertIn("Max-Age=0", cleared)

            # Bearer auth still works 100%
            st, _, ov_b = req_json(
                addr, "GET", "/api/overview",
                headers={"Authorization": f"Bearer {ADMIN_TOKEN}"},
            )
            self.assertEqual(st, 200)
            self.assertEqual([d["id"] for d in ov_b["devices"]], ["mac-mini"])

            # Keep cookie value to verify rotation invalidation after restart
            saved_cookie = cookie_hdr

        # Restart with rotated LAN_ADMIN_TOKEN: old cookie must immediately fail with 401
        with serving(data_dir=self.data_dir, admin_token=ALT_ADMIN_TOKEN) as addr:
            st, _, _ = req_json(addr, "GET", "/api/overview", headers=saved_cookie)
            self.assertEqual(st, 401)

    def test_session_endpoint_demo_and_unconfigured(self):
        with serving(demo=True, admin_token=None) as addr:
            st, _, _ = req_json(addr, "POST", "/api/auth/session", body={"token": ADMIN_TOKEN})
            self.assertEqual(st, 403)
        with serving(demo=False, data_dir=self.data_dir, admin_token=None) as addr:
            st, _, _ = req_json(addr, "POST", "/api/auth/session", body={"token": ADMIN_TOKEN})
            self.assertEqual(st, 403)


class DeviceTokenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def test_token_generation_and_hash_verification(self):
        t1 = generate_device_token()
        t2 = generate_device_token()
        self.assertTrue(t1.startswith(DEVICE_TOKEN_PREFIX))
        self.assertNotEqual(t1, t2)
        h1 = hash_device_token(t1)
        self.assertEqual(len(h1), 64)
        self.assertNotIn(t1, h1)
        self.assertTrue(verify_device_token_hash(t1, h1))
        self.assertFalse(verify_device_token_hash(t2, h1))

    def test_schema_v4_to_v5_migration_is_idempotent(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        db_path = self.data_dir / "lan.db"
        now = datetime.now(UTC).isoformat(timespec="seconds")
        conn = sqlite3.connect(str(db_path))
        try:
            for statement in SCHEMA_V1.split(";"):
                if statement.strip():
                    conn.execute(statement)
            ensure_discovery_schema(conn)
            ensure_network_relations_schema(conn)
            ensure_network_relations_v4_columns(conn)
            ensure_device_merges_schema(conn)
            conn.execute(
                "INSERT INTO schema_migrations(version, applied_at, note) VALUES (4, ?, 'v4')",
                (now,),
            )
            conn.execute(
                """
                INSERT INTO devices(
                    id, revision, name, device_group, state, inventory,
                    services_collected, aliases_json, addresses_json, os_json, created_at, updated_at
                ) VALUES ('dev-v4', 2, 'Legacy v4 Host', '服务主机', 'online', 'uncollected', 0, '[]', '[]', '{}', ?, ?)
                """,
                (now, now),
            )
            conn.execute("PRAGMA user_version = 4")
            conn.commit()
        finally:
            conn.close()

        self.assertEqual(SCHEMA_VERSION, 5)
        store = InventoryStore(self.data_dir)
        self.assertEqual(store.schema_version(), 5)
        # Re-open idempotent
        store2 = InventoryStore(self.data_dir)
        self.assertEqual(store2.schema_version(), 5)
        self.assertEqual(store2.get_device_detail("dev-v4")["device"]["revision"], 2)

        c2 = sqlite3.connect(str(db_path))
        try:
            tables = {r[0] for r in c2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertIn("device_tokens", tables)
            versions = {r[0] for r in c2.execute("SELECT version FROM schema_migrations").fetchall()}
            self.assertIn(4, versions)
            self.assertIn(5, versions)
        finally:
            c2.close()

    def test_device_token_crud_scope_and_revocation(self):
        admin_hdr = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
        now_iso = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        with serving(data_dir=self.data_dir, admin_token=ADMIN_TOKEN) as addr:
            # Create two devices
            st, _, d1 = req_json(
                addr, "POST", "/api/devices", headers=admin_hdr,
                body={"id": "mac-mini", "name": "Mac mini"},
            )
            self.assertEqual(st, 201)
            st, _, d2 = req_json(
                addr, "POST", "/api/devices", headers=admin_hdr,
                body={"id": "win-pc", "name": "Win PC"},
            )
            self.assertEqual(st, 201)

            # Create token for mac-mini
            st, _, created = req_json(
                addr, "POST", "/api/devices/mac-mini/tokens", headers=admin_hdr,
                body={"label": "Mac mini 采集"},
            )
            self.assertEqual(st, 201)
            self.assertTrue(created["ok"])
            plaintext = created["token"]
            rec = created["record"]
            self.assertTrue(plaintext.startswith(DEVICE_TOKEN_PREFIX))
            self.assertEqual(rec["deviceId"], "mac-mini")
            self.assertEqual(rec["label"], "Mac mini 采集")
            self.assertEqual(rec["scope"], "report")
            self.assertIsNone(rec["lastUsedAt"])
            self.assertIsNone(rec["revokedAt"])
            self.assertNotIn("token_hash", rec)
            self.assertNotIn("tokenHash", rec)

            # DB stores ONLY SHA-256 hash, never plaintext
            conn = sqlite3.connect(str(self.data_dir / "lan.db"))
            try:
                stored_hash = conn.execute(
                    "SELECT token_hash FROM device_tokens WHERE id = ?", (rec["id"],)
                ).fetchone()[0]
                self.assertEqual(stored_hash, hash_device_token(plaintext))
                self.assertNotEqual(stored_hash, plaintext)
            finally:
                conn.close()

            # Listing never returns plaintext or hash
            st, _, listed = req_json(addr, "GET", "/api/devices/mac-mini/tokens", headers=admin_hdr)
            self.assertEqual(st, 200)
            self.assertEqual(len(listed["tokens"]), 1)
            listed_json = json.dumps(listed)
            self.assertNotIn(plaintext, listed_json)
            self.assertNotIn(stored_hash, listed_json)

            dev_hdr = {"Authorization": f"Bearer {plaintext}"}

            # Scoped token CANNOT read admin endpoints -> 403
            for target in (
                "/api/overview",
                "/api/devices",
                "/api/devices/mac-mini",
                "/api/devices/mac-mini/reports",
                "/api/devices/mac-mini/tokens",
            ):
                with self.subTest(target=target):
                    st, _, err = req_json(addr, "GET", target, headers=dev_hdr)
                    self.assertEqual(st, 403)
                    self.assertEqual(err["code"], "insufficient_scope")

            # Scoped token CANNOT mint another token -> 403
            st, _, _ = req_json(
                addr, "POST", "/api/devices/mac-mini/tokens", headers=dev_hdr,
                body={"label": "escalation"},
            )
            self.assertEqual(st, 403)

            # Scoped token CANNOT exchange for admin session cookie -> 401
            st, _, _ = req_json(
                addr, "POST", "/api/auth/session", body={"token": plaintext},
            )
            self.assertEqual(st, 401)

            # Scoped token CANNOT report to another device -> 403
            report_payload = {
                "revision": d2["device"]["revision"],
                "provenance": "collected",
                "source": "report-macos.sh",
                "reportedAt": now_iso,
                "report": {
                    "platform": "macos",
                    "hostname": "mac-mini.local",
                    "hardwareModel": "Mac16,10",
                    "addresses": [{"address": "192.168.31.11", "kind": "ipv4", "interface": "en0"}],
                    "os": {
                        "productName": "macOS",
                        "productVersion": "15.2",
                        "buildVersion": "24C101",
                        "kernel": "24.2.0",
                        "cpuArch": "arm64",
                        "processArch": "arm64",
                    },
                },
            }
            st, _, err = req_json(addr, "POST", "/api/devices/win-pc/reports", headers=dev_hdr, body=report_payload)
            self.assertEqual(st, 403)
            self.assertEqual(err["code"], "device_token_scope_mismatch")

            # Scoped token SUCCEEDS on its own device report and updates lastUsedAt
            report_payload["revision"] = d1["device"]["revision"]
            st, _, imp = req_json(addr, "POST", "/api/devices/mac-mini/reports", headers=dev_hdr, body=report_payload)
            self.assertEqual(st, 200)
            self.assertTrue(imp["applied"])
            self.assertEqual(imp["device"]["os"]["id"], "macos")
            self.assertEqual(imp["device"]["os"]["version"], "15.2")

            st, _, listed2 = req_json(addr, "GET", "/api/devices/mac-mini/tokens", headers=admin_hdr)
            self.assertEqual(st, 200)
            self.assertIsNotNone(listed2["tokens"][0]["lastUsedAt"])

            # Admin session cookie can also manage tokens
            st, login_hdrs, _ = req_json(addr, "POST", "/api/auth/session", body={"token": ADMIN_TOKEN})
            self.assertEqual(st, 200)
            cookie_hdr = {"Cookie": _cookie_pair(login_hdrs["set-cookie"])}
            st, _, revoked = req_json(
                addr, "DELETE", f"/api/devices/mac-mini/tokens/{rec['id']}", headers=cookie_hdr,
            )
            self.assertEqual(st, 200)
            self.assertTrue(revoked["ok"])
            self.assertTrue(revoked["revoked"])

            # Revoked token immediately rejected with 401
            report_payload["revision"] = imp["device"]["revision"]
            st, _, _ = req_json(addr, "POST", "/api/devices/mac-mini/reports", headers=dev_hdr, body=report_payload)
            self.assertEqual(st, 401)
            st, _, _ = req_json(addr, "GET", "/api/overview", headers=dev_hdr)
            self.assertEqual(st, 401)


class ScriptsEndpointTests(unittest.TestCase):
    def test_allowlisted_scripts_served_and_traversal_blocked(self):
        with serving(demo=True) as addr:
            for name in sorted(ALLOWED_SCRIPTS):
                with self.subTest(script=name):
                    st, hdrs, body = req(addr, "GET", f"/scripts/{name}")
                    self.assertEqual(st, 200)
                    self.assertEqual(hdrs["content-type"], "text/plain; charset=utf-8")
                    self.assertEqual(hdrs["x-content-type-options"], "nosniff")
                    expected = (REPO_ROOT / "scripts" / name).read_bytes()
                    self.assertEqual(body, expected)
                    # Ensure zero embedded secrets or token-in-URL patterns
                    text = body.decode("utf-8")
                    self.assertNotIn("?token=", text)
                    self.assertNotIn("--token ", text)

            # Path traversal, encoding bypass, and non-allowlisted names -> 404
            for bad in (
                "/scripts/../lan/api.py",
                "/scripts/%2e%2e/lan/api.py",
                "/scripts/..%2flan/api.py",
                "/scripts/..%5clan/api.py",
                "/scripts/unknown.sh",
                "/scripts/Report-macOS.sh",
                "/scripts/",
                "/scripts/report-macos.sh/extra",
            ):
                with self.subTest(bad=bad):
                    st, _, _ = req(addr, "GET", bad)
                    self.assertEqual(st, 404)

            # Write methods rejected -> 405
            for method in ("POST", "PUT", "DELETE"):
                st, _, _ = req(addr, method, "/scripts/report-macos.sh")
                self.assertEqual(st, 405)

    def test_macos_script_dry_run_produces_valid_report(self):
        script = REPO_ROOT / "scripts" / "report-macos.sh"
        proc = subprocess.run(
            ["bash", str(script), "--panel", "http://192.168.31.60:8765", "--device", "mac-mini", "--dry-run"],
            capture_output=True, text=True, timeout=15, check=False,
        )
        if proc.returncode != 0:
            self.fail(f"report-macos.sh --dry-run failed: {proc.stderr}")
        payload = json.loads(proc.stdout)
        parsed = parse_host_report(payload)
        self.assertEqual(parsed["platform"], "macos")
        self.assertEqual(parsed["source"], "report-macos.sh")
        self.assertEqual(parsed["provenance"], "collected")
        self.assertEqual(parsed["os"]["id"], "macos")

    def test_linux_script_dry_run_syntax_and_no_secret_leak(self):
        script = REPO_ROOT / "scripts" / "report-linux.sh"
        env = dict(os.environ)
        env["LAN_DEVICE_TOKEN"] = "lan_dev_secret_should_never_appear_in_output"
        proc = subprocess.run(
            ["sh", str(script), "--panel", "http://192.168.31.60:8765", "--device", "linux-box", "--dry-run"],
            capture_output=True, text=True, timeout=15, check=False, env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("lan_dev_secret_should_never_appear_in_output", proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        parsed = parse_host_report(payload)
        self.assertEqual(parsed["platform"], "linux")
        self.assertEqual(parsed["source"], "report-linux.sh")

    def test_collector_end_to_end_retries_on_409_with_scoped_token(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data_dir = Path(tmp.name) / "data"
        admin_hdr = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
        with serving(data_dir=data_dir, admin_token=ADMIN_TOKEN) as addr:
            # Bump device revision to 2 so default revision=1 hits 409 and retries automatically
            st, _, dev = req_json(
                addr, "POST", "/api/devices", headers=admin_hdr,
                body={"id": "my-mac", "name": "My Mac"},
            )
            self.assertEqual(st, 201)
            st, _, _ = req_json(
                addr, "PUT", "/api/devices/my-mac", headers=admin_hdr,
                body={"revision": dev["device"]["revision"], "notes": "bump"},
            )
            self.assertEqual(st, 200)
            st, _, tok = req_json(
                addr, "POST", "/api/devices/my-mac/tokens", headers=admin_hdr,
                body={"label": "e2e"},
            )
            self.assertEqual(st, 201)
            token_file = Path(tmp.name) / "tok"
            token_file.write_text(tok["token"], encoding="utf-8")
            os.chmod(token_file, 0o600)

            script = REPO_ROOT / "scripts" / "report-macos.sh"
            proc = subprocess.run(
                [
                    "bash", str(script),
                    "--panel", f"http://{addr[0]}:{addr[1]}",
                    "--device", "my-mac",
                    "--token-file", str(token_file),
                ],
                capture_output=True, text=True, timeout=15, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn(tok["token"], proc.stdout + proc.stderr)

            st, _, detail = req_json(addr, "GET", "/api/devices/my-mac", headers=admin_hdr)
            self.assertEqual(st, 200)
            self.assertEqual(len(detail["reports"]), 1)
            self.assertEqual(detail["device"]["os"]["id"], "macos")


if __name__ == "__main__":
    unittest.main()
