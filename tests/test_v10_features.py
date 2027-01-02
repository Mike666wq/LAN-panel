"""LAN Panel v1.0.0 后端特性测试：外部探针上报与合并、状态指纹、在线 SQLite 备份与保留清理。"""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from lan.api import APIDispatcher
from lan.auth import RuntimeConfig
from lan.backup_runner import run_backup
from lan.diagnostics import (
    EXTERNAL_PROBES_FILENAME,
    load_external_probes,
    project_live_telemetry,
    store_external_probe_snapshot,
    validate_external_probe_snapshot,
)
from lan.schema import APIError
from lan.store import InventoryStore


def _now_iso(offset_seconds: int = 0) -> str:
    dt = datetime.now(UTC) + timedelta(seconds=offset_seconds)
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


class ExternalProbesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.admin_token = "v10-admin-token-0123456789abcdef"
        self.config = RuntimeConfig.from_env(
            demo=False,
            data_dir=self.data_dir,
            admin_token=self.admin_token,
        )
        self.dispatcher = APIDispatcher(self.config)
        self.admin_hdr = {
            "authorization": f"Bearer {self.admin_token}",
            "content-type": "application/json",
            "host": "127.0.0.1:8765",
            "origin": "http://127.0.0.1:8765",
            "sec-fetch-site": "same-origin",
        }

    def tearDown(self):
        self._tmp.cleanup()

    def _create_device(self, dev_id: str, name: str, *, services: list[dict] | None = None):
        body = {"id": dev_id, "name": name}
        if services:
            body["services"] = services
        status, data, _ = self.dispatcher.handle(
            method="POST",
            raw_path="/api/devices",
            query="",
            headers=self.admin_hdr,
            body=json.dumps(body).encode("utf-8"),
        )
        self.assertEqual(status, 201, data)
        return data["device"]

    def _create_device_token(self, dev_id: str, label: str = "collector") -> tuple[str, str]:
        status, data, _ = self.dispatcher.handle(
            method="POST",
            raw_path=f"/api/devices/{dev_id}/tokens",
            query="",
            headers=self.admin_hdr,
            body=json.dumps({"label": label}).encode("utf-8"),
        )
        self.assertEqual(status, 201, data)
        return data["token"], data["record"]["id"]

    def _post_probes(self, payload: dict, *, token: str | None = None):
        hdrs = dict(self.admin_hdr)
        hdrs["authorization"] = f"Bearer {token or self.admin_token}"
        return self.dispatcher.handle(
            method="POST",
            raw_path="/api/probes/snapshots",
            query="",
            headers=hdrs,
            body=json.dumps(payload).encode("utf-8"),
        )

    def test_admin_and_scoped_device_token_ingestion_and_scope_checks(self):
        self._create_device(
            "mint",
            "mint",
            services=[
                {"id": "svc-dns", "name": "mint-client-dns", "type": "systemd", "state": "running"},
                {"id": "svc-panel", "name": "lan-panel", "type": "http", "state": "running"},
            ],
        )
        self._create_device(
            "router",
            "router",
            services=[
                {"id": "svc-web", "name": "router-web", "type": "http", "state": "running"},
            ],
        )
        self._create_device("mac-mini", "Mac Mini")
        self._create_device("laptop", "Remote Laptop")

        mac_token, mac_tok_id = self._create_device_token("mac-mini", "mac-probe")

        # 1. Missing auth -> 401
        status, _, _ = self.dispatcher.handle(
            method="POST",
            raw_path="/api/probes/snapshots",
            query="",
            headers={"content-type": "application/json"},
            body=b"{}",
        )
        self.assertEqual(status, 401)

        # 2. Device token omits sourceDeviceId -> defaults to token's deviceId
        now_ts = _now_iso()
        status, resp, _ = self._post_probes({
            "vantage": "lan",
            "collectedAt": now_ts,
            "ttlSeconds": 300,
            "probes": [
                {
                    "id": "lan-dns-53",
                    "label": "LAN DNS (:53)",
                    "kind": "dns",
                    "targetDeviceId": "mint",
                    "serviceName": "mint-client-dns",
                    "target": "192.168.31.60:53",
                    "state": "ok",
                    "latencyMs": 3.25,
                    "detail": "应答 1 条记录",
                    "at": now_ts,
                },
                {
                    "id": "lan-panel-http",
                    "label": "LAN Panel HTTP",
                    "kind": "http",
                    "targetDeviceId": "mint",
                    "serviceName": "lan-panel",
                    "target": "http://192.168.31.60:8765/healthz",
                    "state": "ok",
                    "latencyMs": 12.5,
                    "detail": "HTTP 200",
                    "at": now_ts,
                },
            ],
        }, token=mac_token)
        self.assertEqual(status, 200, resp)
        self.assertEqual(resp["sourceDeviceId"], "mac-mini")
        self.assertEqual(resp["acceptedCount"], 2)

        ext_path = self.data_dir / EXTERNAL_PROBES_FILENAME
        self.assertTrue(ext_path.exists())
        self.assertEqual(stat.S_IMODE(ext_path.stat().st_mode), 0o640)

        # 3. Cross-device sourceDeviceId rejected with 403
        status, err, _ = self._post_probes({
            "vantage": "lan",
            "sourceDeviceId": "laptop",
            "collectedAt": now_ts,
            "probes": [{
                "id": "p1",
                "label": "p1",
                "kind": "tcp",
                "state": "ok",
            }],
        }, token=mac_token)
        self.assertEqual(status, 403, err)

        # 4. Device token cannot subscribe to /api/events
        with self.assertRaises(APIError) as ctx:
            self.dispatcher.authorize_events_stream(
                headers={"authorization": f"Bearer {mac_token}"},
                query="",
            )
        self.assertEqual(ctx.exception.status, 403)

        # 5. Admin ingests remote vantage probe targeting router
        status, r_resp, _ = self._post_probes({
            "vantage": "remote",
            "sourceDeviceId": "laptop",
            "collectedAt": now_ts,
            "ttlSeconds": 300,
            "probes": [{
                "id": "remote-router-http",
                "label": "远端访问主路由",
                "kind": "https",
                "targetDeviceId": "router",
                "serviceName": "router-web",
                "target": "https://router.example",
                "state": "failed",
                "latencyMs": 240.0,
                "detail": "502 Bad Gateway",
                "at": now_ts,
            }],
        })
        self.assertEqual(status, 200, r_resp)

        # 6. Overview merges externalProbes and attaches checks with truthful location labels
        status, ov, _ = self.dispatcher.handle(
            method="GET",
            raw_path="/api/overview",
            query="",
            headers={"authorization": f"Bearer {self.admin_token}"},
        )
        self.assertEqual(status, 200)
        ext = ov["probes"]["externalProbes"]
        self.assertEqual(len(ext), 3)
        by_id = {p["id"]: p for p in ext}
        self.assertEqual(by_id["lan-dns-53"]["vantage"], "lan")
        self.assertEqual(by_id["remote-router-http"]["vantage"], "remote")

        devs = {d["id"]: d for d in ov["devices"]}
        mint_dns = next(s for s in devs["mint"]["services"] if s["name"] == "mint-client-dns")
        dns_check = next(c for c in mint_dns["checks"] if c["id"] == "ext-mac-mini-lan-dns-53")
        self.assertEqual(dns_check["location"], "局域网终端")
        self.assertEqual(dns_check["state"], "ok")

        router_web = next(s for s in devs["router"]["services"] if s["name"] == "router-web")
        r_check = next(c for c in router_web["checks"] if c["id"] == "ext-laptop-remote-router-http")
        self.assertEqual(r_check["location"], "远端节点")
        self.assertEqual(r_check["state"], "failed")

        # 7. Revoked device token returns 401
        status, _, _ = self.dispatcher.handle(
            method="DELETE",
            raw_path=f"/api/devices/mac-mini/tokens/{mac_tok_id}",
            query="",
            headers=self.admin_hdr,
        )
        self.assertEqual(status, 200)
        status, _, _ = self._post_probes({
            "vantage": "lan",
            "probes": [{"id": "p1", "label": "p1", "kind": "dns", "state": "ok"}],
        }, token=mac_token)
        self.assertEqual(status, 401)

    def test_validation_rejects_invalid_and_oversize_payloads(self):
        # Unknown top-level key
        status, _, _ = self._post_probes({
            "vantage": "lan",
            "sourceDeviceId": "mac-mini",
            "evil": True,
            "probes": [{"id": "p1", "label": "p1", "kind": "dns", "state": "ok"}],
        })
        self.assertEqual(status, 422)

        # Unknown probe item key
        status, _, _ = self._post_probes({
            "vantage": "lan",
            "sourceDeviceId": "mac-mini",
            "probes": [{"id": "p1", "label": "p1", "kind": "dns", "state": "ok", "cmd": "rm"}],
        })
        self.assertEqual(status, 422)

        # Empty probes
        status, _, _ = self._post_probes({
            "vantage": "lan",
            "sourceDeviceId": "mac-mini",
            "probes": [],
        })
        self.assertEqual(status, 422)

        # More than 32 probes
        status, _, _ = self._post_probes({
            "vantage": "lan",
            "sourceDeviceId": "mac-mini",
            "probes": [
                {"id": f"p-{i}", "label": f"Probe {i}", "kind": "tcp", "state": "ok"}
                for i in range(33)
            ],
        })
        self.assertEqual(status, 422)

        # Invalid vantage
        status, _, _ = self._post_probes({
            "vantage": "wan",
            "sourceDeviceId": "mac-mini",
            "probes": [{"id": "p1", "label": "p1", "kind": "tcp", "state": "ok"}],
        })
        self.assertEqual(status, 422)

    def test_source_bound_and_expiry_filtering(self):
        # Store 35 distinct sources; bounded to 32 newest
        base_dt = datetime.now(UTC) - timedelta(seconds=120)
        for i in range(35):
            ts = (base_dt + timedelta(seconds=i)).isoformat(timespec="seconds").replace("+00:00", "Z")
            snap = validate_external_probe_snapshot({
                "vantage": "lan",
                "sourceDeviceId": f"src-{i:02d}",
                "collectedAt": ts,
                "ttlSeconds": 600,
                "probes": [{"id": "ping", "label": "Ping", "kind": "ping", "state": "ok"}],
            })
            store_external_probe_snapshot(self.data_dir, snap)

        loaded = load_external_probes(self.data_dir)
        self.assertEqual(len(loaded), 32)
        kept_ids = {p["sourceDeviceId"] for p in loaded}
        self.assertNotIn("src-00", kept_ids)
        self.assertNotIn("src-01", kept_ids)
        self.assertNotIn("src-02", kept_ids)
        self.assertIn("src-34", kept_ids)

        # Expired snapshot is excluded on read
        old_ts = _now_iso(-600)
        expired_snap = validate_external_probe_snapshot({
            "vantage": "remote",
            "sourceDeviceId": "expired-node",
            "collectedAt": old_ts,
            "ttlSeconds": 60,
            "probes": [{"id": "old-p", "label": "Old", "kind": "http", "state": "ok"}],
        })
        store_external_probe_snapshot(self.data_dir, expired_snap)
        loaded_after = load_external_probes(self.data_dir)
        self.assertNotIn("expired-node", {p["sourceDeviceId"] for p in loaded_after})

        # Demo mode rejects POST /api/probes/snapshots
        demo_disp = APIDispatcher(RuntimeConfig.from_env(demo=True))
        d_status, _, _ = demo_disp.handle(
            method="POST",
            raw_path="/api/probes/snapshots",
            query="",
            headers={"content-type": "application/json"},
            body=json.dumps({
                "vantage": "lan",
                "sourceDeviceId": "x",
                "probes": [{"id": "p1", "label": "p1", "kind": "dns", "state": "ok"}],
            }).encode("utf-8"),
        )
        self.assertEqual(d_status, 403)

    def test_state_fingerprint_tracks_db_and_telemetry_files(self):
        gw_file = self.root / "gateway.json"
        pb_file = self.root / "probes.json"
        disc_dir = self.root / "disc"
        disc_dir.mkdir()
        cfg = RuntimeConfig.from_env(
            demo=False,
            data_dir=self.data_dir,
            admin_token=self.admin_token,
            gateway_file=gw_file,
            probes_file=pb_file,
            discovery_dir=disc_dir,
        )
        disp = APIDispatcher(cfg)
        fp0 = disp.compute_state_fingerprint()

        # DB change alters fingerprint
        self._create_device("fp-dev", "Fingerprint Dev")
        fp1 = disp.compute_state_fingerprint()
        self.assertNotEqual(fp0, fp1)

        # Gateway file change alters fingerprint
        gw_file.write_text('{"a": 1}', encoding="utf-8")
        fp2 = disp.compute_state_fingerprint()
        self.assertNotEqual(fp1, fp2)

        # Discovery file change alters fingerprint
        (disc_dir / "snap.json").write_text('{"ok": true}', encoding="utf-8")
        fp3 = disp.compute_state_fingerprint()
        self.assertNotEqual(fp2, fp3)

        # External probes file change alters fingerprint
        self._post_probes({
            "vantage": "lan",
            "sourceDeviceId": "fp-dev",
            "probes": [{"id": "p1", "label": "p1", "kind": "http", "state": "ok"}],
        })
        fp4 = disp.compute_state_fingerprint()
        self.assertNotEqual(fp3, fp4)

    def test_project_live_telemetry_with_external_probes_only(self):
        ov = {
            "devices": [{
                "id": "mint",
                "name": "mint",
                "services": [{"id": "s1", "name": "lan-panel", "checks": []}],
            }],
            "links": [],
        }
        ext = [{
            "vantage": "remote",
            "sourceDeviceId": "peer-a",
            "id": "panel-check",
            "label": "Panel Remote",
            "kind": "http",
            "targetDeviceId": "mint",
            "serviceName": "lan-panel",
            "target": "http://10.0.0.1:8765/healthz",
            "state": "ok",
            "latencyMs": 42.0,
            "detail": "HTTP 200",
            "at": _now_iso(),
        }]
        out = project_live_telemetry(ov, None, None, external_probes=ext)
        self.assertEqual(out["probes"]["externalProbes"], ext)
        checks = out["devices"][0]["services"][0]["checks"]
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]["location"], "远端节点")
        self.assertNotIn("diagnostics", out)


