"""LAN Panel v2.2.0 后端单元测试：消除发现同步误报 409、IP 主机位/组网自动分类、mDNS 噪声过滤。"""

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lan.api import APIDispatcher
from lan.auth import RuntimeConfig
from lan.classification import classify_addresses, default_classification_rules
from lan.discovery_collector import parse_avahi_browse_output, parse_avahi_metadata
from lan.schema import APIError
from lan.store import InventoryStore

TEST_TOKEN = "test-v22-admin-token-0123456789abcdef"


def _make_dispatcher(data_dir: Path, *, demo: bool = False) -> APIDispatcher:
    cfg = RuntimeConfig(
        demo=demo,
        data_dir=None if demo else data_dir,
        admin_token=None if demo else TEST_TOKEN,
    )
    return APIDispatcher(cfg)


def _api(dispatcher: APIDispatcher, method: str, path: str, *, body=None, query: str = "",
         token: str | None = TEST_TOKEN, origin: str | None = "http://127.0.0.1:8765"):
    headers = {"host": "127.0.0.1:8765"}
    if token:
        headers["authorization"] = f"Bearer {token}"
    if origin is not None and method in ("POST", "PUT", "DELETE"):
        headers["origin"] = origin
    raw = b""
    if body is not None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["content-type"] = "application/json"
    return dispatcher.handle(
        method=method,
        raw_path=path,
        query=query,
        headers=headers,
        body=raw,
    )


class TestDiscoveryNoFalseRevisionBump(unittest.TestCase):
    def test_discovery_sync_does_not_bump_revision_while_put_still_enforces_lock(self):
        base = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=2)
        t1 = base.isoformat()
        t2 = (base + timedelta(seconds=30)).isoformat()
        t3 = (base + timedelta(seconds=60)).isoformat()

        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            dispatcher = _make_dispatcher(Path(tmp))
            st, res, _ = _api(dispatcher, "PUT", "/api/discovery/sources/mint-neigh", body={
                "sourceKind": "host_neighbor",
                "enabled": True,
                "allowedInterfaces": ["wlo1"],
                "visibilityScope": "wlo1 test scope",
                "completeness": "partial",
                "ttlSeconds": 900,
            })
            self.assertEqual(st, 200, res)

            # First active observation creates device at revision=1
            st, s1, _ = _api(dispatcher, "POST", "/api/discovery/snapshots", body={
                "schemaVersion": 1,
                "source": "mint-neigh",
                "sourceKind": "host_neighbor",
                "interface": "wlo1",
                "completeness": "partial",
                "collectedAt": t1,
                "observations": [{
                    "mac": "aa:bb:cc:11:22:33",
                    "ip": "192.0.2.55",
                    "interface": "wlo1",
                    "state": "REACHABLE",
                    "seenAt": t1,
                }],
            })
            self.assertEqual(st, 200, s1)
            dev_id = s1["createdDeviceIds"][0]
            assert dispatcher.store is not None
            dev_initial = dispatcher.store.get_device_detail(dev_id)["device"]
            self.assertEqual(dev_initial["revision"], 1)
            initial_updated_at = dev_initial["updatedAt"]

            # Second & third periodic 30s ticks update seen_at, address timestamp, and state
            st, s2, _ = _api(dispatcher, "POST", "/api/discovery/snapshots", body={
                "schemaVersion": 1,
                "source": "mint-neigh",
                "sourceKind": "host_neighbor",
                "interface": "wlo1",
                "completeness": "partial",
                "collectedAt": t2,
                "observations": [{
                    "mac": "aa:bb:cc:11:22:33",
                    "ip": "192.0.2.55",
                    "interface": "wlo1",
                    "state": "FAILED",
                    "seenAt": t2,
                }],
            })
            self.assertEqual(st, 200, s2)
            self.assertEqual(s2["updatedDeviceIds"], [dev_id])

            st, s3, _ = _api(dispatcher, "POST", "/api/discovery/snapshots", body={
                "schemaVersion": 1,
                "source": "mint-neigh",
                "sourceKind": "host_neighbor",
                "interface": "wlo1",
                "completeness": "partial",
                "collectedAt": t3,
                "observations": [{
                    "mac": "aa:bb:cc:11:22:33",
                    "ip": "192.0.2.56",
                    "interface": "wlo1",
                    "state": "REACHABLE",
                    "seenAt": t3,
                }],
            })
            self.assertEqual(st, 200, s3)

            after_sync = dispatcher.store.get_device_detail(dev_id)["device"]
            self.assertEqual(after_sync["revision"], 1, "background discovery sync must not increment revision")
            self.assertEqual(after_sync["state"], "online")
            self.assertEqual(after_sync["addresses"], ["192.0.2.56"])
            self.assertEqual(after_sync["seenAt"], t3)
            self.assertGreaterEqual(after_sync["updatedAt"], initial_updated_at)

            # User edit with the original revision=1 succeeds without false 409!
            st, upd, _ = _api(dispatcher, "PUT", f"/api/devices/{dev_id}", body={
                "revision": 1,
                "name": "我的手机",
            })
            self.assertEqual(st, 200, upd)
            self.assertEqual(upd["device"]["revision"], 2)
            self.assertEqual(upd["device"]["name"], "我的手机")

            # Real concurrent edit with stale revision=1 still returns 409!
            st, conflict, _ = _api(dispatcher, "PUT", f"/api/devices/{dev_id}", body={
                "revision": 1,
                "name": "旧表单覆盖",
            })
            self.assertEqual(st, 409, conflict)
            self.assertEqual(conflict["code"], "revision_conflict")
            self.assertEqual(conflict["details"]["expectedRevision"], 1)
            self.assertEqual(conflict["details"]["currentRevision"], 2)


