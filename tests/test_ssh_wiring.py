"""第二层 Linux SSH 真实 HTTP / ASGI 接线端到端测试（仅测试注入 loopback 策略）。"""

from __future__ import annotations

import asyncio
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from lan.api import APIDispatcher
from lan.auth import RuntimeConfig
from lan.linux_ssh import CollectLimits
from lan.server import Server
from lan.ssh_service import SSHServiceConfig, SSHServiceManager
from tests.test_linux_ssh import _sample_output

try:
    import asyncssh  # type: ignore[import-not-found]
    HAS_ASYNCSSH = True
except Exception:
    asyncssh = None
    HAS_ASYNCSSH = False

try:
    from lan.asgi import create_app  # type: ignore[import-not-found]
    HAS_ASGI = True
except Exception:
    create_app = None
    HAS_ASGI = False

ADMIN_TOKEN = "synthetic-admin-token-0123456789abcdef"
TEST_FP = "SHA256:" + ("C" * 43)


def _http_json(port: int, method: str, path: str, *, token: str | None = ADMIN_TOKEN,
               body: dict | None = None, headers: dict | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        hdrs = {"Accept": "application/json", "Host": f"127.0.0.1:{port}"}
        if token is not None:
            hdrs["Authorization"] = f"Bearer {token}"
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        parsed = json.loads(data.decode("utf-8")) if data else None
        return resp.status, parsed, data.decode("utf-8", errors="replace")
    finally:
        conn.close()


class _LoopbackSSHServerRunner:
    """运行在后台线程的隔离回环一次性 AsyncSSH 测试服务端（无落盘密钥）。"""

    def __init__(self, *, allowed_user="labread", allowed_password="ephemeral-wiring-password",
                 allowed_pubkeys=(), stdout_fn=None):
        self.allowed_user = allowed_user
        self.allowed_password = allowed_password
        self.allowed_pubkeys = list(allowed_pubkeys)
        self.stdout_fn = stdout_fn or (lambda: _sample_output())
        self.host_key = asyncssh.generate_private_key("ssh-ed25519")
        self.fingerprint = self.host_key.get_fingerprint("sha256")
        self.auth_attempts = 0
        self.port = 0
        self._loop = None
        self._stop = None
        self._thread = None
        self._ready = threading.Event()

    def rotate_host_key(self):
        self.host_key = asyncssh.generate_private_key("ssh-ed25519")
        self.fingerprint = self.host_key.get_fingerprint("sha256")
        # Recreate server cleanly on next call if needed

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)
        return self

    def _run(self):
        asyncio.run(self._serve())

    async def _serve(self):
        runner = self

        class Srv(asyncssh.SSHServer):
            def password_auth_supported(self): return True
            def public_key_auth_supported(self): return bool(runner.allowed_pubkeys)
            def kbdint_auth_supported(self): return False

            def validate_password(self, u, p):
                runner.auth_attempts += 1
                return u == runner.allowed_user and p == runner.allowed_password

            def validate_public_key(self, u, key):
                runner.auth_attempts += 1
                if u != runner.allowed_user:
                    return False
                fp = key.get_fingerprint("sha256")
                return any(k.get_fingerprint("sha256") == fp for k in runner.allowed_pubkeys)

        async def handle_proc(proc):
            out = runner.stdout_fn()
            proc.stdout.write(out.encode("utf-8"))
            proc.stdout.write_eof()
            proc.exit(0)

        server = await asyncssh.create_server(
            Srv, host="127.0.0.1", port=0, server_host_keys=[self.host_key],
            process_factory=handle_proc, encoding=None,
        )
        self.port = server.sockets[0].getsockname()[1]
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        self._ready.set()
        await self._stop.wait()
        server.close()
        await server.wait_closed()

    def stop(self):
        if self._loop and self._stop:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread:
            self._thread.join(timeout=3.0)


