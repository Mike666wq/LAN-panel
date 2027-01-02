from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from lan import demo
from lan.discovery_store import ensure_discovery_schema
from lan.schema import SCHEMA_VERSION
from lan.server import Server
from lan.store import InventoryStore, SCHEMA_V1

TEST_TOKEN = "synthetic-nr-token-0123456789abcdef"


@contextmanager
def serving(*, demo_mode=False, data_dir=None, admin_token=None, allowed_origins=None):
    with Server(0, demo=demo_mode, data_dir=data_dir, admin_token=admin_token,
                allowed_origins=allowed_origins) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            thread.join()


def req(address, method, target, *, body=None, token=None, headers=None, expected=200):
    conn = HTTPConnection(*address, timeout=5)
    try:
        hdrs = dict(headers or {})
        if token is not None:
            hdrs["Authorization"] = f"Bearer {token}"
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, target, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        data = json.loads(raw.decode("utf-8"))
        if expected is not None and resp.status != expected:
            raise AssertionError(f"{method} {target}: expected {expected}, got {resp.status}: {data}")
        if token:
            assert token not in raw.decode("utf-8")
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


class NetworkRelationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.data_dir = Path(self.tmp.name) / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def _create_device(self, addr, body):
        _, _, res = req(addr, "POST", "/api/devices", token=TEST_TOKEN, body=body, expected=201)
        return res["device"]

    def test_v2_to_v3_migration_preserves_existing_data(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        db_path = self.data_dir / "lan.db"
        now = datetime.now(UTC).isoformat(timespec="seconds")
        conn = sqlite3.connect(str(db_path))
        try:
            for stmt in SCHEMA_V1.split(";"):
                if stmt.strip():
                    conn.execute(stmt.strip())
            ensure_discovery_schema(conn)
            conn.execute(
                "INSERT INTO schema_migrations(version, applied_at, note) VALUES (2, ?, 'legacy v2')",
                (now,),
            )
            conn.execute(
                """
                INSERT INTO devices(
                    id, revision, name, device_group, state, inventory,
                    services_collected, aliases_json, addresses_json, os_json, created_at, updated_at
                ) VALUES ('dev-legacy', 3, '旧设备', '服务主机', 'online', 'uncollected', 0, '[]', '[]', '{}', ?, ?)
                """,
                (now, now),
            )
            conn.execute("PRAGMA user_version = 2")
            conn.commit()
        finally:
            conn.close()

        store = InventoryStore(self.data_dir)
        self.assertEqual(store.schema_version(), SCHEMA_VERSION)
        self.assertEqual(SCHEMA_VERSION, 3)
        detail = store.get_device_detail("dev-legacy")
        self.assertEqual(detail["device"]["revision"], 3)
        self.assertEqual(detail["device"]["name"], "旧设备")
        self.assertEqual(detail["device"]["networkRoles"], [])
        self.assertEqual(detail["device"]["networkRelations"], [])

        # Confirm migration recorded
        c2 = sqlite3.connect(str(db_path))
        try:
            versions = {r[0] for r in c2.execute("SELECT version FROM schema_migrations").fetchall()}
            self.assertIn(2, versions)
            self.assertIn(3, versions)
        finally:
            c2.close()

    def test_roles_not_auto_confirmed_and_all_modes_persistence_restart(self):
        now_iso = datetime.now(UTC).isoformat(timespec="seconds")
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            # 名字含 mint 的设备不得被自动确认为 proxy_node
            router = self._create_device(addr, {"id": "dev-router", "name": "主路由", "group": "网络设备", "addresses": ["192.0.2.1"]})
            ap = self._create_device(addr, {"id": "dev-ap", "name": "客厅 AP", "kind": "无线接入点", "group": "网络设备", "addresses": ["192.0.2.3"]})
            mint = self._create_device(addr, {"id": "dev-mint", "name": "mint-box", "group": "服务主机", "addresses": ["192.0.2.60"]})
            pc = self._create_device(
                addr,
                {
                    "id": "dev-pc",
                    "name": "合成终端 A",
                    "group": "个人终端",
                    "addresses": ["192.0.2.20"],
                    "gateway": "192.0.2.60",
                    "dns": "192.0.2.60",
                    "links": [{"from": "dev-ap", "to": "dev-pc", "label": "Wi-Fi", "evidence": "observed", "source": "合成", "at": now_iso}],
                },
            )
            speaker = self._create_device(
                addr,
                {"id": "dev-speaker", "name": "音箱", "group": "智能设备", "addresses": ["192.0.2.70"], "dns": "192.0.2.60"},
            )
            mystery = self._create_device(
                addr,
                {"id": "dev-mystery", "name": "未知终端", "group": "智能设备", "addresses": ["192.0.2.88"]},
            )
            laptop = self._create_device(
                addr,
                {"id": "dev-laptop", "name": "笔记本", "group": "个人终端", "addresses": ["192.0.2.31"]},
            )

            _, _, mint_nr = req(addr, "GET", "/api/devices/dev-mint/network-relations", token=TEST_TOKEN)
            self.assertEqual(mint_nr["roles"], [])
            self.assertTrue(any(s["role"] == "proxy_node" and s["autoConfirmed"] is False for s in mint_nr["suggestedRoles"]))

            # 显式赋予多选职责
            req(addr, "PUT", "/api/devices/dev-router/network-roles", token=TEST_TOKEN, body={
                "revision": router["revision"],
                "roles": [{"role": "main_router", "confirmation": "confirmed", "evidence": "manual", "source": "管理员核实"}],
            })
            req(addr, "PUT", "/api/devices/dev-ap/network-roles", token=TEST_TOKEN, body={
                "revision": ap["revision"],
                "roles": [{"role": "ap", "confirmation": "confirmed", "evidence": "manual", "source": "管理员核实"}],
            })
            req(addr, "PUT", "/api/devices/dev-mint/network-roles", token=TEST_TOKEN, body={
                "revision": mint["revision"],
                "roles": [
                    {"role": "proxy_node", "confirmation": "confirmed", "evidence": "manual", "source": "管理员核实"},
                    {"role": "dns_server", "confirmation": "confirmed", "evidence": "manual", "source": "管理员核实"},
                ],
            })

            # 同设备多模式并存：dev-pc 同时拥有 explicit_proxy + pac_rule + lan_direct + router_direct + device_tunnel + dns_only（6 种模式）
            pc_rev = pc["revision"]
            modes = [
                ("nr-pc-lan", "局域网访问", "lan", "lan_direct", {"observedState": "observed", "evidence": "observed", "source": "合成局域网观测", "observedAt": now_iso, "at": now_iso}),
                ("nr-pc-router", "系统更新", "internet", "router_direct", {"nextHopDeviceId": "dev-router", "observedState": "untested", "evidence": "configured", "at": now_iso}),
                ("nr-pc-exp", "开发工具", "overseas", "explicit_proxy", {"nextHopDeviceId": "dev-mint", "upstreamDeviceId": "dev-router", "proxyEndpoint": "192.0.2.60:7897", "observedState": "observed", "evidence": "observed", "confirmation": "confirmed", "source": "合成代理观测", "observedAt": now_iso, "at": now_iso}),
                ("nr-pc-pac", "浏览器", "overseas", "pac_rule", {"nextHopDeviceId": "dev-mint", "upstreamDeviceId": "dev-router", "proxyEndpoint": "http://192.0.2.60:8080/proxy.pac", "observedState": "untested", "evidence": "configured", "at": now_iso}),
                ("nr-pc-tun", "远程回家", "overlay", "device_tunnel", {"nextHopDeviceId": "dev-mint", "observedState": "untested", "evidence": "configured", "at": now_iso}),
                ("nr-pc-dns", "DNS 解析", "dns", "dns_only", {"nextHopDeviceId": "dev-mint", "observedState": "untested", "evidence": "configured", "at": now_iso}),
            ]
            for rid, purpose, cat, mode, extra in modes:
                _, _, res = req(addr, "POST", "/api/devices/dev-pc/network-relations", token=TEST_TOKEN, expected=201, body={
                    "revision": pc_rev, "id": rid, "purpose": purpose, "targetCategory": cat, "mode": mode, **extra,
                })
                pc_rev = res["device"]["revision"]

            # speaker: 仅 DNS 经 mint（防误判）
            _, _, sp_res = req(addr, "POST", "/api/devices/dev-speaker/network-relations", token=TEST_TOKEN, expected=201, body={
                "revision": speaker["revision"], "id": "nr-sp-dns", "purpose": "DNS 解析", "targetCategory": "dns",
                "mode": "dns_only", "nextHopDeviceId": "dev-mint", "observedState": "untested", "evidence": "configured", "at": now_iso,
            })
            self.assertFalse(sp_res["path"]["provesProxyTraffic"])
            self.assertIn("dns_only", sp_res["path"]["flags"])

            # laptop: gateway_mint 但上游未确认 -> 不得画实线
            _, _, lp_res = req(addr, "POST", "/api/devices/dev-laptop/network-relations", token=TEST_TOKEN, expected=201, body={
                "revision": laptop["revision"], "id": "nr-lp-gw", "purpose": "默认外网", "targetCategory": "internet",
                "mode": "gateway_mint", "nextHopDeviceId": "dev-mint", "upstreamDeviceId": None,
                "observedState": "untested", "evidence": "configured", "at": now_iso,
            })
            self.assertFalse(lp_res["path"]["upstreamConfirmed"])
            self.assertIn("upstream_unconfirmed", lp_res["path"]["flags"])
            for edge in lp_res["path"]["edges"]:
                self.assertNotEqual(edge["style"], "solid")

            # mystery: unverified
            req(addr, "POST", "/api/devices/dev-mystery/network-relations", token=TEST_TOKEN, expected=201, body={
                "revision": mystery["revision"], "id": "nr-mys-unv", "purpose": "默认外网", "targetCategory": "internet",
                "mode": "unverified", "at": now_iso,
            })

            # 修改 IP 与摆位不丢关系，设备 ID 稳定
            req(addr, "PUT", "/api/devices/dev-pc", token=TEST_TOKEN, body={
                "revision": pc_rev, "addresses": ["192.0.2.222"], "room": "卧室", "placement": {"zone": "窗边", "slot": "B2"},
            })

        # 重启服务并回读，验证持久化与汇总去重、防误判、AP 不等同流量出口、过期与未知路径区别
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            _, _, ov = req(addr, "GET", "/api/overview", token=TEST_TOKEN)
            summary = ov["networkSummary"]
            self.assertEqual(summary["counts"]["uniqueDevicesWithRelations"], 4)  # pc, speaker, laptop, mystery (去重！)
            self.assertEqual(summary["counts"]["totalRelations"], 9)
            # 防误判：speaker 绝不能出现在任何代理桶
            for proxy_bucket in ("gateway", "explicit_or_pac", "device_tunnel"):
                self.assertNotIn("dev-speaker", summary["buckets"][proxy_bucket])
            self.assertIn("dev-speaker", summary["buckets"]["dns_only"])
            self.assertNotIn("dev-pc", summary["buckets"]["dns_only"])  # pc 同时有代理关系
            self.assertIn("dev-pc", summary["buckets"]["explicit_or_pac"])
            self.assertIn("dev-laptop", summary["buckets"]["gateway"])
            self.assertIn("dev-mystery", summary["buckets"]["no_trusted"])

            # 改 IP 后 dev-pc 仍保留 6 条关系
            _, _, pc_detail = req(addr, "GET", "/api/devices/dev-pc/network-relations", token=TEST_TOKEN)
            self.assertEqual(len(pc_detail["relations"]), 6)

            # AP 接入跳点出现且 isTrafficExit 恒为 False；已观测路径与未核实路径边型不同
            exp_path = next(p for p in pc_detail["paths"] if p["relationId"] == "nr-pc-exp")
            ap_hops = [h for h in exp_path["hops"] if h["kind"] == "access_point"]
            self.assertEqual(len(ap_hops), 1)
            self.assertEqual(ap_hops[0]["deviceId"], "dev-ap")
            self.assertFalse(ap_hops[0]["isTrafficExit"])
            self.assertEqual(exp_path["status"], "observed")
            self.assertTrue(any(e["style"] == "solid" for e in exp_path["edges"]))

            # 用途切换过滤
            _, _, filtered = req(addr, "GET", "/api/network-relations?purpose=%E6%B5%8F%E8%A7%88%E5%99%A8", token=TEST_TOKEN)
            self.assertEqual(len(filtered["relations"]), 1)
            self.assertEqual(filtered["relations"][0]["id"], "nr-pc-pac")

            # unknown / unverified 路径边型全为 dotted
            _, _, mys_nr = req(addr, "GET", "/api/devices/dev-mystery/network-relations", token=TEST_TOKEN)
            self.assertEqual(mys_nr["paths"][0]["status"], "unknown")
            self.assertTrue(all(e["style"] == "dotted" for e in mys_nr["paths"][0]["edges"]))

    def test_stale_relation_detection_and_validation(self):
        old_ts = (datetime.now(UTC) - timedelta(hours=2)).isoformat(timespec="seconds")
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            mint = self._create_device(addr, {"id": "dev-mint", "name": "旁路由", "group": "服务主机"})
            dev = self._create_device(addr, {"id": "dev-h", "name": "主机", "group": "个人终端"})

            # unverified 不能标记 observed
            req(addr, "POST", "/api/devices/dev-h/network-relations", token=TEST_TOKEN, expected=422, body={
                "revision": dev["revision"], "purpose": "默认", "mode": "unverified", "observedState": "observed",
            })
            # observed 缺少证据与时间戳
            req(addr, "POST", "/api/devices/dev-h/network-relations", token=TEST_TOKEN, expected=422, body={
                "revision": dev["revision"], "purpose": "默认", "mode": "router_direct", "observedState": "observed", "evidence": "manual",
            })
            # 禁止自环
            req(addr, "POST", "/api/devices/dev-h/network-relations", token=TEST_TOKEN, expected=422, body={
                "revision": dev["revision"], "purpose": "默认", "mode": "gateway_mint", "nextHopDeviceId": "dev-h",
            })
            # 禁止命令执行字段
            req(addr, "POST", "/api/devices/dev-h/network-relations", token=TEST_TOKEN, expected=422, body={
                "revision": dev["revision"], "purpose": "默认", "mode": "router_direct", "command": "ip route",
            })
            # 禁止引用不存在设备
            req(addr, "POST", "/api/devices/dev-h/network-relations", token=TEST_TOKEN, expected=422, body={
                "revision": dev["revision"], "purpose": "默认", "mode": "gateway_mint", "nextHopDeviceId": "dev-nope",
            })
            # observed 缺少可追溯 source 仍必须被服务端拒绝（422）
            req(addr, "POST", "/api/devices/dev-h/network-relations", token=TEST_TOKEN, expected=422, body={
                "revision": dev["revision"], "purpose": "默认外网", "mode": "gateway_mint",
                "nextHopDeviceId": "dev-mint", "observedState": "observed", "evidence": "observed",
                "at": old_ts, "observedAt": old_ts,
            })
            # 过期的观测关系 -> stale 投影且边不画实线
            _, _, created = req(addr, "POST", "/api/devices/dev-h/network-relations", token=TEST_TOKEN, expected=201, body={
                "revision": dev["revision"], "id": "nr-stale", "purpose": "默认外网", "mode": "gateway_mint",
                "nextHopDeviceId": "dev-mint", "upstreamDeviceId": "dev-mint",
                "observedState": "observed", "evidence": "observed", "confirmation": "confirmed",
                "source": "合成过期观测", "at": old_ts, "observedAt": old_ts, "ttlSeconds": 900,
            })
            self.assertTrue(created["relation"]["stale"])
            self.assertEqual(created["relation"]["effectiveObservedState"], "unknown")
            self.assertEqual(created["path"]["status"], "stale")
            self.assertTrue(all(e["style"] != "solid" for e in created["path"]["edges"]))
            self.assertTrue(mint["id"])

    def test_auth_same_origin_concurrency_ownership_and_deletion(self):
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            # 未授权 401
            req(addr, "GET", "/api/network-relations", expected=401)
            # URL 查询串凭据 400
            req(addr, "GET", "/api/network-relations?token=abc", token=TEST_TOKEN, expected=400)
            # 跨站写入 403
            req(addr, "PUT", "/api/devices/dev-x/network-roles", token=TEST_TOKEN,
                headers={"Sec-Fetch-Site": "cross-site"}, body={"revision": 1, "roles": []}, expected=403)

            mint = self._create_device(addr, {"id": "dev-mint", "name": "旧旁路由", "group": "服务主机"})
            dev_a = self._create_device(addr, {"id": "dev-a", "name": "设备 A", "group": "个人终端"})
            dev_b = self._create_device(addr, {"id": "dev-b", "name": "设备 B", "group": "个人终端"})

            _, _, r1 = req(addr, "POST", "/api/devices/dev-a/network-relations", token=TEST_TOKEN, expected=201, body={
                "revision": dev_a["revision"], "id": "nr-owned", "purpose": "默认外网", "mode": "gateway_mint",
                "nextHopDeviceId": "dev-mint", "confirmation": "confirmed", "evidence": "configured",
            })
            cur_a_rev = r1["device"]["revision"]

            # 乐观锁冲突 409
            req(addr, "PUT", "/api/network-relations/nr-owned", token=TEST_TOKEN, expected=409, body={
                "revision": dev_a["revision"], "purpose": "旧版本写",
            })
            # 跨设备归属冲突 409
            req(addr, "PUT", "/api/network-relations/nr-owned", token=TEST_TOKEN, expected=409, body={
                "revision": cur_a_rev, "deviceId": "dev-b", "purpose": "越权修改",
            })
            req(addr, "PUT", "/api/devices/dev-b/network-relations", token=TEST_TOKEN, expected=409, body={
                "revision": dev_b["revision"],
                "relations": [{"id": "nr-owned", "purpose": "抢占", "mode": "lan_direct"}],
            })

            # 删除被引用设备 dev-mint：保留 dev-a 的关系行，标为 dangling/pending
            req(addr, "DELETE", f"/api/devices/dev-mint?revision={mint['revision']}", token=TEST_TOKEN)
            _, _, a_after = req(addr, "GET", "/api/devices/dev-a/network-relations", token=TEST_TOKEN)
            self.assertEqual(len(a_after["relations"]), 1)
            rel_after = a_after["relations"][0]
            self.assertIsNone(rel_after["nextHopDeviceId"])
            self.assertEqual(rel_after["danglingReason"], "target_deleted")
            self.assertIn("旧旁路由", rel_after["nextHopLabel"])
            self.assertEqual(rel_after["confirmation"], "pending")
            self.assertIn("dangling_target", a_after["paths"][0]["flags"])

            # 删除单条关系需 revision
            req(addr, "DELETE", "/api/network-relations/nr-owned", token=TEST_TOKEN, expected=422)
            req(addr, "DELETE", f"/api/network-relations/nr-owned?revision={cur_a_rev}", token=TEST_TOKEN)
            _, _, a_empty = req(addr, "GET", "/api/devices/dev-a/network-relations", token=TEST_TOKEN)
            self.assertEqual(a_empty["relations"], [])

    def test_discovery_confirm_and_link_guard(self):
        now_iso = datetime.now(UTC).isoformat(timespec="seconds")
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            req(addr, "PUT", "/api/discovery/sources/src-test", token=TEST_TOKEN, body={
                "sourceKind": "host_neighbor", "allowedInterfaces": ["eth0"], "visibilityScope": "LAN",
            })
            req(addr, "POST", "/api/discovery/snapshots", token=TEST_TOKEN, body={
                "source": "src-test", "sourceKind": "host_neighbor", "interface": "eth0",
                "collectedAt": now_iso, "ttlSeconds": 900,
                "observations": [{"mac": "02:aa:bb:cc:dd:01", "ip": "192.0.2.55", "state": "REACHABLE", "seenAt": now_iso}],
            })
            _, _, ov = req(addr, "GET", "/api/overview", token=TEST_TOKEN)
            pending_dev = ov["devices"][0]
            pid = pending_dev["id"]

            # 给待确认设备登记关系后，confirm 保留同一 ID 与关系
            _, _, r_add = req(addr, "POST", f"/api/devices/{pid}/network-relations", token=TEST_TOKEN, expected=201, body={
                "revision": pending_dev["revision"], "id": "nr-disc-1", "purpose": "默认外网", "mode": "router_direct",
            })
            _, _, confirmed = req(addr, "POST", f"/api/devices/{pid}/confirm", token=TEST_TOKEN, body={
                "revision": r_add["device"]["revision"], "name": "已确认终端",
            })
            self.assertEqual(confirmed["device"]["id"], pid)
            self.assertEqual(len(confirmed["device"]["networkRelations"]), 1)

            # link 源设备若已有独立网络关系，拒绝静默删除（409）
            target = self._create_device(addr, {"id": "dev-target", "name": "正式主机", "group": "服务主机"})
            _, _, err = req(addr, "POST", f"/api/devices/{pid}/link", token=TEST_TOKEN, expected=409, body={
                "revision": confirmed["device"]["revision"], "targetDeviceId": target["id"], "targetRevision": target["revision"],
            })
            self.assertEqual(err["code"], "source_has_network_relations")

    def test_demo_scenarios_and_read_only_guard(self):
        with serving(demo_mode=True) as addr:
            _, _, ov = req(addr, "GET", "/api/overview?scenario=dns")
            summary = ov["networkSummary"]
            self.assertIn("speaker", summary["buckets"]["dns_only"])
            self.assertNotIn("speaker", summary["buckets"]["gateway"])
            self.assertNotIn("speaker", summary["buckets"]["explicit_or_pac"])
            self.assertIn("unknown", summary["buckets"]["no_trusted"])
            self.assertIn("laptop", summary["buckets"]["gateway"])
            self.assertIn("mini", summary["buckets"]["explicit_or_pac"])
            self.assertIn("desktop", summary["buckets"]["explicit_or_pac"])
            self.assertIn("phone", summary["buckets"]["device_tunnel"])
            self.assertIn("router", summary["roles"]["confirmed"]["main_router"])
            self.assertIn("mint", summary["roles"]["confirmed"]["proxy_node"])

            # 演示模式只读保护
            req(addr, "POST", "/api/devices/mini/network-relations", expected=403, body={
                "revision": 1, "purpose": "测试", "mode": "lan_direct",
            })
            # stale 场景全部 observed 关系投影为 stale
            stale = demo.overview("stale")
            observed_paths = [p for p in stale["networkPaths"] if p["mode"] in ("explicit_proxy", "pac_rule", "gateway_mint", "device_tunnel")]
            self.assertTrue(any(p["stale"] for p in observed_paths))
            # dns 场景下 desktop 的 dns_only 关系为 failed
            dns_path = next(p for p in ov["networkPaths"] if p["relationId"] == "nr-desktop-dns")
            self.assertEqual(dns_path["observedState"], "failed")
            # laptop 的未确认上游关系：物理接入边可独立为实线，但下一跳与上游/目的绝不画实线
            unconf = next(p for p in ov["networkPaths"] if p["relationId"] == "nr-laptop-gw-unconf")
            self.assertIn("upstream_unconfirmed", unconf["flags"])
            routing_edges = [e for e in unconf["edges"] if e["label"] != "接入"]
            self.assertTrue(len(routing_edges) >= 2)
            self.assertTrue(all(e["style"] != "solid" for e in routing_edges))
            self.assertEqual(routing_edges[-1]["style"], "dotted")

    def test_live_unconfigured_empty(self):
        with serving(demo_mode=False) as addr:
            _, _, ov = req(addr, "GET", "/api/overview")
            self.assertEqual(ov["networkPaths"], [])
            self.assertEqual(ov["networkSummary"]["counts"]["totalDevices"], 0)
            req(addr, "GET", "/api/network-relations", expected=403)


class AccessPointCandidateTests(unittest.TestCase):
    """纯进程内单测（无需绑定端口）：验证接入点候选筛选、方向/介质/时效、冲突保留与配置/观测隔离。"""

    def setUp(self):
        from lan.network_relations import reconstruct_relation_path
        self.reconstruct = reconstruct_relation_path
        self.now = datetime(2027, 1, 1, 12, 0, 0, tzinfo=UTC)
        self.fresh_iso = (self.now - timedelta(minutes=2)).isoformat()
        self.stale_iso = (self.now - timedelta(hours=3)).isoformat()
        self.devices = {
            "rtr": {
                "id": "rtr", "name": "主路由", "kind": "路由器", "connection": "有线",
                "networkRoles": [{"role": "main_router", "confirmation": "confirmed"}],
            },
            "proxy": {
                "id": "proxy", "name": "旁路由节点", "kind": "服务器", "connection": "有线",
                "networkRoles": [{"role": "proxy_node", "confirmation": "confirmed"}],
            },
            "sw": {
                "id": "sw", "name": "书房交换机", "kind": "交换机", "connection": "有线",
                "networkRoles": [{"role": "switch", "confirmation": "confirmed"}],
            },
            "ap1": {
                "id": "ap1", "name": "客厅 AP", "kind": "无线接入点", "connection": "有线",
                "networkRoles": [{"role": "ap", "confirmation": "confirmed"}],
            },
            "ap2": {
                "id": "ap2", "name": "卧室 AP", "kind": "无线接入点", "connection": "有线",
                "networkRoles": [{"role": "ap", "confirmation": "confirmed"}],
            },
            "host-wired": {
                "id": "host-wired", "name": "有线工作站", "kind": "台式机", "connection": "有线 · eth0",
                "networkRoles": [{"role": "endpoint", "confirmation": "manual"}],
            },
            "host-dual": {
                "id": "host-dual", "name": "双网卡主机", "kind": "迷你主机", "connection": "有线与 Wi-Fi",
                "networkRoles": [{"role": "endpoint", "confirmation": "manual"}],
            },
        }

    def _base_rel(self, device_id, **extra):
        rel = {
            "id": "rel-1",
            "deviceId": device_id,
            "purpose": "开发工具",
            "targetCategory": "overseas",
            "mode": "explicit_proxy",
            "nextHopDeviceId": "proxy",
            "upstreamDeviceId": "rtr",
            "configuredState": "configured",
            "observedState": "observed",
            "evidence": "observed",
            "confirmation": "confirmed",
            "source": "合成代理日志",
            "at": self.fresh_iso,
            "observedAt": self.fresh_iso,
        }
        rel.update(extra)
        return rel

    def test_explicit_access_point_wins_over_links_and_missing_does_not_fallback(self):
        links = [
            {"from": "ap1", "to": "host-dual", "label": "Wi-Fi", "evidence": "observed", "at": self.fresh_iso},
            {"from": "sw", "to": "host-dual", "label": "以太网", "evidence": "observed", "at": self.fresh_iso},
        ]
        p = self.reconstruct(self._base_rel("host-dual", accessPointDeviceId="sw"), self.devices, links, now_dt=self.now)
        ap_hop = next(h for h in p["hops"] if h["kind"] == "access_point")
        self.assertEqual(ap_hop["deviceId"], "sw")
        self.assertFalse(ap_hop["isTrafficExit"])
        self.assertNotIn("access_point_ambiguous", p["flags"])
        self.assertEqual(p["edges"][0]["style"], "solid")

        p_miss = self.reconstruct(self._base_rel("host-dual", accessPointDeviceId="ap-gone"), self.devices, links, now_dt=self.now)
        ap_miss = next(h for h in p_miss["hops"] if h["kind"] == "access_point")
        self.assertIsNone(ap_miss["deviceId"])
        self.assertFalse(ap_miss["confirmed"])
        self.assertEqual(p_miss["edges"][0]["style"], "dotted")

    def test_single_switch_not_exit_and_medium_matching_picks_wired_over_wifi(self):
        links = [
            {"from": "ap1", "to": "host-wired", "label": "Wi-Fi · wlan0", "evidence": "observed", "at": self.fresh_iso},
            {"from": "sw", "to": "host-wired", "label": "以太网 · eth0", "evidence": "observed", "at": self.fresh_iso},
        ]
        p = self.reconstruct(self._base_rel("host-wired"), self.devices, links, now_dt=self.now)
        ap_hop = next(h for h in p["hops"] if h["kind"] == "access_point")
        self.assertEqual(ap_hop["deviceId"], "sw")
        self.assertFalse(ap_hop["isTrafficExit"])
        self.assertIn("交换机接入层", ap_hop["detail"])
        self.assertEqual(p["edges"][0]["style"], "solid")

    def test_dual_access_fresh_beats_stale_and_single_stale_is_not_solid(self):
        links = [
            {"from": "ap1", "to": "host-dual", "label": "Wi-Fi", "evidence": "observed", "at": self.stale_iso},
            {"from": "sw", "to": "host-dual", "label": "以太网", "evidence": "observed", "at": self.fresh_iso},
        ]
        p = self.reconstruct(self._base_rel("host-dual"), self.devices, links, now_dt=self.now)
        ap_hop = next(h for h in p["hops"] if h["kind"] == "access_point")
        self.assertEqual(ap_hop["deviceId"], "sw")
        self.assertEqual(p["edges"][0]["style"], "solid")

        p_stale = self.reconstruct(self._base_rel("host-dual"), self.devices, [links[0]], now_dt=self.now)
        ap_stale = next(h for h in p_stale["hops"] if h["kind"] == "access_point")
        self.assertEqual(ap_stale["state"], "stale")
        self.assertIn("access_point_stale", p_stale["flags"])
        self.assertNotEqual(p_stale["edges"][0]["style"], "solid")

    def test_tied_conflict_preserves_candidates_independent_of_input_order(self):
        links_ab = [
            {"from": "ap1", "to": "host-dual", "label": "Wi-Fi", "evidence": "observed", "at": self.fresh_iso},
            {"from": "sw", "to": "host-dual", "label": "以太网", "evidence": "observed", "at": self.fresh_iso},
        ]
        links_ba = list(reversed(links_ab))
        p1 = self.reconstruct(self._base_rel("host-dual"), self.devices, links_ab, now_dt=self.now)
        p2 = self.reconstruct(self._base_rel("host-dual"), self.devices, links_ba, now_dt=self.now)
        for p in (p1, p2):
            self.assertIn("access_point_ambiguous", p["flags"])
            self.assertEqual([c["deviceId"] for c in p["accessPointCandidates"]], ["ap1", "sw"])
            self.assertTrue(p["accessPointAmbiguityReason"])
            ap_hop = next(h for h in p["hops"] if h["kind"] == "access_point")
            self.assertIsNone(ap_hop["deviceId"])
            self.assertFalse(ap_hop["confirmed"])
            self.assertFalse(ap_hop["isTrafficExit"])
            self.assertEqual(p["edges"][0]["style"], "dotted")
            self.assertEqual(p["edges"][0]["label"], "接入待核实")

    def test_infra_downstream_direction_not_treated_as_upstream_access(self):
        links = [
            {"from": "rtr", "to": "ap1", "label": "有线", "evidence": "observed", "at": self.fresh_iso},
            {"from": "rtr", "to": "sw", "label": "有线", "evidence": "observed", "at": self.fresh_iso},
        ]
        p = self.reconstruct(self._base_rel("rtr", mode="lan_direct", nextHopDeviceId=None, upstreamDeviceId=None), self.devices, links, now_dt=self.now)
        self.assertFalse(any(h["kind"] == "access_point" for h in p["hops"]))

    def test_configured_next_hop_never_forged_as_observed(self):
        rel = self._base_rel(
            "host-wired",
            mode="gateway_mint",
            observedState="untested",
            evidence="configured",
            confirmation="manual",
            source="手动登记",
            observedAt=None,
        )
        p = self.reconstruct(rel, self.devices, [], now_dt=self.now)
        self.assertFalse(p["isTrustedObserved"])
        self.assertFalse(p["provesProxyTraffic"])
        self.assertIn("configured_only_traffic", p["flags"])
        nh_edge = p["edges"][0]
        self.assertEqual(nh_edge["label"], "已配置下一跳")
        self.assertNotEqual(nh_edge["style"], "solid")

    def test_unconfirmed_dns_only_not_configured_and_expired_relations(self):
        # 1) 未确认（confirmation=pending + 反向接入链路）不得画实线且不得标为实测代理
        reverse_links = [
            {"from": "host-wired", "to": "sw", "label": "以太网 · eth0", "evidence": "observed", "at": self.fresh_iso},
        ]
        p_unconf = self.reconstruct(
            self._base_rel("host-wired", confirmation="pending"),
            self.devices,
            reverse_links,
            now_dt=self.now,
        )
        self.assertFalse(p_unconf["isTrustedObserved"])
        self.assertFalse(p_unconf["provesProxyTraffic"])
        self.assertIn("unconfirmed", p_unconf["flags"])
        self.assertIn("access_point_unconfirmed", p_unconf["flags"])
        self.assertTrue(all(e["style"] != "solid" for e in p_unconf["edges"]))

        # 2) 仅 DNS（dns_only）即使已观测也不得证明业务流量走代理
        p_dns = self.reconstruct(
            self._base_rel("host-wired", purpose="DNS 解析", targetCategory="dns", mode="dns_only", upstreamDeviceId=None),
            self.devices,
            [],
            now_dt=self.now,
        )
        self.assertIn("dns_only", p_dns["flags"])
        self.assertFalse(p_dns["provesProxyTraffic"])

        # 3) 未配置（configuredState=not_configured / mode=unverified）全段点线且不误判代理
        p_not_cfg = self.reconstruct(
            self._base_rel(
                "host-wired",
                mode="unverified",
                nextHopDeviceId=None,
                upstreamDeviceId=None,
                configuredState="not_configured",
                observedState="unknown",
                evidence="unknown",
                confirmation="unknown",
                source=None,
                observedAt=None,
            ),
            self.devices,
            [],
            now_dt=self.now,
        )
        self.assertIn("unverified", p_not_cfg["flags"])
        self.assertFalse(p_not_cfg["provesProxyTraffic"])
        self.assertTrue(all(e["style"] == "dotted" for e in p_not_cfg["edges"]))

        # 4) 过期观测（observedAt 超过 ttlSeconds）降级为 stale，绝不画实线且 provesProxyTraffic=False
        p_expired = self.reconstruct(
            self._base_rel(
                "host-wired",
                at=self.stale_iso,
                observedAt=self.stale_iso,
                ttlSeconds=900,
            ),
            self.devices,
            [],
            now_dt=self.now,
        )
        self.assertTrue(p_expired["stale"])
        self.assertFalse(p_expired["isTrustedObserved"])
        self.assertFalse(p_expired["provesProxyTraffic"])
        self.assertIn("stale", p_expired["flags"])
        self.assertTrue(all(e["style"] != "solid" for e in p_expired["edges"]))


class ProxyProofAndConflictSemanticsTests(unittest.TestCase):
    """纯进程内回归测试（无需 socket.bind）：覆盖冲突、过期、仅配置、上游未确认、仅 DNS/AP 与干净实测代理 6 类语义及总览/详情一致性。"""

    def setUp(self):
        from lan.network_relations import (
            build_network_summary,
            detect_device_relation_conflicts,
            reconstruct_relation_path,
        )
        self.reconstruct = reconstruct_relation_path
        self.detect_conflicts = detect_device_relation_conflicts
        self.build_summary = build_network_summary
        self.now = datetime(2027, 1, 1, 12, 0, 0, tzinfo=UTC)
        self.fresh_iso = (self.now - timedelta(minutes=2)).isoformat()
        self.stale_iso = (self.now - timedelta(hours=2)).isoformat()
        self.devices = {
            "rtr": {"id": "rtr", "name": "主路由", "kind": "路由器", "networkRoles": [{"role": "main_router", "confirmation": "confirmed"}]},
            "proxy": {"id": "proxy", "name": "旁路由节点", "kind": "服务器", "networkRoles": [{"role": "proxy_node", "confirmation": "confirmed"}]},
            "ap1": {"id": "ap1", "name": "客厅 AP", "kind": "无线接入点", "networkRoles": [{"role": "ap", "confirmation": "confirmed"}]},
            "c-conflict": {"id": "c-conflict", "name": "冲突终端", "kind": "笔记本"},
            "c-stale": {"id": "c-stale", "name": "过期终端", "kind": "笔记本"},
            "c-cfg": {"id": "c-cfg", "name": "仅配置终端", "kind": "笔记本"},
            "c-partial": {"id": "c-partial", "name": "上游未确认终端", "kind": "笔记本"},
            "c-dns": {"id": "c-dns", "name": "仅DNS终端", "kind": "音箱"},
            "c-clean": {"id": "c-clean", "name": "干净实测代理终端", "kind": "台式机"},
        }

    def _rel(self, rid, dev_id, **extra):
        base = {
            "id": rid,
            "deviceId": dev_id,
            "purpose": "默认外网",
            "targetCategory": "internet",
            "mode": "explicit_proxy",
            "nextHopDeviceId": "proxy",
            "upstreamDeviceId": "rtr",
            "configuredState": "configured",
            "observedState": "observed",
            "evidence": "observed",
            "confirmation": "confirmed",
            "source": "合成代理日志",
            "at": self.fresh_iso,
            "observedAt": self.fresh_iso,
            "ttlSeconds": 900,
        }
        base.update(extra)
        return base

    def test_conflict_blocks_proxy_proof_and_preserves_raw_observation(self):
        rel_a = self._rel("nr-conf-1", "c-conflict", source="代理访问日志 A")
        rel_b = self._rel(
            "nr-conf-2",
            "c-conflict",
            mode="router_direct",
            nextHopDeviceId="rtr",
            upstreamDeviceId=None,
            source="主路由连接表 B",
        )
        conflicts = self.detect_conflicts(self.devices["c-conflict"], [rel_a, rel_b], self.devices)
        self.assertEqual(len(conflicts), 1)
        conflict_ids = set(conflicts[0]["relationIds"])
        self.assertEqual(conflict_ids, {"nr-conf-1", "nr-conf-2"})

        p_a = self.reconstruct(rel_a, self.devices, [], has_conflict=True, now_dt=self.now)
        self.assertEqual(p_a["status"], "conflict")
        self.assertIn("conflict", p_a["flags"])
        self.assertFalse(p_a["provesProxyTraffic"])
        self.assertFalse(p_a["provesProxySegment"])
        nh = next(h for h in p_a["hops"] if h["kind"] == "proxy_entry")
        self.assertFalse(nh["isObservedProxy"])
        self.assertFalse(nh["confirmed"])
        self.assertEqual(nh["state"], "conflict")
        self.assertEqual(nh["source"], "代理访问日志 A")
        self.assertEqual(nh["at"], self.fresh_iso)
        self.assertEqual(p_a["observedState"], "observed")
        self.assertEqual(p_a["edges"][-1]["style"], "dotted")
        self.assertEqual(p_a["edges"][-1]["label"], "冲突待核实")

        p_b = self.reconstruct(rel_b, self.devices, [], has_conflict=True, now_dt=self.now)
        summary = self.build_summary([self.devices["c-conflict"]], [rel_a, rel_b], [p_a, p_b])
        self.assertNotIn("c-conflict", summary["buckets"]["observed_proxy"])
        self.assertIn("c-conflict", summary["buckets"]["configured_proxy"])
        self.assertEqual(summary["counts"]["conflictDeviceCount"], 1)

    def test_six_scenarios_cross_layer_classification_boundaries(self):
        links = [
            {"from": "ap1", "to": "c-dns", "label": "Wi-Fi", "evidence": "observed", "at": self.fresh_iso},
        ]
        # 1) 冲突
        r_conf1 = self._rel("r-conf-1", "c-conflict")
        r_conf2 = self._rel("r-conf-2", "c-conflict", mode="router_direct", nextHopDeviceId="rtr", upstreamDeviceId=None)
        # 2) 过期
        r_stale = self._rel("r-stale", "c-stale", at=self.stale_iso, observedAt=self.stale_iso, ttlSeconds=900)
        # 3) 仅配置（未测）
        r_cfg = self._rel("r-cfg", "c-cfg", observedState="untested", evidence="configured", confirmation="manual", source="手动登记", observedAt=None)
        # 4) 上游未确认（仅本段经代理，全路径部分可证）
        r_partial = self._rel("r-partial", "c-partial", upstreamDeviceId=None)
        # 5) 仅 DNS + AP 接入
        r_dns = self._rel("r-dns", "c-dns", purpose="DNS 解析", targetCategory="dns", mode="dns_only", upstreamDeviceId=None)
        # 6) 干净无冲突实测代理
        r_clean = self._rel("r-clean", "c-clean")

        p_conf1 = self.reconstruct(r_conf1, self.devices, links, has_conflict=True, now_dt=self.now)
        p_conf2 = self.reconstruct(r_conf2, self.devices, links, has_conflict=True, now_dt=self.now)
        p_stale = self.reconstruct(r_stale, self.devices, links, now_dt=self.now)
        p_cfg = self.reconstruct(r_cfg, self.devices, links, now_dt=self.now)
        p_partial = self.reconstruct(r_partial, self.devices, links, now_dt=self.now)
        p_dns = self.reconstruct(r_dns, self.devices, links, now_dt=self.now)
        p_clean = self.reconstruct(r_clean, self.devices, links, now_dt=self.now)

        # 过期 / 仅配置 / 仅 DNS 均不得证明本段或全路径经代理
        for p in (p_conf1, p_stale, p_cfg, p_dns):
            self.assertFalse(p["provesProxySegment"])
            self.assertFalse(p["provesProxyTraffic"])

        # AP 接入点绝不等同流量出口
        ap_hop = next(h for h in p_dns["hops"] if h["kind"] == "access_point")
        self.assertFalse(ap_hop["isTrafficExit"])

        # 上游未确认：本段经代理但全路径仅部分可证
        self.assertTrue(p_partial["provesProxySegment"])
        self.assertFalse(p_partial["provesProxyTraffic"])
        self.assertIn("upstream_unconfirmed", p_partial["flags"])
        self.assertIn("partial_proxy_proof", p_partial["flags"])
        nh_partial = next(h for h in p_partial["hops"] if h["kind"] == "proxy_entry")
        self.assertTrue(nh_partial["isObservedProxy"])

        # 干净无冲突实测代理：本段与全路径均证实
        self.assertTrue(p_clean["provesProxySegment"])
        self.assertTrue(p_clean["provesProxyTraffic"])
        self.assertNotIn("partial_proxy_proof", p_clean["flags"])
        nh_clean = next(h for h in p_clean["hops"] if h["kind"] == "proxy_entry")
        self.assertTrue(nh_clean["isObservedProxy"])

        all_rels = [r_conf1, r_conf2, r_stale, r_cfg, r_partial, r_dns, r_clean]
        all_paths = [p_conf1, p_conf2, p_stale, p_cfg, p_partial, p_dns, p_clean]
        summary = self.build_summary(list(self.devices.values()), all_rels, all_paths)

        # observed_proxy 仅允许 c-clean
        self.assertEqual(summary["buckets"]["observed_proxy"], ["c-clean"])
        # 其余代理配置/冲突/过期/部分可证均落入 configured_proxy，不得混入 observed_proxy
        self.assertEqual(set(summary["buckets"]["configured_proxy"]), {"c-conflict", "c-stale", "c-cfg", "c-partial"})
        self.assertEqual(summary["buckets"]["dns_only"], ["c-dns"])

    def test_in_process_dispatcher_overview_and_detail_consistency(self):
        from lan.api import APIDispatcher
        from lan.auth import RuntimeConfig

        now_iso = datetime.now(UTC).isoformat(timespec="seconds")
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as td:
            cfg = RuntimeConfig(demo=False, data_dir=Path(td) / "data", admin_token=TEST_TOKEN)
            dispatcher = APIDispatcher(cfg)
            auth_hdr = {"authorization": f"Bearer {TEST_TOKEN}"}

            def call(method, path, body=None, query=""):
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
                hdrs = dict(auth_hdr)
                if body is not None:
                    hdrs["content-type"] = "application/json"
                return dispatcher.handle(method=method, raw_path=path, query=query, headers=hdrs, body=raw)

            for dev in (
                {"id": "dev-rtr", "name": "主路由", "group": "网络设备"},
                {"id": "dev-mint", "name": "旁路由", "group": "服务主机"},
                {"id": "dev-conf", "name": "冲突设备", "group": "个人终端"},
                {"id": "dev-clean", "name": "干净设备", "group": "个人终端"},
            ):
                status, _, _ = call("POST", "/api/devices", dev)
                self.assertEqual(status, 201)

            # 给 dev-conf 写两条冲突的 fresh observed 关系
            s1, r1, _ = call("POST", "/api/devices/dev-conf/network-relations", {
                "revision": 1, "id": "nr-c1", "purpose": "默认外网", "targetCategory": "internet",
                "mode": "explicit_proxy", "nextHopDeviceId": "dev-mint", "upstreamDeviceId": "dev-rtr",
                "configuredState": "configured", "observedState": "observed", "evidence": "observed",
                "confirmation": "confirmed", "source": "合成代理日志", "at": now_iso, "observedAt": now_iso,
            })
            self.assertEqual(s1, 201)
            s2, _, _ = call("POST", "/api/devices/dev-conf/network-relations", {
                "revision": r1["device"]["revision"], "id": "nr-c2", "purpose": "默认外网", "targetCategory": "internet",
                "mode": "router_direct", "nextHopDeviceId": "dev-rtr",
                "configuredState": "configured", "observedState": "observed", "evidence": "observed",
                "confirmation": "confirmed", "source": "合成路由表", "at": now_iso, "observedAt": now_iso,
            })
            self.assertEqual(s2, 201)

            # 给 dev-clean 写一条干净无冲突的 fresh observed 代理关系
            s3, _, _ = call("POST", "/api/devices/dev-clean/network-relations", {
                "revision": 1, "id": "nr-ok", "purpose": "默认外网", "targetCategory": "internet",
                "mode": "explicit_proxy", "nextHopDeviceId": "dev-mint", "upstreamDeviceId": "dev-rtr",
                "configuredState": "configured", "observedState": "observed", "evidence": "observed",
                "confirmation": "confirmed", "source": "合成代理日志", "at": now_iso, "observedAt": now_iso,
            })
            self.assertEqual(s3, 201)

            so, ov, _ = call("GET", "/api/overview")
            self.assertEqual(so, 200)
            self.assertEqual(ov["networkSummary"]["buckets"]["observed_proxy"], ["dev-clean"])
            self.assertEqual(ov["networkSummary"]["buckets"]["configured_proxy"], ["dev-conf"])
            self.assertEqual(ov["networkSummary"]["counts"]["conflictDeviceCount"], 1)

            ov_c1 = next(p for p in ov["networkPaths"] if p["relationId"] == "nr-c1")
            ov_ok = next(p for p in ov["networkPaths"] if p["relationId"] == "nr-ok")
            self.assertEqual(ov_c1["status"], "conflict")
            self.assertFalse(ov_c1["provesProxyTraffic"])
            self.assertFalse(ov_c1["provesProxySegment"])
            self.assertTrue(ov_ok["provesProxyTraffic"])
            self.assertTrue(ov_ok["provesProxySegment"])

            sd, detail, _ = call("GET", "/api/devices/dev-conf/network-relations")
            self.assertEqual(sd, 200)
            self.assertEqual(len(detail["conflicts"]), 1)
            det_c1 = next(p for p in detail["paths"] if p["relationId"] == "nr-c1")
            self.assertEqual(det_c1["status"], ov_c1["status"])
            self.assertEqual(det_c1["provesProxyTraffic"], ov_c1["provesProxyTraffic"])
            self.assertEqual(det_c1["provesProxySegment"], ov_c1["provesProxySegment"])

    def test_gateway_and_dns_field_matching_dual_stack_and_canonical_equivalents(self):
        devices = {
            "rtr": {"id": "rtr", "name": "主路由", "addresses": ["192.0.2.1/24", "fe80::1%eth0"]},
            "proxy-v4v6": {
                "id": "proxy-v4v6",
                "name": "双栈旁路由",
                "addresses": ["192.0.2.60", "fd00::60"],
            },
            "proxy-rec": {
                "id": "proxy-rec",
                "name": "仅地址记录节点",
                "addresses": [],
                "addressRecords": [{"address": "fd00:0:0:0::61/64"}, {"address": "192.0.2.61/24"}],
            },
            "dev-matched": {"id": "dev-matched", "name": "标准匹配终端", "gateway": "192.0.2.60", "dns": "192.0.2.60"},
            "dev-canon": {
                "id": "dev-canon",
                "name": "双栈规范化终端",
                "gateway": "FD00:0000:0:0::60/64",
                "dns": "[FD00::60]:53, 192.0.2.1",
            },
            "dev-mapped": {
                "id": "dev-mapped",
                "name": "映射与区域ID终端",
                "gateway": "::ffff:192.0.2.61",
                "dns": "fd00::61%en0",
            },
        }
        # 1) 标准 IPv4 匹配
        c1 = self.detect_conflicts(
            devices["dev-matched"],
            [
                self._rel("nr-m1", "dev-matched", mode="gateway_mint", nextHopDeviceId="proxy-v4v6"),
                self._rel("nr-m2", "dev-matched", purpose="DNS 解析", targetCategory="dns", mode="dns_only", nextHopDeviceId="proxy-v4v6", upstreamDeviceId=None),
            ],
            devices,
        )
        self.assertEqual(c1, [])

        # 2) 双栈等价地址（大写/展开 IPv6 + CIDR + [ipv6]:port + 多值 DNS）
        c2 = self.detect_conflicts(
            devices["dev-canon"],
            [
                self._rel("nr-c1", "dev-canon", mode="gateway_mint", nextHopDeviceId="proxy-v4v6"),
                self._rel("nr-c2", "dev-canon", purpose="DNS 解析", targetCategory="dns", mode="dns_only", nextHopDeviceId="proxy-v4v6", upstreamDeviceId=None),
            ],
            devices,
        )
        self.assertEqual(c2, [])

        # 3) IPv4-mapped IPv6、zone ID 以及仅存在于 addressRecords 的节点地址
        c3 = self.detect_conflicts(
            devices["dev-mapped"],
            [
                self._rel("nr-v1", "dev-mapped", mode="gateway_mint", nextHopDeviceId="proxy-rec"),
                self._rel("nr-v2", "dev-mapped", purpose="DNS 解析", targetCategory="dns", mode="dns_only", nextHopDeviceId="proxy-rec", upstreamDeviceId=None),
            ],
            devices,
        )
        self.assertEqual(c3, [])

    def test_scoped_non_default_purposes_not_flagged_as_default_gateway_or_dns_conflict(self):
        devices = {
            "rtr": {"id": "rtr", "name": "主路由", "addresses": ["192.0.2.1"]},
            "proxy": {"id": "proxy", "name": "旁路由", "addresses": ["192.0.2.60"]},
            "dev-scoped": {
                "id": "dev-scoped",
                "name": "分用途终端",
                "gateway": "192.0.2.1",
                "dns": "192.0.2.1",
            },
        }
        rels = [
            # 非默认类别的 gateway_mint / router_direct / dns_only 不应与默认 gateway/dns 误报冲突
            self._rel("nr-s1", "dev-scoped", purpose="代理分流", targetCategory="overseas", mode="gateway_mint", nextHopDeviceId="proxy"),
            self._rel("nr-s2", "dev-scoped", purpose="容器下载", targetCategory="app", mode="gateway_mint", nextHopDeviceId="proxy"),
            self._rel("nr-s3", "dev-scoped", purpose="应用内 DNS", targetCategory="app", mode="dns_only", nextHopDeviceId="proxy", upstreamDeviceId=None),
            self._rel("nr-s4", "dev-scoped", purpose="内网分流", targetCategory="lan", mode="router_direct", nextHopDeviceId="proxy", upstreamDeviceId=None),
            # 显式代理/PAC/隧道即使 targetCategory=internet 也不走默认网关字段对比
            self._rel("nr-s5", "dev-scoped", purpose="浏览器代理", targetCategory="internet", mode="explicit_proxy", nextHopDeviceId="proxy"),
            self._rel("nr-s6", "dev-scoped", purpose="PAC 规则", targetCategory="internet", mode="pac_rule", nextHopDeviceId="proxy"),
            self._rel("nr-s7", "dev-scoped", purpose="组网隧道", targetCategory="overlay", mode="device_tunnel", nextHopDeviceId="proxy"),
        ]
        conflicts = self.detect_conflicts(devices["dev-scoped"], rels, devices)
        self.assertEqual(conflicts, [])

    def test_clear_gateway_and_dns_mismatches_multiple_relations_and_summary_buckets(self):
        devices = {
            "rtr": {"id": "rtr", "name": "主路由", "addresses": ["192.0.2.1"]},
            "proxy": {"id": "proxy", "name": "旁路由", "addresses": ["192.0.2.60"]},
            "dev-bad": {
                "id": "dev-bad",
                "name": "网关与DNS错配终端",
                "gateway": "192.0.2.1",
                "dns": "192.0.2.1",
            },
            "dev-ok": {
                "id": "dev-ok",
                "name": "正常匹配终端",
                "gateway": "192.0.2.60",
                "dns": "192.0.2.60",
            },
        }
        # 同一设备上多条默认类别错配关系：必须全部检出（无提前 break）
        r_gw1 = self._rel("nr-bad-gw1", "dev-bad", purpose="默认外网", targetCategory="internet", mode="gateway_mint", nextHopDeviceId="proxy", upstreamDeviceId="rtr", source="合成网关观测-1")
        r_gw2 = self._rel("nr-bad-gw2", "dev-bad", purpose="默认出口备录", targetCategory="default", mode="gateway_mint", nextHopDeviceId="proxy", upstreamDeviceId="rtr", source="合成网关观测-2")
        r_dns1 = self._rel("nr-bad-dns1", "dev-bad", purpose="默认 DNS", targetCategory="dns", mode="dns_only", nextHopDeviceId="proxy", upstreamDeviceId=None, source="合成DNS观测-1")
        r_dns2 = self._rel("nr-bad-dns2", "dev-bad", purpose="通用 DNS", targetCategory="default", mode="dns_only", nextHopDeviceId="proxy", upstreamDeviceId=None, source="合成DNS观测-2")
        r_ok = self._rel("nr-ok-gw", "dev-ok", purpose="默认外网", targetCategory="internet", mode="gateway_mint", nextHopDeviceId="proxy", upstreamDeviceId="rtr", source="合成正常观测")

        bad_conflicts = self.detect_conflicts(devices["dev-bad"], [r_gw1, r_gw2, r_dns1, r_dns2], devices)
        self.assertEqual(
            {(c["type"], c["relationId"]) for c in bad_conflicts},
            {
                ("gateway_field_mismatch", "nr-bad-gw1"),
                ("gateway_field_mismatch", "nr-bad-gw2"),
                ("dns_field_mismatch", "nr-bad-dns1"),
                ("dns_field_mismatch", "nr-bad-dns2"),
            },
        )
        self.assertEqual(self.detect_conflicts(devices["dev-ok"], [r_ok], devices), [])

        bad_conflict_ids = {c["relationId"] for c in bad_conflicts}
        all_rels = [r_gw1, r_gw2, r_dns1, r_dns2, r_ok]
        all_paths = [
            self.reconstruct(r, devices, [], has_conflict=(r["id"] in bad_conflict_ids), now_dt=self.now)
            for r in all_rels
        ]
        p_gw1 = next(p for p in all_paths if p["relationId"] == "nr-bad-gw1")
        self.assertEqual(p_gw1["status"], "conflict")
        self.assertFalse(p_gw1["provesProxyTraffic"])
        self.assertFalse(p_gw1["provesProxySegment"])
        self.assertEqual(p_gw1["source"], "合成网关观测-1")
        self.assertEqual(p_gw1["observedAt"], self.fresh_iso)

        summary = self.build_summary(list(devices.values()), all_rels, all_paths)
        self.assertEqual(summary["buckets"]["observed_proxy"], ["dev-ok"])
        self.assertEqual(summary["buckets"]["configured_proxy"], ["dev-bad"])
        self.assertEqual(summary["counts"]["conflictDeviceCount"], 1)
        self.assertEqual(summary["counts"]["observedProxyTrafficCount"], 1)
        self.assertEqual(summary["counts"]["configuredOnlyProxyTrafficCount"], 1)

    def test_in_process_dispatcher_gateway_dns_mismatch_and_scoped_purpose_consistency(self):
        from lan.api import APIDispatcher
        from lan.auth import RuntimeConfig

        now_iso = datetime.now(UTC).isoformat(timespec="seconds")
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as td:
            cfg = RuntimeConfig(demo=False, data_dir=Path(td) / "data", admin_token=TEST_TOKEN)
            dispatcher = APIDispatcher(cfg)
            auth_hdr = {"authorization": f"Bearer {TEST_TOKEN}"}

            def call(method, path, body=None, query=""):
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
                hdrs = dict(auth_hdr)
                if body is not None:
                    hdrs["content-type"] = "application/json"
                return dispatcher.handle(method=method, raw_path=path, query=query, headers=hdrs, body=raw)

            for dev in (
                {"id": "dev-rtr", "name": "主路由", "group": "网络设备", "addresses": ["192.0.2.1"]},
                {"id": "dev-mint", "name": "旁路由", "group": "服务主机", "addresses": ["192.0.2.60", "fd00::60"]},
                {"id": "dev-mismatch", "name": "错配终端", "group": "个人终端", "gateway": "192.0.2.1", "dns": "192.0.2.1"},
                {"id": "dev-canon", "name": "双栈终端", "group": "个人终端", "gateway": "FD00:0000:0:0::60/64", "dns": "192.0.2.60, fd00::60"},
                {"id": "dev-scoped", "name": "分用途终端", "group": "个人终端", "gateway": "192.0.2.1"},
            ):
                status, _, _ = call("POST", "/api/devices", dev)
                self.assertEqual(status, 201)

            for did, rid, purpose, cat, mode in (
                ("dev-mismatch", "nr-mm-gw", "默认外网", "internet", "gateway_mint"),
                ("dev-canon", "nr-cn-gw", "默认外网", "internet", "gateway_mint"),
                ("dev-scoped", "nr-sc-app", "容器下载", "app", "gateway_mint"),
            ):
                st, _, _ = call("POST", f"/api/devices/{did}/network-relations", {
                    "revision": 1, "id": rid, "purpose": purpose, "targetCategory": cat,
                    "mode": mode, "nextHopDeviceId": "dev-mint", "upstreamDeviceId": "dev-rtr",
                    "configuredState": "configured", "observedState": "observed", "evidence": "observed",
                    "confirmation": "confirmed", "source": "合成观测", "at": now_iso, "observedAt": now_iso,
                })
                self.assertEqual(st, 201)

            so, ov, _ = call("GET", "/api/overview")
            self.assertEqual(so, 200)
            self.assertEqual(set(ov["networkSummary"]["buckets"]["observed_proxy"]), {"dev-canon", "dev-scoped"})
            self.assertEqual(ov["networkSummary"]["buckets"]["configured_proxy"], ["dev-mismatch"])
            self.assertEqual(ov["networkSummary"]["counts"]["conflictDeviceCount"], 1)

            ov_mm = next(p for p in ov["networkPaths"] if p["relationId"] == "nr-mm-gw")
            self.assertEqual(ov_mm["status"], "conflict")
            self.assertFalse(ov_mm["provesProxyTraffic"])

            sd_mm, det_mm, _ = call("GET", "/api/devices/dev-mismatch/network-relations")
            self.assertEqual(sd_mm, 200)
            self.assertEqual([c["type"] for c in det_mm["conflicts"]], ["gateway_field_mismatch"])
            self.assertEqual(det_mm["paths"][0]["status"], "conflict")

            sd_cn, det_cn, _ = call("GET", "/api/devices/dev-canon/network-relations")
            self.assertEqual(sd_cn, 200)
            self.assertEqual(det_cn["conflicts"], [])
            self.assertTrue(det_cn["paths"][0]["provesProxyTraffic"])

            sd_sc, det_sc, _ = call("GET", "/api/devices/dev-scoped/network-relations")
            self.assertEqual(sd_sc, 200)
            self.assertEqual(det_sc["conflicts"], [])
            self.assertTrue(det_sc["paths"][0]["provesProxyTraffic"])