class TestClassifyAddresses(unittest.TestCase):
    def test_default_rules_matching(self):
        rules = default_classification_rules()

        m_overlay = classify_addresses(["10.144.144.7"], rules)
        self.assertIsNotNone(m_overlay)
        self.assertEqual(m_overlay["group"], "远程节点")
        self.assertEqual(m_overlay["kind"], "远程终端")
        self.assertEqual(m_overlay["room"], "远程区域")
        self.assertEqual(m_overlay["zone"], "remote")

        # Overlay rule takes priority over broad host-bit range
        m_both = classify_addresses(["192.168.31.203", "10.144.144.5"], rules)
        self.assertEqual(m_both["group"], "远程节点")

        m_gw = classify_addresses(["192.168.31.1"], rules)
        self.assertEqual(m_gw["group"], "网络设备")
        self.assertEqual(m_gw["kind"], "路由器")
        self.assertEqual(m_gw["room"], "核心网络")
        self.assertEqual(m_gw["zone"], "core")

        m_host = classify_addresses(["192.168.31.60"], rules)
        self.assertEqual(m_host["group"], "服务主机")
        self.assertEqual(m_host["kind"], "主机")

        m_iot = classify_addresses(["192.168.31.150"], rules)
        self.assertEqual(m_iot["group"], "智能设备")

        m_client = classify_addresses(["192.168.31.220"], rules)
        self.assertEqual(m_client["group"], "个人终端")

        # Synthetic RFC5737 test IPs do not match default rules
        self.assertIsNone(classify_addresses(["192.0.2.10"], rules))
        self.assertIsNone(classify_addresses(["198.51.100.20"], rules))

    def test_disabled_rule_and_ordering(self):
        rules = [
            {
                "id": "r-off",
                "name": "Disabled",
                "subnet": "192.168.31.0/24",
                "hostStart": 200,
                "hostEnd": 254,
                "group": "网络设备",
                "kind": None,
                "room": None,
                "zone": None,
                "enabled": False,
            },
            {
                "id": "r-first",
                "name": "First Range",
                "subnet": "192.168.31.0/24",
                "hostStart": 200,
                "hostEnd": 220,
                "group": "个人终端",
                "kind": "手机",
                "room": "卧室",
                "zone": "bedroom",
                "enabled": True,
            },
            {
                "id": "r-second",
                "name": "Second Range",
                "subnet": "192.168.31.0/24",
                "hostStart": 200,
                "hostEnd": 254,
                "group": "智能设备",
                "kind": "传感器",
                "room": "客厅",
                "zone": "living",
                "enabled": True,
            },
        ]
        res = classify_addresses(["192.168.31.210"], rules)
        self.assertEqual(res["ruleId"], "r-first")
        self.assertEqual(res["group"], "个人终端")
        self.assertEqual(res["kind"], "手机")


