"""可选本机宿主在线证据（lan.self_liveness）与宿主只读刷新脚本（lan.self_host_reporter）合成回归测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest

from lan.api import APIDispatcher
from lan.auth import RuntimeConfig
from lan.self_host_reporter import (
    _NoRedirectHandler,
    _build_strict_opener,
    _read_token_file,
    _validate_target_report_url,
    _verify_remote_device_identity,
    build_heartbeat_payload,
    main as reporter_main,
    report_content_fingerprint,
    verify_host_interface_address,
)
from lan.self_liveness import (
    SelfHostLivenessConfig,
    apply_self_host_liveness_to_devices,
    parse_self_host_liveness_config,
    read_self_host_heartbeat,
)
from lan.server import Server
from lan.store import InventoryStore


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _synthetic_addr_json(*, ifname: str = "wlo1", ip: str = "192.0.2.60", operstate: str = "UP", flags: list[str] | None = None, extra_addr: dict | None = None) -> str:
    addr_info = [{"family": "inet", "local": ip, "prefixlen": 24, "scope": "global"}]
    if extra_addr:
        addr_info = [extra_addr]
    return json.dumps([{
        "ifname": ifname,
        "flags": flags if flags is not None else ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
        "operstate": operstate,
        "addr_info": addr_info,
    }])


def _synthetic_probe_text(*, extra_service: str | None = None, containers_body: str = "AVAILABLE=SKIPPED\n__LAN_RC__=0\n") -> str:
    extra = f"{extra_service} loaded active running Extra synth service\n" if extra_service else ""
    return (
        "===LAN_SSH_V1:META===\n"
        "TIME=2027-01-02T05:00:00Z\n"
        "UID=1000\n"
        "===LAN_SSH_V1:UNAME===\n"
        "SYSNAME=Linux\n"
        "NODENAME=synth-mint\n"
        "RELEASE=6.8.0-synth\n"
        "MACHINE=x86_64\n"
        "===LAN_SSH_V1:OS_RELEASE===\n"
        "FILE=/etc/os-release\n"
        'PRETTY_NAME="Linux Mint 22.3"\n'
        "ID=linuxmint\n"
        'VERSION_ID="22.3"\n'
        "__LAN_RC__=0\n"
        "===LAN_SSH_V1:SYSTEMD===\n"
        "AVAILABLE=1\n"
        "ACTIVE=1\n"
        "ssh.service loaded active running OpenBSD Secure Shell server\n"
        "alsa-state.service loaded inactive dead Manage Sound Card State\n"
        f"{extra}"
        "__LAN_RC__=0\n"
        "===LAN_SSH_V1:FALLBACK===\n"
        "MANAGER=SKIPPED_SYSTEMD\n"
        "__LAN_RC__=0\n"
        "===LAN_SSH_V1:LISTENERS===\n"
        "AVAILABLE=1\n"
        'LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=42,fd=3))\n'
        "__LAN_RC__=0\n"
        "===LAN_SSH_V1:CONTAINERS===\n"
        f"{containers_body}"
    )


class SelfHostLivenessTests(unittest.TestCase):
    def _cfg(self, hb_path: Path, *, device_id: str = "mint", address: str = "192.0.2.60", ttl: int = 180) -> SelfHostLivenessConfig:
        return SelfHostLivenessConfig(
            device_id=device_id,
            address=address,
            heartbeat_file=hb_path,
            ttl_seconds=ttl,
        )

    def _write_hb(self, hb_path: Path, **overrides) -> dict:
        now = datetime.now(UTC).replace(microsecond=0)
        payload = {
            "schemaVersion": 1,
            "source": "host-self-heartbeat",
            "deviceId": "mint",
            "address": "192.0.2.60",
            "state": "online",
            "observedAt": _iso(now),
            "ttlSeconds": 180,
        }
        payload.update(overrides)
        hb_path.write_text(json.dumps(payload), encoding="utf-8")
        return payload

    def test_config_disabled_partial_demo_and_invalid_address(self):
        self.assertIsNone(parse_self_host_liveness_config(demo_enabled=False, device_id="", address="", heartbeat_file=""))
        self.assertIsNone(parse_self_host_liveness_config(demo_enabled=True, device_id="mint", address="192.0.2.60", heartbeat_file="/tmp/hb.json"))
        with self.assertRaises(ValueError):
            parse_self_host_liveness_config(demo_enabled=False, device_id="mint", address="", heartbeat_file="/tmp/hb.json")
        with self.assertRaises(ValueError):
            parse_self_host_liveness_config(demo_enabled=False, device_id="mint", address="127.0.0.1", heartbeat_file="/tmp/hb.json")
        with self.assertRaises(ValueError):
            parse_self_host_liveness_config(demo_enabled=False, device_id="mint", address="fe80::1", heartbeat_file="/tmp/hb.json")
        with self.assertRaises(ValueError):
            parse_self_host_liveness_config(demo_enabled=False, device_id="mint", address="192.0.2.60", heartbeat_file="/tmp/hb.json", ttl_seconds=10)

    def test_missing_stale_future_and_invalid_heartbeat_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hb = root / "hb.json"
            cfg = self._cfg(hb, ttl=180)
            now = datetime(2027, 1, 2, 5, 0, 0, tzinfo=UTC)

            # missing
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "missing")

            # stale (and file cannot extend TTL past server cfg)
            self._write_hb(hb, observedAt=_iso(now - timedelta(seconds=181)), ttlSeconds=900)
            res = read_self_host_heartbeat(cfg, now_dt=now)
            self.assertEqual(res["status"], "stale")
            self.assertFalse(res["active"])
            self.assertTrue(res["stale"])

            # future skew > 60s
            self._write_hb(hb, observedAt=_iso(now + timedelta(seconds=120)))
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "time_anomaly")

            # mismatch deviceId / address
            self._write_hb(hb, deviceId="other-host", observedAt=_iso(now))
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "mismatch")
            self._write_hb(hb, address="192.0.2.61", observedAt=_iso(now))
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "mismatch")

            # non-online state, bool schemaVersion, extra key, command key, naive timestamp
            self._write_hb(hb, state="running", observedAt=_iso(now))
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "invalid")
            self._write_hb(hb, schemaVersion=True, observedAt=_iso(now))
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "invalid")
            self._write_hb(hb, extraField="nope", observedAt=_iso(now))
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "invalid")
            self._write_hb(hb, command="whoami", observedAt=_iso(now))
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "invalid")
            self._write_hb(hb, observedAt="2027-01-02T05:00:00")
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "invalid")

            # bad json / oversized / symlink / directory
            hb.write_text("{not-json", encoding="utf-8")
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "invalid")
            hb.write_text("x" * 5000, encoding="utf-8")
            self.assertEqual(read_self_host_heartbeat(cfg, now_dt=now)["status"], "invalid")
            real_hb = root / "real.json"
            self._write_hb(real_hb, observedAt=_iso(now))
            sym_hb = root / "sym.json"
            os.symlink(real_hb, sym_hb)
            self.assertEqual(read_self_host_heartbeat(self._cfg(sym_hb), now_dt=now)["status"], "invalid")
            self.assertEqual(read_self_host_heartbeat(self._cfg(root), now_dt=now)["status"], "invalid")

    def test_projection_guardrails_no_db_mutation_and_no_cross_device_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            hb = root / "heartbeat.json"
            token = "synthetic-admin-token-0123456789"
            old_iso = _iso(datetime.now(UTC) - timedelta(hours=2))
            self._write_hb(hb)

            config = RuntimeConfig.from_env(
                demo=False,
                data_dir=data_dir,
                admin_token=token,
                self_host_device_id="mint",
                self_host_address="192.0.2.60",
                self_host_heartbeat_file=hb,
                self_host_ttl_seconds=180,
            )
            dispatcher = APIDispatcher(config)
            assert dispatcher.store is not None
            created = dispatcher.store.create_device({
                "id": "mint",
                "name": "合成 Mint",
                "kind": "旁路由/网关",
                "group": "服务主机",
                "addresses": ["192.0.2.60"],
                "state": "unknown",
                "seenAt": old_iso,
            })
            dispatcher.store.create_device({
                "id": "peer",
                "name": "其他主机",
                "kind": "服务器",
                "group": "服务主机",
                "addresses": ["192.0.2.70"],
                "state": "unknown",
            })
            base_rev = created["device"]["revision"]

            # 1. Valid fresh heartbeat -> mint projected online, peer untouched, DB state & rev unchanged!
            #    Also: mint had stale seenAt (2h ago), so discoverySummary must NOT double-count stale,
            #    and GET /api/discovery/status must match overview.discoverySummary identically!
            _, ov = dispatcher.overview("")
            by_id = {d["id"]: d for d in ov["devices"]}
            self.assertEqual(by_id["mint"]["state"], "online")
            self.assertTrue(by_id["mint"]["selfLiveness"]["applied"])
            self.assertEqual(by_id["mint"]["revision"], base_rev)
            self.assertEqual(by_id["peer"]["state"], "unknown")
            self.assertNotIn("selfLiveness", by_id["peer"])
            self.assertEqual(ov["discoverySummary"]["counts"]["online"], 1)
            self.assertEqual(ov["discoverySummary"]["counts"]["stale"], 0)
            self.assertEqual(ov["discoverySummary"]["counts"]["unknown"], 1)
            st_ds, ds_payload, _ = dispatcher.handle(
                method="GET",
                raw_path="/api/discovery/status",
                query="",
                headers={"authorization": f"Bearer {token}"},
            )
            self.assertEqual(st_ds, 200)
            self.assertEqual(ds_payload["counts"], ov["discoverySummary"]["counts"])

            # Raw SQLite row remains unknown (read-time projection only)
            raw_mint = dispatcher.store.get_device_detail("mint")["device"]
            self.assertEqual(raw_mint["state"], "unknown")
            self.assertEqual(raw_mint["revision"], base_rev)

            # 2. Address reuse conflict -> refused on BOTH overview AND GET detail!
            peer_det = dispatcher.store.create_device({
                "id": "dup",
                "name": "冲突设备",
                "kind": "服务器",
                "group": "服务主机",
                "addresses": ["192.0.2.60"],
                "state": "unknown",
            })
            _, ov_conf = dispatcher.overview("")
            mint_conf = next(d for d in ov_conf["devices"] if d["id"] == "mint")
            self.assertEqual(mint_conf["state"], "unknown")
            self.assertEqual(mint_conf["selfLiveness"]["status"], "address_conflict")
            self.assertFalse(mint_conf["selfLiveness"]["applied"])
            st_det, det_conf, _ = dispatcher.handle(
                method="GET",
                raw_path="/api/devices/mint",
                query="",
                headers={"authorization": f"Bearer {token}"},
            )
            self.assertEqual(st_det, 200)
            self.assertEqual(det_conf["device"]["state"], "unknown")
            self.assertEqual(det_conf["device"]["selfLiveness"]["status"], "address_conflict")
            self.assertFalse(det_conf["device"]["selfLiveness"]["applied"])
            dispatcher.store.delete_device("dup", peer_det["device"]["revision"])

            # 3. Manual state offline -> preserved!
            dispatcher.store.update_device("mint", {"revision": base_rev, "state": "offline"})
            _, ov_man = dispatcher.overview("")
            mint_man = next(d for d in ov_man["devices"] if d["id"] == "mint")
            self.assertEqual(mint_man["state"], "offline")
            self.assertEqual(mint_man["selfLiveness"]["status"], "manual_state_preserved")
            self.assertFalse(mint_man["selfLiveness"]["applied"])

            # 4. Address not registered -> refused!
            cur_rev = dispatcher.store.get_device_detail("mint")["device"]["revision"]
            dispatcher.store.update_device("mint", {"revision": cur_rev, "state": "unknown", "addresses": ["192.0.2.99"]})
            _, ov_noaddr = dispatcher.overview("")
            mint_noaddr = next(d for d in ov_noaddr["devices"] if d["id"] == "mint")
            self.assertEqual(mint_noaddr["state"], "unknown")
            self.assertEqual(mint_noaddr["selfLiveness"]["status"], "address_not_registered")

            # 5. Stale heartbeat + fresh host report MUST NOT infer online
            cur_rev = dispatcher.store.get_device_detail("mint")["device"]["revision"]
            dispatcher.store.update_device("mint", {"revision": cur_rev, "addresses": ["192.0.2.60"]})
            self._write_hb(hb, observedAt=old_iso)
            _, ov_stale = dispatcher.overview("")
            mint_stale = next(d for d in ov_stale["devices"] if d["id"] == "mint")
            self.assertEqual(mint_stale["state"], "unknown")
            self.assertEqual(mint_stale["selfLiveness"]["status"], "stale")
            self.assertEqual(ov_stale["discoverySummary"]["counts"]["online"], 0)

    def test_interface_address_verification_and_url_security(self):
        # Active exact IP passes
        verify_host_interface_address(_synthetic_addr_json(ifname="wlo1", ip="192.168.31.60"), interface="wlo1", address="192.168.31.60")
        # Wrong interface / inactive / NO-CARRIER / wrong IP / tentative / link scope all fail
        for label, raw, iface, addr in [
            ("wrong iface", _synthetic_addr_json(ifname="eth0", ip="192.168.31.60"), "wlo1", "192.168.31.60"),
            ("down", _synthetic_addr_json(ifname="wlo1", ip="192.168.31.60", operstate="DOWN"), "wlo1", "192.168.31.60"),
            ("no-carrier", _synthetic_addr_json(ifname="wlo1", ip="192.168.31.60", flags=["BROADCAST", "UP", "NO-CARRIER"]), "wlo1", "192.168.31.60"),
            ("wrong ip", _synthetic_addr_json(ifname="wlo1", ip="192.168.31.61"), "wlo1", "192.168.31.60"),
            ("tentative", _synthetic_addr_json(ifname="wlo1", ip="192.168.31.60", extra_addr={"family": "inet", "local": "192.168.31.60", "scope": "global", "tentative": True}), "wlo1", "192.168.31.60"),
            ("link scope", _synthetic_addr_json(ifname="wlo1", ip="192.168.31.60", extra_addr={"family": "inet", "local": "192.168.31.60", "scope": "link"}), "wlo1", "192.168.31.60"),
        ]:
            with self.subTest(case=label), self.assertRaises(RuntimeError):
                verify_host_interface_address(raw, interface=iface, address=addr)

        # URL restrictions: HTTP allowed for loopback or exact-matched strict private LAN IP; HTTPS kept compatible
        self.assertEqual(
            _validate_target_report_url("http://192.168.31.60:8765/api/devices/mint/reports", device_id="mint", expected_address="192.168.31.60"),
            "http://192.168.31.60:8765/api/devices/mint/reports",
        )
        self.assertEqual(
            _validate_target_report_url("http://[fd00::60]:8765/api/devices/mint/reports", device_id="mint", expected_address="fd00::60"),
            "http://[fd00::60]:8765/api/devices/mint/reports",
        )
        self.assertEqual(
            _validate_target_report_url("https://192.168.31.60:8765/api/devices/mint/reports", device_id="mint", expected_address="192.168.31.60"),
            "https://192.168.31.60:8765/api/devices/mint/reports",
        )
        self.assertEqual(
            _validate_target_report_url("http://127.0.0.1:8765/api/devices/mint/reports", device_id="mint", expected_address="192.168.31.60"),
            "http://127.0.0.1:8765/api/devices/mint/reports",
        )
        for bad_url, exp_ip in [
            ("http://192.0.2.60:8765/api/devices/mint/reports", "192.0.2.60"),
            ("http://169.254.169.254:8765/api/devices/mint/reports", "169.254.169.254"),
            ("http://100.64.0.1:8765/api/devices/mint/reports", "100.64.0.1"),
            ("http://mint.lan:8765/api/devices/mint/reports", "192.168.31.60"),
            ("http://192.168.31.99:8765/api/devices/mint/reports", "192.168.31.60"),
            ("http://192.168.31.60:8765/api/devices/other/reports", "192.168.31.60"),
            ("https://192.168.31.99:8765/api/devices/mint/reports", "192.168.31.60"),
            ("https://192.168.31.60:8765/api/devices/other/reports", "192.168.31.60"),
            ("https://192.168.31.60:8765/api/devices/mint/reports?token=abc", "192.168.31.60"),
            ("https://user:pass@192.168.31.60:8765/api/devices/mint/reports", "192.168.31.60"),
            (" http://192.168.31.60:8765/api/devices/mint/reports", "192.168.31.60"),
        ]:
            with self.subTest(url=bad_url), self.assertRaises(RuntimeError):
                _validate_target_report_url(bad_url, device_id="mint", expected_address=exp_ip)

        # --ca-file CLI flag must be removed
        with self.assertRaises(SystemExit) as ca_exit:
            reporter_main([
                "--device-id", "mint", "--address", "192.168.31.60", "--interface", "wlo1",
                "--ca-file", "/tmp/ca.crt",
            ])
        self.assertEqual(ca_exit.exception.code, 2)

        # Redirect handler must always reject 3xx
        with self.assertRaises(RuntimeError):
            _NoRedirectHandler().redirect_request(None, None, 302, "Found", {}, "https://evil.example/")

        # Remote identity verification checks id, address, and address_reuse conflict
        with self.assertRaises(RuntimeError):
            _verify_remote_device_identity({"id": "other", "addresses": ["192.168.31.60"]}, device_id="mint", address="192.168.31.60")
        with self.assertRaises(RuntimeError):
            _verify_remote_device_identity({"id": "mint", "addresses": ["192.168.31.99"]}, device_id="mint", address="192.168.31.60")
        with self.assertRaises(RuntimeError):
            _verify_remote_device_identity({"id": "mint", "addresses": ["192.168.31.60"], "conflicts": [{"type": "address_reuse", "address": "192.168.31.60"}]}, device_id="mint", address="192.168.31.60")

        # Heartbeat interface mismatch rejected when LAN_SELF_HOST_INTERFACE configured
        with tempfile.TemporaryDirectory() as tmp:
            hb = Path(tmp) / "hb.json"
            self._write_hb(hb, interface="eth0")
            cfg = SelfHostLivenessConfig(device_id="mint", address="192.0.2.60", heartbeat_file=hb, ttl_seconds=180, interface="wlo1")
            self.assertEqual(read_self_host_heartbeat(cfg)["status"], "mismatch")

            # Live heartbeat CLI without --interface refused
            with self.assertRaises(SystemExit):
                reporter_main(["--device-id", "mint", "--address", "192.0.2.60", "--heartbeat-out", str(hb)])

            # --min-refresh-seconds >= 900 refused
            with self.assertRaises(SystemExit):
                reporter_main([
                    "--device-id", "mint", "--address", "192.0.2.60", "--interface", "wlo1",
                    "--heartbeat-out", str(hb), "--min-refresh-seconds", "900",
                ])

    def test_same_source_containers_protection_and_include_containers_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            hb = root / "heartbeat.json"
            addr_file = root / "addr.json"
            token_file = root / "token"
            state_file = root / "state.json"
            token = "synthetic-ctr-token-0123456789abcdef"
            addr_file.write_text(_synthetic_addr_json(ifname="wlo1", ip="192.0.2.60"), encoding="utf-8")
            token_file.write_text(token, encoding="utf-8")
            os.chmod(token_file, 0o600)

            ctr_body = (
                "AVAILABLE=1\n"
                "aaaabbbbcccc1111\tpanel-1\texample/app:1\trunning\tUp 1 hour\t0.0.0.0:8765->8080/tcp\n"
                "aaaabbbbcccc2222\tpanel-2\texample/app:1\trunning\tUp 1 hour\t\n"
                "aaaabbbbcccc3333\tpanel-3\texample/app:1\texited\tExited (0) 2 minutes ago\t\n"
                "aaaabbbbcccc4444\tpanel-4\texample/app:1\trunning\tUp 1 hour\t\n"
                "__LAN_RC__=0\n"
            )
            probe_no_ctr = root / "probe_no_ctr.txt"
            probe_with_ctr = root / "probe_with_ctr.txt"
            probe_perm_denied = root / "probe_denied.txt"
            probe_no_ctr.write_text(_synthetic_probe_text(), encoding="utf-8")
            probe_with_ctr.write_text(_synthetic_probe_text(containers_body=ctr_body), encoding="utf-8")
            probe_perm_denied.write_text(_synthetic_probe_text(containers_body="AVAILABLE=1\npermission denied\n__LAN_RC__=1\n"), encoding="utf-8")

            server = Server(0, demo=False, data_dir=data_dir, admin_token=token)
            assert server.dispatcher.store is not None
            server.dispatcher.store.create_device({
                "id": "mint",
                "name": "合成 Mint",
                "kind": "旁路由/网关",
                "group": "服务主机",
                "addresses": ["192.0.2.60"],
                "state": "unknown",
            })
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base_url = f"http://127.0.0.1:{server.server_address[1]}"
                t0 = datetime.now(UTC).replace(microsecond=0)

                # 1. Seed initial combined report with 4 same-source containers
                rc1 = reporter_main([
                    "--device-id", "mint", "--address", "192.0.2.60", "--interface", "wlo1", "--addr-file", str(addr_file),
                    "--heartbeat-out", str(hb),
                    "--source", "mint 宿主只读快照",
                    "--probe-file", str(probe_with_ctr), "--include-containers",
                    "--post-report-url", f"{base_url}/api/devices/mint/reports",
                    "--token-file", str(token_file), "--state-file", str(state_file),
                    "--observed-at", _iso(t0),
                ])
                self.assertEqual(rc1, 0)
                det1 = server.dispatcher.store.get_device_detail("mint")["device"]
                ctrs1 = [s for s in det1["services"] if s["environment"] == "容器"]
                self.assertEqual(len(ctrs1), 4)

                # 2. Attempting host-only refresh WITHOUT --include-containers must be REFUSED
                with self.assertRaises(RuntimeError):
                    reporter_main([
                        "--device-id", "mint", "--address", "192.0.2.60", "--interface", "wlo1", "--addr-file", str(addr_file),
                        "--source", "mint 宿主只读快照",
                        "--probe-file", str(probe_no_ctr),
                        "--post-report-url", f"{base_url}/api/devices/mint/reports",
                        "--token-file", str(token_file), "--state-file", str(state_file),
                        "--force", "--observed-at", _iso(t0 + timedelta(seconds=60)),
                    ])
                # Existing 4 containers remain untouched!
                det_after_refuse = server.dispatcher.store.get_device_detail("mint")["device"]
                self.assertEqual(len([s for s in det_after_refuse["services"] if s["environment"] == "容器"]), 4)

                # 3. Docker permission denied with --include-containers preserves existing 4 containers (source_merge)!
                rc3 = reporter_main([
                    "--device-id", "mint", "--address", "192.0.2.60", "--interface", "wlo1", "--addr-file", str(addr_file),
                    "--source", "mint 宿主只读快照",
                    "--probe-file", str(probe_perm_denied), "--include-containers",
                    "--post-report-url", f"{base_url}/api/devices/mint/reports",
                    "--token-file", str(token_file), "--state-file", str(state_file),
                    "--force", "--observed-at", _iso(t0 + timedelta(seconds=120)),
                ])
                self.assertEqual(rc3, 0)
                det3 = server.dispatcher.store.get_device_detail("mint")["device"]
                self.assertEqual(len([s for s in det3["services"] if s["environment"] == "容器"]), 4)

                # 4. Stale / conflict report (older timestamp -> stale_ignored, applied=False) MUST fail & NOT overwrite state-file!
                prev_state = json.loads(state_file.read_text(encoding="utf-8"))
                with self.assertRaises(RuntimeError):
                    reporter_main([
                        "--device-id", "mint", "--address", "192.0.2.60", "--interface", "wlo1", "--addr-file", str(addr_file),
                        "--source", "mint 宿主只读快照",
                        "--probe-file", str(probe_with_ctr), "--include-containers",
                        "--post-report-url", f"{base_url}/api/devices/mint/reports",
                        "--token-file", str(token_file), "--state-file", str(state_file),
                        "--force", "--observed-at", _iso(t0 - timedelta(seconds=300)),
                    ])
                self.assertEqual(json.loads(state_file.read_text(encoding="utf-8")), prev_state)
            finally:
                server.shutdown()
                server.server_close()

    def test_reporter_token_file_and_offline_end_to_end_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            hb = root / "heartbeat.json"
            probe1 = root / "probe1.txt"
            probe2 = root / "probe2.txt"
            addr_file = root / "addr.json"
            state_file = root / "state.json"
            token_file = root / "token"
            token = "synthetic-reporter-token-9876543210"
            probe1.write_text(_synthetic_probe_text(), encoding="utf-8")
            probe2.write_text(_synthetic_probe_text(extra_service="demo-extra.service"), encoding="utf-8")
            addr_file.write_text(_synthetic_addr_json(ifname="wlo1", ip="192.0.2.60"), encoding="utf-8")

            # Overly permissive token file must be rejected
            token_file.write_text(token, encoding="utf-8")
            os.chmod(token_file, 0o644)
            with self.assertRaises(RuntimeError):
                _read_token_file(token_file)
            os.chmod(token_file, 0o600)
            self.assertEqual(_read_token_file(token_file), token)

            # Seed live server with LAN_SELF_HOST_* configured
            prev_env = {k: os.environ.get(k) for k in ("LAN_SELF_HOST_DEVICE_ID", "LAN_SELF_HOST_ADDRESS", "LAN_SELF_HOST_HEARTBEAT_FILE")}
            os.environ["LAN_SELF_HOST_DEVICE_ID"] = "mint"
            os.environ["LAN_SELF_HOST_ADDRESS"] = "192.0.2.60"
            os.environ["LAN_SELF_HOST_HEARTBEAT_FILE"] = str(hb)
            try:
                server = Server(0, demo=False, data_dir=data_dir, admin_token=token)
                assert server.dispatcher.store is not None
                server.dispatcher.store.create_device({
                    "id": "mint",
                    "name": "合成 Mint",
                    "kind": "旁路由/网关",
                    "group": "服务主机",
                    "addresses": ["192.0.2.60"],
                    "state": "unknown",
                    "services": [
                        {
                            "id": "svc-manual-keep",
                            "name": "manual-app",
                            "type": "应用",
                            "environment": "宿主",
                            "state": "running",
                            "expectedState": "running",
                            "confirmation": "manual",
                            "source": "手动登记",
                        }
                    ],
                })
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    base_url = f"http://127.0.0.1:{server.server_address[1]}"
                    t0 = datetime.now(UTC).replace(microsecond=0)

                    # Run 1: write heartbeat + post report
                    rc = reporter_main([
                        "--device-id", "mint",
                        "--address", "192.0.2.60",
                        "--interface", "wlo1",
                        "--addr-file", str(addr_file),
                        "--heartbeat-out", str(hb),
                        "--source", "mint 宿主只读快照",
                        "--probe-file", str(probe1),
                        "--post-report-url", f"{base_url}/api/devices/mint/reports",
                        "--token-file", str(token_file),
                        "--state-file", str(state_file),
                        "--min-refresh-seconds", "600",
                        "--observed-at", _iso(t0),
                    ])
                    self.assertEqual(rc, 0)
                    _, ov = server.dispatcher.overview("")
                    mint = next(d for d in ov["devices"] if d["id"] == "mint")
                    self.assertEqual(mint["state"], "online")
                    self.assertTrue(mint["selfLiveness"]["applied"])
                    names = {s["name"] for s in mint["services"]}
                    self.assertIn("manual-app", names)
                    self.assertIn("ssh.service", names)
                    self.assertIn("alsa-state.service", names)
                    alsa = next(s for s in mint["services"] if s["name"] == "alsa-state.service")
                    self.assertEqual(alsa["state"], "idle")
                    self.assertEqual(alsa["source"], "mint 宿主只读快照")
                    manual = next(s for s in mint["services"] if s["name"] == "manual-app")
                    self.assertEqual(manual["expectedState"], "running")

                    # Run 2: same content 5 min later (< 600s) -> throttled, zero extra reports!
                    reports_before = len(server.dispatcher.store.get_device_detail("mint")["reports"])
                    rc2 = reporter_main([
                        "--device-id", "mint",
                        "--address", "192.0.2.60",
                        "--probe-file", str(probe1),
                        "--post-report-url", f"{base_url}/api/devices/mint/reports",
                        "--token-file", str(token_file),
                        "--state-file", str(state_file),
                        "--min-refresh-seconds", "600",
                        "--observed-at", _iso(t0 + timedelta(seconds=300)),
                    ])
                    self.assertEqual(rc2, 0)
                    reports_after = len(server.dispatcher.store.get_device_detail("mint")["reports"])
                    self.assertEqual(reports_after, reports_before)

                    # Run 3: content changed -> posts immediately and preserves manual service
                    rc3 = reporter_main([
                        "--device-id", "mint",
                        "--address", "192.0.2.60",
                        "--probe-file", str(probe2),
                        "--post-report-url", f"{base_url}/api/devices/mint/reports",
                        "--token-file", str(token_file),
                        "--state-file", str(state_file),
                        "--min-refresh-seconds", "600",
                        "--observed-at", _iso(t0 + timedelta(seconds=305)),
                    ])
                    self.assertEqual(rc3, 0)
                    det3 = server.dispatcher.store.get_device_detail("mint")["device"]
                    names3 = {s["name"] for s in det3["services"]}
                    self.assertIn("demo-extra.service", names3)
                    self.assertIn("manual-app", names3)
                    self.assertEqual(len(server.dispatcher.store.get_device_detail("mint")["reports"]), reports_before + 1)
                finally:
                    server.shutdown()
                    server.server_close()
            finally:
                for k, v in prev_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
