"""独立 SSH 绑定存储与业务服务模块集成测试（使用临时 SQLite 与 mock / 隔离回环 SSH）。"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from lan.linux_ssh import (
    CollectLimits,
    ConcurrencyLimiter,
    ProbeOutput,
    SSHCollectError,
    SSHCollectRequest,
)
from lan.ssh_binding import get_ssh_binding
from lan.ssh_service import (
    DOCKER_REPORT_SOURCE,
    HOST_REPORT_SOURCE,
    SSHServiceConfig,
    SSHServiceManager,
    dispatch_ssh_route,
    match_ssh_route,
    verify_ssh_secure_transport,
)
from lan.store import InventoryStore
from tests.test_linux_ssh import _sample_output

try:
    import asyncssh  # type: ignore[import-not-found]
    HAS_ASYNCSSH = True
except Exception:
    asyncssh = None
    HAS_ASYNCSSH = False

TEST_FP = "SHA256:" + ("A" * 43)
ALT_FP = "SHA256:" + ("B" * 43)


class SyncFakeTransport:
    def __init__(
        self,
        stdout: str,
        *,
        fp: str = TEST_FP,
        key_type: str = "ssh-ed25519",
        exc: Exception | None = None,
        on_enter: threading.Event | None = None,
        release: threading.Event | None = None,
    ):
        self.stdout = stdout
        self.fp = fp
        self.key_type = key_type
        self.exc = exc
        self.on_enter = on_enter
        self.release = release
        self.calls = 0

    async def execute_probe(self, request: SSHCollectRequest, command: str) -> ProbeOutput:
        self.calls += 1
        if self.on_enter is not None:
            self.on_enter.set()
        if self.release is not None:
            await asyncio.get_running_loop().run_in_executor(None, self.release.wait, 5.0)
        if self.exc is not None:
            raise self.exc
        return ProbeOutput(
            stdout=self.stdout,
            host_key_fingerprint=self.fp,
            host_key_type=self.key_type,
            exit_status=0,
            elapsed_ms=8,
        )


def _create_linux_device(store: InventoryStore, device_id: str = "dev-linux-01",
                         addresses=("192.168.10.20", "10.0.0.20"), os_obj=None, services=None):
    payload = {
        "id": device_id,
        "name": f"主机 {device_id}",
        "group": "服务主机",
        "addresses": list(addresses),
    }
    if os_obj is not None:
        payload["os"] = os_obj
    if services is not None:
        payload["services"] = services
    return store.create_device(payload)["device"]


class SSHServiceTests(unittest.TestCase):
    def _make_mgr(self, *, enabled=True, transport=None, limiter=None, allow_loopback=False, clock_val="2027-01-01T12:00:05+00:00"):
        return SSHServiceManager(
            config=SSHServiceConfig(
                enabled=enabled,
                require_secure_transport=True,
                include_containers_default=False,
                allow_loopback_for_test=allow_loopback,
            ),
            limiter=limiter or ConcurrencyLimiter(max_global=4, max_per_device=1),
            transport=transport,
            clock=lambda: clock_val,
        )

    def test_disabled_by_default_and_transport_security_and_route_matching(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            _create_linux_device(store, os_obj={"id": "debian", "name": "Debian 12"})
            mgr_off = self._make_mgr(enabled=False)

            route, dev_id, methods = match_ssh_route("/api/devices/dev-linux-01/ssh-binding")
            self.assertEqual((route, dev_id, methods), ("ssh_binding", "dev-linux-01", ("GET", "PUT", "DELETE")))
            route2, dev_id2, methods2 = match_ssh_route("/api/devices/dev-linux-01/collect/linux-ssh")
            self.assertEqual((route2, dev_id2, methods2), ("ssh_collect", "dev-linux-01", ("POST",)))

            st, body = dispatch_ssh_route(
                mgr_off, store, route="ssh_binding", raw_device_id="dev-linux-01",
                method="PUT", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"host": "192.168.10.20", "port": 22, "username": "ro",
                             "expectedFingerprint": TEST_FP, "fingerprintVerified": True},
            )
            self.assertEqual(st, 403)
            self.assertEqual(body["code"], "ssh_collect_disabled")

            # Transport security refuses spoofed Host/Origin/X-Forwarded-*/Forwarded from non-private peer
            # and refuses non-private hostnames from private LAN peer
            for bad_ip, hdrs, trusted in [
                ("192.0.2.50", {"host": "127.0.0.1:8080", "x-forwarded-for": "127.0.0.1", "x-forwarded-proto": "https", "forwarded": "proto=https"}, False),
                ("203.0.113.50", {"host": "192.168.31.60:8765", "origin": "https://lan.example", "x-forwarded-for": "172.18.0.1"}, True),
                ("100.64.0.1", {"host": "127.0.0.1:8080", "x-forwarded-proto": "https"}, True),
                ("169.254.169.254", {"host": "127.0.0.1:8080"}, False),
                ("::ffff:192.0.2.10", {"host": "127.0.0.1:8080", "x-forwarded-proto": "https"}, True),
                ("192.168.31.20", {"host": "evil.example:8765", "x-forwarded-proto": "https", "forwarded": "proto=https", "x-forwarded-host": "192.168.31.60"}, False),
                ("172.18.0.1", {"host": "lan.example:8080", "origin": "https://lan.example"}, True),
                ("192.168.31.20", {"host": "lan.example:8080", "origin": "https://lan.example"}, True),
                ("172.18.0.1", {"host": "lan.example:8080", "origin": "https://evil.example"}, True),
                ("172.18.0.1", {"host": "lan.example:8080", "origin": "http://lan.example"}, True),
                ("127.0.0.1", {"host": "lan.example:8080", "origin": "https://lan.example"}, False),
                (None, {"host": "127.0.0.1:8080"}, False),
            ]:
                with self.subTest(bad_ip=bad_ip, trusted=trusted, hdrs=hdrs):
                    with self.assertRaises(SSHCollectError) as ctx:
                        verify_ssh_secure_transport(
                            hdrs, scheme="http", client_ip=bad_ip,
                            allowed_origins=(("https", "lan.example", 443),),
                            trusted_proxy_https=trusted,
                        )
                    self.assertEqual(ctx.exception.code, "insecure_transport")

            # Malformed Host headers rejected stably
            for bad_host in ("user@127.0.0.1:8080", "127.0.0.1:8080/path", "[::1", "127.0.0.1:notaport"):
                with self.subTest(bad_host=bad_host):
                    with self.assertRaises(SSHCollectError) as ctx:
                        verify_ssh_secure_transport(
                            {"host": bad_host}, scheme="http", client_ip="127.0.0.1",
                        )
                    self.assertEqual(ctx.exception.code, "invalid_host_header")

            # Real loopback, private LAN, and Docker bridge peers with loopback/private LAN IP Host are allowed
            for ok_ip, ok_host in [
                ("127.0.0.1", "127.0.0.1:8080"),
                ("172.18.0.1", "127.0.0.1:8765"),
                ("172.18.0.1", "192.168.31.60:8765"),
                ("::ffff:172.18.0.1", "192.168.31.60:8765"),
                ("192.168.31.20", "192.168.31.60:8765"),
                ("10.0.0.5", "[fd00::60]:8765"),
            ]:
                with self.subTest(ok_ip=ok_ip, ok_host=ok_host):
                    verify_ssh_secure_transport({"host": ok_host}, scheme="http", client_ip=ok_ip)

            # Legacy trusted_proxy_https=True remains strictly restricted to real TCP loopback peers
            verify_ssh_secure_transport(
                {"host": "panel.internal:8080", "origin": "https://lan.example"},
                scheme="http", client_ip="127.0.0.1",
                allowed_origins=(("https", "lan.example", 443),),
                trusted_proxy_https=True,
            )

            # Query credentials rejected
            mgr_on = self._make_mgr(enabled=True)
            for bad_q in ("password=123", "private_key=abc", "token=xyz"):
                st_q, body_q = dispatch_ssh_route(
                    mgr_on, store, route="ssh_collect", raw_device_id="dev-linux-01",
                    method="POST", query=bad_q, headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                )
                self.assertEqual(st_q, 400)
                self.assertEqual(body_q["code"], "credential_in_url")

    def test_binding_single_db_cascade_delete_validation_and_ip_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            dev = _create_linux_device(store, "dev-linux-01", addresses=("192.168.10.20",))
            _create_linux_device(store, "dev-win-01", addresses=("192.168.10.30",),
                                 os_obj={"id": "windows-11", "name": "Windows 11"})
            _create_linux_device(store, "dev-reuse-01", addresses=("192.168.10.40",))
            _create_linux_device(store, "dev-reuse-02", addresses=("192.168.10.40",))

            mgr = self._make_mgr(enabled=True)
            # Only lan.db exists (no extra database file)
            self.assertEqual([p.name for p in Path(tmp).glob("*.db")], ["lan.db"])

            # Non-Linux rejected
            st_win, b_win = dispatch_ssh_route(
                mgr, store, route="ssh_binding", raw_device_id="dev-win-01",
                method="PUT", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"host": "192.168.10.30", "port": 22, "username": "ro",
                             "expectedFingerprint": TEST_FP, "fingerprintVerified": True},
            )
            self.assertEqual(st_win, 422)
            self.assertEqual(b_win["code"], "unsupported_os")

            # Unknown OS requires explicit linuxVerified
            st_unk, b_unk = dispatch_ssh_route(
                mgr, store, route="ssh_binding", raw_device_id="dev-linux-01",
                method="PUT", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"host": "192.168.10.20", "port": 22, "username": "ro",
                             "expectedFingerprint": TEST_FP, "fingerprintVerified": True, "linuxVerified": False},
            )
            self.assertEqual(st_unk, 422)
            self.assertEqual(b_unk["code"], "linux_verification_required")

            # Reject secret fields in binding
            st_sec, b_sec = dispatch_ssh_route(
                mgr, store, route="ssh_binding", raw_device_id="dev-linux-01",
                method="PUT", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"host": "192.168.10.20", "port": 22, "username": "ro",
                             "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                             "linuxVerified": True, "password": "must-not-be-accepted"},
            )
            self.assertEqual(st_sec, 422)
            self.assertEqual(b_sec["code"], "forbidden_field")

            # Reject IP reused by another device
            st_reuse, b_reuse = dispatch_ssh_route(
                mgr, store, route="ssh_binding", raw_device_id="dev-reuse-01",
                method="PUT", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"host": "192.168.10.40", "port": 22, "username": "ro",
                             "expectedFingerprint": TEST_FP, "fingerprintVerified": True, "linuxVerified": True},
            )
            self.assertEqual(st_reuse, 409)
            self.assertEqual(b_reuse["code"], "address_reuse_conflict")

            # Valid bind succeeds
            st_ok, b_ok = dispatch_ssh_route(
                mgr, store, route="ssh_binding", raw_device_id="dev-linux-01",
                method="PUT", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"revision": dev["revision"], "host": "192.168.10.20", "port": 22,
                             "username": "ro_user", "expectedFingerprint": TEST_FP,
                             "expectedHostKeyType": "ssh-ed25519", "fingerprintVerified": True, "linuxVerified": True},
            )
            self.assertEqual(st_ok, 200)
            self.assertEqual(b_ok["binding"]["bindingVersion"], 1)
            self.assertEqual(b_ok["binding"]["status"], "active")

            # Deleting device cascades and deletes ssh_bindings row automatically
            store.delete_device("dev-linux-01", dev["revision"])
            conn = sqlite3.connect(str(Path(tmp) / "lan.db"))
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM ssh_bindings WHERE device_id='dev-linux-01'").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(cnt, 0)

    def test_server_authority_blocks_client_overrides_and_layer1_rev_bump_no_409(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            dev = _create_linux_device(
                store, "dev-linux-01",
                addresses=("192.168.10.20", "10.0.0.20"),
                os_obj={"id": "debian", "name": "Debian GNU/Linux 12"},
                services=[{"id": "svc-manual-ha", "name": "Home Assistant", "environment": "容器", "state": "running", "confirmation": "manual"}],
            )
            entered = threading.Event()
            release = threading.Event()
            fake = SyncFakeTransport(_sample_output(), on_enter=entered, release=release)
            mgr = self._make_mgr(enabled=True, transport=fake)
            mgr.put_binding(store, "dev-linux-01", {
                "host": "192.168.10.20", "port": 22, "username": "ro_user",
                "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
            }, headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1")

            # Reject client override of host / port / username / fingerprint / source
            for field, val in [
                ("host", "10.0.0.20"),
                ("port", 2222),
                ("username", "root"),
                ("expectedFingerprint", ALT_FP),
                ("source", "forged-source"),
                ("deviceId", "other-dev"),
            ]:
                with self.subTest(override=field):
                    st_ov, b_ov = dispatch_ssh_route(
                        mgr, store, route="ssh_collect", raw_device_id="dev-linux-01",
                        method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                        parsed_body={field: val, "auth": {"method": "password", "password": "pw-only"}},
                    )
                    self.assertIn(st_ov, (403, 409))
            self.assertEqual(fake.calls, 0)

            # Missing credential rejected cleanly
            st_nc, b_nc = dispatch_ssh_route(
                mgr, store, route="ssh_collect", raw_device_id="dev-linux-01",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"includeContainers": False},
            )
            self.assertEqual(st_nc, 422)
            self.assertEqual(b_nc["code"], "invalid_credential")

            # Run SSH collect in background while Layer-1 bumps devices.revision via seen_at/state!
            result_box: dict = {}

            def run_collect():
                result_box["resp"] = dispatch_ssh_route(
                    mgr, store, route="ssh_collect", raw_device_id="dev-linux-01",
                    method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                    parsed_body={"includeContainers": True, "auth": {"method": "password", "password": "ephemeral-secret-pw"}},
                )

            t = threading.Thread(target=run_collect)
            t.start()
            self.assertTrue(entered.wait(timeout=2.0))

            # Simulate scheduled Layer-1 update writing while SSH I/O is blocked (proves NO DB write lock held!)
            with store._write_tx() as conn:
                conn.execute(
                    "UPDATE devices SET seen_at=?, state='online', revision=revision+1 WHERE id='dev-linux-01'",
                    ("2027-01-01T12:00:02+00:00",),
                )
            release.set()
            t.join(timeout=3.0)

            st_col, b_col = result_box["resp"]
            self.assertEqual(st_col, 200, b_col)
            self.assertEqual(b_col["import"]["status"], "applied")
            self.assertEqual(b_col["dockerImport"]["status"], "applied")

            # Verify split sources, manual service preserved, Layer-1 state preserved, multi-addr preserved, zero secrets in DB
            detail = store.get_device_detail("dev-linux-01")["device"]
            self.assertEqual(detail["state"], "online")
            self.assertEqual(set(detail["addresses"]), {"192.168.10.20", "10.0.0.20"})
            by_name = {s["name"]: s for s in detail["services"]}
            self.assertEqual(by_name["Home Assistant"]["origin"], "manual")
            self.assertEqual(by_name["ssh.service"]["managedSource"], HOST_REPORT_SOURCE)
            self.assertEqual(by_name["proxy-edge"]["managedSource"], DOCKER_REPORT_SOURCE)
            self.assertNotIn(b"ephemeral-secret-pw", (Path(tmp) / "lan.db").read_bytes())

            # Partial Docker failure preserves previously collected linux-ssh-docker services!
            fake_perm = SyncFakeTransport(_sample_output(
                containers_body="AVAILABLE=1\npermission denied\n__LAN_RC__=1\n"
            ))
            mgr2 = self._make_mgr(enabled=True, transport=fake_perm, clock_val="2027-01-01T12:05:00+00:00")
            st_p, b_p = dispatch_ssh_route(
                mgr2, store, route="ssh_collect", raw_device_id="dev-linux-01",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"includeContainers": True, "auth": {"method": "password", "password": "ephemeral-secret-pw"}},
            )
            self.assertEqual(st_p, 200)
            self.assertIsNone(b_p["dockerImport"])
            self.assertEqual(b_p["collection"]["containerServicesStatus"], "permission_denied")
            detail2 = store.get_device_detail("dev-linux-01")["device"]
            self.assertIn("proxy-edge", {s["name"] for s in detail2["services"]})
            self.assertIn("Home Assistant", {s["name"] for s in detail2["services"]})

            # System services unavailable does NOT reset servicesCollected=1 or delete services
            fake_unavail = SyncFakeTransport(_sample_output(
                systemd_body=None, fallback_body="MANAGER=none\n__LAN_RC__=127\n",
                containers_body="AVAILABLE=0\n__LAN_RC__=127\n",
            ))
            mgr3 = self._make_mgr(enabled=True, transport=fake_unavail, clock_val="2027-01-01T12:10:00+00:00")
            st_u, b_u = dispatch_ssh_route(
                mgr3, store, route="ssh_collect", raw_device_id="dev-linux-01",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"includeContainers": False, "auth": {"method": "password", "password": "ephemeral-secret-pw"}},
            )
            self.assertEqual(st_u, 200)
            detail3 = store.get_device_detail("dev-linux-01")["device"]
            self.assertTrue(detail3["servicesCollected"])
            self.assertIn("ssh.service", {s["name"] for s in detail3["services"]})

            # Duplicate retry with identical timestamp -> duplicate
            st_d, b_d = dispatch_ssh_route(
                mgr3, store, route="ssh_collect", raw_device_id="dev-linux-01",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"includeContainers": False, "auth": {"method": "password", "password": "ephemeral-secret-pw"}},
            )
            self.assertEqual(st_d, 200)
            self.assertEqual(b_d["import"]["status"], "duplicate")

    def test_host_key_change_locks_binding_and_ssh_401_vs_concurrent_os_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            _create_linux_device(store, "dev-linux-01", addresses=("192.168.10.20",),
                                 os_obj={"id": "debian", "name": "Debian 12"})

            # 1. Host key change sets status=needs_reconfirm and blocks subsequent collects
            mgr_hk = self._make_mgr(
                enabled=True,
                transport=SyncFakeTransport("", exc=SSHCollectError(
                    "host_key_mismatch", "指纹不匹配", http_status=409,
                    details={"observedFingerprint": ALT_FP},
                )),
            )
            mgr_hk.put_binding(store, "dev-linux-01", {
                "host": "192.168.10.20", "port": 22, "username": "ro_user",
                "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
            }, headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1")
            st_hk, b_hk = dispatch_ssh_route(
                mgr_hk, store, route="ssh_collect", raw_device_id="dev-linux-01",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"auth": {"method": "password", "password": "pw"}},
            )
            self.assertEqual(st_hk, 409)
            self.assertEqual(b_hk["code"], "host_key_mismatch")
            self.assertEqual(get_ssh_binding(store, "dev-linux-01")["status"], "needs_reconfirm")

            st_blk, b_blk = dispatch_ssh_route(
                mgr_hk, store, route="ssh_collect", raw_device_id="dev-linux-01",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"auth": {"method": "password", "password": "pw"}},
            )
            self.assertEqual(st_blk, 409)
            self.assertEqual(b_blk["code"], "host_key_reconfirm_required")

            # Reconfirming with new fingerprint restores active status
            mgr_hk.put_binding(store, "dev-linux-01", {
                "bindingVersion": 1, "host": "192.168.10.20", "port": 22, "username": "ro_user",
                "expectedFingerprint": ALT_FP, "fingerprintVerified": True,
            }, headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1")
            self.assertEqual(get_ssh_binding(store, "dev-linux-01")["status"], "active")

            # 2. SSH 401 uses code='auth_failed' (distinct from panel Bearer code='unauthorized')
            mgr_401 = self._make_mgr(
                enabled=True,
                transport=SyncFakeTransport("", exc=SSHCollectError("auth_failed", "认证拒绝", http_status=401)),
            )
            st_401, b_401 = dispatch_ssh_route(
                mgr_401, store, route="ssh_collect", raw_device_id="dev-linux-01",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"auth": {"method": "password", "password": "bad-pw"}},
            )
            self.assertEqual(st_401, 401)
            self.assertEqual(b_401["code"], "auth_failed")

            # 3. Missing dependency returns 503
            mgr_dep = self._make_mgr(
                enabled=True,
                transport=SyncFakeTransport("", exc=SSHCollectError("dependency_missing", "缺依赖", http_status=503)),
            )
            st_dep, b_dep = dispatch_ssh_route(
                mgr_dep, store, route="ssh_collect", raw_device_id="dev-linux-01",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"auth": {"method": "password", "password": "pw"}},
            )
            self.assertEqual(st_dep, 503)
            self.assertEqual(b_dep["code"], "dependency_missing")

            # 4. Concurrent OS change during SSH wait aborts safely with 409
            entered = threading.Event()
            release = threading.Event()
            mgr_race = self._make_mgr(
                enabled=True,
                transport=SyncFakeTransport(_sample_output(), fp=ALT_FP, on_enter=entered, release=release),
            )
            box: dict = {}
            t = threading.Thread(target=lambda: box.setdefault("r", dispatch_ssh_route(
                mgr_race, store, route="ssh_collect", raw_device_id="dev-linux-01",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"auth": {"method": "password", "password": "pw"}},
            )))
            t.start()
            self.assertTrue(entered.wait(timeout=2.0))
            dev_cur = store.get_device_detail("dev-linux-01")["device"]
            store.update_device("dev-linux-01", {
                "revision": dev_cur["revision"],
                "os": {"id": "ubuntu", "name": "Ubuntu 24.04"},
            })
            release.set()
            t.join(timeout=3.0)
            self.assertEqual(box["r"][0], 409)
            self.assertEqual(box["r"][1]["code"], "revision_conflict")

    def test_cross_device_concurrency_allowed_same_device_limited(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            for did, ip in (("dev-a", "192.168.10.21"), ("dev-b", "192.168.10.22")):
                _create_linux_device(store, did, addresses=(ip,), os_obj={"id": "debian", "name": "Debian 12"})
            entered_a = threading.Event()
            release_a = threading.Event()
            limiter = ConcurrencyLimiter(max_global=2, max_per_device=1)
            mgr_a = self._make_mgr(enabled=True, transport=SyncFakeTransport(_sample_output(), on_enter=entered_a, release=release_a), limiter=limiter)
            mgr_b = self._make_mgr(enabled=True, transport=SyncFakeTransport(_sample_output()), limiter=limiter)
            for did, ip in (("dev-a", "192.168.10.21"), ("dev-b", "192.168.10.22")):
                mgr_a.put_binding(store, did, {
                    "host": ip, "port": 22, "username": "ro_user",
                    "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                }, headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1")

            ta = threading.Thread(target=lambda: dispatch_ssh_route(
                mgr_a, store, route="ssh_collect", raw_device_id="dev-a",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"auth": {"method": "password", "password": "pw"}},
            ))
            ta.start()
            self.assertTrue(entered_a.wait(timeout=2.0))

            # Same device rejected with 429
            st_same, _ = dispatch_ssh_route(
                mgr_a, store, route="ssh_collect", raw_device_id="dev-a",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"auth": {"method": "password", "password": "pw"}},
            )
            self.assertEqual(st_same, 429)

            # Different device proceeds cleanly!
            st_other, _ = dispatch_ssh_route(
                mgr_b, store, route="ssh_collect", raw_device_id="dev-b",
                method="POST", query="", headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                parsed_body={"auth": {"method": "password", "password": "pw"}},
            )
            self.assertEqual(st_other, 200)
            release_a.set()
            ta.join(timeout=3.0)


@unittest.skipUnless(HAS_ASYNCSSH, "未安装可选依赖 asyncssh，跳过服务层回环 SSH 集成测试")
class SSHServiceLoopbackIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_service_end_to_end_with_loopback_ssh_server(self):
        hk = asyncssh.generate_private_key("ssh-ed25519")
        fp = hk.get_fingerprint("sha256")
        pw = "ephemeral-svc-loop-pw"

        class Srv(asyncssh.SSHServer):
            def password_auth_supported(self): return True
            def validate_password(self, u, p): return u == "labread" and p == pw

        async def handle_proc(proc):
            proc.stdout.write(_sample_output().encode("utf-8"))
            proc.stdout.write_eof()
            proc.exit(0)

        server = await asyncssh.create_server(
            Srv, host="127.0.0.1", port=0, server_host_keys=[hk],
            process_factory=handle_proc, encoding=None,
        )
        port = server.sockets[0].getsockname()[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store = InventoryStore(Path(tmp))
                _create_linux_device(store, "dev-loop-svc", addresses=("127.0.0.1",),
                                     os_obj={"id": "debian", "name": "Debian 12"})
                mgr = SSHServiceManager(
                    config=SSHServiceConfig(enabled=True, allow_loopback_for_test=True),
                    limits=CollectLimits(),
                    clock=lambda: "2027-01-01T12:00:05+00:00",
                )
                mgr.put_binding(store, "dev-loop-svc", {
                    "host": "127.0.0.1", "port": port, "username": "labread",
                    "expectedFingerprint": fp, "fingerprintVerified": True,
                }, headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1")
                res = await mgr.collect_async(
                    store, "dev-loop-svc",
                    {"includeContainers": False, "auth": {"method": "password", "password": pw}},
                    headers={"host": "127.0.0.1:8080"}, client_ip="127.0.0.1",
                )
                self.assertEqual(res["import"]["status"], "applied")
                self.assertIsNone(res["dockerImport"])
                self.assertEqual(res["collection"]["containerServicesStatus"], "skipped")
                self.assertNotIn(pw.encode(), (Path(tmp) / "lan.db").read_bytes())
        finally:
            server.close()
            await server.wait_closed()


if __name__ == "__main__":
    unittest.main()
