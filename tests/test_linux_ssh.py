"""Linux SSH 只读采集模块离线单元测试（仅使用合成数据、mock 传输与临时 SQLite）。"""

from __future__ import annotations

import logging
from pathlib import Path
import tempfile
import threading
import time
import unittest

from lan.linux_ssh import (
    CollectLimits,
    ConcurrencyLimiter,
    ProbeOutput,
    READ_ONLY_LINUX_PROBE_COMMAND,
    READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND,
    SSHAuth,
    SSHCollectError,
    SSHCollectRequest,
    TargetPolicy,
    collect_linux_host,
    parse_collect_request,
    stable_service_id,
)
from lan.schema import APIError, ID_PATTERN
from lan.ssh_policy import redact_sensitive_text, strip_control_and_ansi
from lan.store import InventoryStore

TEST_FP = "SHA256:" + ("A" * 43)
OTHER_FP = "SHA256:" + ("B" * 43)
SYNTH_KEY_TEXT = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "SYNTHETIC-NOT-A-REAL-KEY-MATERIAL\n"
    "-----END OPENSSH PRIVATE KEY-----\n"
)


def _sample_output(
    *,
    sysname: str = "Linux",
    nodename: str = "lab-debian-01",
    release: str = "6.6.15-amd64",
    machine: str = "x86_64",
    host_time: str = "2027-01-01T12:00:00Z",
    os_file: str = "/etc/os-release",
    os_body: str = 'PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\nID=debian\nVERSION_ID="12"\n',
    systemd_body: str | None = (
        "AVAILABLE=1\n"
        "ACTIVE=1\n"
        "ssh.service loaded active running OpenBSD Secure Shell server\n"
        "backup-job.service loaded active exited Nightly backup oneshot\n"
        "old-cron.service loaded inactive dead Old cron unit\n"
        "broken.service loaded failed failed Broken demo unit\n"
        "timer-wait.service loaded active waiting Waiting demo unit\n"
        "ghost.service not-found inactive dead Missing ref\n"
        "secret-note.service loaded active running API_KEY=super_secret_value_123 Bearer abcdef123456\n"
        "__LAN_RC__=0\n"
    ),
    fallback_body: str = "MANAGER=SKIPPED_SYSTEMD\n__LAN_RC__=0\n",
    listeners_body: str = (
        "AVAILABLE=1\n"
        'LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=42,fd=3))\n'
        "__LAN_RC__=0\n"
    ),
    containers_body: str = (
        "AVAILABLE=1\n"
        "aabbccddeeff1122\tproxy-edge\tnginx:1.27\trunning\tUp 2 hours\t0.0.0.0:8080->80/tcp\n"
        "1122334455667788\tbatch-done\talpine:3.20\texited\tExited (0) 5 minutes ago\t\n"
        "__LAN_RC__=0\n"
    ),
) -> str:
    sys_sec = systemd_body if systemd_body is not None else "AVAILABLE=0\nACTIVE=0\n__LAN_RC__=127\n"
    return (
        "===LAN_SSH_V1:META===\n"
        f"TIME={host_time}\n"
        "UID=1000\n"
        "===LAN_SSH_V1:UNAME===\n"
        f"SYSNAME={sysname}\n"
        f"NODENAME={nodename}\n"
        f"RELEASE={release}\n"
        f"MACHINE={machine}\n"
        "===LAN_SSH_V1:OS_RELEASE===\n"
        f"FILE={os_file}\n"
        f"{os_body}"
        "__LAN_RC__=0\n"
        "===LAN_SSH_V1:SYSTEMD===\n"
        f"{sys_sec}"
        "===LAN_SSH_V1:FALLBACK===\n"
        f"{fallback_body}"
        "===LAN_SSH_V1:LISTENERS===\n"
        f"{listeners_body}"
        "===LAN_SSH_V1:CONTAINERS===\n"
        f"{containers_body}"
    )


class FakeTransport:
    def __init__(self, stdout: str, *, fp: str = TEST_FP, key_type: str = "ssh-ed25519",
                 stdout_truncated: bool = False, exc: Exception | None = None, delay: float = 0.0):
        self.stdout = stdout
        self.fp = fp
        self.key_type = key_type
        self.stdout_truncated = stdout_truncated
        self.exc = exc
        self.delay = delay
        self.commands: list[str] = []

    async def execute_probe(self, request: SSHCollectRequest, command: str) -> ProbeOutput:
        self.commands.append(command)
        if self.delay:
            import asyncio
            await asyncio.sleep(self.delay)
        if self.exc is not None:
            raise self.exc
        return ProbeOutput(
            stdout=self.stdout,
            host_key_fingerprint=self.fp,
            host_key_type=self.key_type,
            exit_status=0,
            elapsed_ms=12,
            stdout_truncated=self.stdout_truncated,
        )


