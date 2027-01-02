"""Compose LAN_SELF_HOST_* 透传、ASGI 本机心跳与 systemd LoadCredential 权限回归。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from lan.asgi import create_app
from lan.self_host_reporter import _read_token_file, build_heartbeat_payload
from tests.deployment.test_asgi import request

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "compose.yaml"
TLS_OVERRIDE_FILE = REPO_ROOT / "compose.ssh-tls.yaml"
DEFAULT_IMAGE_RE = re.compile(r"^ghcr\.io/mike666wq/lan-panel:v\d+\.\d+\.\d+$")
SELF_HOST_ENV_KEYS = (
    "LAN_SELF_HOST_DEVICE_ID",
    "LAN_SELF_HOST_ADDRESS",
    "LAN_SELF_HOST_INTERFACE",
    "LAN_SELF_HOST_HEARTBEAT_FILE",
    "LAN_SELF_HOST_TTL_SECONDS",
)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ComposeAndSelfLivenessDeploymentTests(unittest.TestCase):
    def test_compose_forwards_all_five_self_host_vars_and_stays_hardened(self):
        raw = COMPOSE_FILE.read_text(encoding="utf-8")
        m = re.search(r"\$\{LAN_IMAGE:-([^}]+)\}", raw)
        self.assertIsNotNone(m)
        default_image = m.group(1)
        self.assertRegex(default_image, DEFAULT_IMAGE_RE)
        for key in SELF_HOST_ENV_KEYS:
            self.assertIn(f"{key}: ${{{key}:-}}", raw)
        self.assertNotIn("/var/run/docker.sock", raw)
        self.assertNotIn("network_mode: host", raw)

        if shutil.which("docker") is None:
            self.skipTest("docker CLI unavailable")

        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("LAN_")}
        # 1) Default (empty, isolated from any user .env via --env-file /dev/null): all 5 keys forwarded as ""
        proc_def = subprocess.run(
            ["docker", "compose", "--env-file", "/dev/null", "-f", str(COMPOSE_FILE), "config", "--format", "json"],
            env=clean_env,
            capture_output=True,
            text=True,
            check=True,
        )
        cfg_def = json.loads(proc_def.stdout)
        panel_def = cfg_def["services"]["panel"]
        self.assertEqual(panel_def["image"], default_image)
        self.assertIn("ALL", panel_def.get("cap_drop", []))
        self.assertIn("no-new-privileges:true", panel_def.get("security_opt", []))
        for key in SELF_HOST_ENV_KEYS:
            self.assertEqual(panel_def["environment"].get(key), "")
        for vol in panel_def.get("volumes", []):
            self.assertNotIn("docker.sock", str(vol))

        # 2) Full 5-var env forwarded intact (still isolated from any local .env)
        full_env = {
            **clean_env,
            "LAN_SELF_HOST_DEVICE_ID": "mint",
            "LAN_SELF_HOST_ADDRESS": "192.168.31.60",
            "LAN_SELF_HOST_INTERFACE": "wlo1",
            "LAN_SELF_HOST_HEARTBEAT_FILE": "/self-liveness/heartbeat.json",
            "LAN_SELF_HOST_TTL_SECONDS": "180",
        }
        proc_full = subprocess.run(
            ["docker", "compose", "--env-file", "/dev/null", "-f", str(COMPOSE_FILE), "config", "--format", "json"],
            env=full_env,
            capture_output=True,
            text=True,
            check=True,
        )
        env_full = json.loads(proc_full.stdout)["services"]["panel"]["environment"]
        for key in SELF_HOST_ENV_KEYS:
            self.assertEqual(env_full.get(key), full_env[key])

    def test_compose_tls_override_keeps_ssh_opt_in(self):
        raw = TLS_OVERRIDE_FILE.read_text(encoding="utf-8")
        self.assertIn("LAN_SSH_ENABLED: ${LAN_SSH_ENABLED:-0}", raw)
        if shutil.which("docker") is None:
            self.skipTest("docker CLI unavailable")

        base_env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("LAN_")},
            "LAN_TLS_CERT_HOST_PATH": "/srv/lan-tls/tls.crt",
            "LAN_TLS_KEY_HOST_PATH": "/srv/lan-tls/tls.key",
        }
        # 1) HTTPS override alone must NOT enable SSH
        proc_default = subprocess.run(
            [
                "docker", "compose", "--env-file", "/dev/null",
                "-f", str(COMPOSE_FILE), "-f", str(TLS_OVERRIDE_FILE),
                "config", "--format", "json",
            ],
            env=base_env,
            capture_output=True,
            text=True,
            check=True,
        )
        env_default = json.loads(proc_default.stdout)["services"]["panel"]["environment"]
        self.assertEqual(env_default.get("LAN_SSH_ENABLED"), "0")
        self.assertEqual(env_default.get("LAN_SSH_TRUSTED_PROXY_HTTPS"), "0")

        # 2) Explicit LAN_SSH_ENABLED=1 preserves opt-in behavior
        proc_opt_in = subprocess.run(
            [
                "docker", "compose", "--env-file", "/dev/null",
                "-f", str(COMPOSE_FILE), "-f", str(TLS_OVERRIDE_FILE),
                "config", "--format", "json",
            ],
            env={**base_env, "LAN_SSH_ENABLED": "1"},
            capture_output=True,
            text=True,
            check=True,
        )
        env_opt_in = json.loads(proc_opt_in.stdout)["services"]["panel"]["environment"]
        self.assertEqual(env_opt_in.get("LAN_SSH_ENABLED"), "1")
        self.assertEqual(env_opt_in.get("LAN_SSH_TRUSTED_PROXY_HTTPS"), "0")

    def test_asgi_self_host_empty_partial_fresh_and_stale(self):
        token = "asgi-selflive-token-0123456789abcdef"
        auth = {"Authorization": f"Bearer {token}"}
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            hb = root / "heartbeat.json"

            # Empty Compose defaults -> disabled cleanly
            empty_env = {"LAN_DATA_DIR": str(data_dir), "LAN_ADMIN_TOKEN": token, **{k: "" for k in SELF_HOST_ENV_KEYS}}
            with patch.dict(os.environ, empty_env, clear=True):
                app_off = create_app()
            self.assertIsNone(app_off.state.lan_config.self_host_liveness)

            # Partial config -> fails fast with ValueError
            partial_env = {**empty_env, "LAN_SELF_HOST_DEVICE_ID": "mint"}
            with patch.dict(os.environ, partial_env, clear=True):
                with self.assertRaises(ValueError):
                    create_app()

            # Fresh heartbeat -> overview & /api/discovery/status match
            now = datetime.now(UTC).replace(microsecond=0)
            hb.write_text(
                json.dumps(build_heartbeat_payload(
                    device_id="mint",
                    address="192.0.2.60",
                    interface="wlo1",
                    observed_at=_iso(now),
                    ttl_seconds=180,
                )),
                encoding="utf-8",
            )
            full_env = {
                "LAN_DATA_DIR": str(data_dir),
                "LAN_ADMIN_TOKEN": token,
                "LAN_SELF_HOST_DEVICE_ID": "mint",
                "LAN_SELF_HOST_ADDRESS": "192.0.2.60",
                "LAN_SELF_HOST_INTERFACE": "wlo1",
                "LAN_SELF_HOST_HEARTBEAT_FILE": str(hb),
                "LAN_SELF_HOST_TTL_SECONDS": "180",
            }
            with patch.dict(os.environ, full_env, clear=True):
                app = create_app()
            app.state.lan_dispatcher.store.create_device({
                "id": "mint",
                "name": "合成 Mint",
                "kind": "旁路由/网关",
                "group": "服务主机",
                "addresses": ["192.0.2.60"],
                "state": "unknown",
            })
            st_ov, _, body_ov = asyncio.run(request(app, "/api/overview", headers=auth))
            st_ds, _, body_ds = asyncio.run(request(app, "/api/discovery/status", headers=auth))
            self.assertEqual((st_ov, st_ds), (200, 200))
            ov = json.loads(body_ov)
            ds = json.loads(body_ds)
            mint = next(d for d in ov["devices"] if d["id"] == "mint")
            self.assertEqual(mint["state"], "online")
            self.assertEqual(mint["selfLiveness"]["interface"], "wlo1")
            self.assertEqual(ov["discoverySummary"]["counts"], ds["counts"])
            self.assertEqual(ds["counts"]["online"], 1)

            # Stale heartbeat -> falls back to unknown
            hb.write_text(
                json.dumps(build_heartbeat_payload(
                    device_id="mint",
                    address="192.0.2.60",
                    interface="wlo1",
                    observed_at=_iso(now - timedelta(seconds=600)),
                    ttl_seconds=180,
                )),
                encoding="utf-8",
            )
            _, _, body_ov2 = asyncio.run(request(app, "/api/overview", headers=auth))
            ov2 = json.loads(body_ov2)
            mint2 = next(d for d in ov2["devices"] if d["id"] == "mint")
            self.assertEqual(mint2["state"], "unknown")
            self.assertEqual(mint2["selfLiveness"]["status"], "stale")
            self.assertEqual(ov2["discoverySummary"]["counts"]["online"], 0)

    def test_systemd_load_credential_token_file_modes(self):
        token = "systemd-cred-token-0123456789abcdef"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cred_dir = root / "creds"
            cred_dir.mkdir(mode=0o750)
            os.chmod(cred_dir, 0o750)
            cred_file = cred_dir / "report-token"
            cred_file.write_text(token, encoding="utf-8")

            # 0440 outside CREDENTIALS_DIRECTORY -> rejected
            os.chmod(cred_file, 0o440)
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(RuntimeError):
                    _read_token_file(cred_file)

            # 0440 inside private CREDENTIALS_DIRECTORY (0750) -> accepted
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": str(cred_dir)}, clear=True):
                self.assertEqual(_read_token_file(cred_file), token)

                # world-readable or group-writable credential file -> rejected
                os.chmod(cred_file, 0o644)
                with self.assertRaises(RuntimeError):
                    _read_token_file(cred_file)
                os.chmod(cred_file, 0o460)
                with self.assertRaises(RuntimeError):
                    _read_token_file(cred_file)

                # world-readable CREDENTIALS_DIRECTORY (0755) -> rejected
                os.chmod(cred_file, 0o440)
                os.chmod(cred_dir, 0o755)
                with self.assertRaises(RuntimeError):
                    _read_token_file(cred_file)


if __name__ == "__main__":
    unittest.main()