class BackupRunnerTests(unittest.TestCase):
    def test_backup_integrity_permissions_and_pruning(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            backup_dir = root / "backups"
            backup_dir.mkdir()
            store = InventoryStore(data_dir, read_only=False)
            store.create_device({"id": "dev-1", "name": "Backup Test Device"})

            # Pre-seed 3 older backups and 1 unrelated file
            for idx, name in enumerate([
                "lan-20260101T000000Z.db",
                "lan-20260102T000000Z.db",
                "lan-20260103T000000Z.db",
            ]):
                p = backup_dir / name
                p.write_bytes(b"old-backup")
                os.utime(p, (1700000000 + idx * 10, 1700000000 + idx * 10))
            unrelated = backup_dir / "notes.txt"
            unrelated.write_text("keep me", encoding="utf-8")

            res = run_backup(data_dir, backup_dir, keep=2, now_dt=datetime(2027, 1, 2, 8, 0, 0, tzinfo=UTC))
            self.assertTrue(res["ok"])
            self.assertEqual(res["pruned"], 2)
            backup_path = Path(str(res["backup"]))
            self.assertEqual(backup_path.name, "lan-20270102T080000Z.db")
            self.assertTrue(backup_path.exists())
            self.assertEqual(stat.S_IMODE(backup_path.stat().st_mode), 0o600)
            self.assertGreater(res["bytes"], 0)

            conn = sqlite3.connect(str(backup_path))
            try:
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                cnt = conn.execute("SELECT COUNT(*) FROM devices WHERE id = 'dev-1'").fetchone()[0]
                self.assertEqual(cnt, 1)
            finally:
                conn.close()

            remaining = sorted(p.name for p in backup_dir.iterdir())
            self.assertEqual(remaining, [
                "lan-20260103T000000Z.db",
                "lan-20270102T080000Z.db",
                "notes.txt",
            ])

            # CLI invocation outputs valid JSON
            proc = subprocess.run(
                [
                    sys.executable, "-B", "-m", "lan.backup_runner",
                    "--data-dir", str(data_dir),
                    "--backup-dir", str(backup_dir),
                    "--keep", "2",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cli_out = json.loads(proc.stdout.strip())
            self.assertTrue(cli_out["ok"])
            self.assertEqual(cli_out["pruned"], 1)

            # Invalid --keep returns non-zero
            bad_proc = subprocess.run(
                [
                    sys.executable, "-B", "-m", "lan.backup_runner",
                    "--data-dir", str(data_dir),
                    "--backup-dir", str(backup_dir),
                    "--keep", "0",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(bad_proc.returncode, 0)


class CollectorScriptTests(unittest.TestCase):
    def test_report_macos_script_syntax_and_dry_run_flags(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "report-macos.sh"
        syntax = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        # Default dry-run stays plain report JSON
        res_plain = subprocess.run(
            ["bash", str(script), "--panel", "http://127.0.0.1:8765", "--device", "test-mac", "--dry-run"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_plain.returncode, 0, res_plain.stderr)
        plain_obj = json.loads(res_plain.stdout)
        self.assertIn("report", plain_obj)
        self.assertNotIn("lanProbeSnapshot", plain_obj)

        # --with-lan-probe --dry-run includes valid lanProbeSnapshot
        res_probe = subprocess.run(
            [
                "bash", str(script),
                "--panel", "http://127.0.0.1:1",
                "--device", "test-mac",
                "--with-lan-probe",
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_probe.returncode, 0, res_probe.stderr)
        probe_obj = json.loads(res_probe.stdout)
        self.assertIn("report", probe_obj)
        self.assertIn("lanProbeSnapshot", probe_obj)
        validated = validate_external_probe_snapshot(probe_obj["lanProbeSnapshot"])
        self.assertEqual(validated["vantage"], "lan")
        self.assertEqual(validated["sourceDeviceId"], "test-mac")
        self.assertEqual(len(validated["probes"]), 2)
