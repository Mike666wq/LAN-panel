"""第一层动态在线终端发现端到端测试（仅回环、合成数据与项目内临时目录，零真实网络访问）。"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from lan import discovery_collector
from lan.discovery import build_snapshot, normalize_mac, parse_ip_neigh_output
from lan.server import Server

TOKEN = "test-layer1-admin-token-0123456789"


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


@contextmanager
def serving(*, demo=False, data_dir=None, admin_token=None, discovery_dir=None, discovery_interval=0):
    with Server(
        0,
        demo=demo,
        data_dir=data_dir,
        admin_token=admin_token,
        discovery_dir=discovery_dir,
        discovery_interval=discovery_interval,
    ) as server:
        t = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        t.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            t.join()


class DiscoveryTests(unittest.TestCase):
    def req(self, address, method, path, *, body=None, token=TOKEN, expected_status=None, headers=None):
        conn = HTTPConnection(*address, timeout=5)
        try:
            hdrs = dict(headers or {})
            if token is not None:
                hdrs["Authorization"] = f"Bearer {token}"
            raw = b""
            if body is not None:
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=raw if body is not None else None, headers=hdrs)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            if expected_status is not None:
                self.assertEqual(resp.status, expected_status, f"{method} {path}: {data}")
            return resp.status, data
        finally:
            conn.close()

    def _authorize_eth0(self, addr, source="mint-neigh-eth0", ttl=900):
        _, res = self.req(addr, "PUT", f"/api/discovery/sources/{source}", expected_status=200, body={
            "sourceKind": "host_neighbor",
            "enabled": True,
            "allowedInterfaces": ["eth0"],
            "ttlSeconds": ttl,
            "completeness": "partial",
        })
        return res["source"]

    def test_scenario1_full_lifecycle_empty_online_confirm_ip_change_offline_stale_return(self):
        """①空→未知上线→补身份→换地址→失联/过期→再上线，稳定身份与位置保留。"""
        base = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=60)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            data_dir = Path(tmp) / "data"
            with serving(data_dir=data_dir, admin_token=TOKEN) as addr:
                # 0) 初始为空
                _, ov = self.req(addr, "GET", "/api/overview", expected_status=200)
                self.assertEqual(ov["devices"], [])
                self.assertEqual(ov["discoverySummary"]["configured"], False)

                # 未授权来源被拒 403
                snap0 = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(base),
                    observations=[{"ip": "192.0.2.10", "mac": "02:11:22:33:44:01", "state": "REACHABLE"}],
                )
                _, err = self.req(addr, "POST", "/api/discovery/snapshots", body=snap0, expected_status=403)
                self.assertEqual(err["code"], "source_not_authorized")

                # 显式授权单一接口 eth0
                self._authorize_eth0(addr, ttl=120)

                # 1) 未知终端上线（无需 SSH、中性模型、未分配区、系统未知、服务未采集、待确认）
                _, r1 = self.req(addr, "POST", "/api/discovery/snapshots", body=snap0, expected_status=200)
                self.assertEqual(r1["status"], "applied")
                self.assertEqual(len(r1["createdDeviceIds"]), 1)
                dev_id = r1["createdDeviceIds"][0]

                _, det = self.req(addr, "GET", f"/api/devices/{dev_id}", expected_status=200)
                dev = det["device"]
                self.assertEqual(dev["state"], "online")
                self.assertEqual(dev["photo"], "unknown")
                self.assertIsNone(dev["room"])
                self.assertEqual(dev["placement"], {"zone": None, "slot": None})
                self.assertEqual(dev["os"]["confidence"], "unknown")
                self.assertFalse(dev["servicesCollected"])
                self.assertEqual(dev["discovery"]["confirmation"], "pending")
                self.assertEqual(dev["discovery"]["presence"], "online")
                self.assertEqual(dev["discovery"]["source"], "mint-neigh-eth0")
                self.assertIn("eth0", dev["discovery"]["visibilityScope"])

                # 2) 补身份、指定房间/摆位/型号
                _, conf = self.req(addr, "POST", f"/api/devices/{dev_id}/confirm", expected_status=200, body={
                    "revision": dev["revision"],
                    "name": "书房测试终端",
                    "room": "书房",
                    "placement": {"zone": "study", "slot": "desk-center"},
                    "model": "Synthetic Box",
                })
                dev = conf["device"]
                self.assertEqual(dev["discovery"]["confirmation"], "confirmed")
                self.assertEqual(dev["room"], "书房")
                self.assertEqual(dev["placement"], {"zone": "study", "slot": "desk-center"})

                # 3) 换地址（同一 MAC -> 同一 device.id，不重复，保留房间/位置）
                t2 = base + timedelta(seconds=15)
                snap_ip_change = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(t2),
                    observations=[{"ip": "192.0.2.25", "mac": "02:11:22:33:44:01", "state": "REACHABLE"}],
                )
                _, r2 = self.req(addr, "POST", "/api/discovery/snapshots", body=snap_ip_change, expected_status=200)
                self.assertEqual(r2["createdDeviceIds"], [])
                self.assertEqual(r2["updatedDeviceIds"], [dev_id])
                _, ov = self.req(addr, "GET", "/api/overview", expected_status=200)
                self.assertEqual(len(ov["devices"]), 1)
                self.assertEqual(ov["devices"][0]["addresses"], ["192.0.2.25"])
                self.assertEqual(ov["devices"][0]["room"], "书房")
                hist = self.req(addr, "GET", f"/api/devices/{dev_id}/history", expected_status=200)[1]["history"]
                self.assertTrue(any("192.0.2.10" in h["text"] and "192.0.2.25" in h["text"] for h in hist))

                # 4) 缺失观测不是离线证据
                t3 = base + timedelta(seconds=30)
                snap_missing = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(t3),
                    observations=[],
                )
                self.req(addr, "POST", "/api/discovery/snapshots", body=snap_missing, expected_status=200)
                _, det = self.req(addr, "GET", f"/api/devices/{dev_id}", expected_status=200)
                self.assertEqual(det["device"]["state"], "online")
                self.assertTrue(det["device"]["discovery"]["missingFromLatest"])
                self.assertEqual(det["device"]["placement"], {"zone": "study", "slot": "desk-center"})

                # 5) 明确失联（FAILED）保留最后位置与记录
                t4 = base + timedelta(seconds=40)
                snap_failed = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(t4),
                    observations=[{"ip": "192.0.2.25", "mac": "02:11:22:33:44:01", "state": "FAILED"}],
                )
                self.req(addr, "POST", "/api/discovery/snapshots", body=snap_failed, expected_status=200)
                _, det = self.req(addr, "GET", f"/api/devices/{dev_id}", expected_status=200)
                self.assertEqual(det["device"]["state"], "offline")
                self.assertEqual(det["device"]["discovery"]["presence"], "offline")
                self.assertEqual(det["device"]["room"], "书房")
                self.assertIsNotNone(det["device"]["discovery"]["lastActiveAt"])

                # 6) 再上线：恢复同一模型/身份/位置
                t5 = base + timedelta(seconds=55)
                snap_return = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(t5),
                    observations=[{"ip": "192.0.2.25", "mac": "02:11:22:33:44:01", "state": "REACHABLE"}],
                )
                self.req(addr, "POST", "/api/discovery/snapshots", body=snap_return, expected_status=200)
                _, det = self.req(addr, "GET", f"/api/devices/{dev_id}", expected_status=200)
                self.assertEqual(det["device"]["id"], dev_id)
                self.assertEqual(det["device"]["state"], "online")
                self.assertEqual(det["device"]["model"], "Synthetic Box")
                self.assertEqual(det["device"]["placement"], {"zone": "study", "slot": "desk-center"})

    def test_scenario2_ip_reuse_and_intra_snapshot_collision(self):
        """②另一个设备复用旧 IP 时无错误关联；同快照碰撞转入待确认。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            with serving(data_dir=Path(tmp) / "data", admin_token=TOKEN) as addr:
                self._authorize_eth0(addr)
                # 先让已有主机 A 持有 192.0.2.50 并带有 OS + 服务 + 房间
                _, created = self.req(addr, "POST", "/api/devices", expected_status=201, body={
                    "id": "dev-host-a",
                    "name": "主机 A",
                    "group": "服务主机",
                    "room": "书房",
                    "addresses": ["192.0.2.50"],
                    "os": {"id": "debian", "name": "Debian", "version": "12", "confidence": "confirmed"},
                    "services": [{"id": "svc-a-web", "name": "Web", "state": "running"}],
                })
                self.assertEqual(created["device"]["id"], "dev-host-a")

                # 新 MAC B 复用 192.0.2.50：绝不覆盖主机 A，进入待确认队列
                snap = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now - timedelta(seconds=10)),
                    observations=[{"ip": "192.0.2.50", "mac": "02:aa:bb:cc:dd:ee", "state": "REACHABLE"}],
                )
                _, r = self.req(addr, "POST", "/api/discovery/snapshots", body=snap, expected_status=200)
                self.assertEqual(r["createdDeviceIds"], [])
                self.assertEqual(len(r["pendingIds"]), 1)

                # 主机 A 完全未受影响
                _, det_a = self.req(addr, "GET", "/api/devices/dev-host-a", expected_status=200)
                self.assertEqual(det_a["device"]["os"]["version"], "12")
                self.assertEqual(len(det_a["device"]["services"]), 1)
                self.assertEqual(det_a["device"]["room"], "书房")

                # 待确认项明确标明 IP 复用与涉及设备
                _, pend = self.req(addr, "GET", "/api/discovery/pending?status=open", expected_status=200)
                self.assertEqual(len(pend["pending"]), 1)
                self.assertIn(pend["pending"][0]["reason"], ("ip_reuse", "randomized_conflict"))
                self.assertEqual(pend["pending"][0]["conflictDeviceIds"], ["dev-host-a"])

                # 同快照内两个不同 MAC 声明同一个新 IP 192.0.2.99：两者均进入待确认
                snap_col = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now),
                    observations=[
                        {"ip": "192.0.2.99", "mac": "00:11:22:33:44:55", "state": "REACHABLE"},
                        {"ip": "192.0.2.99", "mac": "00:11:22:33:44:66", "state": "REACHABLE"},
                    ],
                )
                _, rcol = self.req(addr, "POST", "/api/discovery/snapshots", body=snap_col, expected_status=200)
                self.assertEqual(rcol["createdDeviceIds"], [])
                self.assertEqual(len(rcol["pendingIds"]), 2)

    def test_scenario3_missing_source_old_snapshot_time_anomaly_cached_and_lease(self):
        """③来源丢失/旧快照/未来时间异常/重复快照/过期快照/仅缓存与租约不伪装在线。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            with serving(data_dir=Path(tmp) / "data", admin_token=TOKEN) as addr:
                self._authorize_eth0(addr, ttl=120)

                # 未授权接口 wlan99 被拒 403
                bad_iface = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="wlan99",
                    collected_at=_iso(now),
                    observations=[],
                )
                _, err = self.req(addr, "POST", "/api/discovery/snapshots", body=bad_iface, expected_status=403)
                self.assertEqual(err["code"], "interface_not_authorized")

                # 禁止命令字段被拒 422
                bad_cmd = {
                    "schemaVersion": 1,
                    "source": "mint-neigh-eth0",
                    "sourceKind": "host_neighbor",
                    "interface": "eth0",
                    "collectedAt": _iso(now),
                    "observations": [],
                    "command": "ip neigh",
                }
                self.req(addr, "POST", "/api/discovery/snapshots", body=bad_cmd, expected_status=422)

                # 未来时间异常：拒绝应用且不污染设备
                future_snap = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now + timedelta(hours=2)),
                    observations=[{"ip": "192.0.2.77", "mac": "00:22:33:44:55:66", "state": "REACHABLE"}],
                )
                _, rf = self.req(addr, "POST", "/api/discovery/snapshots", body=future_snap, expected_status=200)
                self.assertEqual(rf["status"], "time_anomaly")
                self.assertFalse(rf["applied"])

                # 到达即过期：绝不创建在线设备
                expired_snap = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now - timedelta(minutes=30)),
                    observations=[{"ip": "192.0.2.78", "mac": "00:22:33:44:55:67", "state": "REACHABLE"}],
                )
                _, rexp = self.req(addr, "POST", "/api/discovery/snapshots", body=expired_snap, expected_status=200)
                self.assertEqual(rexp["status"], "expired_snapshot")
                self.assertFalse(rexp["applied"])

                # 仅 STALE 缓存与 DHCP 租约：绝不计入在线数，进入待确认
                fresh_snap = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now - timedelta(seconds=5)),
                    observations=[
                        {"ip": "192.0.2.80", "mac": "00:22:33:44:55:80", "state": "STALE"},
                        {"ip": "192.0.2.81", "mac": "00:22:33:44:55:81", "state": "LEASE_ONLY"},
                        {"ip": "192.0.2.82", "mac": "00:22:33:44:55:82", "state": "REACHABLE"},
                    ],
                )
                _, rfresh = self.req(addr, "POST", "/api/discovery/snapshots", body=fresh_snap, expected_status=200)
                self.assertEqual(rfresh["status"], "applied")
                self.assertEqual(len(rfresh["createdDeviceIds"]), 1)  # 仅 REACHABLE 那台
                self.assertEqual(len(rfresh["pendingIds"]), 2)        # STALE + LEASE_ONLY

                _, status = self.req(addr, "GET", "/api/discovery/status", expected_status=200)
                self.assertEqual(status["counts"]["online"], 1)

                # 完全重复快照幂等去重
                _, rdup = self.req(addr, "POST", "/api/discovery/snapshots", body=fresh_snap, expected_status=200)
                self.assertEqual(rdup["status"], "duplicate")
                self.assertFalse(rdup["applied"])

                # 乱序旧快照被忽略
                older_snap = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now - timedelta(seconds=20)),
                    observations=[],
                )
                _, rold = self.req(addr, "POST", "/api/discovery/snapshots", body=older_snap, expected_status=200)
                self.assertEqual(rold["status"], "stale_ignored")
                self.assertFalse(rold["applied"])

                # 撤销采集源后设备记录仍保留
                self.req(addr, "DELETE", "/api/discovery/sources/mint-neigh-eth0", expected_status=200)
                _, ov = self.req(addr, "GET", "/api/overview", expected_status=200)
                self.assertEqual(len(ov["devices"]), 1)

    def test_ttl_expiration_projects_stale_not_offline(self):
        """已在线设备超过 TTL 后投影为观测过期（state=unknown, stale=True），绝不伪装在线或误报 offline。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            data_dir = Path(tmp) / "data"
            with serving(data_dir=data_dir, admin_token=TOKEN) as addr:
                self._authorize_eth0(addr, ttl=60)
                snap = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now - timedelta(seconds=10)),
                    ttl_seconds=60,
                    observations=[{"ip": "192.0.2.44", "mac": "00:33:44:55:66:44", "state": "REACHABLE"}],
                )
                _, res = self.req(addr, "POST", "/api/discovery/snapshots", body=snap, expected_status=200)
                dev_id = res["createdDeviceIds"][0]

                # 模拟时间推移超过 TTL（仅改测试库内时间戳）
                import sqlite3
                old_ts = _iso(now - timedelta(seconds=180))
                conn = sqlite3.connect(str(data_dir / "lan.db"))
                conn.execute("UPDATE device_discovery SET last_seen_at=?, last_active_at=? WHERE device_id=?", (old_ts, old_ts, dev_id))
                conn.execute("UPDATE devices SET seen_at=? WHERE id=?", (old_ts, dev_id))
                conn.commit()
                conn.close()

                _, ov = self.req(addr, "GET", "/api/overview", expected_status=200)
                dev = ov["devices"][0]
                self.assertEqual(dev["state"], "unknown")
                self.assertTrue(dev["stale"])
                self.assertEqual(dev["discovery"]["presence"], "stale")
                self.assertEqual(dev["discovery"]["lastState"], "online")
                self.assertEqual(ov["discoverySummary"]["counts"]["online"], 0)
                self.assertEqual(ov["discoverySummary"]["counts"]["stale"], 1)

    def test_delay_probe_incomplete_and_ordering_truthfulness(self):
        """DELAY/PROBE 不得标在线，INCOMPLETE 不得标明确离线；旧 REACHABLE 不能复活已失联设备，旧 FAILED 不能踢掉已上线设备。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            with serving(data_dir=Path(tmp) / "data", admin_token=TOKEN) as addr:
                self._authorize_eth0(addr, ttl=300)

                # 1) DELAY / PROBE / INCOMPLETE 原始输出均归为 unknown，且不能通过伪造 evidenceClass 绕过
                text = (
                    "192.0.2.31 dev eth0 lladdr 00:44:55:66:77:31 DELAY\n"
                    "192.0.2.32 dev eth0 lladdr 00:44:55:66:77:32 PROBE\n"
                    "192.0.2.33 dev eth0 lladdr 00:44:55:66:77:33 INCOMPLETE\n"
                )
                parsed = parse_ip_neigh_output(text, interface="eth0")
                self.assertEqual([o["evidenceClass"] for o in parsed], ["unknown", "unknown", "unknown"])

                snap_ambig = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now - timedelta(seconds=90)),
                    observations=[
                        {"ip": "192.0.2.31", "mac": "00:44:55:66:77:31", "state": "DELAY", "evidenceClass": "active"},
                        {"ip": "192.0.2.32", "mac": "00:44:55:66:77:32", "state": "PROBE", "evidenceClass": "active"},
                        {"ip": "192.0.2.33", "mac": "00:44:55:66:77:33", "state": "INCOMPLETE", "evidenceClass": "unreachable"},
                    ],
                )
                _, r_ambig = self.req(addr, "POST", "/api/discovery/snapshots", body=snap_ambig, expected_status=200)
                self.assertEqual(r_ambig["createdDeviceIds"], [])
                self.assertTrue(len(r_ambig["warnings"]) >= 3)

                # 2) 多状态数组优先级：只有 REACHABLE 为 active，FAILED 为 unreachable，DELAY/PROBE/INCOMPLETE 为 unknown
                j_parsed = parse_ip_neigh_output(json.dumps([
                    {"dst": "192.0.2.34", "dev": "eth0", "lladdr": "00:44:55:66:77:34", "state": ["DELAY", "STALE"]},
                    {"dst": "192.0.2.35", "dev": "eth0", "lladdr": "00:44:55:66:77:35", "state": ["PROBE", "REACHABLE"]},
                ]), interface="eth0")
                self.assertEqual(j_parsed[0]["state"], "DELAY")
                self.assertEqual(j_parsed[0]["evidenceClass"], "unknown")
                self.assertEqual(j_parsed[1]["state"], "REACHABLE")
                self.assertEqual(j_parsed[1]["evidenceClass"], "active")

                # 3) 先 REACHABLE(t0) 上线 -> 再 INCOMPLETE(t1) 不得变 offline -> 再 FAILED(t2) 明确失联
                t0 = now - timedelta(seconds=60)
                t1 = now - timedelta(seconds=40)
                t2 = now - timedelta(seconds=20)
                _, r0 = self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(t0),
                    observations=[{"ip": "192.0.2.36", "mac": "00:44:55:66:77:36", "state": "REACHABLE"}],
                ))
                dev_id = r0["createdDeviceIds"][0]

                self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(t1),
                    observations=[{"ip": "192.0.2.36", "mac": "00:44:55:66:77:36", "state": "INCOMPLETE"}],
                ))
                _, det = self.req(addr, "GET", f"/api/devices/{dev_id}", expected_status=200)
                self.assertNotEqual(det["device"]["state"], "offline")

                self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(t2),
                    observations=[{"ip": "192.0.2.36", "mac": "00:44:55:66:77:36", "state": "FAILED"}],
                ))
                _, det = self.req(addr, "GET", f"/api/devices/{dev_id}", expected_status=200)
                self.assertEqual(det["device"]["state"], "offline")
                self.assertEqual(det["device"]["discovery"]["lastActiveAt"], _iso(t0))

                # 4) 即使后续快照 collectedAt 更新，但单条 REACHABLE 仍携旧 seenAt=t0 -> 不得复活已失联设备！
                t3 = now - timedelta(seconds=5)
                _, r_rev = self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(t3),
                    observations=[{"ip": "192.0.2.36", "mac": "00:44:55:66:77:36", "state": "REACHABLE", "seenAt": _iso(t0)}],
                ))
                _, det = self.req(addr, "GET", f"/api/devices/{dev_id}", expected_status=200)
                self.assertEqual(det["device"]["state"], "offline")
                self.assertEqual(det["device"]["discovery"]["lastActiveAt"], _iso(t0))

    def test_router_clients_timestamps_and_static_file_reread_do_not_refresh(self):
        """路由器客户端原始时间/无时间/过期/STALE/租约/空/掉线，及重复读取静态文件不刷新在线状态。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            # 1) 无顶层时间也无单条时间的静态路由器导出文件
            no_ts_file = root / "router_no_ts.json"
            no_ts_file.write_text(json.dumps({
                "clients": [
                    {"ip": "192.0.2.91", "mac": "00:55:66:77:88:91", "online": True},
                ]
            }), encoding="utf-8")
            snap_no_ts_out = root / "disc" / "router-no-ts.json"
            rc = discovery_collector.main([
                "--source", "router-main", "--source-kind", "router_clients",
                "--router-clients-file", str(no_ts_file),
                "--out", str(snap_no_ts_out),
            ])
            self.assertEqual(rc, 0)
            snap_no_ts = json.loads(snap_no_ts_out.read_text(encoding="utf-8"))
            self.assertFalse(snap_no_ts["sourceTimestampPresent"])

            # 2) 带真实导出时间 + 混合（新鲜在线、已过期在线、STALE、LEASE_ONLY、实际掉线）
            mixed_file = root / "router_mixed.json"
            mixed_file.write_text(json.dumps({
                "generatedAt": _iso(now - timedelta(seconds=5)),
                "clients": [
                    {"ip": "192.0.2.92", "mac": "00:55:66:77:88:92", "state": "ONLINE", "seenAt": _iso(now - timedelta(seconds=5))},
                    {"ip": "192.0.2.93", "mac": "00:55:66:77:88:93", "state": "ONLINE", "seenAt": _iso(now - timedelta(minutes=30))},
                    {"ip": "192.0.2.94", "mac": "00:55:66:77:88:94", "state": "STALE"},
                    {"ip": "192.0.2.95", "mac": "00:55:66:77:88:95", "state": "LEASE_ONLY"},
                    {"ip": "192.0.2.96", "mac": "00:55:66:77:88:96", "state": "OFFLINE", "seenAt": _iso(now - timedelta(seconds=5))},
                ],
            }), encoding="utf-8")
            snap_mixed_1 = root / "disc" / "router-mixed-1.json"
            snap_mixed_2 = root / "disc" / "router-mixed-2.json"
            for out_p in (snap_mixed_1, snap_mixed_2):
                self.assertEqual(discovery_collector.main([
                    "--source", "router-main", "--source-kind", "router_clients",
                    "--router-clients-file", str(mixed_file),
                    "--ttl-seconds", "120",
                    "--out", str(out_p),
                ]), 0)
            p1 = json.loads(snap_mixed_1.read_text(encoding="utf-8"))
            p2 = json.loads(snap_mixed_2.read_text(encoding="utf-8"))
            self.assertEqual(p1["collectedAt"], p2["collectedAt"])  # 锚定原始导出时间，不随重读变成 now

            # 3) 静态 --neigh-file 重复读取锚定文件 mtime，不生成新时间戳
            nf = root / "static_neigh.json"
            nf.write_text(json.dumps([
                {"dst": "192.0.2.97", "dev": "eth0", "lladdr": "00:55:66:77:88:97", "state": ["REACHABLE"]}
            ]), encoding="utf-8")
            nf_out1 = root / "nf1.json"
            nf_out2 = root / "nf2.json"
            for op in (nf_out1, nf_out2):
                self.assertEqual(discovery_collector.main([
                    "--source", "mint-neigh-eth0", "--source-kind", "host_neighbor", "--interface", "eth0",
                    "--neigh-file", str(nf), "--out", str(op),
                ]), 0)
            self.assertEqual(
                json.loads(nf_out1.read_text(encoding="utf-8"))["collectedAt"],
                json.loads(nf_out2.read_text(encoding="utf-8"))["collectedAt"],
            )

            with serving(data_dir=root / "data", admin_token=TOKEN) as addr:
                self.req(addr, "PUT", "/api/discovery/sources/router-main", expected_status=200, body={
                    "sourceKind": "router_clients",
                    "enabled": True,
                    "ttlSeconds": 120,
                    "completeness": "partial",
                })
                # 无时间文件导入：不创建在线设备
                _, r_nt = self.req(addr, "POST", "/api/discovery/snapshots", body=snap_no_ts, expected_status=200)
                self.assertEqual(r_nt["createdDeviceIds"], [])

                # 混合路由器文件：仅 92（新鲜 ONLINE）上线；93（过期 ONLINE）、94（STALE）、95（LEASE_ONLY）绝不计在线
                _, r_mix = self.req(addr, "POST", "/api/discovery/snapshots", body=p1, expected_status=200)
                self.assertEqual(len(r_mix["createdDeviceIds"]), 1)
                dev92_id = r_mix["createdDeviceIds"][0]
                _, st = self.req(addr, "GET", "/api/discovery/status", expected_status=200)
                self.assertEqual(st["counts"]["online"], 1)

                # 再次读取同一个文件快照：返回 duplicate，不刷新
                _, r_dup = self.req(addr, "POST", "/api/discovery/snapshots", body=p2, expected_status=200)
                self.assertEqual(r_dup["status"], "duplicate")

                # 路由器上报空 clients: []：缺失不是离线证据，92 仍保留
                _, r_empty = self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="router-main", source_kind="router_clients", interface=None,
                    collected_at=_iso(now - timedelta(seconds=2)),
                    observations=[],
                ))
                self.assertEqual(r_empty["status"], "applied")
                _, det92 = self.req(addr, "GET", f"/api/devices/{dev92_id}", expected_status=200)
                self.assertEqual(det92["device"]["state"], "online")
                self.assertTrue(det92["device"]["discovery"]["missingFromLatest"])

                # 路由器上报 92 实际掉线 OFFLINE -> 明确标记 offline
                self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="router-main", source_kind="router_clients", interface=None,
                    collected_at=_iso(now),
                    observations=[{"ip": "192.0.2.92", "mac": "00:55:66:77:88:92", "state": "OFFLINE"}],
                ))
                _, det92 = self.req(addr, "GET", f"/api/devices/{dev92_id}", expected_status=200)
                self.assertEqual(det92["device"]["state"], "offline")

    def test_scenario5_link_preserves_os_services_and_room(self):
        """⑤一台有服务/系统/房间，其余未知；关联后原服务、系统与房间完好保留。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            with serving(data_dir=Path(tmp) / "data", admin_token=TOKEN) as addr:
                self._authorize_eth0(addr)
                # 已有设备（含 Linux OS、服务与房间）
                _, existing = self.req(addr, "POST", "/api/devices", expected_status=201, body={
                    "id": "dev-mint-srv",
                    "name": "mint 主机",
                    "group": "服务主机",
                    "room": "书房",
                    "placement": {"zone": "study", "slot": "desk-back-left"},
                    "os": {"id": "debian", "name": "Debian GNU/Linux", "version": "12", "confidence": "confirmed"},
                    "servicesCollected": True,
                    "services": [{"id": "svc-dns", "name": "dnsmasq", "state": "running"}],
                })
                # 发现两台未知在线终端（无 IP 碰撞）
                snap = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now - timedelta(seconds=5)),
                    observations=[
                        {"ip": "192.0.2.60", "mac": "00:aa:00:00:00:60", "state": "REACHABLE"},
                        {"ip": "192.0.2.61", "mac": "00:aa:00:00:00:61", "state": "REACHABLE"},
                    ],
                )
                _, res = self.req(addr, "POST", "/api/discovery/snapshots", body=snap, expected_status=200)
                self.assertEqual(len(res["createdDeviceIds"]), 2)
                cand_id = None
                for did in res["createdDeviceIds"]:
                    d = self.req(addr, "GET", f"/api/devices/{did}", expected_status=200)[1]["device"]
                    if "192.0.2.60" in d["addresses"]:
                        cand_id = did
                self.assertIsNotNone(cand_id)

                # 将发现终端关联到已有 dev-mint-srv
                _, linked = self.req(addr, "POST", f"/api/devices/{cand_id}/link", expected_status=200, body={
                    "targetDeviceId": "dev-mint-srv",
                    "targetRevision": existing["device"]["revision"],
                })
                merged = linked["device"]
                self.assertEqual(merged["id"], "dev-mint-srv")
                self.assertEqual(merged["room"], "书房")
                self.assertEqual(merged["placement"], {"zone": "study", "slot": "desk-back-left"})
                self.assertEqual(merged["os"]["id"], "debian")
                self.assertEqual(merged["os"]["version"], "12")
                self.assertEqual([s["name"] for s in merged["services"]], ["dnsmasq"])
                self.assertIn("192.0.2.60", merged["addresses"])
                self.assertEqual(merged["discovery"]["presence"], "online")

                # 后续快照更新同一 MAC 时，服务/系统/房间仍完整保留
                snap2 = build_snapshot(
                    source="mint-neigh-eth0",
                    source_kind="host_neighbor",
                    interface="eth0",
                    collected_at=_iso(now),
                    observations=[
                        {"ip": "192.0.2.60", "mac": "00:aa:00:00:00:60", "state": "REACHABLE"},
                        {"ip": "192.0.2.61", "mac": "00:aa:00:00:00:61", "state": "REACHABLE"},
                    ],
                )
                self.req(addr, "POST", "/api/discovery/snapshots", body=snap2, expected_status=200)
                _, det = self.req(addr, "GET", "/api/devices/dev-mint-srv", expected_status=200)
                self.assertEqual(det["device"]["room"], "书房")
                self.assertEqual(det["device"]["os"]["version"], "12")
                self.assertEqual([s["name"] for s in det["device"]["services"]], ["dnsmasq"])

    def test_collector_offline_fixtures_and_dir_sync_idempotency(self):
        """离线 ip neigh JSON/文本、路由器客户端导出与目录只读同步防重。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            neigh_json = root / "ip_neigh.json"
            neigh_json.write_text(json.dumps([
                {"dst": "192.0.2.11", "dev": "eth0", "lladdr": "00:11:22:33:44:11", "state": ["REACHABLE"]},
                {"dst": "192.0.2.12", "dev": "eth0", "lladdr": "00:11:22:33:44:12", "state": ["STALE"]},
                {"dst": "192.0.2.13", "dev": "eth9", "lladdr": "00:11:22:33:44:13", "state": ["REACHABLE"]},  # 其他接口，应被过滤
            ]), encoding="utf-8")
            text_sample = "192.0.2.14 dev eth0 lladdr 02:11:22:33:44:14 DELAY\n192.0.2.15 dev eth0 INCOMPLETE\n"
            parsed_text = parse_ip_neigh_output(text_sample, interface="eth0")
            self.assertEqual(parsed_text[0]["evidenceClass"], "unknown")
            self.assertEqual(parsed_text[1]["evidenceClass"], "unknown")

            mac, is_rand = normalize_mac("02-11-22-33-44-14")
            self.assertEqual(mac, "02:11:22:33:44:14")
            self.assertTrue(is_rand)

            disc_dir = root / "discovery"
            out_file = disc_dir / "mint-neigh-eth0.json"
            rc = discovery_collector.main([
                "--source", "mint-neigh-eth0",
                "--source-kind", "host_neighbor",
                "--interface", "eth0",
                "--neigh-file", str(neigh_json),
                "--collected-at", _iso(now),
                "--out", str(out_file),
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.exists())

            with serving(data_dir=root / "data", admin_token=TOKEN, discovery_dir=disc_dir) as addr:
                self._authorize_eth0(addr)
                _, sync1 = self.req(addr, "POST", "/api/discovery/sync", expected_status=200)
                self.assertTrue(sync1["ok"])
                self.assertEqual(sync1["results"][0]["status"], "applied")
                self.assertEqual(len(sync1["results"][0]["createdDeviceIds"]), 1)  # eth9 过滤、STALE 不上线

                # 再次同步幂等防重
                _, sync2 = self.req(addr, "POST", "/api/discovery/sync", expected_status=200)
                self.assertEqual(sync2["results"][0]["status"], "duplicate")

    def test_ipv6_link_local_filtered_and_ula_preserved(self):
        """IPv6 链路本地 fe80::/10 应被过滤以免跨接口虚假冲突；ULA/全局 IPv6 保留。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            with serving(data_dir=Path(tmp) / "data", admin_token=TOKEN) as addr:
                self._authorize_eth0(addr)
                # 已有路由器持有 fe80::1（手工登记场景）
                self.req(addr, "POST", "/api/devices", expected_status=201, body={
                    "id": "dev-router-ll", "name": "路由器", "group": "网络设备", "addresses": ["fe80::1"],
                })
                # 仅含 fe80::1 与 ULA fd00::22 的活跃终端：fe80::1 被过滤，不会误判与路由器冲突！
                snap = build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(now - timedelta(seconds=5)),
                    observations=[
                        {"addresses": ["fe80::1", "fe80::abcd%eth0", "fd00::22"], "mac": "00:66:77:88:99:22", "state": "REACHABLE"},
                        {"addresses": ["fe80::99"], "state": "REACHABLE"},  # 无 MAC 且仅链路本地，应忽略
                    ],
                )
                _, res = self.req(addr, "POST", "/api/discovery/snapshots", body=snap, expected_status=200)
                self.assertEqual(len(res["createdDeviceIds"]), 1)
                self.assertEqual(res["pendingIds"], [])
                dev = self.req(addr, "GET", f"/api/devices/{res['createdDeviceIds'][0]}", expected_status=200)[1]["device"]
                self.assertEqual(dev["addresses"], ["fd00::22"])

    def test_pending_cannot_hijack_bound_identity_and_link_shows_evidence_immediately(self):
        """过期候选不能抢绑已有 MAC；关联至无 discovery 行的已有设备时立即展示第一层证据且不破坏服务/系统/手工状态。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            with serving(data_dir=Path(tmp) / "data", admin_token=TOKEN) as addr:
                self._authorize_eth0(addr)
                # 1) 目标已有设备 A（含 Debian 12、dnsmasq、书房、无 device_discovery）
                _, a = self.req(addr, "POST", "/api/devices", expected_status=201, body={
                    "id": "dev-a-reg", "name": "已有主机 A", "group": "服务主机",
                    "room": "书房", "placement": {"zone": "study", "slot": "desk-center"},
                    "addresses": ["192.0.2.150"],
                    "os": {"id": "debian", "name": "Debian", "version": "12", "confidence": "confirmed"},
                    "servicesCollected": True,
                    "services": [{"id": "svc-a-dns", "name": "dnsmasq", "state": "running"}],
                })
                # 2) 新 MAC 复用 A 的 IP 192.0.2.150 -> 生成待确认项
                self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(now - timedelta(seconds=10)),
                    observations=[{"ip": "192.0.2.150", "mac": "00:77:88:99:aa:01", "state": "REACHABLE", "hostname": "host-a-hint"}],
                ))
                pid = self.req(addr, "GET", "/api/discovery/pending?status=open", expected_status=200)[1]["pending"][0]["id"]

                # 3) 关联待确认项至 A -> 立即显示 device.discovery 且 OS/服务/房间/手工 state 完整保留
                _, linked = self.req(addr, "POST", f"/api/discovery/pending/{pid}/resolve", expected_status=200, body={
                    "action": "link", "targetDeviceId": "dev-a-reg", "targetRevision": a["device"]["revision"],
                })
                dev_a = linked["device"]
                self.assertEqual(dev_a["room"], "书房")
                self.assertEqual(dev_a["os"]["version"], "12")
                self.assertEqual([s["name"] for s in dev_a["services"]], ["dnsmasq"])
                self.assertEqual(dev_a["state"], "unknown")  # 保持原有手工状态，不篡改
                self.assertTrue(dev_a["discovery"]["tracked"])
                self.assertFalse(dev_a["discovery"]["managedState"])
                self.assertEqual(dev_a["discovery"]["confirmation"], "confirmed")
                self.assertEqual(dev_a["discovery"]["source"], "mint-neigh-eth0")
                self.assertEqual(dev_a["discovery"]["observedHostname"], "host-a-hint")

                # 4) 创建另一台设备 B，往 DB 注入一条重复引用同一 MAC 的陈旧 open 候选，尝试抢绑/新建必须返回 409！
                self.req(addr, "POST", "/api/devices", expected_status=201, body={"id": "dev-b-other", "name": "主机 B"})
                import sqlite3
                conn = sqlite3.connect(str(Path(tmp) / "data" / "lan.db"))
                conn.execute(
                    """INSERT INTO discovery_pending(
                        id, candidate_key, source, source_kind, interface, identity_key, identity_kind,
                        mac, is_randomized, addresses_json, evidence_class, raw_state, reason,
                        conflict_device_ids_json, status, first_seen_at, last_seen_at, seen_count, message, updated_at
                    ) VALUES ('pnd-stale-hijack', 'cand:stale-hijack', 'mint-neigh-eth0', 'host_neighbor', 'eth0',
                              'mac:00:77:88:99:aa:01', 'mac', '00:77:88:99:aa:01', 0, '["192.0.2.150"]',
                              'active', 'REACHABLE', 'ip_reuse', '["dev-a-reg"]', 'open', ?, ?, 1, 'stale', ?)""",
                    (_iso(now - timedelta(hours=2)), _iso(now - timedelta(hours=2)), _iso(now)),
                )
                conn.commit()
                conn.close()

                _, err_link = self.req(addr, "POST", "/api/discovery/pending/pnd-stale-hijack/resolve", expected_status=409, body={
                    "action": "link", "targetDeviceId": "dev-b-other",
                })
                self.assertEqual(err_link["code"], "identity_already_bound")
                _, err_new = self.req(addr, "POST", "/api/discovery/pending/pnd-stale-hijack/resolve", expected_status=409, body={
                    "action": "create_new", "name": "劫持测试",
                })
                self.assertEqual(err_new["code"], "identity_already_bound")

    def test_sync_dir_error_persistence_and_snapshot_retention(self):
        """后台目录同步错误持久化到 discovery_status.lastError（成功后清除）；旧快照审计行裁剪不影响去重与身份。"""
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            missing_dir = root / "no-such-disc"
            disc_dir = root / "disc"
            disc_dir.mkdir()
            with serving(data_dir=data_dir, admin_token=TOKEN, discovery_dir=missing_dir) as addr:
                self._authorize_eth0(addr)
                self.req(addr, "POST", "/api/discovery/sync", expected_status=200)
                st = self.req(addr, "GET", "/api/discovery/status", expected_status=200)[1]
                self.assertIn("不存在", st["lastError"])

            # 恢复有效目录并写入合法快照后，lastError 自动清除
            valid_snap = build_snapshot(
                source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                collected_at=_iso(now - timedelta(seconds=5)),
                observations=[{"ip": "192.0.2.180", "mac": "00:88:99:aa:bb:80", "state": "REACHABLE"}],
            )
            (disc_dir / "mint-neigh-eth0.json").write_text(json.dumps(valid_snap), encoding="utf-8")
            with serving(data_dir=data_dir, admin_token=TOKEN, discovery_dir=disc_dir) as addr:
                self.req(addr, "POST", "/api/discovery/sync", expected_status=200)
                st_ok = self.req(addr, "GET", "/api/discovery/status", expected_status=200)[1]
                self.assertIsNone(st_ok["lastError"])

                # 模拟 260 条 30 天前旧快照，验证自动裁剪保留最近 200 条 + 当前最新指纹，且身份/去重完好
                import sqlite3
                old_ts = _iso(now - timedelta(days=30))
                conn = sqlite3.connect(str(data_dir / "lan.db"))
                for i in range(260):
                    conn.execute(
                        """INSERT INTO discovery_snapshots(
                            id, source, fingerprint, source_kind, interface, visibility_scope,
                            completeness, collected_at, received_at, ttl_seconds, status, applied,
                            observation_count, summary, warnings_json, errors_json
                        ) VALUES (?, 'mint-neigh-eth0', ?, 'host_neighbor', 'eth0', 'scope',
                                  'partial', ?, ?, 900, 'applied', 1, 0, 'old', '[]', '[]')""",
                        (f"snp-old-{i:04d}", f"fp-old-{i:04d}", old_ts, old_ts),
                    )
                conn.commit()
                conn.close()

                newer_snap = build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(now),
                    observations=[{"ip": "192.0.2.180", "mac": "00:88:99:aa:bb:80", "state": "REACHABLE"}],
                )
                self.req(addr, "POST", "/api/discovery/snapshots", body=newer_snap, expected_status=200)
                conn = sqlite3.connect(str(data_dir / "lan.db"))
                remaining = conn.execute("SELECT COUNT(*) FROM discovery_snapshots WHERE source = 'mint-neigh-eth0'").fetchone()[0]
                ident_cnt = conn.execute("SELECT COUNT(*) FROM device_identities").fetchone()[0]
                conn.close()
                self.assertLessEqual(remaining, 202)
                self.assertEqual(ident_cnt, 1)

                # 最新快照再次提交依然幂等去重
                _, dup = self.req(addr, "POST", "/api/discovery/snapshots", body=newer_snap, expected_status=200)
                self.assertEqual(dup["status"], "duplicate")

    def test_link_merge_freshness_offline_to_online_and_timezone_ordering(self):
        """回归：已有 dst_dd 离线→较新 active 更新；较旧/过期不覆盖新鲜目标；+08:00/+00:00 按 UTC 比较；过期源不使目标变在线。"""
        import sqlite3
        from datetime import timezone
        now = datetime.now(UTC).replace(microsecond=0)
        tz8 = timezone(timedelta(hours=8))

        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            data_dir = Path(tmp) / "data"
            with serving(data_dir=data_dir, admin_token=TOKEN) as addr:
                self._authorize_eth0(addr, ttl=900)
                self.req(addr, "PUT", "/api/discovery/sources/router-src", expected_status=200, body={
                    "sourceKind": "router_clients", "enabled": True, "ttlSeconds": 900, "completeness": "partial",
                })

                # --- Case 1: resolve_discovery_pending(link) 已有 dst_dd 离线(managed_state=1) → 较新新鲜 active 候选 ---
                t_off = now - timedelta(seconds=60)
                t_new = now - timedelta(seconds=10)
                _, r1 = self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(t_off - timedelta(seconds=30)),
                    observations=[{"ip": "192.0.2.201", "mac": "00:99:00:00:00:01", "state": "REACHABLE"}],
                ))
                dev1_id = r1["createdDeviceIds"][0]
                self.req(addr, "POST", f"/api/devices/{dev1_id}/confirm", expected_status=200, body={
                    "room": "书房", "placement": {"zone": "study", "slot": "desk-center"},
                })
                # 补 OS 与服务，确保后续关联不丢失
                d1 = self.req(addr, "GET", f"/api/devices/{dev1_id}", expected_status=200)[1]["device"]
                self.req(addr, "PUT", f"/api/devices/{dev1_id}", expected_status=200, body={
                    "revision": d1["revision"],
                    "os": {"id": "debian", "name": "Debian", "version": "12", "confidence": "confirmed"},
                    "servicesCollected": True,
                    "services": [{"id": "svc-c1", "name": "caddy", "state": "running"}],
                })
                # 标记 dev1 明确失联且 missing_from_latest=1
                self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(t_off),
                    observations=[{"ip": "192.0.2.201", "mac": "00:99:00:00:00:01", "state": "FAILED"}],
                ))
                conn = sqlite3.connect(str(data_dir / "lan.db"))
                conn.execute("UPDATE device_discovery SET missing_from_latest = 1 WHERE device_id = ?", (dev1_id,))
                # 注入来自 router-src 的较新新鲜 active 待确认候选
                conn.execute(
                    """INSERT INTO discovery_pending(
                        id, candidate_key, source, source_kind, interface, identity_key, identity_kind,
                        mac, is_randomized, addresses_json, evidence_class, raw_state, reason,
                        conflict_device_ids_json, status, first_seen_at, last_seen_at, seen_count,
                        visibility_scope, message, updated_at
                    ) VALUES ('pnd-c1-new', 'cand:c1-new', 'router-src', 'router_clients', 'br-lan',
                              'mac:00:99:00:00:00:11', 'mac', '00:99:00:00:00:11', 0, '["192.0.2.201"]',
                              'active', 'ONLINE', 'ip_reuse', ?, 'open', ?, ?, 1, 'router-scope', 'newer active', ?)""",
                    (json.dumps([dev1_id]), _iso(t_new), _iso(t_new), _iso(now)),
                )
                conn.commit()
                conn.close()

                _, linked1 = self.req(addr, "POST", "/api/discovery/pending/pnd-c1-new/resolve", expected_status=200, body={
                    "action": "link", "targetDeviceId": dev1_id,
                })
                out1 = linked1["device"]
                self.assertEqual(out1["state"], "online")
                self.assertEqual(out1["discovery"]["lastState"], "online")
                self.assertEqual(out1["discovery"]["evidenceClass"], "active")
                self.assertFalse(out1["discovery"]["missingFromLatest"])
                self.assertEqual(out1["discovery"]["source"], "router-src")
                self.assertEqual(out1["discovery"]["interface"], "br-lan")
                self.assertEqual(out1["room"], "书房")
                self.assertEqual(out1["os"]["version"], "12")
                self.assertEqual([s["name"] for s in out1["services"]], ["caddy"])

                # --- Case 2: 已有新鲜 online 目标 → 较旧/过期候选（含 +08:00 字符串看似更大但 UTC 更旧！）不得覆盖 ---
                t_utc = (now - timedelta(seconds=20)).astimezone(UTC)
                t_plus8_older = (t_utc - timedelta(minutes=5)).astimezone(tz8)
                conn = sqlite3.connect(str(data_dir / "lan.db"))
                conn.execute(
                    "UPDATE device_discovery SET last_source='fresh-src', last_interface='eth0', last_seen_at=?, last_active_at=?, last_state='online', last_evidence_class='active', visibility_scope='fresh-scope', missing_from_latest=0 WHERE device_id=?",
                    (t_utc.isoformat(timespec="seconds"), t_utc.isoformat(timespec="seconds"), dev1_id),
                )
                conn.execute(
                    """INSERT INTO discovery_pending(
                        id, candidate_key, source, source_kind, interface, identity_key, identity_kind,
                        mac, is_randomized, addresses_json, evidence_class, raw_state, reason,
                        conflict_device_ids_json, status, first_seen_at, last_seen_at, seen_count,
                        visibility_scope, message, updated_at
                    ) VALUES ('pnd-c2-older-tz8', 'cand:c2-older', 'old-src', 'router_clients', 'wlan0',
                              'mac:00:99:00:00:00:22', 'mac', '00:99:00:00:00:22', 0, '["192.0.2.201"]',
                              'unreachable', 'OFFLINE', 'ip_reuse', ?, 'open', ?, ?, 1, 'old-scope', 'older +08:00', ?)""",
                    (json.dumps([dev1_id]), t_plus8_older.isoformat(timespec="seconds"), t_plus8_older.isoformat(timespec="seconds"), _iso(now)),
                )
                conn.commit()
                conn.close()

                _, linked2 = self.req(addr, "POST", "/api/discovery/pending/pnd-c2-older-tz8/resolve", expected_status=200, body={
                    "action": "link", "targetDeviceId": dev1_id,
                })
                d2 = linked2["device"]["discovery"]
                self.assertEqual(d2["source"], "fresh-src")
                self.assertEqual(d2["lastState"], "online")
                self.assertEqual(d2["evidenceClass"], "active")
                self.assertEqual(d2["lastSeenAt"], t_utc.isoformat(timespec="seconds"))

                # --- Case 3: 目标为 +08:00（UTC 较早）vs 候选为 +00:00（UTC 较晚，但字典序字符串更小！）→ 候选胜出 ---
                t_dst_plus8 = (now - timedelta(minutes=2)).astimezone(tz8)
                t_cand_utc_newer = (now - timedelta(seconds=5)).astimezone(UTC)
                conn = sqlite3.connect(str(data_dir / "lan.db"))
                conn.execute(
                    "UPDATE device_discovery SET managed_state=0, last_source='old-plus8', last_interface='eth0', last_seen_at=?, last_active_at=?, last_state='offline', last_evidence_class='unreachable', visibility_scope='old-plus8-scope' WHERE device_id=?",
                    (t_dst_plus8.isoformat(timespec="seconds"), None, dev1_id),
                )
                conn.execute("UPDATE devices SET state='offline' WHERE id=?", (dev1_id,))
                conn.execute(
                    """INSERT INTO discovery_pending(
                        id, candidate_key, source, source_kind, interface, identity_key, identity_kind,
                        mac, is_randomized, addresses_json, evidence_class, raw_state, reason,
                        conflict_device_ids_json, status, first_seen_at, last_seen_at, seen_count,
                        visibility_scope, message, updated_at
                    ) VALUES ('pnd-c3-utc-newer', 'cand:c3-utc', 'new-utc-src', 'router_clients', 'eth1',
                              'mac:00:99:00:00:00:33', 'mac', '00:99:00:00:00:33', 0, '["192.0.2.201"]',
                              'active', 'ONLINE', 'ip_reuse', ?, 'open', ?, ?, 1, 'new-utc-scope', 'newer UTC', ?)""",
                    (json.dumps([dev1_id]), t_cand_utc_newer.isoformat(timespec="seconds"), t_cand_utc_newer.isoformat(timespec="seconds"), _iso(now)),
                )
                conn.commit()
                conn.close()

                _, linked3 = self.req(addr, "POST", "/api/discovery/pending/pnd-c3-utc-newer/resolve", expected_status=200, body={
                    "action": "link", "targetDeviceId": dev1_id,
                })
                dev3 = linked3["device"]
                # discovery 证据已更新为 UTC 更新的候选，但手工 managed_state=0 不被篡改！
                self.assertEqual(dev3["discovery"]["source"], "new-utc-src")
                self.assertEqual(dev3["discovery"]["lastState"], "online")
                self.assertEqual(dev3["discovery"]["evidenceClass"], "active")
                self.assertEqual(dev3["discovery"]["lastSeenAt"], t_cand_utc_newer.isoformat(timespec="seconds"))
                self.assertEqual(dev3["state"], "offline")  # 保持人工登记状态！

                # --- Case 4: link_discovered_device() 过期源不得使目标变在线；来源与时间出自同一原始记录 ---
                _, tgt = self.req(addr, "POST", "/api/devices", expected_status=201, body={
                    "id": "dev-link-tgt", "name": "手工目标", "group": "服务主机",
                    "room": "客厅", "state": "unknown",
                    "os": {"id": "ubuntu", "name": "Ubuntu", "version": "24.04", "confidence": "confirmed"},
                    "servicesCollected": True,
                    "services": [{"id": "svc-tgt", "name": "nginx", "state": "running"}],
                })
                _, r_src = self.req(addr, "POST", "/api/discovery/snapshots", expected_status=200, body=build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(now),
                    observations=[{"ip": "192.0.2.210", "mac": "00:99:00:00:00:44", "state": "REACHABLE"}],
                ))
                expired_src_id = r_src["createdDeviceIds"][0]
                old_expired = _iso(now - timedelta(hours=2))
                conn = sqlite3.connect(str(data_dir / "lan.db"))
                conn.execute(
                    "UPDATE device_discovery SET last_seen_at=?, last_active_at=?, ttl_seconds=60 WHERE device_id=?",
                    (old_expired, old_expired, expired_src_id),
                )
                conn.execute("UPDATE devices SET seen_at=? WHERE id=?", (old_expired, expired_src_id))
                conn.commit()
                conn.close()

                _, merged = self.req(addr, "POST", f"/api/devices/{expired_src_id}/link", expected_status=200, body={
                    "targetDeviceId": "dev-link-tgt",
                })
                out_tgt = merged["device"]
                self.assertNotEqual(out_tgt["state"], "online")
                self.assertEqual(out_tgt["discovery"]["lastState"], "unknown")
                self.assertEqual(out_tgt["discovery"]["presence"], "stale")
                self.assertEqual(out_tgt["discovery"]["source"], "mint-neigh-eth0")
                self.assertEqual(out_tgt["discovery"]["lastSeenAt"], old_expired)
                self.assertEqual(out_tgt["room"], "客厅")
                self.assertEqual(out_tgt["os"]["version"], "24.04")
                self.assertEqual([s["name"] for s in out_tgt["services"]], ["nginx"])

    def test_collector_post_url_validation_and_strict_transport(self):
        """采集器 --post-url：仅允许 HTTPS 或回环 HTTP、固定路径、拒跳转、禁环境代理、支持 --ca-file 与默认 CA。"""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import os
        import shutil
        import ssl
        import subprocess
        from unittest.mock import patch

        # 1. URL 校验矩阵
        for good in (
            "https://192.0.2.10:8443/api/discovery/snapshots",
            "https://panel.example/api/discovery/snapshots",
            "http://127.0.0.1:8765/api/discovery/snapshots",
            "http://localhost:8765/api/discovery/snapshots",
            "http://[::1]:8765/api/discovery/snapshots",
        ):
            with self.subTest(good_url=good):
                self.assertEqual(discovery_collector._validate_post_url(good), good)

        for bad in (
            "http://192.0.2.10:8765/api/discovery/snapshots",
            "http://panel.example/api/discovery/snapshots",
            "http://127.0.0.1.evil.example/api/discovery/snapshots",
            "http://127.0.0.2:8765/api/discovery/snapshots",
            "https://192.0.2.10:8443/api/discovery/snapshots/",
            "https://192.0.2.10:8443/api/devices",
            "https://192.0.2.10:8443/api/discovery/../discovery/snapshots",
            "https://192.0.2.10:8443/api/discovery/snapshots?token=abc",
            "https://192.0.2.10:8443/api/discovery/snapshots#frag",
            "https://user:pass@192.0.2.10:8443/api/discovery/snapshots",
            "https://192.0.2.10:99999/api/discovery/snapshots",
            "ftp://127.0.0.1/api/discovery/snapshots",
            " http://127.0.0.1:8765/api/discovery/snapshots",
        ):
            with self.subTest(bad_url=bad), self.assertRaises(RuntimeError):
                discovery_collector._validate_post_url(bad)

        # 2. CLI 提前拒绝非法 --post-url（不触发网络 opener，也不读取令牌）
        now = datetime.now(UTC).replace(microsecond=0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            neigh_file = root / "neigh.json"
            neigh_file.write_text(json.dumps([
                {"dst": "192.0.2.40", "dev": "eth0", "lladdr": "00:aa:bb:cc:dd:40", "state": ["REACHABLE"]}
            ]), encoding="utf-8")
            with patch.object(discovery_collector, "build_opener", side_effect=AssertionError("must not open")):
                rc_bad_http = discovery_collector.main([
                    "--source", "mint-neigh-eth0", "--source-kind", "host_neighbor", "--interface", "eth0",
                    "--neigh-file", str(neigh_file), "--collected-at", _iso(now),
                    "--post-url", "http://192.0.2.10:8765/api/discovery/snapshots",
                ])
                rc_bad_path = discovery_collector.main([
                    "--source", "mint-neigh-eth0", "--source-kind", "host_neighbor", "--interface", "eth0",
                    "--neigh-file", str(neigh_file), "--collected-at", _iso(now),
                    "--post-url", "http://127.0.0.1:8765/api/devices",
                ])
            self.assertEqual(rc_bad_http, 2)
            self.assertEqual(rc_bad_path, 2)

            # 3. 拒绝 301/302/307/308 跳转，绝不向目标发送令牌
            trap_hits = []

            class TrapHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    trap_hits.append((self.path, self.headers.get("Authorization")))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"status":"applied","applied":true}')

                def log_message(self, *args):
                    pass

            trap_srv = ThreadingHTTPServer(("127.0.0.1", 0), TrapHandler)
            trap_port = trap_srv.server_address[1]
            trap_t = Thread(target=trap_srv.serve_forever, daemon=True)
            trap_t.start()

            redir_code = [302]

            class RedirHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    self.send_response(redir_code[0])
                    self.send_header("Location", f"http://127.0.0.1:{trap_port}/api/discovery/snapshots")
                    self.end_headers()

                def log_message(self, *args):
                    pass

            redir_srv = ThreadingHTTPServer(("127.0.0.1", 0), RedirHandler)
            redir_port = redir_srv.server_address[1]
            redir_t = Thread(target=redir_srv.serve_forever, daemon=True)
            redir_t.start()

            # 4. 禁用环境代理：直连回环服务，不走 trap 代理
            real_hits = []

            class OkHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    length = int(self.headers.get("Content-Length", "0"))
                    _ = self.rfile.read(length)
                    real_hits.append((self.path, self.headers.get("Authorization")))
                    body = b'{"status":"applied","applied":true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, *args):
                    pass

            ok_srv = ThreadingHTTPServer(("127.0.0.1", 0), OkHandler)
            ok_port = ok_srv.server_address[1]
            ok_t = Thread(target=ok_srv.serve_forever, daemon=True)
            ok_t.start()

            try:
                snap = build_snapshot(
                    source="mint-neigh-eth0", source_kind="host_neighbor", interface="eth0",
                    collected_at=_iso(now), observations=[],
                )
                for code in (301, 302, 307, 308):
                    redir_code[0] = code
                    with self.subTest(redirect_code=code), self.assertRaisesRegex(RuntimeError, "拒绝 HTTP 跳转"):
                        discovery_collector._post_snapshot(
                            f"http://127.0.0.1:{redir_port}/api/discovery/snapshots",
                            snap,
                            token=TOKEN,
                        )
                self.assertEqual(trap_hits, [])

                proxy_url = f"http://127.0.0.1:{trap_port}"
                proxy_env = {
                    "HTTP_PROXY": proxy_url,
                    "HTTPS_PROXY": proxy_url,
                    "ALL_PROXY": proxy_url,
                    "http_proxy": proxy_url,
                    "https_proxy": proxy_url,
                    "all_proxy": proxy_url,
                    "LAN_ADMIN_TOKEN": TOKEN,
                }
                with patch.dict(os.environ, proxy_env, clear=False):
                    rc_ok = discovery_collector.main([
                        "--source", "mint-neigh-eth0", "--source-kind", "host_neighbor", "--interface", "eth0",
                        "--neigh-file", str(neigh_file), "--collected-at", _iso(now),
                        "--post-url", f"http://127.0.0.1:{ok_port}/api/discovery/snapshots",
                    ])
                self.assertEqual(rc_ok, 0)
                self.assertEqual(trap_hits, [])
                self.assertEqual(real_hits, [("/api/discovery/snapshots", f"Bearer {TOKEN}")])

                # 5. 默认 CA 上下文校验（保留 check_hostname 与 CERT_REQUIRED）
                fake_ctx = ssl.create_default_context()
                with patch.object(discovery_collector.ssl, "create_default_context", return_value=fake_ctx) as mock_ctx:
                    discovery_collector._build_strict_opener(ca_file=None)
                mock_ctx.assert_called_once_with()
                self.assertTrue(fake_ctx.check_hostname)
                self.assertEqual(fake_ctx.verify_mode, ssl.CERT_REQUIRED)

                # 6. 拒绝符号链接 CA 文件
                real_ca_stub = root / "ca-stub.pem"
                real_ca_stub.write_text("stub", encoding="utf-8")
                link_ca = root / "ca-link.pem"
                link_ca.symlink_to(real_ca_stub)
                with self.assertRaisesRegex(RuntimeError, "符号链接"):
                    discovery_collector._build_strict_opener(ca_file=link_ca)

                # 7. 本地回环 HTTPS + --ca-file 端到端校验（有 openssl 时执行）
                if shutil.which("openssl"):
                    ca_key = root / "ca.key"
                    ca_crt = root / "ca.crt"
                    srv_key = root / "srv.key"
                    srv_csr = root / "srv.csr"
                    srv_crt = root / "srv.crt"
                    srv_ext = root / "srv.ext"
                    srv_ext.write_text(
                        "basicConstraints=critical,CA:FALSE\n"
                        "keyUsage=critical,digitalSignature,keyEncipherment\n"
                        "extendedKeyUsage=serverAuth\n"
                        "subjectKeyIdentifier=hash\n"
                        "authorityKeyIdentifier=keyid,issuer\n"
                        "subjectAltName=IP:127.0.0.1\n",
                        encoding="utf-8",
                    )
                    subprocess.run(
                        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                         "-keyout", str(ca_key), "-out", str(ca_crt), "-days", "1", "-subj", "/CN=Synthetic-LAN-CA",
                         "-addext", "basicConstraints=critical,CA:TRUE",
                         "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                         "-addext", "subjectKeyIdentifier=hash"],
                        check=True, capture_output=True,
                    )
                    subprocess.run(
                        ["openssl", "req", "-newkey", "rsa:2048", "-nodes",
                         "-keyout", str(srv_key), "-out", str(srv_csr), "-subj", "/CN=127.0.0.1"],
                        check=True, capture_output=True,
                    )
                    subprocess.run(
                        ["openssl", "x509", "-req", "-in", str(srv_csr), "-CA", str(ca_crt), "-CAkey", str(ca_key),
                         "-CAcreateserial", "-out", str(srv_crt), "-days", "1", "-extfile", str(srv_ext)],
                        check=True, capture_output=True,
                    )

                    bad_key = root / "bad.key"
                    bad_csr = root / "bad.csr"
                    bad_crt = root / "bad.crt"
                    bad_ext = root / "bad.ext"
                    bad_ext.write_text(
                        "basicConstraints=critical,CA:FALSE\n"
                        "keyUsage=critical,digitalSignature,keyEncipherment\n"
                        "extendedKeyUsage=serverAuth\n"
                        "subjectKeyIdentifier=hash\n"
                        "authorityKeyIdentifier=keyid,issuer\n"
                        "subjectAltName=DNS:wrong-host.invalid\n",
                        encoding="utf-8",
                    )
                    subprocess.run(
                        ["openssl", "req", "-newkey", "rsa:2048", "-nodes",
                         "-keyout", str(bad_key), "-out", str(bad_csr), "-subj", "/CN=wrong-host.invalid"],
                        check=True, capture_output=True,
                    )
                    subprocess.run(
                        ["openssl", "x509", "-req", "-in", str(bad_csr), "-CA", str(ca_crt), "-CAkey", str(ca_key),
                         "-CAcreateserial", "-out", str(bad_crt), "-days", "1", "-extfile", str(bad_ext)],
                        check=True, capture_output=True,
                    )

                    tls_srv = ThreadingHTTPServer(("127.0.0.1", 0), OkHandler)
                    tls_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                    tls_ctx.load_cert_chain(certfile=str(srv_crt), keyfile=str(srv_key))
                    tls_srv.socket = tls_ctx.wrap_socket(tls_srv.socket, server_side=True)
                    tls_port = tls_srv.server_address[1]
                    Thread(target=tls_srv.serve_forever, daemon=True).start()

                    bad_srv = ThreadingHTTPServer(("127.0.0.1", 0), OkHandler)
                    bad_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                    bad_ctx.load_cert_chain(certfile=str(bad_crt), keyfile=str(bad_key))
                    bad_srv.socket = bad_ctx.wrap_socket(bad_srv.socket, server_side=True)
                    bad_port = bad_srv.server_address[1]
                    Thread(target=bad_srv.serve_forever, daemon=True).start()

                    try:
                        real_hits.clear()
                        with patch.dict(os.environ, proxy_env, clear=False):
                            # 无 --ca-file（默认 CA）必须拒绝自签证书
                            rc_no_ca = discovery_collector.main([
                                "--source", "mint-neigh-eth0", "--source-kind", "host_neighbor", "--interface", "eth0",
                                "--neigh-file", str(neigh_file), "--collected-at", _iso(now),
                                "--post-url", f"https://127.0.0.1:{tls_port}/api/discovery/snapshots",
                            ])
                            self.assertEqual(rc_no_ca, 1)
                            self.assertEqual(real_hits, [])

                            # 使用受信 --ca-file 且 SAN 匹配时成功推送，且绕过代理
                            rc_with_ca = discovery_collector.main([
                                "--source", "mint-neigh-eth0", "--source-kind", "host_neighbor", "--interface", "eth0",
                                "--neigh-file", str(neigh_file), "--collected-at", _iso(now),
                                "--post-url", f"https://127.0.0.1:{tls_port}/api/discovery/snapshots",
                                "--ca-file", str(ca_crt),
                            ])
                            self.assertEqual(rc_with_ca, 0)
                            self.assertEqual(trap_hits, [])
                            self.assertEqual(real_hits, [("/api/discovery/snapshots", f"Bearer {TOKEN}")])

                            # 同一 CA 签发但主机名/SAN 不匹配必须拒绝
                            real_hits.clear()
                            rc_bad_host = discovery_collector.main([
                                "--source", "mint-neigh-eth0", "--source-kind", "host_neighbor", "--interface", "eth0",
                                "--neigh-file", str(neigh_file), "--collected-at", _iso(now),
                                "--post-url", f"https://127.0.0.1:{bad_port}/api/discovery/snapshots",
                                "--ca-file", str(ca_crt),
                            ])
                            self.assertEqual(rc_bad_host, 1)
                            self.assertEqual(real_hits, [])
                    finally:
                        tls_srv.shutdown()
                        tls_srv.server_close()
                        bad_srv.shutdown()
                        bad_srv.server_close()
            finally:
                trap_srv.shutdown()
                trap_srv.server_close()
                redir_srv.shutdown()
                redir_srv.server_close()
                ok_srv.shutdown()
                ok_srv.server_close()


if __name__ == "__main__":
    unittest.main()
