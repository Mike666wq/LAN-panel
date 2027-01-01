"""隔离回环一次性测试 SSH 服务器集成测试（无真实设备、无 ~/.ssh、无外部网络）。

若当前环境未安装可选依赖 asyncssh，本文件中的真实传输测试会自动 skip，不影响纯标准库测试。
"""

from __future__ import annotations

import asyncio
import logging
import unittest

from lan.linux_ssh import (
    CollectLimits,
    READ_ONLY_LINUX_PROBE_COMMAND,
    SSHAuth,
    SSHCollectError,
    SSHCollectRequest,
    TargetPolicy,
    collect_linux_host_async,
    get_dependency_status,
)
from tests.test_linux_ssh import _sample_output

try:
    import asyncssh  # type: ignore[import-not-found]
    HAS_ASYNCSSH = True
except Exception:
    asyncssh = None
    HAS_ASYNCSSH = False

LOOPBACK_TEST_POLICY = TargetPolicy(allow_loopback=True)


def _make_ephemeral_server_cls(
    *,
    allowed_user: str,
    allowed_password: str | None,
    allowed_pubkeys: list[object],
    stats: dict,
):
    class _DisposableSSHServer(asyncssh.SSHServer):
        def password_auth_supported(self) -> bool:
            return allowed_password is not None

        def public_key_auth_supported(self) -> bool:
            return bool(allowed_pubkeys)

        def kbdint_auth_supported(self) -> bool:
            return False

        def validate_password(self, username: str, password: str) -> bool:
            stats["password_attempts"] += 1
            return username == allowed_user and allowed_password is not None and password == allowed_password

        def validate_public_key(self, username: str, key: object) -> bool:
            stats["pubkey_attempts"] += 1
            if username != allowed_user:
                return False
            obs_fp = key.get_fingerprint("sha256")
            return any(k.get_fingerprint("sha256") == obs_fp for k in allowed_pubkeys)

    return _DisposableSSHServer