class TestClassificationAPIAndDiscoveryAutoFill(unittest.TestCase):
    def test_get_put_rules_and_apply_and_empty_persistence(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            dispatcher = _make_dispatcher(Path(tmp))

            # Unauthenticated rejected
            st, _, _ = _api(dispatcher, "GET", "/api/classification/rules", token=None)
            self.assertEqual(st, 401)

            # Default rules returned before saving
            st, res, _ = _api(dispatcher, "GET", "/api/classification/rules")
            self.assertEqual(st, 200, res)
            self.assertGreaterEqual(len(res["rules"]), 5)
            self.assertEqual(res["rules"][0]["subnet"], "10.144.144.0/24")

            # Validation rejects invalid host range
            st, err, _ = _api(dispatcher, "PUT", "/api/classification/rules", body={
                "rules": [{
                    "name": "Bad range",
                    "subnet": "192.168.31.0/24",
                    "hostStart": 200,
                    "hostEnd": 100,
                    "group": "个人终端",
                }],
            })
            self.assertEqual(st, 422, err)

            # Save custom rules
            custom_rules = [
                {
                    "id": "rule-et",
                    "name": "EasyTier Overlay",
                    "subnet": "10.144.144.0/24",
                    "hostStart": None,
                    "hostEnd": None,
                    "group": "远程节点",
                    "kind": "远程终端",
                    "room": "远程区域",
                    "zone": "remote",
                    "enabled": True,
                },
                {
                    "id": "rule-phones",
                    "name": "Phones",
                    "subnet": "192.168.31.0/24",
                    "hostStart": 200,
                    "hostEnd": 254,
                    "group": "个人终端",
                    "kind": "手机",
                    "room": "客厅",
                    "zone": "living",
                    "enabled": True,
                },
            ]
            st, saved, _ = _api(dispatcher, "PUT", "/api/classification/rules", body={"rules": custom_rules})
            self.assertEqual(st, 200, saved)
            self.assertTrue(saved["ok"])
            self.assertEqual(len(saved["rules"]), 2)

            # Discovery auto-classifies brand-new matching device while keeping confirmation=pending
            now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
            _api(dispatcher, "PUT", "/api/discovery/sources/test-src", body={
                "sourceKind": "host_neighbor",
                "enabled": True,
                "allowedInterfaces": ["wlo1"],
                "visibilityScope": "wlo1",
                "completeness": "partial",
                "ttlSeconds": 900,
            })
            st, snap, _ = _api(dispatcher, "POST", "/api/discovery/snapshots", body={
                "schemaVersion": 1,
                "source": "test-src",
                "sourceKind": "host_neighbor",
                "interface": "wlo1",
                "completeness": "partial",
                "collectedAt": now_iso,
                "observations": [
                    {
                        "mac": "02:aa:bb:cc:dd:01",
                        "ip": "10.144.144.12",
                        "interface": "wlo1",
                        "state": "REACHABLE",
                        "seenAt": now_iso,
                    },
                    {
                        "mac": "02:aa:bb:cc:dd:02",
                        "ip": "192.0.2.77",
                        "interface": "wlo1",
                        "state": "REACHABLE",
                        "seenAt": now_iso,
                    },
                ],
            })
            self.assertEqual(st, 200, snap)
            assert dispatcher.store is not None
            devs = {d["addresses"][0]: d for d in dispatcher.store.list_devices()}
            et_dev = devs["10.144.144.12"]
            self.assertEqual(et_dev["group"], "远程节点")
            self.assertEqual(et_dev["kind"], "远程终端")
            self.assertEqual(et_dev["room"], "远程区域")
            self.assertEqual(et_dev["placement"]["zone"], "remote")
            self.assertEqual(et_dev["discovery"]["confirmation"], "pending")

            rfc_dev = devs["192.0.2.77"]
            self.assertEqual(rfc_dev["group"], "智能设备")
            self.assertIsNone(rfc_dev["room"])

            # Create two existing devices: one unclassified (room=None), one classified
            _, c_unclass, _ = _api(dispatcher, "POST", "/api/devices", body={
                "id": "dev-phone-unclass",
                "name": "Redmi K70 Pro",
                "group": "智能设备",
                "addresses": ["192.168.31.215"],
            })
            _, c_class, _ = _api(dispatcher, "POST", "/api/devices", body={
                "id": "dev-phone-class",
                "name": "Classified Phone",
                "group": "智能设备",
                "room": "书房",
                "addresses": ["192.168.31.216"],
            })
            self.assertEqual(c_unclass["device"]["revision"], 1)
            self.assertEqual(c_class["device"]["revision"], 1)

            # apply with onlyUnclassified=true updates only unclassified device
            st, app1, _ = _api(dispatcher, "POST", "/api/classification/apply", body={"onlyUnclassified": True})
            self.assertEqual(st, 200, app1)
            self.assertTrue(app1["ok"])
            self.assertEqual(app1["updatedDeviceIds"], ["dev-phone-unclass"])
            self.assertEqual(app1["updatedCount"], 1)
            d1 = dispatcher.store.get_device_detail("dev-phone-unclass")["device"]
            self.assertEqual(d1["group"], "个人终端")
            self.assertEqual(d1["kind"], "手机")
            self.assertEqual(d1["room"], "客厅")
            self.assertEqual(d1["placement"]["zone"], "living")
            self.assertEqual(d1["revision"], 2)

            # apply with onlyUnclassified=false updates already-classified device too
            st, app2, _ = _api(dispatcher, "POST", "/api/classification/apply", body={"onlyUnclassified": False})
            self.assertEqual(st, 200, app2)
            self.assertEqual(app2["updatedDeviceIds"], ["dev-phone-class"])
            d2 = dispatcher.store.get_device_detail("dev-phone-class")["device"]
            self.assertEqual(d2["group"], "个人终端")
            self.assertEqual(d2["room"], "客厅")
            self.assertEqual(d2["revision"], 2)

            # Saving empty rules list persists as empty (does NOT revert to defaults)
            st, empty_res, _ = _api(dispatcher, "PUT", "/api/classification/rules", body={"rules": []})
            self.assertEqual(st, 200, empty_res)
            self.assertEqual(empty_res["rules"], [])
            st, got_empty, _ = _api(dispatcher, "GET", "/api/classification/rules")
            self.assertEqual(st, 200, got_empty)
            self.assertEqual(got_empty["rules"], [])

    def test_demo_mode_read_only(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            dispatcher = _make_dispatcher(Path(tmp), demo=True)
            st, res, _ = _api(dispatcher, "GET", "/api/classification/rules", token=None)
            self.assertEqual(st, 200, res)
            self.assertGreaterEqual(len(res["rules"]), 1)
            st, _, _ = _api(dispatcher, "PUT", "/api/classification/rules", body={"rules": []}, token=None)
            self.assertEqual(st, 403)
            st, _, _ = _api(dispatcher, "POST", "/api/classification/apply", body={}, token=None)
            self.assertEqual(st, 403)


class TestNoisyMdnsFiltering(unittest.TestCase):
    def test_filters_nearby_presence_googlecast_matter_uuid_and_hex(self):
        sample = "\n".join([
            '=;wlo1;IPv4;nearby-presence-ns1234567890;_nearbypresence._tcp;local;nearby-presence-ns1234567890.local;192.168.31.210;5000;',
            '=;wlo1;IPv4;nearby-presence-abc123;_nearbypresence._tcp;local;Redmi-K70-Pro.local;192.168.31.211;5000;',
            '=;wlo1;IPv4;_googlecast-1234;_googlecast._tcp;local;a1b2c3d4-e5f6-4789-abcd-0123456789ab.local;192.168.31.212;8009;',
            '=;wlo1;IPv4;_matter-node-99;_matter._tcp;local;0123456789abcdef0123456789abcdef.local;192.168.31.213;5540;',
            '=;wlo1;IPv4;bbben\\231\\154\\132Mac\\032Mini;_airplay._tcp;local;bbbendeMac-Mini.local;192.168.31.203;7000;',
        ])
        meta = parse_avahi_metadata(sample)
        self.assertIsNone(meta["192.168.31.210"]["hostname"])
        self.assertEqual(meta["192.168.31.211"]["hostname"], "Redmi-K70-Pro")
        self.assertIsNone(meta["192.168.31.212"]["hostname"])
        self.assertIsNone(meta["192.168.31.213"]["hostname"])
        self.assertEqual(meta["192.168.31.203"]["hostname"], "bbben的Mac Mini")

        flat = parse_avahi_browse_output(sample)
        self.assertNotIn("192.168.31.210", flat)
        self.assertEqual(flat["192.168.31.211"], "Redmi-K70-Pro")
        self.assertNotIn("192.168.31.212", flat)
        self.assertNotIn("192.168.31.213", flat)
        self.assertEqual(flat["192.168.31.203"], "bbben的Mac Mini")


if __name__ == "__main__":
    unittest.main()
