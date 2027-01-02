"""LAN Panel v0.3.0 后端新增能力单元测试。

覆盖：
- lan.oui 离线 IEEE OUI 查询与 discovery.vendor 输出
- lan.discovery_collector.parse_avahi_metadata 增强 mDNS 元数据提取
- lan.service_curation 3 层服务分级与 serviceSummary
- schema v3 -> v4 迁移（proxy_protocol 列 + device_merges 表）及 proxyProtocol 持久化
- POST /api/devices/{target}/merge 与 POST /api/devices/merges/{id}/undo
- POST /api/devices/{id}/bind-mac（解决 router IP↔MAC 冲突）
- history_events 去重（address / service / 24h 冲突冷却）与 isUnreachableOnly 标记
"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from lan.discovery_collector import parse_avahi_browse_output, parse_avahi_metadata
from lan.network_relations_store import ensure_network_relations_schema
from lan.oui import lookup_oui_vendor
from lan.schema import SCHEMA_VERSION
from lan.server import Server
from lan.service_curation import classify_service_tier, summarize_device_services
from lan.store import InventoryStore, SCHEMA_V1
from lan.discovery_store import ensure_discovery_schema

TEST_TOKEN = "v03-test-admin-token-0123456789"


@contextmanager
def serving(*, data_dir: Path, admin_token: str = TEST_TOKEN):
    with Server(0, demo=False, data_dir=data_dir, admin_token=admin_token) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            host, port = server.server_address[:2]
            yield f"http://{host}:{port}"
        finally:
            server.shutdown()
            thread.join(timeout=2)


def req_json(base: str, method: str, path: str, body=None, *, token: str | None = TEST_TOKEN, expected: int = 200):
    headers = {"Accept": "application/json"}
    data = None
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(f"{base}{path}", data=data, method=method, headers=headers)
    try:
        with urlopen(req, timeout=5) as resp:
            status = resp.status
            payload = json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        with err:
            status = err.code
            payload = json.loads(err.read().decode("utf-8"))
    assert status == expected, f"{method} {path} expected {expected}, got {status}: {payload}"
    return payload


class TestOUILookup(unittest.TestCase):
    def test_builtin_lookup_and_formats(self):
        self.assertEqual(lookup_oui_vendor("a4:ba:70:7c:59:5c"), "Xiaomi")
        self.assertEqual(lookup_oui_vendor("A4-BA-70-7C-59-5C"), "Xiaomi")
        self.assertEqual(lookup_oui_vendor("8c:85:90:11:22:33"), "Apple")
        self.assertEqual(lookup_oui_vendor("b827.eb00.1122"), "Raspberry Pi")
        self.assertEqual(lookup_oui_vendor("24:0a:c4:aa:bb:cc"), "Espressif")
        self.assertEqual(lookup_oui_vendor("00:e0:4c:12:34:56"), "Realtek")
        self.assertEqual(lookup_oui_vendor("04:92:26:12:34:56"), "ASUSTek")

    def test_invalid_multicast_and_randomized_return_none(self):
        for bad in (
            None,
            "",
            "not-a-mac",
            "00:00:00:00:00:00",
            "ff:ff:ff:ff:ff:ff",
            "01:00:5e:00:00:01",  # multicast (bit 0)
            "02:11:22:33:44:55",  # locally administered / randomized (bit 1)
            "da:a1:19:00:11:22",  # locally administered (0xda & 0x02 != 0)
        ):
            self.assertIsNone(lookup_oui_vendor(bad), f"expected None for {bad!r}")

    def test_csv_fallback_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "oui.csv"
            csv_path.write_text(
                "Registry,Assignment,Organization Name,Organization Address\n"
                "MA-L,00AABB,Synthetic Corp,Nowhere\n",
                encoding="utf-8",
            )
            self.assertEqual(
                lookup_oui_vendor("00:aa:bb:11:22:33", oui_csv_path=csv_path),
                "Synthetic Corp",
            )
            # Locally administered MAC still skipped even if CSV had matching prefix
            self.assertIsNone(
                lookup_oui_vendor("02:aa:bb:11:22:33", oui_csv_path=csv_path),
            )


class TestAvahiMetadata(unittest.TestCase):
    def test_parse_avahi_metadata_extracts_model_and_services(self):
        sample = "\n".join([
            '=;wlo1;IPv4;bbben\\231\\154\\132Mac\\032Mini;_airplay._tcp;local;bbbendeMac-Mini.local;192.168.31.203;7000;"model=Mac18,5" "flags=0x44"',
            '=;wlo1;IPv4;bbben\\231\\154\\132Mac\\032Mini;_ssh._tcp;local;bbbendeMac-Mini.local;192.168.31.203;22;',
            '=;wlo1;IPv4;bbben\\231\\154\\132Mac\\032Mini;_rfb._tcp;local;bbbendeMac-Mini.local;192.168.31.203;5900;',
            '=;wlo1;IPv4;bbben\\231\\154\\132Mac\\032Mini;_raop._tcp;local;bbbendeMac-Mini.local;192.168.31.203;7000;"am=Mac18,4"',
            '=;wlo1;IPv4;bbben\\231\\154\\132Mac\\032Mini;_device-info._tcp;local;bbbendeMac-Mini.local;192.168.31.203;0;"model=Mac18,5"',
            '=;wlo1;IPv4;LAPTOP-78V1DCUH;_smb._tcp;local;oink-6ce3-73ge-gbn4.local;192.168.31.200;445;',
            '=;wlo1;IPv4;speaker;_raop._tcp;local;speaker.local;192.168.31.210;7000;"am=AudioAccessory5,1"',
        ])
        meta = parse_avahi_metadata(sample)
        self.assertIn("192.168.31.203", meta)
        mac = meta["192.168.31.203"]
        self.assertEqual(mac["hostname"], "bbben的Mac Mini")
        self.assertEqual(mac["modelHint"], "Mac18,5")  # model= beats am=
        self.assertEqual(mac["mdnsServices"], ["AirPlay", "AirTunes", "SSH", "VNC"])

        self.assertEqual(meta["192.168.31.200"]["hostname"], "LAPTOP-78V1DCUH")
        self.assertIsNone(meta["192.168.31.200"]["modelHint"])
        self.assertEqual(meta["192.168.31.200"]["mdnsServices"], ["SMB"])

        self.assertEqual(meta["192.168.31.210"]["modelHint"], "AudioAccessory5,1")

        # Backward compatibility of parse_avahi_browse_output
        flat = parse_avahi_browse_output(sample)
        self.assertEqual(flat["192.168.31.203"], "bbben的Mac Mini")
        self.assertEqual(flat["192.168.31.200"], "LAPTOP-78V1DCUH")


class TestServiceCuration(unittest.TestCase):
    def test_classify_and_summarize(self):
        services = [
            {"name": "open-webui", "type": "容器服务", "state": "running", "endpoint": "http://192.168.31.60:3000"},
            {"name": "easytier@default.service", "type": "系统服务", "state": "running", "endpoint": None},
            {"name": "mihomo.service", "type": "系统服务", "state": "running", "endpoint": None},
            {"name": "custom-app", "type": "系统服务", "state": "running", "pinned": True, "endpoint": None},
            {"name": "broken.service", "type": "系统服务", "state": "failed", "endpoint": None},
            {"name": "web-admin", "type": "系统服务", "state": "running", "endpoint": "http://192.168.31.60:8080"},
            {"name": "cron.service", "type": "系统服务", "state": "running", "endpoint": None},
            {"name": "foo.service", "type": "系统服务", "state": "idle", "endpoint": None},
            {"name": "bar.service", "type": "系统服务", "state": "completed", "endpoint": None},
        ]
        tiers = [classify_service_tier(s) for s in services]
        self.assertEqual(tiers, ["core", "core", "core", "core", "core", "core", "system", "system", "system"])

        summary = summarize_device_services(services)
        self.assertEqual(summary, {
            "coreCount": 6,
            "systemCount": 3,
            "systemFailedCount": 0,
            "systemRunningCount": 1,
            "systemIdleCount": 1,
            "systemCompletedCount": 1,
        })


class TestV4MigrationMergeBindDedup(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_v3_to_v4_migration_and_proxy_protocol_persistence(self):
        db_path = self.data_dir / "lan.db"
        now = datetime.now(UTC).isoformat(timespec="seconds")
        conn = sqlite3.connect(str(db_path))
        try:
            for stmt in SCHEMA_V1.split(";"):
                if stmt.strip():
                    conn.execute(stmt)
            ensure_discovery_schema(conn)
            ensure_network_relations_schema(conn)
            # Simulate genuine pre-v4 network_relations table WITHOUT proxy_protocol column
            conn.execute("DROP TABLE network_relations")
            conn.execute("""
                CREATE TABLE network_relations (
                    id TEXT PRIMARY KEY,
                    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
                    purpose TEXT NOT NULL,
                    target_category TEXT NOT NULL DEFAULT 'default',
                    mode TEXT NOT NULL,
                    next_hop_device_id TEXT REFERENCES devices(id) ON DELETE SET NULL,
                    next_hop_address TEXT,
                    next_hop_label TEXT,
                    upstream_device_id TEXT REFERENCES devices(id) ON DELETE SET NULL,
                    upstream_label TEXT,
                    access_point_device_id TEXT REFERENCES devices(id) ON DELETE SET NULL,
                    access_point_label TEXT,
                    proxy_endpoint TEXT,
                    destination TEXT,
                    configured_state TEXT NOT NULL DEFAULT 'configured',
                    observed_state TEXT NOT NULL DEFAULT 'untested',
                    evidence TEXT NOT NULL DEFAULT 'manual',
                    confirmation TEXT NOT NULL DEFAULT 'manual',
                    source TEXT,
                    at TEXT,
                    observed_at TEXT,
                    ttl_seconds INTEGER,
                    dangling_reason TEXT,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            conn.execute(
                "INSERT INTO schema_migrations(version, applied_at, note) VALUES (3, ?, 'v3')",
                (now,),
            )
            conn.execute(
                """
                INSERT INTO devices(
                    id, revision, name, device_group, state, inventory,
                    services_collected, aliases_json, addresses_json, os_json, created_at, updated_at
                ) VALUES ('dev-a', 1, 'Host A', '服务主机', 'online', 'uncollected', 0, '[]', '[]', '{}', ?, ?)
                """,
                (now, now),
            )
            conn.execute("PRAGMA user_version = 3")
            conn.commit()
        finally:
            conn.close()

        store = InventoryStore(self.data_dir)
        self.assertEqual(store.schema_version(), SCHEMA_VERSION)
        self.assertEqual(SCHEMA_VERSION, 5)

        # Idempotent re-open
        store2 = InventoryStore(self.data_dir)
        self.assertEqual(store2.schema_version(), SCHEMA_VERSION)

        # Verify columns & tables exist
        c2 = sqlite3.connect(str(db_path))
        try:
            cols = {r[1] for r in c2.execute("PRAGMA table_info(network_relations)").fetchall()}
            self.assertIn("proxy_protocol", cols)
            tables = {r[0] for r in c2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertIn("device_merges", tables)
            self.assertIn("device_tokens", tables)
            versions = {r[0] for r in c2.execute("SELECT version FROM schema_migrations").fetchall()}
            self.assertIn(4, versions)
            self.assertIn(5, versions)
        finally:
            c2.close()

        # Verify proxyProtocol persists via API
        with serving(data_dir=self.data_dir) as base:
            created = req_json(
                base,
                "POST",
                "/api/devices/dev-a/network-relations",
                {
                    "revision": 1,
                    "purpose": "默认出口",
                    "mode": "explicit_proxy",
                    "proxyProtocol": "http",
                    "proxyEndpoint": "http://192.168.31.60:7897",
                },
                expected=201,
            )
            self.assertEqual(created["relation"]["proxyProtocol"], "http")
            rid = created["relation"]["id"]
            rev = created["device"]["revision"]

            updated = req_json(
                base,
                "PUT",
                f"/api/network-relations/{rid}",
                {"revision": rev, "proxyProtocol": "socks5"},
            )
            self.assertEqual(updated["relation"]["proxyProtocol"], "socks5")

            listed = req_json(base, "GET", "/api/network-relations")
            self.assertEqual(listed["relations"][0]["proxyProtocol"], "socks5")

    def test_merge_and_undo_devices(self):
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with serving(data_dir=self.data_dir) as base:
            # Create manual laptop (no IP/MAC), router, and auto-discovered duplicate
            req_json(base, "POST", "/api/devices", {
                "id": "router", "name": "Router", "group": "网络设备", "addresses": ["192.168.31.1"],
            }, expected=201)
            laptop = req_json(base, "POST", "/api/devices", {
                "id": "laptop", "name": "My Laptop", "group": "个人终端", "room": "书房",
                "services": [{"id": "svc-manual", "name": "my-app", "type": "应用服务", "state": "running"}],
            }, expected=201)["device"]
            req_json(base, "POST", "/api/devices/laptop/network-roles", {
                "revision": laptop["revision"],
                "roles": [{"role": "gateway"}],
            }, expected=405)  # verify method sanity not used
            req_json(base, "PUT", "/api/devices/laptop/network-roles", {
                "revision": laptop["revision"],
                "roles": [{"role": "ap"}],
            })

            # Configure discovery source & ingest discovered duplicate
            req_json(base, "PUT", "/api/discovery/sources/src-wlo1", {
                "sourceKind": "host_neighbor", "allowedInterfaces": ["wlo1"], "enabled": True, "ttlSeconds": 900, "completeness": "partial",
            })
            req_json(base, "POST", "/api/discovery/snapshots", {
                "source": "src-wlo1",
                "sourceKind": "host_neighbor",
                "interface": "wlo1",
                "collectedAt": now,
                "ttlSeconds": 900,
                "observations": [
                    {
                        "ip": "192.168.31.200",
                        "mac": "8c:85:90:11:22:33",
                        "state": "REACHABLE",
                        "hostname": "LAPTOP-78V1DCUH",
                        "seenAt": now,
                    }
                ],
            })
            devs = req_json(base, "GET", "/api/devices")["devices"]
            dup = next(d for d in devs if d["id"] not in ("router", "laptop"))
            dup_id = dup["id"]
            self.assertEqual(dup["discovery"]["vendor"], "Apple")
            self.assertEqual(dup["discovery"]["macs"][0]["vendor"], "Apple")

            # Add a network relation from router pointing to dup as next_hop
            router = next(d for d in devs if d["id"] == "router")
            req_json(base, "POST", "/api/devices/router/network-relations", {
                "revision": router["revision"],
                "purpose": "test-ref",
                "mode": "gateway_mint",
                "nextHopDeviceId": dup_id,
            }, expected=201)

            # Self-merge rejected
            req_json(base, "POST", "/api/devices/laptop/merge", {"sourceDeviceId": "laptop"}, expected=422)
            # Unauthorized rejected
            req_json(base, "POST", "/api/devices/laptop/merge", {"sourceDeviceId": dup_id}, token=None, expected=401)

            # Perform merge
            res = req_json(base, "POST", "/api/devices/laptop/merge", {"sourceDeviceId": dup_id})
            self.assertTrue(res["ok"])
            merge_id = res["mergeId"]
            merged = res["device"]
            self.assertEqual(merged["id"], "laptop")
            self.assertIn("192.168.31.200", merged["addresses"])
            self.assertEqual(merged["discovery"]["vendor"], "Apple")
            self.assertEqual(merged["serviceSummary"]["coreCount"], 1)
            self.assertEqual(merged["services"][0]["tier"], "core")
            # Source deleted
            req_json(base, "GET", f"/api/devices/{dup_id}", expected=404)
            # Router's relation rewritten to target
            r_rels = req_json(base, "GET", "/api/devices/router/network-relations")["relations"]
            self.assertEqual(r_rels[0]["nextHopDeviceId"], "laptop")

            # Undo merge
            undo_res = req_json(base, "POST", f"/api/devices/merges/{merge_id}/undo")
            self.assertTrue(undo_res["ok"])
            self.assertEqual(undo_res["restoredDeviceId"], dup_id)
            self.assertEqual(undo_res["targetDeviceId"], "laptop")

            # Source restored & target reverted
            restored = req_json(base, "GET", f"/api/devices/{dup_id}")["device"]
            self.assertEqual(restored["discovery"]["vendor"], "Apple")
            reverted_laptop = req_json(base, "GET", "/api/devices/laptop")["device"]
            self.assertEqual(reverted_laptop["addresses"], [])
            # Router's relation reverted back to dup_id
            r_rels_after = req_json(base, "GET", "/api/devices/router/network-relations")["relations"]
            self.assertEqual(r_rels_after[0]["nextHopDeviceId"], dup_id)

            # Second undo rejected
            req_json(base, "POST", f"/api/devices/merges/{merge_id}/undo", expected=409)

    def test_bind_mac_resolves_router_conflict_and_dedup_history(self):
        t0 = datetime.now(UTC) - timedelta(minutes=10)
        t1 = t0 + timedelta(seconds=30)
        t2 = t0 + timedelta(seconds=60)
        t3 = t0 + timedelta(hours=25)
        with serving(data_dir=self.data_dir) as base:
            req_json(base, "POST", "/api/devices", {
                "id": "router", "name": "主路由", "group": "网络设备", "addresses": ["192.168.31.1"],
            }, expected=201)
            req_json(base, "PUT", "/api/discovery/sources/src-wlo1", {
                "sourceKind": "host_neighbor", "allowedInterfaces": ["wlo1"], "enabled": True, "ttlSeconds": 86400, "completeness": "partial",
            })

            def snap(ts: datetime, mac: str, state: str = "REACHABLE", extra=None):
                obs = [{"ip": "192.168.31.1", "mac": mac, "state": state, "seenAt": ts.isoformat(timespec="seconds")}]
                if extra:
                    obs.extend(extra)
                return req_json(base, "POST", "/api/discovery/snapshots", {
                    "source": "src-wlo1",
                    "sourceKind": "host_neighbor",
                    "interface": "wlo1",
                    "collectedAt": ts.isoformat(timespec="seconds"),
                    "ttlSeconds": 86400,
                    "observations": obs,
                })

            # Send two snapshots with same conflict + a FAILED-only unreachable neighbor
            snap(t0, "a4:ba:70:7c:59:5c", extra=[{"ip": "192.168.31.55", "state": "FAILED", "seenAt": t0.isoformat(timespec="seconds")}])
            snap(t1, "a4:ba:70:7c:59:5c")

            pending = req_json(base, "GET", "/api/discovery/pending?status=open")["pending"]
            router_p = next(p for p in pending if p["mac"] == "a4:ba:70:7c:59:5c")
            failed_p = next(p for p in pending if "192.168.31.55" in p["addresses"])
            self.assertFalse(router_p["isUnreachableOnly"])
            self.assertTrue(failed_p["isUnreachableOnly"])
            self.assertEqual(router_p["seenCount"], 2)

            # Conflict event logged only ONCE within 24h cooldown!
            hist = req_json(base, "GET", "/api/devices/router/history")["history"]
            conflict_events = [e for e in hist if e["category"] == "conflict"]
            self.assertEqual(len(conflict_events), 1)

            # Invalid MAC rejected
            req_json(base, "POST", "/api/devices/router/bind-mac", {"mac": "00:00:00:00:00:00"}, expected=422)

            # Bind router MAC -> resolves open conflict immediately
            bind_res = req_json(base, "POST", "/api/devices/router/bind-mac", {
                "mac": "A4-BA-70-7C-59-5C",
                "pendingId": router_p["id"],
            })
            self.assertTrue(bind_res["ok"])
            self.assertEqual(bind_res["mac"], "a4:ba:70:7c:59:5c")
            self.assertIn(router_p["id"], bind_res["resolvedPendingIds"])
            self.assertEqual(bind_res["device"]["discovery"]["vendor"], "Xiaomi")

            # Follow-up snapshots with identical IP set do NOT emit address events or conflicts
            snap(t2, "a4:ba:70:7c:59:5c")
            snap(t3, "a4:ba:70:7c:59:5c")
            hist_after = req_json(base, "GET", "/api/devices/router/history")["history"]
            addr_events = [e for e in hist_after if e["category"] == "address"]
            conflict_events_after = [e for e in hist_after if e["category"] == "conflict"]
            self.assertEqual(len(addr_events), 0)
            self.assertEqual(len(conflict_events_after), 1)

            # Binding same MAC to another device fails with 409
            req_json(base, "POST", "/api/devices", {"id": "other", "name": "Other", "group": "智能设备"}, expected=201)
            req_json(base, "POST", "/api/devices/other/bind-mac", {"mac": "a4:ba:70:7c:59:5c"}, expected=409)

    def test_service_history_dedup_on_unchanged_periodic_reports(self):
        t0 = datetime.now(UTC) - timedelta(minutes=10)
        t1 = t0 + timedelta(minutes=2)
        t2 = t0 + timedelta(minutes=4)
        with serving(data_dir=self.data_dir) as base:
            dev = req_json(base, "POST", "/api/devices", {
                "id": "mint", "name": "mint", "group": "服务主机", "addresses": ["192.168.31.60"],
            }, expected=201)["device"]

            def report(rev: int, ts: datetime, state: str):
                iso = ts.isoformat(timespec="seconds")
                return req_json(base, "POST", "/api/devices/mint/reports", {
                    "revision": rev,
                    "source": "self-host",
                    "provenance": "collected",
                    "reportedAt": iso,
                    "report": {
                        "platform": "linux",
                        "servicesCollected": True,
                        "services": [
                            {
                                "id": "svc-cron",
                                "name": "cron.service",
                                "type": "系统服务",
                                "state": state,
                                "source": "self-host",
                                "at": iso,
                            }
                        ],
                    },
                })

            r1 = report(dev["revision"], t0, "running")
            r2 = report(r1["device"]["revision"], t1, "running")
            # Timestamp updated in DB for freshness, but NO duplicate service history event!
            self.assertEqual(r2["device"]["services"][0]["at"], t1.isoformat(timespec="seconds"))
            hist2 = req_json(base, "GET", "/api/devices/mint/history")["history"]
            svc_events2 = [e for e in hist2 if e["category"] == "service"]
            self.assertEqual(len(svc_events2), 1)  # only the initial add

            # Actual state transition running -> failed records 1 new service event
            report(r2["device"]["revision"], t2, "failed")
            hist3 = req_json(base, "GET", "/api/devices/mint/history")["history"]
            svc_events3 = [e for e in hist3 if e["category"] == "service"]
            self.assertEqual(len(svc_events3), 2)
            # And failed service gets auto-promoted to tier="core"
            d3 = req_json(base, "GET", "/api/devices/mint")["device"]
            self.assertEqual(d3["services"][0]["tier"], "core")
            self.assertEqual(d3["serviceSummary"]["coreCount"], 1)


if __name__ == "__main__":
    unittest.main()