def _base_payload(**overrides):
    data = {
        "deviceId": "dev-linux-01",
        "host": "192.168.10.20",
        "port": 22,
        "username": "readonly_user",
        "expectedFingerprint": TEST_FP,
        "auth": {"method": "password", "password": "synthetic-password-only"},
        "revision": 1,
        "source": "linux-ssh",
    }
    data.update(overrides)
    return data


class PolicyAndValidationTests(unittest.TestCase):
    def test_private_targets_allowed_and_unsafe_targets_rejected(self):
        policy = TargetPolicy()
        for ok_ip in ("10.0.0.10", "172.16.5.4", "192.168.1.50", "fd00::10"):
            self.assertEqual(str(policy.validate(ok_ip)), ok_ip if ":" not in ok_ip else "fd00::10")

        bad_targets = [
            "127.0.0.1",
            "::1",
            "::ffff:127.0.0.1",
            "::ffff:8.8.8.8",
            "0.0.0.0",
            "::",
            "169.254.169.254",
            "100.100.100.200",
            "fe80::1",
            "224.0.0.1",
            "ff02::1",
            "255.255.255.255",
            "8.8.8.8",
            "192.0.2.10",
            "host.example.com",
            "localhost",
            "fe80::1%eth0",
            "192.168.1.1 ",
        ]
        for target in bad_targets:
            with self.subTest(target=target):
                with self.assertRaises(SSHCollectError):
                    policy.validate(target)

    def test_bound_addresses_prevents_address_jump(self):
        policy = TargetPolicy()
        self.assertEqual(
            str(policy.validate("192.168.10.20", bound_addresses=["192.168.10.20", "10.0.0.20"])),
            "192.168.10.20",
        )
        with self.assertRaises(SSHCollectError) as ctx:
            policy.validate("192.168.10.99", bound_addresses=["192.168.10.20"])
        self.assertEqual(ctx.exception.code, "target_not_bound")
        self.assertEqual(ctx.exception.http_status, 403)

    def test_request_rejects_forbidden_keys_and_bad_credentials(self):
        for bad_key in ("command", "cmd", "exec", "shell", "sudo", "proxy", "tunnel", "agent",
                        "config", "knownHosts", "allow_loopback", "keyPath"):
            with self.subTest(bad_key=bad_key):
                payload = _base_payload()
                payload[bad_key] = "x"
                with self.assertRaises(SSHCollectError) as ctx:
                    parse_collect_request(payload)
                self.assertEqual(ctx.exception.code, "forbidden_field")

        # Missing/weak/wildcard fingerprints
        for fp in ("", None, "MD5:aa:bb:cc", "*", "SHA256:short"):
            with self.subTest(fp=fp):
                with self.assertRaises(SSHCollectError):
                    parse_collect_request(_base_payload(expectedFingerprint=fp))

        # Bad usernames and ports
        for uname in ("", "-bad", "root;id", "user name", "a" * 40):
            with self.subTest(uname=uname):
                with self.assertRaises(SSHCollectError):
                    parse_collect_request(_base_payload(username=uname))
        for port in (0, 65536, True, "22"):
            with self.subTest(port=port):
                with self.assertRaises(SSHCollectError):
                    parse_collect_request(_base_payload(port=port))

        # Mutual exclusivity of password and private key
        with self.assertRaises(SSHCollectError):
            parse_collect_request(_base_payload(auth={
                "method": "password",
                "password": "synthetic-password-only",
                "privateKey": SYNTH_KEY_TEXT,
            }))
        with self.assertRaises(SSHCollectError):
            parse_collect_request(_base_payload(auth={
                "method": "private_key",
                "privateKey": "/home/user/.ssh/id_ed25519",
            }))

    def test_secret_redaction_and_repr_safety(self):
        req = parse_collect_request(_base_payload(auth={
            "method": "password",
            "password": "VERY_SECRET_TEST_PW_987",
        }))
        self.assertNotIn("VERY_SECRET_TEST_PW_987", repr(req))
        self.assertNotIn("VERY_SECRET_TEST_PW_987", str(req))
        self.assertNotIn("VERY_SECRET_TEST_PW_987", repr(req.auth))

        key_req = parse_collect_request(_base_payload(auth={
            "method": "private_key",
            "privateKey": SYNTH_KEY_TEXT,
            "passphrase": "KEY_PASS_SECRET_654",
        }))
        self.assertNotIn("SYNTHETIC-NOT-A-REAL-KEY-MATERIAL", repr(key_req))
        self.assertNotIn("KEY_PASS_SECRET_654", repr(key_req.auth))
        key_req.clear_secrets()
        self.assertIsNone(key_req.auth.private_key)
        self.assertIsNone(key_req.auth.passphrase)

        scrubbed = redact_sensitive_text(
            "PASSWORD=abc123 Bearer eyJhbGciOiJIUzI1NiJ9 https://alice:s3cr3t@example.local/ "
            f"{SYNTH_KEY_TEXT}"
        )
        self.assertNotIn("abc123", scrubbed)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", scrubbed)
        self.assertNotIn("s3cr3t", scrubbed)
        self.assertNotIn("SYNTHETIC-NOT-A-REAL-KEY-MATERIAL", scrubbed)
        self.assertEqual(strip_control_and_ansi("\x1b[31mhi\x1b[0m\x00\x07"), "hi")

    def test_concurrency_limiter(self):
        limiter = ConcurrencyLimiter(max_global=2, max_per_device=1)
        entered = threading.Event()
        release = threading.Event()
        errors: list[str] = []

        def hold(dev: str):
            with limiter.acquire(dev):
                entered.set()
                release.wait(timeout=2)

        t1 = threading.Thread(target=hold, args=("dev-a",))
        t1.start()
        self.assertTrue(entered.wait(timeout=1))
        with self.assertRaises(SSHCollectError) as ctx:
            with limiter.acquire("dev-a"):
                pass
        self.assertEqual(ctx.exception.code, "concurrency_limited")
        self.assertEqual(ctx.exception.http_status, 429)

        with limiter.acquire("dev-b"):
            with self.assertRaises(SSHCollectError) as ctx_g:
                with limiter.acquire("dev-c"):
                    errors.append("unexpected")
            self.assertEqual(ctx_g.exception.code, "concurrency_limited")
        release.set()
        t1.join(timeout=2)
        self.assertEqual(errors, [])