@unittest.skipUnless(HAS_ASYNCSSH, "未安装可选依赖 asyncssh，跳过回环 SSH 服务器集成测试")
class LoopbackSSHTransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.server_host_key = asyncssh.generate_private_key("ssh-ed25519")
        self.server_fp = self.server_host_key.get_fingerprint("sha256")
        self.alt_host_key = asyncssh.generate_private_key("ssh-ed25519")
        self.client_ed25519 = asyncssh.generate_private_key("ssh-ed25519")
        self.client_rsa = asyncssh.generate_private_key("ssh-rsa", key_size=2048)
        self.wrong_client_key = asyncssh.generate_private_key("ssh-ed25519")
        self.temp_password = "ephemeral-loopback-only-pass"
        self.temp_passphrase = b"ephemeral-key-passphrase"

    async def _start_server(self, *, host_key=None, allowed_password=None, allowed_pubkeys=(),
                            stdout_payload=None, stderr_payload="", sleep_seconds=0.0):
        stats = {"password_attempts": 0, "pubkey_attempts": 0, "pty_requested": False, "commands": []}
        out_bytes = (_sample_output() if stdout_payload is None else stdout_payload).encode("utf-8")
        err_bytes = stderr_payload.encode("utf-8")

        async def _handle_process(process) -> None:
            if process.get_terminal_type() is not None:
                stats["pty_requested"] = True
            if process.command is not None:
                stats["commands"].append(process.command)
            if sleep_seconds:
                await asyncio.sleep(sleep_seconds)
            if process.is_closing():
                return
            if err_bytes:
                process.stderr.write(err_bytes)
                process.stderr.write_eof()
            if out_bytes:
                process.stdout.write(out_bytes)
            process.stdout.write_eof()
            process.exit(0)

        server_cls = _make_ephemeral_server_cls(
            allowed_user="labread",
            allowed_password=allowed_password,
            allowed_pubkeys=list(allowed_pubkeys),
            stats=stats,
        )
        server = await asyncssh.create_server(
            server_cls,
            host="127.0.0.1",
            port=0,
            server_host_keys=[host_key or self.server_host_key],
            process_factory=_handle_process,
            encoding=None,
        )
        port = server.sockets[0].getsockname()[1]
        return server, port, stats

    async def test_dependency_status_reports_ready(self):
        status = get_dependency_status()
        self.assertTrue(status["ready"])
        self.assertTrue(status["encryptedOpenSSHKeyReady"])

    async def test_password_auth_known_fingerprint_succeeds_and_logs_safely(self):
        server, port, stats = await self._start_server(allowed_password=self.temp_password)
        try:
            req = SSHCollectRequest(
                device_id="dev-loop-pw",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_password(self.temp_password),
                limits=CollectLimits(connect_timeout=3.0, auth_timeout=3.0, command_timeout=4.0, total_timeout=6.0),
            )
            with self.assertLogs("lan.linux_ssh", level=logging.INFO) as logs:
                result = await collect_linux_host_async(
                    req,
                    policy=LOOPBACK_TEST_POLICY,
                    bound_addresses=["127.0.0.1"],
                    clock=lambda: "2027-01-01T12:00:05+00:00",
                )
            self.assertEqual(result.os_info["id"], "debian")
            self.assertTrue(result.services_complete)
            self.assertEqual(stats["password_attempts"], 1)
            self.assertEqual(stats["pubkey_attempts"], 0)
            self.assertFalse(stats["pty_requested"])
            self.assertEqual(stats["commands"], [READ_ONLY_LINUX_PROBE_COMMAND])
            self.assertIsNone(req.auth.password)
            joined = "\n".join(logs.output)
            self.assertNotIn(self.temp_password, joined)
            self.assertNotIn(READ_ONLY_LINUX_PROBE_COMMAND, joined)
        finally:
            server.close()
            await server.wait_closed()

    async def test_pubkey_ed25519_and_encrypted_openssh_rsa_and_ed25519(self):
        server, port, stats = await self._start_server(
            allowed_pubkeys=[self.client_ed25519, self.client_rsa],
        )
        try:
            # 1. Plain in-memory Ed25519 key
            ed_pem = self.client_ed25519.export_private_key("openssh").decode("ascii")
            req1 = SSHCollectRequest(
                device_id="dev-loop-ed",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_private_key(ed_pem),
            )
            res1 = await collect_linux_host_async(req1, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(res1.os_info["id"], "debian")
            self.assertIsNone(req1.auth.private_key)

            # 2. Encrypted OpenSSH Ed25519 key with temporary passphrase
            enc_ed = self.client_ed25519.export_private_key("openssh", passphrase=self.temp_passphrase).decode("ascii")
            req2 = SSHCollectRequest(
                device_id="dev-loop-ed-enc",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_private_key(enc_ed, passphrase=self.temp_passphrase.decode("ascii")),
            )
            res2 = await collect_linux_host_async(req2, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(res2.os_info["id"], "debian")
            self.assertIsNone(req2.auth.passphrase)

            # 3. Encrypted OpenSSH RSA key with temporary passphrase
            enc_rsa = self.client_rsa.export_private_key("openssh", passphrase=self.temp_passphrase).decode("ascii")
            req3 = SSHCollectRequest(
                device_id="dev-loop-rsa-enc",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_private_key(enc_rsa, passphrase=self.temp_passphrase.decode("ascii")),
            )
            res3 = await collect_linux_host_async(req3, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(res3.os_info["id"], "debian")

            # 4. Wrong passphrase rejected without leaking key
            req_bad = SSHCollectRequest(
                device_id="dev-loop-badpass",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_private_key(enc_ed, passphrase="wrong-ephemeral-passphrase"),
            )
            with self.assertRaises(SSHCollectError) as ctx:
                await collect_linux_host_async(req_bad, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx.exception.code, "invalid_credential")
            self.assertEqual(ctx.exception.http_status, 401)
            self.assertNotIn("wrong-ephemeral-passphrase", ctx.exception.message)

            # 5. Missing passphrase on encrypted OpenSSH key rejected with 401
            req_nopass = SSHCollectRequest(
                device_id="dev-loop-nopass",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_private_key(enc_ed),
            )
            with self.assertRaises(SSHCollectError) as ctx_np:
                await collect_linux_host_async(req_nopass, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx_np.exception.code, "invalid_credential")
            self.assertEqual(ctx_np.exception.http_status, 401)
            self.assertEqual(stats["password_attempts"], 0)
        finally:
            server.close()
            await server.wait_closed()

    async def test_unknown_and_changed_host_key_abort_before_any_auth(self):
        # Server presents rotated alt_host_key while client expects server_fp
        server, port, stats = await self._start_server(
            host_key=self.alt_host_key,
            allowed_password=self.temp_password,
        )
        try:
            req = SSHCollectRequest(
                device_id="dev-loop-rotated",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_password(self.temp_password),
            )
            with self.assertRaises(SSHCollectError) as ctx:
                await collect_linux_host_async(req, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx.exception.code, "host_key_mismatch")
            self.assertEqual(ctx.exception.http_status, 409)
            self.assertEqual(
                ctx.exception.details["observedFingerprint"],
                self.alt_host_key.get_fingerprint("sha256"),
            )
            # Crucial: NO auth attempt sent when host key does not match!
            self.assertEqual(stats["password_attempts"], 0)
            self.assertEqual(stats["pubkey_attempts"], 0)
            self.assertEqual(stats["commands"], [])
            self.assertIsNone(req.auth.password)
        finally:
            server.close()
            await server.wait_closed()

    async def test_host_key_type_mismatch_rejected(self):
        server, port, stats = await self._start_server(allowed_password=self.temp_password)
        try:
            req = SSHCollectRequest(
                device_id="dev-loop-ktype",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                expected_host_key_type="ecdsa-sha2-nistp256",
                auth=SSHAuth.with_password(self.temp_password),
            )
            with self.assertRaises(SSHCollectError) as ctx:
                await collect_linux_host_async(req, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx.exception.code, "host_key_type_mismatch")
            self.assertEqual(stats["password_attempts"], 0)
        finally:
            server.close()
            await server.wait_closed()

    async def test_wrong_password_and_wrong_key_do_not_fallback(self):
        server, port, stats = await self._start_server(
            allowed_password=self.temp_password,
            allowed_pubkeys=[self.client_ed25519],
        )
        try:
            # Wrong password -> 1 attempt only, no pubkey fallback
            req_pw = SSHCollectRequest(
                device_id="dev-loop-wrongpw",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_password("wrong-ephemeral-password"),
            )
            with self.assertRaises(SSHCollectError) as ctx1:
                await collect_linux_host_async(req_pw, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx1.exception.code, "auth_failed")
            self.assertEqual(ctx1.exception.http_status, 401)
            self.assertEqual(stats["password_attempts"], 1)
            self.assertEqual(stats["pubkey_attempts"], 0)

            # Wrong key -> 1 attempt only, no password fallback
            wrong_pem = self.wrong_client_key.export_private_key("openssh").decode("ascii")
            req_k = SSHCollectRequest(
                device_id="dev-loop-wrongkey",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_private_key(wrong_pem),
            )
            with self.assertRaises(SSHCollectError) as ctx2:
                await collect_linux_host_async(req_k, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx2.exception.code, "auth_failed")
            self.assertEqual(stats["password_attempts"], 1)
            self.assertEqual(stats["pubkey_attempts"], 1)
        finally:
            server.close()
            await server.wait_closed()

    async def test_timeout_and_output_limits_and_abnormal_output(self):
        # 1. Timeout
        s1, p1, _ = await self._start_server(allowed_password=self.temp_password, sleep_seconds=2.5)
        try:
            req_t = SSHCollectRequest(
                device_id="dev-loop-timeout",
                host="127.0.0.1",
                port=p1,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_password(self.temp_password),
                limits=CollectLimits(connect_timeout=2.0, auth_timeout=2.0, command_timeout=1.0, total_timeout=1.5),
            )
            with self.assertRaises(SSHCollectError) as ctx_t:
                await collect_linux_host_async(req_t, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx_t.exception.code, "timeout")
            self.assertEqual(ctx_t.exception.http_status, 504)
        finally:
            s1.close()
            await s1.wait_closed()

        # 2. Oversized stdout
        s2, p2, _ = await self._start_server(allowed_password=self.temp_password, stdout_payload="X" * 4096)
        try:
            req_o = SSHCollectRequest(
                device_id="dev-loop-bigout",
                host="127.0.0.1",
                port=p2,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_password(self.temp_password),
                limits=CollectLimits(max_stdout_bytes=1024),
            )
            with self.assertRaises(SSHCollectError) as ctx_o:
                await collect_linux_host_async(req_o, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx_o.exception.code, "output_limit_exceeded")
        finally:
            s2.close()
            await s2.wait_closed()

        # 3. Oversized stderr
        s3, p3, _ = await self._start_server(allowed_password=self.temp_password, stderr_payload="E" * 1024)
        try:
            req_e = SSHCollectRequest(
                device_id="dev-loop-bigerr",
                host="127.0.0.1",
                port=p3,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_password(self.temp_password),
                limits=CollectLimits(max_stderr_bytes=256),
            )
            with self.assertRaises(SSHCollectError) as ctx_e:
                await collect_linux_host_async(req_e, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx_e.exception.code, "output_limit_exceeded")
        finally:
            s3.close()
            await s3.wait_closed()

        # 4. Malformed output over real SSH
        s4, p4, _ = await self._start_server(allowed_password=self.temp_password, stdout_payload="garbage output\n")
        try:
            req_m = SSHCollectRequest(
                device_id="dev-loop-badout",
                host="127.0.0.1",
                port=p4,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_password(self.temp_password),
            )
            with self.assertRaises(SSHCollectError) as ctx_m:
                await collect_linux_host_async(req_m, policy=LOOPBACK_TEST_POLICY, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx_m.exception.code, "malformed_output")
        finally:
            s4.close()
            await s4.wait_closed()

    async def test_default_policy_blocks_loopback_even_with_valid_server(self):
        server, port, stats = await self._start_server(allowed_password=self.temp_password)
        try:
            req = SSHCollectRequest(
                device_id="dev-loop-blocked",
                host="127.0.0.1",
                port=port,
                username="labread",
                expected_fingerprint=self.server_fp,
                auth=SSHAuth.with_password(self.temp_password),
            )
            with self.assertRaises(SSHCollectError) as ctx:
                await collect_linux_host_async(req, bound_addresses=["127.0.0.1"])
            self.assertEqual(ctx.exception.code, "target_not_allowed")
            self.assertEqual(stats["password_attempts"], 0)
            self.assertEqual(stats["commands"], [])
        finally:
            server.close()
            await server.wait_closed()


if __name__ == "__main__":
    unittest.main()
