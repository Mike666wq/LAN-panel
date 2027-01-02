"""LAN Panel v2.3.1 单元测试：EasyTier 节点统一指纹与 LAN↔Overlay 零重复融合。"""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
import unittest

from lan.diagnostics import project_live_telemetry
from lan.fingerprint import infer_device_fingerprint
from lan.schema import OS_ICON_WHITELIST


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _base_overview(extra_devices: list[dict] | None = None) -> dict:
    devices = [
        {
            "id": "router",
            "name": "主路由",
            "kind": "路由器",
            "group": "网络设备",
            "addresses": ["192.168.31.1"],
            "state": "online",
            "placement": {"zone": "network", "slot": None},
            "aliases": [],
            "services": [],
        },
        {
            "id": "mint",
            "name": "mint",
            "kind": "服务器",
            "group": "服务主机",
            "addresses": ["192.168.31.60", "10.144.144.13"],
            "state": "online",
            "placement": {"zone": "server", "slot": None},
            "aliases": [],
            "services": [],
        },
    ]
    if extra_devices:
        devices.extend(extra_devices)
    return {
        "devices": devices,
        "links": [],
        "paths": [],
        "events": [],
    }


def _gw_snapshot(peers: list[dict], *, stale: bool = False) -> dict:
    return {
        "schemaVersion": 1,
        "collectedAt": _now_iso(),
        "ttlSeconds": 180,
        "stale": stale,
        "errors": [],
        "defaultRoute": {"gateway": "192.168.31.1", "dev": "wlo1", "src": "192.168.31.60"},
        "easytier": {
            "ok": True,
            "local": {"hostname": "mint", "virtualIp": "10.144.144.13"},
            "peers": peers,
        },
        "services": {"easytier@default.service": "active"},
    }


class TestV231FingerprintParity(unittest.TestCase):
    def test_redmi_k_series_and_overlay_parity(self):
        # Exact model & kind parity between LAN MiWiFi hostnames and EasyTier short hostnames
        lan_k70 = infer_device_fingerprint(hostname="Redmi-K70-Pro", connection_hint="wifi-5g")
        lan_k70_space = infer_device_fingerprint(hostname="redmi k70pro")
        et_k70 = infer_device_fingerprint(hostname="k70pro")
        for fp in (lan_k70, lan_k70_space, et_k70):
            self.assertEqual(fp["group"], "个人终端")
            self.assertEqual(fp["kind"], "手机")
            self.assertEqual(fp["model"], "Redmi K70 Pro")
            self.assertEqual(fp["displayName"], "Redmi K70 Pro")
            self.assertEqual(fp["osCandidate"], "Android")
            self.assertEqual(fp["osIconHint"], "android")
            self.assertIn(fp["osIconHint"], OS_ICON_WHITELIST)

        other_k = [
            ("k70", "Redmi K70"),
            ("k60pro", "Redmi K60 Pro"),
            ("k80pro", "Redmi K80 Pro"),
            ("k70-ultra", "Redmi K70 Ultra"),
            ("k60e", "Redmi K60E"),
        ]
        for host, expected_model in other_k:
            with self.subTest(hostname=host):
                fp = infer_device_fingerprint(hostname=host)
                self.assertEqual(fp["group"], "个人终端")
                self.assertEqual(fp["kind"], "手机")
                self.assertEqual(fp["model"], expected_model)
                self.assertEqual(fp["osCandidate"], "Android")
                self.assertEqual(fp["osIconHint"], "android")

    def test_mac_and_iphone_parity(self):
        pairs = [
            ("macbook", "MacBook", "MacBook", "笔记本"),
            ("macmini", "bbbendeMac-Mini", "Mac mini", "桌面主机"),
            ("iphone", "iPhone", "iPhone", "手机"),
        ]
        for et_host, lan_host, model, kind in pairs:
            with self.subTest(et_host=et_host, lan_host=lan_host):
                fp_et = infer_device_fingerprint(hostname=et_host)
                fp_lan = infer_device_fingerprint(hostname=lan_host)
                self.assertEqual(fp_et["model"], model)
                self.assertEqual(fp_lan["model"], model)
                self.assertEqual(fp_et["kind"], kind)
                self.assertEqual(fp_lan["kind"], kind)

    def test_relay_vps_exit_fingerprints(self):
        for host in ("relay-shouer", "hk-relay", "tokyo-vps-01", "sg-exit"):
            with self.subTest(hostname=host):
                fp = infer_device_fingerprint(hostname=host)
                self.assertEqual(fp["group"], "远程节点")
                self.assertEqual(fp["kind"], "中转节点")
                self.assertEqual(fp["model"], "EasyTier Relay")
                self.assertEqual(fp["osCandidate"], "Linux")
                self.assertEqual(fp["osIconHint"], "linux")
                self.assertIn(fp["osIconHint"], OS_ICON_WHITELIST)