class HTTPWiringSecurityTests(unittest.TestCase):
    def test_disabled_demo_unconfigured_and_header_spoofing_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Default live with SSH disabled
            srv_off = Server(0, data_dir=tmp, admin_token=ADMIN_TOKEN)
            port_off = srv_off.server_address[1]
            t = threading.Thread(target=srv_off.serve_forever, daemon=True)
            t.start()
            try:
                st, ov, _ = _http_json(port_off, "GET", "/api/overview")
                self.assertEqual(st, 200)
                self.assertIs(ov["capabilities"]["sshCollect"], False)

                _http_json(port_off, "POST", "/api/devices", body={
                    "id": "dev-lin", "name": "Linux A", "group": "服务主机",
                    "addresses": ["192.168.10.20"], "os": {"id": "debian", "name": "Debian 12"},
                })
                st_b, b_b, _ = _http_json(port_off, "PUT", "/api/devices/dev-lin/ssh-binding", body={
                    "host": "192.168.10.20", "port": 22, "username": "ro",
                    "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                })
                self.assertEqual(st_b, 403)
                self.assertEqual(b_b["code"], "ssh_collect_disabled")

                # Panel 401 uses code='unauthorized'
                st_401, b_401, _ = _http_json(port_off, "POST", "/api/devices/dev-lin/collect/linux-ssh",
                                              token="wrong-token", body={"auth": {"method": "password", "password": "x"}})
                self.assertEqual(st_401, 401)
                self.assertEqual(b_401["code"], "unauthorized")
            finally:
                srv_off.shutdown()
                srv_off.server_close()

            # 2. Demo mode rejects SSH routes
            srv_demo = Server(0, demo=True)
            port_demo = srv_demo.server_address[1]
            td = threading.Thread(target=srv_demo.serve_forever, daemon=True)
            td.start()
            try:
                st_d, _, _ = _http_json(port_demo, "PUT", "/api/devices/dev-lin/ssh-binding", token=None, body={})
                self.assertEqual(st_d, 403)
            finally:
                srv_demo.shutdown()
                srv_demo.server_close()

            # 3. Direct APIDispatcher spoofed public/non-private client_ip rejected even with spoofed Host/Origin/Forwarded
            cfg = RuntimeConfig.from_env(
                data_dir=tmp, admin_token=ADMIN_TOKEN,
                allowed_origins="https://lan.example",
                ssh_enabled=True, ssh_trusted_proxy_https=True,
            )
            disp = APIDispatcher(cfg)
            st_sp, b_sp, _ = disp.handle(
                method="PUT",
                raw_path="/api/devices/dev-lin/ssh-binding",
                query="",
                headers={
                    "authorization": f"Bearer {ADMIN_TOKEN}",
                    "content-type": "application/json",
                    "host": "127.0.0.1:8080",
                    "origin": "https://lan.example",
                    "x-forwarded-for": "127.0.0.1",
                    "x-forwarded-proto": "https",
                    "forwarded": "proto=https",
                },
                body=json.dumps({
                    "host": "192.168.10.20", "port": 22, "username": "ro",
                    "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                }).encode("utf-8"),
                scheme="http",
                client_ip="192.0.2.50",
            )
            self.assertEqual(st_sp, 403)
            self.assertEqual(b_sp["code"], "insecure_transport")

            # Real Docker bridge HTTP (peer 172.18.0.1 + private LAN Host + same-origin) succeeds without trusted_proxy_https
            cfg_lan = RuntimeConfig.from_env(data_dir=tmp, admin_token=ADMIN_TOKEN, ssh_enabled=True)
            disp_lan = APIDispatcher(cfg_lan)
            st_lan_ok, _, _ = disp_lan.handle(
                method="PUT",
                raw_path="/api/devices/dev-lin/ssh-binding",
                query="",
                headers={
                    "authorization": f"Bearer {ADMIN_TOKEN}",
                    "content-type": "application/json",
                    "host": "192.168.31.60:8765",
                    "origin": "http://192.168.31.60:8765",
                },
                body=json.dumps({
                    "host": "192.168.10.20", "port": 22, "username": "ro",
                    "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                }).encode("utf-8"),
                scheme="http",
                client_ip="172.18.0.1",
            )
            self.assertEqual(st_lan_ok, 200)

            # Cross-origin from private LAN HTTP is still blocked
            st_xorig, b_xorig, _ = disp_lan.handle(
                method="PUT",
                raw_path="/api/devices/dev-lin/ssh-binding",
                query="",
                headers={
                    "authorization": f"Bearer {ADMIN_TOKEN}",
                    "content-type": "application/json",
                    "host": "192.168.31.60:8765",
                    "origin": "http://evil.example",
                },
                body=json.dumps({
                    "host": "192.168.10.20", "port": 22, "username": "ro",
                    "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                }).encode("utf-8"),
                scheme="http",
                client_ip="192.168.31.20",
            )
            self.assertEqual(st_xorig, 403)
            self.assertEqual(b_xorig["code"], "cross_origin_forbidden")

            # Legacy trusted_proxy_https=True must NOT expand to private LAN / Docker bridge peers with non-IP Host
            st_br_ext, b_br_ext, _ = disp.handle(
                method="PUT",
                raw_path="/api/devices/dev-lin/ssh-binding",
                query="",
                headers={
                    "authorization": f"Bearer {ADMIN_TOKEN}",
                    "content-type": "application/json",
                    "host": "panel.internal:8080",
                    "origin": "https://lan.example",
                },
                body=json.dumps({
                    "host": "192.168.10.20", "port": 22, "username": "ro",
                    "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                }).encode("utf-8"),
                scheme="http",
                client_ip="172.18.0.1",
            )
            self.assertEqual(st_br_ext, 403)
            self.assertEqual(b_br_ext["code"], "insecure_transport")

            # Docker bridge proxy rewriting Host to loopback or private LAN IP succeeds with allowed HTTPS Origin
            st_br_rw, _, _ = disp.handle(
                method="PUT",
                raw_path="/api/devices/dev-lin/ssh-binding",
                query="",
                headers={
                    "authorization": f"Bearer {ADMIN_TOKEN}",
                    "content-type": "application/json",
                    "host": "127.0.0.1:8765",
                    "origin": "https://lan.example",
                },
                body=json.dumps({
                    "host": "192.168.10.20", "port": 22, "username": "ro",
                    "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                }).encode("utf-8"),
                scheme="http",
                client_ip="172.18.0.1",
            )
            self.assertEqual(st_br_rw, 200)

            # Direct local trusted proxy (real loopback TCP peer + trusted_proxy_https=True + allowed HTTPS Origin) succeeds
            st_prx, _, _ = disp.handle(
                method="PUT",
                raw_path="/api/devices/dev-lin/ssh-binding",
                query="",
                headers={
                    "authorization": f"Bearer {ADMIN_TOKEN}",
                    "content-type": "application/json",
                    "host": "panel.internal:8080",
                    "origin": "https://lan.example",
                },
                body=json.dumps({
                    "host": "192.168.10.20", "port": 22, "username": "ro",
                    "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                }).encode("utf-8"),
                scheme="http",
                client_ip="127.0.0.1",
            )
            self.assertEqual(st_prx, 200)

            # Query credential rejected
            st_q, b_q, _ = disp.handle(
                method="POST",
                raw_path="/api/devices/dev-lin/collect/linux-ssh",
                query="password=leak",
                headers={"authorization": f"Bearer {ADMIN_TOKEN}", "content-type": "application/json"},
                body=b"{}",
                scheme="https",
                client_ip="192.168.10.50",
            )
            self.assertEqual(st_q, 400)
            self.assertEqual(b_q["code"], "credential_in_url")

            # Malformed Host / Origin headers return stable 403 (never 500 ValueError)
            for bad_hdrs in [
                {"host": "[::1", "origin": "https://lan.example"},
                {"host": "127.0.0.1:notaport"},
                {"host": "127.0.0.1:8080", "origin": "https://[::1"},
                {"host": "127.0.0.1:8080", "origin": "http://127.0.0.1:99999"},
            ]:
                with self.subTest(bad_hdrs=bad_hdrs):
                    hdrs = {"authorization": f"Bearer {ADMIN_TOKEN}", "content-type": "application/json", **bad_hdrs}
                    st_m, b_m, _ = disp.handle(
                        method="PUT",
                        raw_path="/api/devices/dev-lin/ssh-binding",
                        query="",
                        headers=hdrs,
                        body=b"{}",
                        scheme="http",
                        client_ip="127.0.0.1",
                    )
                    self.assertEqual(st_m, 403)
                    self.assertIn(b_m["code"], ("cross_origin_forbidden", "insecure_transport", "invalid_host_header"))

            # DELETE remains available when LAN_SSH_ENABLED=0 (audit/revoke) and is idempotent
            cfg_off = RuntimeConfig.from_env(data_dir=tmp, admin_token=ADMIN_TOKEN, ssh_enabled=False)
            disp_off = APIDispatcher(cfg_off)
            st_del1, b_del1, _ = disp_off.handle(
                method="DELETE", raw_path="/api/devices/dev-lin/ssh-binding", query="",
                headers={"authorization": f"Bearer {ADMIN_TOKEN}", "host": "127.0.0.1:8080"},
                scheme="http", client_ip="127.0.0.1",
            )
            self.assertEqual(st_del1, 200)
            self.assertIs(b_del1["deleted"], True)
            st_del2, b_del2, _ = disp_off.handle(
                method="DELETE", raw_path="/api/devices/dev-lin/ssh-binding", query="",
                headers={"authorization": f"Bearer {ADMIN_TOKEN}", "host": "127.0.0.1:8080"},
                scheme="http", client_ip="127.0.0.1",
            )
            self.assertEqual(st_del2, 200)
            self.assertIs(b_del2["deleted"], False)


@unittest.skipUnless(HAS_ASYNCSSH, "未安装可选依赖 asyncssh，跳过真实 HTTP+SSH 端到端测试")
class EndToEndLoopbackHTTPAndSSHTests(unittest.TestCase):
    def test_full_http_flow_password_key_rotation_conflict_and_manual_preservation(self):
        client_key = asyncssh.generate_private_key("ssh-ed25519")
        client_pem = client_key.export_private_key("openssh").decode("ascii")
        mode = {"out": _sample_output()}
        ssh1 = _LoopbackSSHServerRunner(
            allowed_user="labread",
            allowed_password="ephemeral-wiring-password",
            allowed_pubkeys=[client_key],
            stdout_fn=lambda: mode["out"],
        ).start()
        ssh2 = _LoopbackSSHServerRunner(
            allowed_user="labread",
            allowed_password="ephemeral-wiring-password",
        ).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                # Test-only loopback policy injection; production Server never exposes loopback bypass!
                mgr = SSHServiceManager(
                    config=SSHServiceConfig(
                        enabled=True, require_secure_transport=True,
                        include_containers_default=False, allow_loopback_for_test=True,
                    ),
                    limits=CollectLimits(),
                    clock=lambda: "2027-01-01T12:00:05+00:00",
                )
                srv = Server(0, data_dir=tmp, admin_token=ADMIN_TOKEN, ssh_enabled=True, ssh_service_manager=mgr)
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    # 1. Create Linux device with manual Home Assistant service + duplicate IP device
                    _http_json(port, "POST", "/api/devices", body={
                        "id": "dev-e2e-lin", "name": "E2E Linux 主机", "group": "服务主机",
                        "addresses": ["127.0.0.1"],
                        "os": {"id": "debian", "name": "Debian 12"},
                        "services": [{"id": "svc-manual-ha", "name": "Home Assistant", "environment": "容器",
                                      "state": "running", "confirmation": "manual"}],
                    })

                    # 2. Wrong password -> 401 auth_failed (must bind first!)
                    st_bind, b_bind, _ = _http_json(port, "PUT", "/api/devices/dev-e2e-lin/ssh-binding", body={
                        "host": "127.0.0.1", "port": ssh1.port, "username": "labread",
                        "expectedFingerprint": ssh1.fingerprint, "fingerprintVerified": True,
                    })
                    self.assertEqual(st_bind, 200, b_bind)

                    # Reject client source override
                    st_src, _, _ = _http_json(port, "POST", "/api/devices/dev-e2e-lin/collect/linux-ssh", body={
                        "source": "fake-src",
                        "auth": {"method": "password", "password": "wrong-password-val"},
                    })
                    self.assertEqual(st_src, 403)

                    st_wpw, b_wpw, raw_wpw = _http_json(port, "POST", "/api/devices/dev-e2e-lin/collect/linux-ssh", body={
                        "auth": {"method": "password", "password": "wrong-password-val"},
                    })
                    self.assertEqual(st_wpw, 401)
                    self.assertEqual(b_wpw["code"], "auth_failed")
                    self.assertNotIn("wrong-password-val", raw_wpw)

                    # 3. Right password -> 200, host services applied, manual HA preserved
                    st_ok, b_ok, raw_ok = _http_json(port, "POST", "/api/devices/dev-e2e-lin/collect/linux-ssh", body={
                        "includeContainers": False,
                        "auth": {"method": "password", "password": "ephemeral-wiring-password"},
                    })
                    self.assertEqual(st_ok, 200, b_ok)
                    self.assertNotIn("ephemeral-wiring-password", raw_ok)
                    self.assertIsNone(b_ok["dockerImport"])
                    names = {s["name"] for s in b_ok["import"]["device"]["services"]}
                    self.assertIn("ssh.service", names)
                    self.assertIn("Home Assistant", names)

                    # 4. Private key auth -> 200 (duplicate report, no secrets in response)
                    st_k, b_k, raw_k = _http_json(port, "POST", "/api/devices/dev-e2e-lin/collect/linux-ssh", body={
                        "includeContainers": False,
                        "auth": {"method": "private_key", "privateKey": client_pem},
                    })
                    self.assertEqual(st_k, 200, b_k)
                    self.assertEqual(b_k["import"]["status"], "duplicate")
                    self.assertNotIn("BEGIN OPENSSH PRIVATE KEY", raw_k)

                    # 5. Unavailable service manager later preserves previous list & manual service!
                    mode["out"] = _sample_output(systemd_body=None, fallback_body="MANAGER=none\n__LAN_RC__=127\n",
                                                 containers_body="AVAILABLE=0\n__LAN_RC__=127\n")
                    st_u, b_u, _ = _http_json(port, "POST", "/api/devices/dev-e2e-lin/collect/linux-ssh", body={
                        "includeContainers": False,
                        "auth": {"method": "password", "password": "ephemeral-wiring-password"},
                    })
                    self.assertEqual(st_u, 200, b_u)
                    _, det_u, _ = _http_json(port, "GET", "/api/devices/dev-e2e-lin")
                    names_u = {s["name"] for s in det_u["device"]["services"]}
                    self.assertIn("ssh.service", names_u)
                    self.assertIn("Home Assistant", names_u)

                    # 6. Host key change (connect to ssh2 port after rebinding? Test mismatch by keeping ssh1 fp and changing server!)
                    ssh2_prev_attempts = ssh2.auth_attempts
                    _http_json(port, "PUT", "/api/devices/dev-e2e-lin/ssh-binding", body={
                        "bindingVersion": 1, "host": "127.0.0.1", "port": ssh2.port, "username": "labread",
                        "expectedFingerprint": ssh1.fingerprint, "fingerprintVerified": True,
                    })
                    st_rot, b_rot, _ = _http_json(port, "POST", "/api/devices/dev-e2e-lin/collect/linux-ssh", body={
                        "auth": {"method": "password", "password": "ephemeral-wiring-password"},
                    })
                    self.assertEqual(st_rot, 409)
                    self.assertEqual(b_rot["code"], "host_key_mismatch")
                    self.assertEqual(ssh2.auth_attempts, ssh2_prev_attempts)  # ZERO auth attempts!

                    # 7. IP reuse conflict blocks collect
                    _http_json(port, "POST", "/api/devices", body={
                        "id": "dev-e2e-dup", "name": "IP 复用设备", "group": "服务主机", "addresses": ["127.0.0.1"],
                    })
                    st_rc, b_rc, _ = _http_json(port, "PUT", "/api/devices/dev-e2e-lin/ssh-binding", body={
                        "bindingVersion": 2, "host": "127.0.0.1", "port": ssh2.port, "username": "labread",
                        "expectedFingerprint": ssh2.fingerprint, "fingerprintVerified": True,
                    })
                    self.assertEqual(st_rc, 409)
                    self.assertEqual(b_rc["code"], "address_reuse_conflict")

                    # 8. Zero test secrets in SQLite database bytes
                    db_bytes = (Path(tmp) / "lan.db").read_bytes()
                    self.assertNotIn(b"ephemeral-wiring-password", db_bytes)
                    self.assertNotIn(b"wrong-password-val", db_bytes)
                    self.assertNotIn(client_pem.splitlines()[1].encode("ascii"), db_bytes)
                finally:
                    srv.shutdown()
                    srv.server_close()
        finally:
            ssh1.stop()
            ssh2.stop()


@unittest.skipUnless(HAS_ASGI, "未安装可选依赖 fastapi/starlette，跳过 ASGI 冒烟")
class ASGIWiringSmokeTest(unittest.TestCase):
    def test_asgi_app_capabilities_and_spoofed_peer_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(data_dir=tmp, admin_token=ADMIN_TOKEN, ssh_enabled=True, ssh_trusted_proxy_https=True,
                             allowed_origins="https://lan.example")
            self.assertEqual(app.state.lan_config.ssh_enabled, True)
            self.assertEqual(app.state.lan_config.capabilities["sshCollect"], True)
            # Directly verify dispatcher passes real client_ip blocking spoofed non-private remote client
            st, body, _ = app.state.lan_dispatcher.handle(
                method="PUT",
                raw_path="/api/devices/dev-x/ssh-binding",
                query="",
                headers={
                    "authorization": f"Bearer {ADMIN_TOKEN}",
                    "content-type": "application/json",
                    "host": "127.0.0.1:8080",
                    "origin": "https://lan.example",
                    "x-forwarded-for": "127.0.0.1",
                    "x-forwarded-proto": "https",
                },
                body=b"{}",
                scheme="http",
                client_ip="203.0.113.99",
            )
            self.assertEqual(st, 403)
            self.assertEqual(body["code"], "insecure_transport")

    @unittest.skipUnless(HAS_ASYNCSSH, "未安装可选依赖 asyncssh，跳过 ASGI 动态 SSH 采集回归")
    def test_asgi_uvicorn_dynamic_ssh_collect_nonblocking(self):
        import socket
        import time
        import uvicorn

        delay = {"sec": 0.0}

        class SlowLoopbackSSH(_LoopbackSSHServerRunner):
            async def _serve(self):
                runner = self

                class Srv(asyncssh.SSHServer):
                    def password_auth_supported(self): return True
                    def kbdint_auth_supported(self): return False
                    def validate_password(self, u, p):
                        runner.auth_attempts += 1
                        return u == runner.allowed_user and p == runner.allowed_password

                async def handle_proc(proc):
                    if delay["sec"] > 0:
                        await asyncio.sleep(delay["sec"])
                    proc.stdout.write(runner.stdout_fn().encode("utf-8"))
                    proc.stdout.write_eof()
                    proc.exit(0)

                server = await asyncssh.create_server(
                    Srv, host="127.0.0.1", port=0, server_host_keys=[self.host_key],
                    process_factory=handle_proc, encoding=None,
                )
                self.port = server.sockets[0].getsockname()[1]
                self._loop = asyncio.get_running_loop()
                self._stop = asyncio.Event()
                self._ready.set()
                await self._stop.wait()
                server.close()
                await server.wait_closed()

        ssh = SlowLoopbackSSH(allowed_user="labread", allowed_password="ephemeral-asgi-password").start()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        with tempfile.TemporaryDirectory() as tmp:
            # Test-only loopback policy injection; production ASGI never exposes loopback bypass!
            mgr = SSHServiceManager(
                config=SSHServiceConfig(
                    enabled=True, require_secure_transport=True,
                    include_containers_default=False, allow_loopback_for_test=True,
                ),
                limits=CollectLimits(command_timeout=5.0, total_timeout=8.0),
                clock=lambda: "2027-01-01T12:00:05+00:00",
            )
            app = create_app(data_dir=tmp, admin_token=ADMIN_TOKEN, ssh_enabled=True, ssh_service_manager=mgr)
            uv_cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", proxy_headers=False)
            uv_srv = uvicorn.Server(uv_cfg)
            uv_thread = threading.Thread(target=uv_srv.run, daemon=True)
            uv_thread.start()
            try:
                # Wait for real uvicorn HTTP ready
                ready = False
                for _ in range(50):
                    try:
                        st, body, _ = _http_json(port, "GET", "/healthz", token=None)
                        if st == 200 and body == {"status": "ok"}:
                            ready = True
                            break
                    except Exception:
                        time.sleep(0.1)
                self.assertTrue(ready, "uvicorn ASGI server failed to start")

                _http_json(port, "POST", "/api/devices", body={
                    "id": "dev-asgi-lin", "name": "ASGI Linux", "group": "服务主机",
                    "addresses": ["127.0.0.1"], "os": {"id": "debian", "name": "Debian 12"},
                    "services": [{"id": "svc-manual-ha", "name": "Home Assistant", "environment": "容器",
                                  "state": "running", "confirmation": "manual"}],
                })
                st_b, b_b, _ = _http_json(port, "PUT", "/api/devices/dev-asgi-lin/ssh-binding", body={
                    "host": "127.0.0.1", "port": ssh.port, "username": "labread",
                    "expectedFingerprint": ssh.fingerprint, "fingerprintVerified": True,
                })
                self.assertEqual(st_b, 200, b_b)

                # Wrong password -> 401 auth_failed (NOT 500 invalid_context!)
                st_w, b_w, raw_w = _http_json(port, "POST", "/api/devices/dev-asgi-lin/collect/linux-ssh", body={
                    "auth": {"method": "password", "password": "wrong-asgi-password"},
                })
                self.assertEqual(st_w, 401, b_w)
                self.assertEqual(b_w["code"], "auth_failed")
                self.assertNotIn("wrong-asgi-password", raw_w)

                # Slow SSH collect must NOT block concurrent /healthz on ASGI event loop!
                delay["sec"] = 0.6
                col_box: dict = {}

                def do_collect():
                    col_box["res"] = _http_json(port, "POST", "/api/devices/dev-asgi-lin/collect/linux-ssh", body={
                        "includeContainers": False,
                        "auth": {"method": "password", "password": "ephemeral-asgi-password"},
                    })

                ct = threading.Thread(target=do_collect)
                ct.start()
                time.sleep(0.15)
                t0 = time.monotonic()
                st_hc, body_hc, _ = _http_json(port, "GET", "/healthz", token=None)
                hc_elapsed = time.monotonic() - t0
                self.assertEqual(st_hc, 200)
                self.assertEqual(body_hc, {"status": "ok"})
                self.assertLess(hc_elapsed, 0.35)
                ct.join(timeout=8.0)

                st_ok, b_ok, raw_ok = col_box["res"]
                self.assertEqual(st_ok, 200, b_ok)
                self.assertNotIn("ephemeral-asgi-password", raw_ok)
                names = {s["name"] for s in b_ok["import"]["device"]["services"]}
                self.assertIn("ssh.service", names)
                self.assertIn("Home Assistant", names)
                db_bytes = (Path(tmp) / "lan.db").read_bytes()
                self.assertNotIn(b"ephemeral-asgi-password", db_bytes)
                self.assertNotIn(b"wrong-asgi-password", db_bytes)
            finally:
                uv_srv.should_exit = True
                uv_thread.join(timeout=5.0)
                ssh.stop()


if __name__ == "__main__":
    unittest.main()
