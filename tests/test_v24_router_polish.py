"""Unit tests for LAN Panel v2.4.0 backend router polish."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lan.api import APIDispatcher
from lan.auth import RuntimeConfig
from lan.diagnostics import load_router_meta, project_live_telemetry
from lan.discovery import build_snapshot, parse_discovery_snapshot
from lan.miwifi_collector import build_miwifi_discovery_snapshot

TOKEN = "v24-test-admin-token-0123456789abcdef"


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat()


def _make_dispatcher(tmp_root: Path) -> APIDispatcher:
    cfg = RuntimeConfig(
        demo=False,
        data_dir=tmp_root / "data",
        admin_token=TOKEN,
        discovery_dir=tmp_root / "discovery",
        discovery_interval=0,
    )
    return APIDispatcher(cfg)


def _api(dispatcher: APIDispatcher, method: str, path: str, body: dict | None = None):
    headers = {
        "host": "127.0.0.1:8765",
        "authorization": f"Bearer {TOKEN}",
    }
    if method in ("POST", "PUT", "DELETE"):
        headers["origin"] = "http://127.0.0.1:8765"
    payload = b""
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["content-type"] = "application/json"
    return dispatcher.handle(method=method, raw_path=path, query="", headers=headers, body=payload)


class TestRouterProjectionV24(unittest.TestCase):
    def _base_overview(self, router_state: str = "unknown", router_os: dict | None = None) -> dict:
        return {
            "mode": "live",
            "devices": [
                {
                    "id": "router",
                    "name": "主路由",
                    "kind": "路由器",
                    "group": "网络设备",
                    "addresses": ["192.168.31.1"],
                    "state": router_state,
                    "os": router_os or {"id": None, "name": None, "version": None, "confidence": "unknown"},
                    "services": [],
                },
                {
                    "id": "mint",
                    "name": "mint",
                    "kind": "服务器",
                    "group": "服务主机",
                    "addresses": ["192.168.31.60"],
                    "state": "online",
                    "os": {"id": "linuxmint", "name": "Linux Mint", "version": "22", "confidence": "confirmed"},
                    "services": [],
                },
            ],
            "links": [],
        }

    def _probes(self, *, state: str = "ok", stale: bool = False) -> dict:
        at = _iso(datetime.now(UTC))
        return {
            "schemaVersion": 1,
            "collectedAt": at,
            "ttlSeconds": 180,
            "stale": stale,
            "vantage": "host",
            "probes": [
                {
                    "id": "router-http",
                    "label": "主路由 Web",
                    "kind": "http",
                    "targetDeviceId": "router",
                    "serviceName": None,
                    "target": "http://192.168.31.1/",
                    "state": state,
                    "latencyMs": 3.2 if state == "ok" else None,
                    "detail": "HTTP 200" if state == "ok" else "timeout",
                    "at": at,
                }
            ],
        }

    def test_router_projected_online_when_probe_fresh_and_ok(self):
        out = project_live_telemetry(self._base_overview("unknown"), None, self._probes(state="ok", stale=False))
        router = next(d for d in out["devices"] if d["id"] == "router")
        self.assertEqual(router["state"], "online")

    def test_router_stays_unknown_when_probe_stale_or_failed(self):
        out_stale = project_live_telemetry(self._base_overview("unknown"), None, self._probes(state="ok", stale=True))
        router_stale = next(d for d in out_stale["devices"] if d["id"] == "router")
        self.assertEqual(router_stale["state"], "unknown")

        out_fail = project_live_telemetry(self._base_overview("unknown"), None, self._probes(state="failed", stale=False))
        router_fail = next(d for d in out_fail["devices"] if d["id"] == "router")
        self.assertEqual(router_fail["state"], "unknown")

    def test_manual_offline_or_sleeping_never_overridden(self):
        for manual_state in ("offline", "sleeping"):
            out = project_live_telemetry(
                self._base_overview(manual_state),
                None,
                self._probes(state="ok", stale=False),
            )
            router = next(d for d in out["devices"] if d["id"] == "router")
            self.assertEqual(router["state"], manual_state)

    def test_router_firmware_projected_from_miwifi_snapshot_only_when_unknown_and_fresh(self):
        now = datetime.now(UTC).replace(microsecond=0)
        init_info = {
            "displayName": "Xiaomi路由器BE3600",
            "routername": "XiaoQiang",
            "model": "xiaomi.router.rd15",
            "hardware": "RD15",
            "romversion": "1.0.47",
        }
        snap = build_miwifi_discovery_snapshot(
            {"list": []},
            init_info=init_info,
            source="miwifi-router",
            ttl_seconds=180,
            collected_at=_iso(now - timedelta(seconds=10)),
        )
        self.assertEqual(snap["routerMeta"]["romversion"], "1.0.47")
        self.assertEqual(snap["routerMeta"]["displayName"], "Xiaomi路由器BE3600")
        parsed = parse_discovery_snapshot(snap)
        self.assertEqual(parsed["routerMeta"]["hardware"], "RD15")

        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            disc_dir = Path(tmp) / "discovery"
            disc_dir.mkdir(parents=True)
            (disc_dir / "miwifi-router.json").write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")

            meta = load_router_meta(disc_dir, now_dt=now)
            self.assertIsNotNone(meta)
            out = project_live_telemetry(self._base_overview("unknown"), None, self._probes(), router_meta=meta)
            router = next(d for d in out["devices"] if d["id"] == "router")
            self.assertEqual(router["os"]["id"], "miwifi")
            self.assertEqual(router["os"]["name"], "MiWiFi")
            self.assertEqual(router["os"]["version"], "1.0.47")
            self.assertEqual(router["os"]["confidence"], "confirmed")

            # Does not overwrite confirmed/manual OS
            manual_os = {"id": "openwrt", "name": "OpenWrt", "version": "24.10", "confidence": "manual"}
            out_manual = project_live_telemetry(
                self._base_overview("unknown", router_os=manual_os),
                None,
                self._probes(),
                router_meta=meta,
            )
            router_manual = next(d for d in out_manual["devices"] if d["id"] == "router")
            self.assertEqual(router_manual["os"]["id"], "openwrt")
            self.assertEqual(router_manual["os"]["confidence"], "manual")

            # Stale snapshot returns None
            self.assertIsNone(load_router_meta(disc_dir, now_dt=now + timedelta(seconds=600)))

            # Backward-compatible visibilityScope fallback when routerMeta absent
            legacy_snap = dict(snap)
            legacy_snap.pop("routerMeta", None)
            (disc_dir / "miwifi-router.json").write_text(json.dumps(legacy_snap, ensure_ascii=False), encoding="utf-8")
            legacy_meta = load_router_meta(disc_dir, now_dt=now)
            self.assertIsNotNone(legacy_meta)
            self.assertEqual(legacy_meta["romversion"], "1.0.47")
            self.assertEqual(legacy_meta["displayName"], "Xiaomi路由器BE3600")


class TestDiscoveryNamingAndNoiseV24(unittest.TestCase):
    def test_router_clients_auto_naming_uses_fingerprint_display_name(self):
        now_iso = _iso(datetime.now(UTC))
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
                {
                    "list": [
                        {
                            "mac": "00:A5:0A:00:55:06",
                            "name": "Redmi-K70-Pro",
                            "type": 2,
                            "ip": [{"ip": "192.168.31.142", "active": 1}],
                        },
                        {
                            "mac": "9A:3A:40:98:3B:60",
                            "name": "MacBook-M1",
                            "type": 2,
                            "ip": [{"ip": "192.168.31.30", "active": 1}],
                        },
                        {
                            "mac": "AA:BB:CC:DD:EE:01",
                            "name": "AA:BB:CC:DD:EE:01",
                            "type": 2,
                            "ip": [{"ip": "192.168.31.156", "active": 1}],
                        },
                    ]
                },
                source="miwifi-router",
                ttl_seconds=180,
                collected_at=now_iso,
            )
            st, res, _ = _api(dispatcher, "POST", "/api/discovery/snapshots", body=snap)
            self.assertEqual(st, 200, res)
            assert dispatcher.store is not None
            devs_by_ip = {d["addresses"][0]: d for d in dispatcher.store.list_devices()}
            self.assertEqual(devs_by_ip["192.168.31.142"]["name"], "Redmi K70 Pro")
            self.assertEqual(devs_by_ip["192.168.31.30"]["name"], "MacBook M1")
            self.assertTrue(devs_by_ip["192.168.31.156"]["name"].startswith("未知终端"))

    def test_unreachable_no_mac_observation_skips_pending_spam(self):
        now_iso = _iso(datetime.now(UTC))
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
            st, _, _ = _api(dispatcher, "PUT", "/api/discovery/sources/mint-neigh-wlo1", body={
                "sourceKind": "host_neighbor",
                "enabled": True,
                "allowedInterfaces": ["wlo1"],
                "visibilityScope": "wlo1 test",
                "completeness": "partial",
                "ttlSeconds": 180,
            })
            self.assertEqual(st, 200)

            snap = build_snapshot(
                source="mint-neigh-wlo1",
                source_kind="host_neighbor",
                interface="wlo1",
                collected_at=now_iso,
                observations=[
                    {"ip": "192.168.31.199", "mac": None, "state": "FAILED"},
                    {"ip": "192.168.31.198", "mac": None, "state": "STALE"},
                ],
            )
            st, res, _ = _api(dispatcher, "POST", "/api/discovery/snapshots", body=snap)
            self.assertEqual(st, 200, res)
            assert dispatcher.store is not None
            pending = dispatcher.store.list_discovery_pending(status="open")
            # Bare FAILED IP produces zero noise when router_clients is enabled; STALE IP-only still recorded
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["addresses"], ["192.168.31.198"])
            self.assertEqual(pending[0]["evidenceClass"], "cached")

            # Also suppressed directly on router_clients snapshots
            r_snap = build_snapshot(
                source="miwifi-router",
                source_kind="router_clients",
                interface=None,
                collected_at=now_iso,
                observations=[
                    {"ip": "192.168.31.197", "mac": None, "state": "OFFLINE"},
                ],
            )
            st, res, _ = _api(dispatcher, "POST", "/api/discovery/snapshots", body=r_snap)
            self.assertEqual(st, 200, res)
            pending_after = dispatcher.store.list_discovery_pending(status="open")
            self.assertEqual(len(pending_after), 1)


if __name__ == "__main__":
    unittest.main()