class CollectorAndParserTests(unittest.TestCase):
    def test_collect_systemd_and_containers_produces_valid_linux_report(self):
        req = parse_collect_request(_base_payload(), bound_addresses=["192.168.10.20"])
        transport = FakeTransport(_sample_output())
        with self.assertLogs("lan.linux_ssh", level=logging.INFO) as logs:
            result = collect_linux_host(
                req,
                transport=transport,
                bound_addresses=["192.168.10.20"],
                clock=lambda: "2027-01-01T12:00:05+00:00",
            )

        self.assertEqual(transport.commands, [READ_ONLY_LINUX_PROBE_COMMAND])
        # Verify credential cleared after call
        self.assertIsNone(req.auth.password)
        # Verify log safety
        joined_logs = "\n".join(logs.output)
        self.assertNotIn("synthetic-password-only", joined_logs)
        self.assertNotIn("super_secret_value_123", joined_logs)
        self.assertNotIn(READ_ONLY_LINUX_PROBE_COMMAND, joined_logs)

        self.assertEqual(result.os_info["id"], "debian")
        self.assertEqual(result.os_info["version"], "12")
        self.assertEqual(result.os_info["kernel"], "6.6.15-amd64")
        self.assertEqual(result.os_info["cpuArch"], "x86_64")
        self.assertEqual(result.os_info["confidence"], "confirmed")
        self.assertEqual(result.service_manager, "systemd")
        self.assertEqual(result.system_services_status, "complete")
        self.assertEqual(result.container_services_status, "complete")
        self.assertTrue(result.services_complete)
        # addresses must be omitted so existing multi-homed addresses are preserved
        self.assertNotIn("addresses", result.report_payload["report"])
        self.assertTrue(result.report_payload["report"]["servicesCollected"])

        by_name = {s["name"]: s for s in result.services}
        self.assertEqual(by_name["ssh.service"]["state"], "running")
        self.assertEqual(by_name["ssh.service"]["endpoint"], "0.0.0.0:22")
        self.assertEqual(by_name["ssh.service"]["environment"], "宿主")
        self.assertEqual(by_name["backup-job.service"]["state"], "completed")
        self.assertEqual(by_name["old-cron.service"]["state"], "idle")
        self.assertEqual(by_name["broken.service"]["state"], "failed")
        self.assertEqual(by_name["timer-wait.service"]["state"], "registered")
        self.assertNotIn("ghost.service", by_name)

        # Container separated from host; explicit Exited (0) maps to completed
        self.assertEqual(by_name["proxy-edge"]["environment"], "容器")
        self.assertEqual(by_name["proxy-edge"]["type"], "容器服务")
        self.assertEqual(by_name["proxy-edge"]["endpoint"], "192.168.10.20:8080")
        self.assertEqual(by_name["batch-done"]["state"], "completed")
        self.assertEqual(
            result.service_details[by_name["batch-done"]["id"]]["status"],
            "Exited (0) 5 minutes ago",
        )

        # Secret scrubbed from metadata description too
        secret_sid = by_name["secret-note.service"]["id"]
        self.assertNotIn("super_secret_value_123", result.service_details[secret_sid]["description"])
        self.assertNotIn("abcdef123456", result.service_details[secret_sid]["description"])

        # Deterministic globally unique IDs
        for svc in result.services:
            self.assertRegex(svc["id"], ID_PATTERN)
        self.assertEqual(
            stable_service_id("dev-a", "systemd", "nginx.service"),
            stable_service_id("dev-a", "systemd", "NGINX.SERVICE"),
        )
        self.assertNotEqual(
            stable_service_id("dev-a", "systemd", "nginx.service"),
            stable_service_id("dev-b", "systemd", "nginx.service"),
        )
        self.assertNotEqual(
            stable_service_id("dev-a", "systemd", "nginx"),
            stable_service_id("dev-a", "docker", "nginx"),
        )

    def test_container_exit_code_state_mapping_does_not_guess_by_name(self):
        out = _sample_output(
            containers_body=(
                "AVAILABLE=1\n"
                "0101010101010101\tbatch-done\talpine:3.20\texited\tExited (0) 5 minutes ago\t\n"
                "0202020202020202\tnginx-oneshot\tnginx:1.27\texited\tExited (0)\t\n"
                "0303030303030303\tansi-clean\talpine:3.20\texited\t\x1b[32mExited (0)\x1b[0m Less than a second ago\t\n"
                "0404040404040404\tbackup-job-fail\talpine:3.20\texited\tExited (1) 2 minutes ago\t\n"
                "0505050505050505\tbatch-oom\talpine:3.20\texited\tExited (137) 1 minute ago\t\n"
                "0606060606060606\tbatch-leading-zero\talpine:3.20\texited\tExited (00) 1 minute ago\t\n"
                "0707070707070707\tbatch-padded-code\talpine:3.20\texited\tExited (01) 1 minute ago\t\n"
                "0808080808080808\tbatch-malformed-code\talpine:3.20\texited\tExited () 1 minute ago\t\n"
                "0909090909090909\tbatch-suffix-noise\talpine:3.20\texited\tExited (0)abc\t\n"
                "0a0a0a0a0a0a0a0a\tbatch-unanchored\talpine:3.20\texited\tFailed after Exited (0) 1 minute ago\t\n"
                "0b0b0b0b0b0b0b0b\tbatch-empty-status\talpine:3.20\texited\t\t\n"
                "0c0c0c0c0c0c0c0c\tdead-with-zero\talpine:3.20\tdead\tExited (0) 1 minute ago\t\n"
                "0d0d0d0d0d0d0d0d\tpaused-with-zero\talpine:3.20\tpaused\tExited (0) 1 minute ago\t\n"
                "0e0e0e0e0e0e0e0e\trestarting-ctr\talpine:3.20\trestarting\tRestarting (1) 5 seconds ago\t\n"
                "0f0f0f0f0f0f0f0f\tcreated-ctr\talpine:3.20\tcreated\tCreated\t\n"
                "1010101010101010\tmystery-ctr\talpine:3.20\tbogus\tWeird state\t\n"
                "__LAN_RC__=0\n"
            )
        )
        result = collect_linux_host(
            parse_collect_request(_base_payload()),
            transport=FakeTransport(out),
            clock=lambda: "2027-01-01T12:00:05+00:00",
        )
        by_name = {s["name"]: s for s in result.services}
        expected = {
            "batch-done": "completed",
            "nginx-oneshot": "completed",
            "ansi-clean": "completed",
            "backup-job-fail": "failed",
            "batch-oom": "failed",
            "batch-leading-zero": "stopped",
            "batch-padded-code": "stopped",
            "batch-malformed-code": "stopped",
            "batch-suffix-noise": "stopped",
            "batch-unanchored": "stopped",
            "batch-empty-status": "stopped",
            "dead-with-zero": "failed",
            "paused-with-zero": "unknown",
            "restarting-ctr": "unknown",
            "created-ctr": "registered",
            "mystery-ctr": "unknown",
        }
        for name, state in expected.items():
            with self.subTest(container=name):
                self.assertEqual(by_name[name]["state"], state)

    def test_systemd_idle_masked_and_failed_classification(self):
        out = _sample_output(
            systemd_body=(
                "AVAILABLE=1\n"
                "ACTIVE=1\n"
                "alsa-state.service loaded inactive dead Manage Sound Card State\n"
                "anacron.service loaded inactive dead Run anacron jobs\n"
                "apt-daily.service loaded inactive dead Daily apt download activities\n"
                "masked-demo.service masked inactive dead Masked unit\n"
                "real-fail.service loaded failed failed Real failed unit\n"
                "oneshot-done.service loaded active exited Oneshot completed\n"
                "ssh.service loaded active running OpenBSD Secure Shell server\n"
                "__LAN_RC__=0\n"
            )
        )
        result = collect_linux_host(
            parse_collect_request(_base_payload()),
            transport=FakeTransport(out),
            clock=lambda: "2027-01-01T12:00:05+00:00",
        )
        by_name = {s["name"]: s for s in result.services}
        self.assertEqual(by_name["alsa-state.service"]["state"], "idle")
        self.assertEqual(by_name["anacron.service"]["state"], "idle")
        self.assertEqual(by_name["apt-daily.service"]["state"], "idle")
        self.assertEqual(by_name["masked-demo.service"]["state"], "idle")
        self.assertEqual(by_name["real-fail.service"]["state"], "failed")
        self.assertEqual(by_name["oneshot-done.service"]["state"], "completed")
        self.assertEqual(by_name["ssh.service"]["state"], "running")

    def test_expected_state_preserved_across_report_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            created = store.create_device({
                "id": "dev-exp-01",
                "name": "Synthetic Host",
                "kind": "服务器",
                "group": "服务主机",
            })
            # 1. Initial report establishes report-owned worker.service & alsa-state.service
            out1 = _sample_output(
                systemd_body=(
                    "AVAILABLE=1\n"
                    "ACTIVE=1\n"
                    "worker.service loaded active running Worker unit\n"
                    "alsa-state.service loaded inactive dead Manage Sound Card State\n"
                    "__LAN_RC__=0\n"
                ),
                containers_body="AVAILABLE=0\n__LAN_RC__=127\n",
            )
            res1 = collect_linux_host(
                parse_collect_request(_base_payload(revision=created["device"]["revision"])),
                transport=FakeTransport(out1),
                clock=lambda: "2027-01-01T12:00:00+00:00",
            )
            imp1 = store.import_report("dev-exp-01", res1.report_payload)
            self.assertEqual(imp1["status"], "applied")

            # 2. Operator sets expectedState="running" on report-owned worker.service without breaking report ownership
            svcs = []
            for s in imp1["device"]["services"]:
                entry = {
                    "id": s["id"],
                    "name": s["name"],
                    "type": s["type"],
                    "version": s["version"],
                    "environment": s["environment"],
                    "endpoint": s["endpoint"],
                    "source": s["source"],
                    "at": s["at"],
                    "pinned": s["pinned"],
                    "state": s.get("lastState") or s["state"],
                    "expectedState": "running" if s["name"] == "worker.service" else s.get("expectedState"),
                    "confirmation": s["confirmation"],
                    "checks": s["checks"],
                }
                svcs.append(entry)
            updated = store.update_device("dev-exp-01", {
                "revision": imp1["device"]["revision"],
                "services": svcs,
            })
            worker_after_put = next(s for s in updated["device"]["services"] if s["name"] == "worker.service")
            self.assertEqual(worker_after_put["origin"], "report")
            self.assertEqual(worker_after_put["expectedState"], "running")

            # 3. Later report observes worker.service as inactive dead -> state becomes idle, expectedState stays running!
            out2 = _sample_output(
                systemd_body=(
                    "AVAILABLE=1\n"
                    "ACTIVE=1\n"
                    "worker.service loaded inactive dead Worker unit\n"
                    "alsa-state.service loaded inactive dead Manage Sound Card State\n"
                    "__LAN_RC__=0\n"
                ),
                containers_body="AVAILABLE=0\n__LAN_RC__=127\n",
            )
            res2 = collect_linux_host(
                parse_collect_request(_base_payload(revision=updated["device"]["revision"])),
                transport=FakeTransport(out2),
                clock=lambda: "2027-01-01T12:05:00+00:00",
            )
            imp2 = store.import_report("dev-exp-01", res2.report_payload)
            self.assertEqual(imp2["status"], "applied")
            by_name = {s["name"]: s for s in imp2["device"]["services"]}
            self.assertEqual(by_name["worker.service"]["state"], "idle")
            self.assertEqual(by_name["worker.service"]["expectedState"], "running")
            self.assertEqual(by_name["alsa-state.service"]["state"], "idle")
            self.assertIsNone(by_name["alsa-state.service"]["expectedState"])

    def test_docker_permission_denied_marks_partial_and_no_fake_services(self):
        req = parse_collect_request(_base_payload())
        out = _sample_output(
            containers_body=(
                "AVAILABLE=1\n"
                "permission denied while trying to connect to the Docker daemon socket\n"
                "__LAN_RC__=1\n"
            )
        )
        result = collect_linux_host(
            req,
            transport=FakeTransport(out),
            clock=lambda: "2027-01-01T12:00:05+00:00",
        )
        self.assertEqual(result.system_services_status, "complete")
        self.assertEqual(result.container_services_status, "permission_denied")
        self.assertFalse(result.services_complete)
        # Must NOT declare servicesCollected=True when containers failed due to permission
        self.assertNotIn("servicesCollected", result.report_payload["report"])
        self.assertTrue(all(s["environment"] == "宿主" for s in result.services))
        self.assertTrue(any("Docker" in msg for msg in result.limitations))

    def test_no_systemd_with_openrc_and_with_no_manager(self):
        # OpenRC fallback (Alpine)
        out_rc = _sample_output(
            os_file="/usr/lib/os-release",
            os_body='PRETTY_NAME="Alpine Linux v3.20"\nID=alpine\nVERSION_ID=3.20.0\n',
            systemd_body=None,
            fallback_body=(
                "MANAGER=openrc\n"
                " sshd                                [  started  ]\n"
                " crond                               [  stopped  ]\n"
                "__LAN_RC__=0\n"
            ),
            containers_body="AVAILABLE=0\n__LAN_RC__=127\n",
        )
        res_rc = collect_linux_host(
            parse_collect_request(_base_payload()),
            transport=FakeTransport(out_rc),
            clock=lambda: "2027-01-01T12:00:05+00:00",
        )
        self.assertEqual(res_rc.os_info["id"], "alpinelinux")
        self.assertEqual(res_rc.service_manager, "openrc")
        self.assertEqual(res_rc.system_services_status, "partial")
        self.assertFalse(res_rc.services_complete)
        self.assertNotIn("servicesCollected", res_rc.report_payload["report"])

        # No service manager at all -> MUST NOT report servicesCollected=True, services=[]
        out_none = _sample_output(
            systemd_body=None,
            fallback_body="MANAGER=none\n__LAN_RC__=127\n",
            containers_body="AVAILABLE=0\n__LAN_RC__=127\n",
        )
        res_none = collect_linux_host(
            parse_collect_request(_base_payload()),
            transport=FakeTransport(out_none),
            clock=lambda: "2027-01-01T12:00:05+00:00",
        )
        self.assertEqual(res_none.system_services_status, "unavailable")
        self.assertFalse(res_none.services_complete)
        self.assertIs(res_none.report_payload["report"]["servicesCollected"], False)
        self.assertNotIn("services", res_none.report_payload["report"])

    def test_genuinely_empty_systemd_allows_complete_empty_list(self):
        out_empty = _sample_output(
            systemd_body="AVAILABLE=1\nACTIVE=1\n__LAN_RC__=0\n",
            containers_body="AVAILABLE=0\n__LAN_RC__=127\n",
        )
        res = collect_linux_host(
            parse_collect_request(_base_payload()),
            transport=FakeTransport(out_empty),
            clock=lambda: "2027-01-01T12:00:05+00:00",
        )
        self.assertTrue(res.services_complete)
        self.assertIs(res.report_payload["report"]["servicesCollected"], True)
        self.assertEqual(res.report_payload["report"]["services"], [])

    def test_fingerprint_mismatch_non_linux_and_malformed_and_spoofed_marker(self):
        # Fingerprint mismatch from transport
        req = parse_collect_request(_base_payload())
        with self.assertRaises(SSHCollectError) as ctx:
            collect_linux_host(req, transport=FakeTransport(_sample_output(), fp=OTHER_FP))
        self.assertEqual(ctx.exception.code, "host_key_mismatch")
        self.assertIsNone(req.auth.password)

        # Non-Linux OS rejected
        with self.assertRaises(SSHCollectError) as ctx2:
            collect_linux_host(
                parse_collect_request(_base_payload()),
                transport=FakeTransport(_sample_output(sysname="Darwin")),
            )
        self.assertEqual(ctx2.exception.code, "unsupported_os")

        # Truncated output rejected
        with self.assertRaises(SSHCollectError) as ctx3:
            collect_linux_host(
                parse_collect_request(_base_payload()),
                transport=FakeTransport(_sample_output(), stdout_truncated=True),
            )
        self.assertEqual(ctx3.exception.code, "output_limit_exceeded")

        # Malformed output missing sections
        with self.assertRaises(SSHCollectError) as ctx4:
            collect_linux_host(
                parse_collect_request(_base_payload()),
                transport=FakeTransport("banner noise only"),
            )
        self.assertEqual(ctx4.exception.code, "malformed_output")

        # Spoofed earlier section marker inside systemd must NOT overwrite OS_RELEASE
        spoofed = _sample_output(
            systemd_body=(
                "AVAILABLE=1\nACTIVE=1\n"
                "===LAN_SSH_V1:OS_RELEASE===\n"
                "ID=ubuntu\nPRETTY_NAME=FakeUbuntu\n"
                "ssh.service loaded active running SSH\n"
                "__LAN_RC__=0\n"
            ),
            containers_body="AVAILABLE=0\n__LAN_RC__=127\n",
        )
        res = collect_linux_host(
            parse_collect_request(_base_payload()),
            transport=FakeTransport(spoofed),
            clock=lambda: "2027-01-01T12:00:05+00:00",
        )
        self.assertEqual(res.os_info["id"], "debian")
        self.assertEqual(res.system_services_status, "partial")

    def test_skewed_host_time_warns_and_include_containers_false(self):
        req = parse_collect_request(_base_payload(includeContainers=False))
        transport = FakeTransport(_sample_output(host_time="2026-01-01T00:00:00Z"))
        res = collect_linux_host(
            req,
            transport=transport,
            clock=lambda: "2027-01-01T12:00:00+00:00",
        )
        self.assertEqual(transport.commands, [READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND])
        self.assertEqual(res.container_services_status, "skipped")
        self.assertTrue(any("偏差" in w for w in res.warnings))

    def test_end_to_end_store_persistence_preserves_manual_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            created = store.create_device({
                "id": "dev-linux-01",
                "name": "测试 Linux 主机",
                "group": "服务主机",
                "addresses": ["192.168.10.20", "10.0.0.20"],
                "services": [
                    {
                        "id": "svc-manual-ha",
                        "name": "Home Assistant",
                        "type": "应用服务",
                        "environment": "容器",
                        "endpoint": "192.168.10.20:8123",
                        "state": "running",
                        "confirmation": "manual",
                    }
                ],
            })
            dev = created["device"]
            self.assertEqual(dev["revision"], 1)

            # 1. Full SSH collect & import
            req1 = parse_collect_request(
                _base_payload(revision=dev["revision"]),
                bound_addresses=dev["addresses"],
            )
            res1 = collect_linux_host(
                req1,
                transport=FakeTransport(_sample_output()),
                bound_addresses=dev["addresses"],
                clock=lambda: "2027-01-01T12:00:00+00:00",
            )
            imp1 = store.import_report("dev-linux-01", res1.report_payload)
            self.assertEqual(imp1["status"], "applied")
            self.assertTrue(imp1["applied"])
            dev1 = imp1["device"]
            # Multi-homed addresses preserved!
            self.assertEqual(set(dev1["addresses"]), {"192.168.10.20", "10.0.0.20"})
            # Manual service preserved!
            ids1 = {s["id"] for s in dev1["services"]}
            self.assertIn("svc-manual-ha", ids1)
            self.assertEqual(dev1["os"]["id"], "debian")
            self.assertEqual(dev1["os"]["confidence"], "confirmed")

            # 1b. Legacy stopped row (old DB data) remains readable and is updated cleanly on newer collect
            legacy_sid = stable_service_id("dev-linux-01", "docker", "batch-done")
            with store._write_tx() as conn:
                conn.execute(
                    "UPDATE services SET state='stopped' WHERE id=?",
                    (legacy_sid,),
                )
            legacy_dev = store.get_device_detail("dev-linux-01")["device"]
            legacy_by_name = {s["name"]: s for s in legacy_dev["services"]}
            self.assertEqual(legacy_by_name["batch-done"]["state"], "stopped")
            req_recollect = parse_collect_request(
                _base_payload(revision=legacy_dev["revision"]),
                bound_addresses=legacy_dev["addresses"],
            )
            res_recollect = collect_linux_host(
                req_recollect,
                transport=FakeTransport(_sample_output()),
                bound_addresses=legacy_dev["addresses"],
                clock=lambda: "2027-01-01T12:02:00+00:00",
            )
            imp_recollect = store.import_report("dev-linux-01", res_recollect.report_payload)
            self.assertEqual(imp_recollect["status"], "applied")
            recollect_by_name = {s["name"]: s for s in imp_recollect["device"]["services"]}
            self.assertEqual(recollect_by_name["batch-done"]["state"], "completed")
            # Update dev1 pointer for subsequent steps
            dev1 = imp_recollect["device"]

            # 2. Exact retry with same timestamp -> duplicate, no revision bump, no dup services
            req2 = parse_collect_request(
                _base_payload(revision=dev1["revision"]),
                bound_addresses=dev1["addresses"],
            )
            res2 = collect_linux_host(
                req2,
                transport=FakeTransport(_sample_output()),
                bound_addresses=dev1["addresses"],
                clock=lambda: "2027-01-01T12:02:00+00:00",
            )
            imp2 = store.import_report("dev-linux-01", res2.report_payload)
            self.assertEqual(imp2["status"], "duplicate")
            self.assertEqual(imp2["device"]["revision"], dev1["revision"])
            self.assertEqual(len(imp2["device"]["services"]), len(dev1["services"]))

            # 3. Partial report (Docker permission denied) -> must NOT delete previously collected container
            partial_out = _sample_output(
                containers_body="AVAILABLE=1\npermission denied\n__LAN_RC__=1\n"
            )
            req3 = parse_collect_request(
                _base_payload(revision=dev1["revision"]),
                bound_addresses=dev1["addresses"],
            )
            res3 = collect_linux_host(
                req3,
                transport=FakeTransport(partial_out),
                bound_addresses=dev1["addresses"],
                clock=lambda: "2027-01-01T12:05:00+00:00",
            )
            imp3 = store.import_report("dev-linux-01", res3.report_payload)
            self.assertEqual(imp3["status"], "applied")
            names3 = {s["name"] for s in imp3["device"]["services"]}
            self.assertIn("proxy-edge", names3)
            self.assertIn("Home Assistant", names3)

            # 4. Complete empty list ONLY cleans same-source linux-ssh services, never manual
            empty_out = _sample_output(
                systemd_body="AVAILABLE=1\nACTIVE=1\n__LAN_RC__=0\n",
                containers_body="AVAILABLE=0\n__LAN_RC__=127\n",
            )
            req4 = parse_collect_request(
                _base_payload(revision=imp3["device"]["revision"]),
                bound_addresses=imp3["device"]["addresses"],
            )
            res4 = collect_linux_host(
                req4,
                transport=FakeTransport(empty_out),
                bound_addresses=imp3["device"]["addresses"],
                clock=lambda: "2027-01-01T12:10:00+00:00",
            )
            imp4 = store.import_report("dev-linux-01", res4.report_payload)
            self.assertEqual(imp4["status"], "applied")
            self.assertEqual([s["id"] for s in imp4["device"]["services"]], ["svc-manual-ha"])

            # 5. Stale revision rejected
            with self.assertRaises(APIError) as ctx:
                store.import_report("dev-linux-01", res1.report_payload)
            self.assertEqual(ctx.exception.status, 409)

            # 6. Zero credentials leaked into SQLite database bytes
            db_bytes = (Path(tmp) / "lan.db").read_bytes()
            self.assertNotIn(b"synthetic-password-only", db_bytes)
            self.assertNotIn(b"super_secret_value_123", db_bytes)


if __name__ == "__main__":
    unittest.main()