class TestV231OverlayUnification(unittest.TestCase):
    def test_offline_lan_device_unifies_and_moves_to_remote(self):
        redmi_dev = {
            "id": "dev-redmi-k70pro",
            "name": "redmi k70pro",
            "kind": "手机",
            "group": "个人终端",
            "model": "Redmi K70 Pro",
            "photo": "phone-redmi-k70-pro",
            "connection": "Wi-Fi 5GHz",
            "addresses": ["192.168.31.142"],
            "state": "offline",
            "placement": {"zone": "living", "slot": 2},
            "aliases": [],
            "os": {"id": "android", "name": "Android", "confidence": "confirmed"},
            "services": [],
        }
        overview = _base_overview([redmi_dev])
        overview_before = deepcopy(overview)
        peer = {
            "ipv4": "10.144.144.20",
            "hostname": "k70pro",
            "isP2p": False,
            "isRelay": True,
            "latencyMs": 148.0,
        }

        projected = project_live_telemetry(overview, _gw_snapshot([peer]), None)
        devs = {d["id"]: d for d in projected["devices"]}

        # Zero duplicate et-peer-k70pro created
        self.assertNotIn("et-peer-k70pro", devs)
        self.assertIn("dev-redmi-k70pro", devs)

        unified = devs["dev-redmi-k70pro"]
        # Exact 3D appearance & identity preserved
        self.assertEqual(unified["model"], "Redmi K70 Pro")
        self.assertEqual(unified["kind"], "手机")
        self.assertEqual(unified["photo"], "phone-redmi-k70-pro")
        self.assertEqual(unified["name"], "redmi k70pro")
        self.assertEqual(unified["os"], {"id": "android", "name": "Android", "confidence": "confirmed"})

        # Dynamically projected online in remote zone with overlay details
        self.assertEqual(unified["state"], "online")
        self.assertEqual(unified["connection"], "EasyTier 中转 · 148ms")
        self.assertEqual(unified["placement"], {"zone": "remote", "slot": None})
        self.assertEqual(unified["easytierPeer"], peer)
        self.assertEqual(unified["addresses"], ["192.168.31.142", "10.144.144.20"])

        # Overlay link routes to the REAL inventory device id, and no fake LAN access link is added
        links = {l["id"]: l for l in projected["links"]}
        self.assertIn("live-overlay-dev-redmi-k70pro-mint", links)
        self.assertEqual(links["live-overlay-dev-redmi-k70pro-mint"]["from"], "dev-redmi-k70pro")
        self.assertEqual(links["live-overlay-dev-redmi-k70pro-mint"]["to"], "mint")
        self.assertNotIn("live-access-dev-redmi-k70pro-router", links)

        # Original overview dictionary was never mutated
        self.assertEqual(overview, overview_before)

    def test_online_lan_device_unifies_and_stays_in_lan_zone(self):
        redmi_dev = {
            "id": "dev-redmi-k70pro",
            "name": "redmi k70pro",
            "kind": "手机",
            "group": "个人终端",
            "model": "Redmi K70 Pro",
            "photo": "phone-redmi-k70-pro",
            "connection": "Wi-Fi 5GHz",
            "addresses": ["192.168.31.142"],
            "state": "online",
            "placement": {"zone": "desk", "slot": 1},
            "aliases": [],
            "os": {"id": "android", "name": "Android", "confidence": "confirmed"},
            "services": [],
        }
        peer = {
            "ipv4": "10.144.144.20",
            "hostname": "k70pro",
            "isP2p": True,
            "isRelay": False,
            "latencyMs": 12.4,
        }

        projected = project_live_telemetry(_base_overview([redmi_dev]), _gw_snapshot([peer]), None)
        devs = {d["id"]: d for d in projected["devices"]}

        self.assertNotIn("et-peer-k70pro", devs)
        unified = devs["dev-redmi-k70pro"]
        self.assertEqual(unified["state"], "online")
        self.assertEqual(unified["placement"], {"zone": "desk", "slot": 1})
        self.assertEqual(unified["connection"], "Wi-Fi 5GHz")
        self.assertEqual(unified["easytierPeer"], peer)
        self.assertIn("10.144.144.20", unified["addresses"])

        links = {l["id"]: l for l in projected["links"]}
        self.assertIn("live-access-dev-redmi-k70pro-router", links)
        self.assertIn("live-overlay-dev-redmi-k70pro-mint", links)

    def test_unmatched_relay_peer_uses_fingerprint_in_remote_zone(self):
        peer = {
            "ipv4": "10.144.144.1",
            "hostname": "relay-shouer",
            "isP2p": True,
            "isRelay": False,
            "latencyMs": 93.0,
        }
        projected = project_live_telemetry(_base_overview(), _gw_snapshot([peer]), None)
        devs = {d["id"]: d for d in projected["devices"]}

        self.assertIn("et-peer-relay-shouer", devs)
        relay = devs["et-peer-relay-shouer"]
        self.assertTrue(relay["isProjected"])
        self.assertEqual(relay["group"], "远程节点")
        self.assertEqual(relay["kind"], "中转节点")
        self.assertEqual(relay["model"], "EasyTier Relay")
        self.assertEqual(relay["placement"], {"zone": "remote", "slot": None})
        self.assertEqual(relay["os"]["confidence"], "confirmed")
        self.assertEqual(relay["os"]["id"], "linux")
        self.assertEqual(relay["os"]["name"], "Linux")
        self.assertIsNone(relay["os"].get("candidate"))
        self.assertEqual(relay["os"]["source"], "名称指纹识别")
        self.assertEqual(relay["connection"], "EasyTier P2P · 93ms")

    def test_legacy_pending_os_candidate_projected_as_confirmed(self):
        legacy_dev = {
            "id": "dev-legacy-mac",
            "name": "Mac mini",
            "kind": "桌面主机",
            "group": "个人终端",
            "addresses": ["192.168.31.202"],
            "state": "online",
            "placement": {"zone": "desk", "slot": 1},
            "aliases": [],
            "os": {
                "id": None,
                "name": None,
                "candidate": "macOS",
                "confidence": "pending",
                "source": "被动指纹 (miwifi-router)",
            },
            "services": [],
        }
        projected = project_live_telemetry(_base_overview([legacy_dev]), _gw_snapshot([]), None)
        dev = next(d for d in projected["devices"] if d["id"] == "dev-legacy-mac")
        self.assertEqual(dev["os"]["confidence"], "confirmed")
        self.assertEqual(dev["os"]["id"], "macos")
        self.assertEqual(dev["os"]["name"], "macOS")
        self.assertIsNone(dev["os"]["candidate"])

    def test_discovery_observed_hostname_and_ambiguous_substring_guard(self):
        # 1) Match via discovery.observedHostname
        unnamed = {
            "id": "dev-phone-1",
            "name": "主力手机",
            "kind": "手机",
            "group": "个人终端",
            "addresses": ["192.168.31.142"],
            "state": "offline",
            "placement": {"zone": "desk", "slot": 3},
            "aliases": [],
            "discovery": {"observedHostname": "Redmi-K70-Pro"},
            "services": [],
        }
        peer_k70 = {"ipv4": "10.144.144.20", "hostname": "k70pro", "isP2p": True, "latencyMs": 22.0}
        out = project_live_telemetry(_base_overview([unnamed]), _gw_snapshot([peer_k70]), None)
        devs = {d["id"]: d for d in out["devices"]}
        self.assertNotIn("et-peer-k70pro", devs)
        self.assertEqual(devs["dev-phone-1"]["easytierPeer"], peer_k70)
        self.assertEqual(devs["dev-phone-1"]["placement"], {"zone": "remote", "slot": None})

        # 2) Ambiguous substring match ("macbook" inside both "MacBook Air M2" and "MacBook Pro M3") MUST NOT guess
        mb1 = {
            "id": "mb-air",
            "name": "MacBook Air M2",
            "kind": "笔记本",
            "group": "个人终端",
            "addresses": ["192.168.31.101"],
            "state": "offline",
            "services": [],
        }
        mb2 = {
            "id": "mb-pro",
            "name": "MacBook Pro M3",
            "kind": "笔记本",
            "group": "个人终端",
            "addresses": ["192.168.31.102"],
            "state": "offline",
            "services": [],
        }
        peer_mb = {"ipv4": "10.144.144.30", "hostname": "macbook", "isP2p": True, "latencyMs": 18.0}
        out_amb = project_live_telemetry(_base_overview([mb1, mb2]), _gw_snapshot([peer_mb]), None)
        devs_amb = {d["id"]: d for d in out_amb["devices"]}
        self.assertIn("et-peer-macbook", devs_amb)
        self.assertEqual(devs_amb["et-peer-macbook"]["kind"], "笔记本")
        self.assertEqual(devs_amb["et-peer-macbook"]["model"], "MacBook")
        self.assertEqual(devs_amb["et-peer-macbook"]["os"]["confidence"], "confirmed")
        self.assertEqual(devs_amb["et-peer-macbook"]["os"]["id"], "macos")
        self.assertEqual(devs_amb["et-peer-macbook"]["os"]["name"], "macOS")
        self.assertIsNone(devs_amb["et-peer-macbook"]["os"]["candidate"])
        self.assertEqual(devs_amb["et-peer-macbook"]["os"]["source"], "名称指纹识别")
        self.assertEqual(devs_amb["mb-air"]["state"], "offline")
        self.assertEqual(devs_amb["mb-pro"]["state"], "offline")

        # 3) Short peer hostname (< 5 chars) must NOT substring-match, and router/gateway are excluded from fuzzy match
        short_dev = {
            "id": "dev-mac-mini",
            "name": "Mac mini",
            "kind": "桌面主机",
            "group": "个人终端",
            "addresses": ["192.168.31.202"],
            "state": "offline",
            "services": [],
        }
        peer_short = {"ipv4": "10.144.144.31", "hostname": "mac", "isP2p": True}
        out_short = project_live_telemetry(_base_overview([short_dev]), _gw_snapshot([peer_short]), None)
        devs_short = {d["id"]: d for d in out_short["devices"]}
        self.assertIn("et-peer-mac", devs_short)
        self.assertEqual(devs_short["dev-mac-mini"]["state"], "offline")

        # 4) Stale gateway snapshot must NOT flip offline device to online/remote
        out_stale = project_live_telemetry(_base_overview([unnamed]), _gw_snapshot([peer_k70], stale=True), None)
        devs_stale = {d["id"]: d for d in out_stale["devices"]}
        self.assertNotIn("et-peer-k70pro", devs_stale)
        self.assertEqual(devs_stale["dev-phone-1"]["state"], "offline")
        self.assertEqual(devs_stale["dev-phone-1"]["placement"], {"zone": "desk", "slot": 3})


if __name__ == "__main__":
    unittest.main()
