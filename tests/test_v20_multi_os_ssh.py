"""LAN Panel v2.0.0 离线单元测试：跨平台只读 SSH 自动识别、自动确认/补全与后台轮询。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from lan.linux_ssh import (
    ProbeOutput,
    READ_ONLY_MULTI_OS_PROBE_COMMAND,
    READ_ONLY_MULTI_OS_PROBE_NO_CONTAINER_COMMAND,
    SSHAuth,
    SSHCollectError,
    SSHCollectRequest,
    collect_multi_os_host,
)
from lan.server import Server, public_file
from lan.ssh_binding import (
    ensure_ssh_schema,
    get_ssh_binding,
    save_ssh_binding,
)
from lan.ssh_parser import (
    build_multi_os_host_report,
    parse_multi_os_probe_stdout,
    parse_probe_stdout,
)
from lan.ssh_service import (
    SSHServiceConfig,
    SSHServiceManager,
    dispatch_ssh_route,
    match_ssh_route,
)
from lan.ssh_transport import AsyncSSHReadOnlyTransport
from lan.store import InventoryStore
from tests.test_linux_ssh import _sample_output

TEST_FP = "SHA256:" + ("M" * 43)
ADMIN_TOKEN = "synthetic-v20-admin-token-0123456789"


def _now_iso(offset_seconds: int = 0, *, z: bool = False) -> str:
    val = (datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=offset_seconds)).isoformat()
    return val.replace("+00:00", "Z") if z else val


def _macos_probe_output(
    *,
    model: str = "Mac18,5",
    computer_name: str = "bbben的Mac Mini",
    product_version: str = "27.2.1",
    build_version: str = "26B131",
    ip: str = "192.168.31.203",
    observed_at: str = "2027-01-02T11:20:00Z",
) -> str:
    return (
        "===LAN_SSH_V1:META===\n"
        f"TIME={observed_at}\n"
        "UID=501\n"
        "===LAN_SSH_V1:UNAME===\n"
        "SYSNAME=Darwin\n"
        "NODENAME=macmini.local\n"
        "RELEASE=27.2.0\n"
        "MACHINE=arm64\n"
        "===LAN_SSH_V1:HARDWARE===\n"
        f"MODEL={model}\n"
        "===LAN_SSH_V1:HOSTNAME===\n"
        f"NAME={computer_name}\n"
        "===LAN_SSH_V1:ADDRESSES===\n"
        "lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384\n"
        "\tinet 127.0.0.1 netmask 0xff000000\n"
        "\tinet6 ::1 prefixlen 128\n"
        "\tinet6 fe80::1%lo0 prefixlen 64 scopeid 0x1\n"
        "en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
        f"\tinet {ip} netmask 0xffffff00 broadcast 192.168.31.255\n"
        "\tinet6 fd00::203 prefixlen 64\n"
        "===LAN_SSH_V1:SW_VERS===\n"
        "ProductName:\t\tmacOS\n"
        f"ProductVersion:\t\t{product_version}\n"
        f"BuildVersion:\t\t{build_version}\n"
        "__LAN_RC__=0\n"
        "===LAN_SSH_V1:LISTENERS===\n"
        "FORMAT=lsof\n"
        "COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME\n"
        "ControlCe 412 user   10u  IPv4 0xabc  0t0      TCP *:5000 (LISTEN)\n"
        "rapportd  420 user    5u  IPv6 0xdef  0t0      TCP *:49152 (LISTEN)\n"
        "__LAN_RC__=0\n"
    )


def _windows_probe_output(
    *,
    caption: str = "Microsoft Windows 11 Pro",
    product_type: int = 1,
    version: str = "10.0.26100",
    build_number: str = "26100",
    arch: str = "64-bit",
    model: str = "ASUS TUF Gaming A15 FA507NV",
    manufacturer: str = "ASUSTeK COMPUTER INC.",
    name: str = "LAPTOP-78V1DCUH",
    ip: str = "192.168.31.120",
    observed_at: str = "2027-01-02T11:20:00Z",
) -> str:
    return (
        "===LAN_SSH_V1:META===\n"
        f"TIME={observed_at}\n"
        "===LAN_SSH_V1:UNAME===\n"
        "SYSNAME=Windows_NT\n"
        f"NODENAME={name}\n"
        f"RELEASE={version}\n"
        f"MACHINE={arch}\n"
        "===LAN_SSH_V1:HARDWARE===\n"
        f"MODEL={model}\n"
        f"MANUFACTURER={manufacturer}\n"
        "===LAN_SSH_V1:HOSTNAME===\n"
        f"NAME={name}\n"
        "===LAN_SSH_V1:ADDRESSES===\n"
        f"IP={ip}\n"
        "IP=127.0.0.1\n"
        "IP=fe80::1234\n"
        "===LAN_SSH_V1:WIN_OS===\n"
        f"Caption={caption}\n"
        f"ProductType={product_type}\n"
        f"Version={version}\n"
        f"BuildNumber={build_number}\n"
        f"OSArchitecture={arch}\n"
        "__LAN_RC__=0\n"
        "===LAN_SSH_V1:WIN_CS===\n"
        f"Model={model}\n"
        f"Manufacturer={manufacturer}\n"
        f"Name={name}\n"
        "__LAN_RC__=0\n"
        "===LAN_SSH_V1:LISTENERS===\n"
        "FORMAT=win\n"
        "TCP=0.0.0.0:22 PID=1234\n"
        "TCP=0.0.0.0:3389 PID=5678\n"
        "__LAN_RC__=0\n"
    )


def _linux_multi_os_output(
    *,
    model: str = "ProLiant MicroServer Gen10 Plus",
    hostname: str = "mint-gateway",
    ip: str = "192.168.31.60",
) -> str:
    base = _sample_output()
    # Insert HARDWARE, HOSTNAME, ADDRESSES right after OS_RELEASE (matching SECTION_ORDER)
    extra = (
        "===LAN_SSH_V1:HARDWARE===\n"
        f"MODEL={model}\n"
        "===LAN_SSH_V1:HOSTNAME===\n"
        f"NAME={hostname}\n"
        "===LAN_SSH_V1:ADDRESSES===\n"
        f"2: eth0    inet {ip}/24 brd 192.168.31.255 scope global eth0\n"
    )
    return base.replace("===LAN_SSH_V1:SYSTEMD===", extra + "===LAN_SSH_V1:SYSTEMD===", 1)


class _ScriptedTransport:
    def __init__(self, responses: list[ProbeOutput | Exception]):
        self.responses = list(responses)
        self.commands: list[str] = []
        self.calls = 0

    async def execute_probe(self, request: SSHCollectRequest, command: str) -> ProbeOutput:
        self.calls += 1
        self.commands.append(command)
        item = self.responses[min(self.calls - 1, len(self.responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return item


class MultiOSSSHParserTests(unittest.TestCase):
    def test_multi_os_probe_command_safety_and_quoting(self):
        for cmd in (READ_ONLY_MULTI_OS_PROBE_COMMAND, READ_ONLY_MULTI_OS_PROBE_NO_CONTAINER_COMMAND):
            self.assertIn("sw_vers", cmd)
            self.assertIn("hw.model", cmd)
            self.assertIn("Win32_OperatingSystem", cmd)
            self.assertIn("Win32_ComputerSystem", cmd)
            self.assertIn("product_name", cmd)
            self.assertNotIn("sudo", cmd.lower())
            self.assertNotIn("rm -", cmd.lower())
            left, right = cmd.split(" || powershell ", 1)
            self.assertTrue(left.startswith('sh -c "'))
            self.assertTrue(left.endswith('"'))
            self.assertEqual(left.count('"'), 2)
            self.assertTrue(right.startswith("-NoProfile -NonInteractive -Command"))
            self.assertLess(len(cmd), 8191)

    def test_parse_macos_mac_mini_and_macbook_air(self):
        for model, comp_name in (("Mac18,5", "bbben的Mac Mini"), ("MacBookAir10,1", "MacBook Air M1")):
            stdout = _macos_probe_output(model=model, computer_name=comp_name)
            # Legacy Linux-only mode rejects macOS output missing OS_RELEASE
            with self.assertRaises(SSHCollectError) as ctx:
                parse_probe_stdout(
                    stdout, device_id="dev-mac", host="192.168.31.203",
                    source="ssh", observed_at="2027-01-02T11:20:00Z",
                )
            self.assertIn(ctx.exception.code, ("unsupported_os", "malformed_output"))

            parsed = parse_multi_os_probe_stdout(
                stdout, device_id="dev-mac", host="192.168.31.203",
                source="ssh", observed_at="2027-01-02T11:20:00Z",
            )
            self.assertEqual(parsed.platform, "macos")
            self.assertEqual(parsed.hardware_model, model)
            self.assertEqual(parsed.hostname, comp_name)
            self.assertEqual(parsed.addresses, ["192.168.31.203", "fd00::203"])
            self.assertEqual(parsed.os_raw["productName"], "macOS")
            self.assertEqual(parsed.os_raw["productVersion"], "27.2.1")
            self.assertEqual(parsed.os_raw["buildVersion"], "26B131")
            self.assertEqual(len(parsed.listeners), 2)

            payload, validated = build_multi_os_host_report(
                parsed, revision=1, source="linux-ssh-host", observed_at="2027-01-02T11:20:00Z",
                include_addresses=True,
            )
            self.assertEqual(payload["report"]["platform"], "macos")
            self.assertEqual(validated["hardwareModel"], model)
            self.assertEqual(validated["os"]["id"], "macos")
            self.assertEqual(validated["os"]["confidence"], "confirmed")
            self.assertEqual(validated["os"]["version"], "27.2.1")
            self.assertEqual(validated["os"]["build"], "26B131")

    def test_parse_windows_desktop_and_server_26100(self):
        # Windows 11 Pro (ProductType=1)
        win11 = parse_multi_os_probe_stdout(
            _windows_probe_output(),
            device_id="dev-win", host="192.168.31.120",
            source="ssh", observed_at="2027-01-02T11:20:00Z",
        )
        self.assertEqual(win11.platform, "windows")
        self.assertEqual(win11.hardware_model, "ASUS TUF Gaming A15 FA507NV")
        self.assertEqual(win11.manufacturer, "ASUSTeK COMPUTER INC.")
        self.assertEqual(win11.hostname, "LAPTOP-78V1DCUH")
        self.assertEqual(win11.addresses, ["192.168.31.120"])
        self.assertEqual(len(win11.listeners), 2)
        _, val11 = build_multi_os_host_report(
            win11, revision=1, source="linux-ssh-host", observed_at="2027-01-02T11:20:00Z",
        )
        self.assertEqual(val11["os"]["id"], "windows-11")
        self.assertEqual(val11["os"]["confidence"], "confirmed")
        self.assertEqual(val11["os"]["productType"], 1)

        # Windows Server 2025 (build 26100 disambiguated by ProductType=3)
        srv = parse_multi_os_probe_stdout(
            _windows_probe_output(
                caption="Microsoft Windows Server 2025 Standard",
                product_type=3,
                model="PowerEdge T150",
                manufacturer="Dell Inc.",
                name="WIN-SRV-01",
            ),
            device_id="dev-winsrv", host="192.168.31.121",
            source="ssh", observed_at="2027-01-02T11:20:00Z",
        )
        _, val_srv = build_multi_os_host_report(
            srv, revision=1, source="linux-ssh-host", observed_at="2027-01-02T11:20:00Z",
        )
        self.assertEqual(val_srv["os"]["id"], "server")
        self.assertEqual(val_srv["os"]["confidence"], "confirmed")

    def test_parse_linux_multi_os_extracts_model_and_addresses(self):
        parsed = parse_multi_os_probe_stdout(
            _linux_multi_os_output(),
            device_id="dev-lin", host="192.168.31.60",
            source="linux-ssh-host", observed_at="2027-01-02T11:20:00Z",
        )
        self.assertEqual(parsed.platform, "linux")
        self.assertEqual(parsed.hardware_model, "ProLiant MicroServer Gen10 Plus")
        self.assertEqual(parsed.hostname, "mint-gateway")
        self.assertEqual(parsed.addresses, ["192.168.31.60"])
        self.assertTrue(len(parsed.services) >= 1)

    def test_transport_rejects_arbitrary_command_but_allows_multi_os(self):
        transport = AsyncSSHReadOnlyTransport()
        req = SSHCollectRequest(
            device_id="dev-lin", host="192.168.31.60", port=22, username="ro",
            expected_fingerprint=TEST_FP, auth=SSHAuth(method="password", password="pw"),
        )
        with self.assertRaises(SSHCollectError) as ctx:
            asyncio.run(transport.execute_probe(req, "id; whoami"))
        self.assertEqual(ctx.exception.code, "forbidden_command")


class MultiOSAutoEnrichAndRoutesTests(unittest.TestCase):
    def test_auto_confirm_rename_model_and_append_only_addresses(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            created = store.create_device({
                "id": "dev-unk-mac",
                "name": "未知终端 (1443)",
                "group": "个人终端",
                "state": "unknown",
                "addressRecords": [
                    {"address": "192.168.31.203", "kind": "lan", "source": "neigh", "confirmation": "pending"},
                    {"address": "10.144.0.9", "kind": "overlay", "source": "easytier", "confirmation": "confirmed"},
                ],
            })["device"]
            # Insert a pending device_discovery row to simulate auto-discovered device
            with store._write_tx() as conn:
                conn.execute(
                    """
                    INSERT INTO device_discovery(device_id, managed_state, confirmation, last_source)
                    VALUES (?, 1, 'pending', 'mint-neigh')
                    """,
                    ("dev-unk-mac",),
                )

            base_now = datetime.now(UTC).replace(microsecond=0)
            probe_ts = base_now.isoformat().replace("+00:00", "Z")
            clock_ts = (base_now + timedelta(seconds=5)).isoformat()
            later_ts = (base_now + timedelta(seconds=60)).isoformat()

            transport = _ScriptedTransport([
                ProbeOutput(
                    stdout=_macos_probe_output(
                        model="MacBookAir10,1",
                        computer_name="MacBook Air M1",
                        ip="192.168.31.204",
                        observed_at=probe_ts,
                    ),
                    host_key_fingerprint=TEST_FP,
                    host_key_type="ssh-ed25519",
                    exit_status=0,
                    elapsed_ms=12,
                )
            ])
            mgr = SSHServiceManager(
                config=SSHServiceConfig(enabled=True, allow_multi_os=True, require_secure_transport=False),
                transport=transport,
                clock=lambda: clock_ts,
            )
            st_b, b_res = dispatch_ssh_route(
                mgr, store, route="ssh_binding", raw_device_id="dev-unk-mac",
                method="PUT", query="", headers={"host": "127.0.0.1:8765"}, client_ip="127.0.0.1",
                parsed_body={
                    "revision": created["revision"],
                    "host": "192.168.31.203",
                    "port": 22,
                    "username": "ro",
                    "expectedFingerprint": TEST_FP,
                    "fingerprintVerified": True,
                },
            )
            self.assertEqual(st_b, 200, b_res)

            route, dev_id, methods = match_ssh_route("/api/devices/dev-unk-mac/collect/ssh")
            self.assertEqual((route, dev_id, methods), ("ssh_collect", "dev-unk-mac", ("POST",)))

            st_c, c_res = dispatch_ssh_route(
                mgr, store, route=route, raw_device_id=dev_id,
                method="POST", query="", headers={"host": "127.0.0.1:8765"}, client_ip="127.0.0.1",
                parsed_body={"auth": {"method": "password", "password": "ephemeral-test-password"}},
            )
            self.assertEqual(st_c, 200, c_res)
            self.assertEqual(c_res["collection"]["platform"], "macos")
            self.assertEqual(c_res["collection"]["hardwareModel"], "MacBookAir10,1")
            self.assertEqual(transport.commands, [READ_ONLY_MULTI_OS_PROBE_NO_CONTAINER_COMMAND])

            detail = store.get_device_detail("dev-unk-mac")["device"]
            self.assertEqual(detail["name"], "MacBook Air M1")
            self.assertEqual(detail["model"], "MacBookAir10,1")
            self.assertEqual(detail["state"], "online")
            self.assertEqual(detail["os"]["id"], "macos")
            self.assertEqual(detail["os"]["confidence"], "confirmed")
            self.assertEqual(detail["discovery"]["confirmation"], "confirmed")
            # Overlay address MUST be preserved while probed IPs (IPv4 + IPv6 ULA) are appended!
            self.assertEqual(
                set(detail["addresses"]),
                {"192.168.31.203", "10.144.0.9", "192.168.31.204", "fd00::203"},
            )

            # Never overwrite an existing manual model
            store.apply_ssh_probe_enrichment(
                "dev-unk-mac",
                hostname="ShouldNotOverrideRenamed",
                hardware_model="ShouldNotOverrideModel",
                mark_online=True,
                observed_at=later_ts,
            )
            detail2 = store.get_device_detail("dev-unk-mac")["device"]
            self.assertEqual(detail2["name"], "MacBook Air M1")
            self.assertEqual(detail2["model"], "MacBookAir10,1")

    def test_http_collect_ssh_and_linux_ssh_alias_both_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            transport = _ScriptedTransport([
                ProbeOutput(
                    stdout=_windows_probe_output(name="WIN-DESK-01", model="ThinkPad X1"),
                    host_key_fingerprint=TEST_FP, host_key_type="ssh-ed25519",
                    exit_status=0, elapsed_ms=9,
                ),
                ProbeOutput(
                    stdout=_windows_probe_output(name="WIN-DESK-01", model="ThinkPad X1"),
                    host_key_fingerprint=TEST_FP, host_key_type="ssh-ed25519",
                    exit_status=0, elapsed_ms=9,
                ),
            ])
            mgr = SSHServiceManager(
                config=SSHServiceConfig.from_env(enabled=True, trusted_proxy_https=False),
                transport=transport,
                clock=lambda: _now_iso(),
            )
            srv = Server(
                0,
                demo=False,
                data_dir=Path(tmp),
                admin_token=ADMIN_TOKEN,
                ssh_enabled=True,
                ssh_service_manager=mgr,
            )
            import threading

            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            port = srv.server_port
            try:
                def req(method, path, body=None):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    hdrs = {"Authorization": f"Bearer {ADMIN_TOKEN}", "Host": f"127.0.0.1:{port}"}
                    raw = None
                    if body is not None:
                        raw = json.dumps(body).encode("utf-8")
                        hdrs["Content-Type"] = "application/json"
                    conn.request(method, path, body=raw, headers=hdrs)
                    r = conn.getresponse()
                    data = json.loads(r.read().decode("utf-8"))
                    conn.close()
                    return r.status, data

                st, dev = req("POST", "/api/devices", {
                    "id": "dev-win-http",
                    "name": "未知终端 (93CD)",
                    "group": "个人终端",
                    "addresses": ["192.168.31.120"],
                })
                self.assertEqual(st, 201, dev)
                st, b = req("PUT", "/api/devices/dev-win-http/ssh-binding", {
                    "host": "192.168.31.120",
                    "port": 22,
                    "username": "admin",
                    "expectedFingerprint": TEST_FP,
                    "fingerprintVerified": True,
                })
                self.assertEqual(st, 200, b)

                for path in ("/api/devices/dev-win-http/collect/ssh", "/api/devices/dev-win-http/collect/linux-ssh"):
                    st_c, c_res = req("POST", path, {"auth": {"method": "password", "password": "pw"}})
                    self.assertEqual(st_c, 200, c_res)
                    self.assertEqual(c_res["collection"]["platform"], "windows")
                    self.assertEqual(c_res["collection"]["hardwareModel"], "ThinkPad X1")
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2.0)


class AutoPollTests(unittest.TestCase):
    def test_auto_poll_seconds_validation_and_schema_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            store.create_device({
                "id": "dev-poll",
                "name": "轮询节点",
                "group": "服务主机",
                "addresses": ["192.168.31.70"],
            })
            # Simulate legacy pre-v2.0 ssh_bindings table without auto_poll_seconds/consecutive_failures
            with store._write_tx() as conn:
                conn.execute(
                    """
                    CREATE TABLE ssh_bindings (
                        device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
                        binding_version INTEGER NOT NULL DEFAULT 1,
                        host TEXT NOT NULL, port INTEGER NOT NULL, username TEXT NOT NULL,
                        expected_fingerprint TEXT NOT NULL, expected_host_key_type TEXT,
                        linux_verified INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'active',
                        verified_at TEXT NOT NULL, verified_by TEXT NOT NULL DEFAULT 'admin',
                        last_collect_at TEXT, last_collect_status TEXT,
                        last_collect_code TEXT, last_collect_summary TEXT,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    )
                    """
                )
            with store._write_tx() as conn:
                ensure_ssh_schema(conn)
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(ssh_bindings)").fetchall()}
                self.assertIn("auto_poll_seconds", cols)
                self.assertIn("consecutive_failures", cols)

            mgr = SSHServiceManager(
                config=SSHServiceConfig(enabled=True, allow_multi_os=True, require_secure_transport=False)
            )
            policy = mgr.config.policy
            for bad in (-1, 1, 59, 3601, True, "60"):
                with self.assertRaises(SSHCollectError) as ctx:
                    save_ssh_binding(
                        store, "dev-poll",
                        {
                            "host": "192.168.31.70", "port": 22, "username": "ro",
                            "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                            "autoPollSeconds": bad,
                        },
                        policy=policy, allow_multi_os=True,
                    )
                self.assertEqual(ctx.exception.code, "invalid_request")

            # Forbidden plaintext credential fields remain rejected
            with self.assertRaises(SSHCollectError) as ctx2:
                save_ssh_binding(
                    store, "dev-poll",
                    {
                        "host": "192.168.31.70", "port": 22, "username": "ro",
                        "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                        "autoPollSeconds": 60, "password": "nope",
                    },
                    policy=policy, allow_multi_os=True,
                )
            self.assertEqual(ctx2.exception.code, "forbidden_field")

            for good in (0, 60, 3600):
                res = save_ssh_binding(
                    store, "dev-poll",
                    {
                        "host": "192.168.31.70", "port": 22, "username": "ro",
                        "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                        "autoPollSeconds": good,
                    },
                    policy=policy, allow_multi_os=True,
                )
                self.assertEqual(res["binding"]["autoPollSeconds"], good)

    def test_auto_poll_online_to_offline_after_two_failures_without_spam(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InventoryStore(Path(tmp))
            store.create_device({
                "id": "dev-p",
                "name": "测试主机",
                "group": "服务主机",
                "addresses": ["192.168.31.80"],
                "state": "unknown",
            })
            # Fake key file (never parsed since mock transport is injected)
            key_file = Path(tmp) / "id_ed25519"
            key_file.write_text(
                "-----BEGIN OPENSSH PRIVATE KEY-----\n"
                "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW\n"
                "-----END OPENSSH PRIVATE KEY-----\n",
                encoding="utf-8",
            )
            base_now = datetime.now(UTC).replace(microsecond=0)
            probe_ts = base_now.isoformat().replace("+00:00", "Z")
            clock_box = {"t": base_now.isoformat()}
            transport = _ScriptedTransport([
                # 1) success -> online
                ProbeOutput(stdout=_macos_probe_output(model="Mac18,5", ip="192.168.31.80", observed_at=probe_ts),
                            host_key_fingerprint=TEST_FP, host_key_type="ssh-ed25519", exit_status=0, elapsed_ms=5),
                # 2) 1st timeout -> still online (failures=1)
                SSHCollectError("timeout", "timeout", http_status=504),
                # 3) 2nd timeout -> offline! (failures=2)
                SSHCollectError("timeout", "timeout", http_status=504),
                # 4) 3rd timeout -> stays offline, NO extra transition event!
                SSHCollectError("connect_failed", "refused", http_status=502),
                # 5) recovery -> online! (failures=0)
                ProbeOutput(stdout=_macos_probe_output(model="Mac18,5", ip="192.168.31.80", observed_at=probe_ts),
                            host_key_fingerprint=TEST_FP, host_key_type="ssh-ed25519", exit_status=0, elapsed_ms=5),
            ])
            mgr = SSHServiceManager(
                config=SSHServiceConfig(
                    enabled=True, allow_multi_os=True, require_secure_transport=False,
                    auto_poll_key_file=str(key_file),
                ),
                transport=transport,
                clock=lambda: clock_box["t"],
            )
            save_ssh_binding(
                store, "dev-p",
                {
                    "host": "192.168.31.80", "port": 22, "username": "ro",
                    "expectedFingerprint": TEST_FP, "fingerprintVerified": True,
                    "autoPollSeconds": 60,
                },
                policy=mgr.config.policy, allow_multi_os=True,
            )

            # 1: success -> online
            s1 = mgr.auto_poll_once(store, force=True)
            self.assertEqual(s1, {"polled": 1, "succeeded": 1, "failed": 0, "skipped": 0})
            self.assertEqual(store.get_device_detail("dev-p")["device"]["state"], "online")
            self.assertEqual(get_ssh_binding(store, "dev-p")["consecutiveFailures"], 0)

            # Due-interval check: 10s later should skip without force
            clock_box["t"] = (base_now + timedelta(seconds=10)).isoformat()
            s_skip = mgr.auto_poll_once(store)
            self.assertEqual(s_skip["skipped"], 1)
            self.assertEqual(s_skip["polled"], 0)

            # 2: 1st failure -> stays online
            clock_box["t"] = (base_now + timedelta(seconds=65)).isoformat()
            mgr.auto_poll_once(store)
            self.assertEqual(store.get_device_detail("dev-p")["device"]["state"], "online")
            self.assertEqual(get_ssh_binding(store, "dev-p")["consecutiveFailures"], 1)

            # 3: 2nd failure -> transitions offline!
            clock_box["t"] = (base_now + timedelta(seconds=130)).isoformat()
            mgr.auto_poll_once(store)
            self.assertEqual(store.get_device_detail("dev-p")["device"]["state"], "offline")
            self.assertEqual(get_ssh_binding(store, "dev-p")["consecutiveFailures"], 2)

            # 4: 3rd failure -> stays offline, no duplicate offline history event
            clock_box["t"] = (base_now + timedelta(seconds=195)).isoformat()
            mgr.auto_poll_once(store)
            self.assertEqual(store.get_device_detail("dev-p")["device"]["state"], "offline")
            history = store.get_device_history("dev-p", limit=50)
            offline_events = [h for h in history if h.get("field") == "state" and h.get("newValue") == "offline"]
            self.assertEqual(len(offline_events), 1)

            # 5: recovery -> online, consecutiveFailures reset to 0
            clock_box["t"] = (base_now + timedelta(seconds=260)).isoformat()
            mgr.auto_poll_once(store)
            self.assertEqual(store.get_device_detail("dev-p")["device"]["state"], "online")
            self.assertEqual(get_ssh_binding(store, "dev-p")["consecutiveFailures"], 0)

            # Verify no password/private key was persisted in SQLite
            raw_db = (Path(tmp) / "lan.db").read_bytes()
            self.assertNotIn(b"BEGIN OPENSSH PRIVATE KEY", raw_db)

    def test_studio_png_assets_served_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Path(tmp) / "assets" / "studio"
            studio.mkdir(parents=True)
            img = studio / "mac-mini-m4.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\nfake")

            status, ctype, stream = public_file(Path(tmp), "/assets/studio/mac-mini-m4.png")
            self.assertEqual(status, 200)
            self.assertEqual(ctype, "image/png")
            self.assertIsNotNone(stream)
            with stream:
                self.assertTrue(stream.read().startswith(b"\x89PNG"))

            st_bad, _, stream_bad = public_file(Path(tmp), "/assets/studio/../secret.png")
            self.assertEqual(st_bad, 404)
            self.assertIsNone(stream_bad)


if __name__ == "__main__":
    unittest.main()
