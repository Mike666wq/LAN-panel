from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import unittest

from lan.auth import validate_admin_token
from lan.server import Server
from lan.store import InventoryStore

TEST_TOKEN = "synthetic-test-token-0123456789abcdef"


@contextmanager
def serving(*, demo=False, data_dir=None, admin_token=None, allowed_origins=None):
    with Server(0, demo=demo, data_dir=data_dir, admin_token=admin_token,
                allowed_origins=allowed_origins) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            thread.join()


def request_json(address, method, target, *, body=None, token=None, headers=None, expected=200):
    conn = HTTPConnection(*address, timeout=5)
    try:
        req_headers = dict(headers or {})
        if token is not None:
            req_headers["Authorization"] = f"Bearer {token}"
        payload = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                payload = body
            else:
                payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                req_headers.setdefault("Content-Type", "application/json")
        conn.request(method, target, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        data = json.loads(raw.decode("utf-8"))
        if expected is not None and resp.status != expected:
            raise AssertionError(f"{method} {target}: expected {expected}, got {resp.status}: {data}")
        if token and len(token) >= 16:
            assert token not in raw.decode("utf-8"), "token leaked in response body"
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


class InventoryAndReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.data_dir = Path(self.tmp.name) / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_persistence_and_restart_reload(self):
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            _, _, health = request_json(addr, "GET", "/healthz")
            self.assertEqual(health, {"status": "ok"})
            _, _, ov = request_json(addr, "GET", "/api/overview", token=TEST_TOKEN)
            self.assertEqual(ov["mode"], "live")
            self.assertEqual(ov["capabilities"], {"inventoryWrite": True, "reportImport": True, "sshCollect": False})
            self.assertEqual(ov["devices"], [])
            self.assertEqual(ov["links"], [])
            self.assertEqual(ov["paths"], [])
            self.assertEqual(ov["events"], [])

            _, _, created = request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                body={
                    "id": "dev-mini",
                    "name": "合成主机 M",
                    "kind": "迷你主机",
                    "group": "服务主机",
                    "aliases": ["lab-m"],
                    "room": "书房",
                    "placement": {"zone": "桌面", "slot": "A1"},
                    "addresses": ["192.0.2.21"],
                },
            )
            dev = created["device"]
            self.assertEqual(dev["revision"], 1)
            self.assertEqual(dev["state"], "unknown")
            self.assertIsNone(dev["seenAt"])
            self.assertFalse(dev["servicesCollected"])

        # 重启新服务实例回读同一 SQLite 目录。
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            _, _, ov = request_json(addr, "GET", "/api/overview", token=TEST_TOKEN)
            self.assertEqual(len(ov["devices"]), 1)
            dev = ov["devices"][0]
            self.assertEqual(dev["id"], "dev-mini")
            self.assertEqual(dev["placement"], {"zone": "桌面", "slot": "A1"})
            self.assertEqual(dev["aliases"], ["lab-m"])
            self.assertEqual(dev["addresses"], ["192.0.2.21"])
            self.assertTrue(len(ov["events"]) >= 1)

    def test_stable_identity_selective_update_and_address_reuse(self):
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            _, _, c1 = request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                body={
                    "id": "dev-a",
                    "name": "合成设备 A",
                    "group": "服务主机",
                    "room": "书房",
                    "placement": {"zone": "桌面", "slot": "A1"},
                    "aliases": ["alpha"],
                    "addresses": ["192.0.2.10"],
                    "seenAt": "2027-01-01T10:00:00+00:00",
                    "servicesCollected": True,
                    "services": [
                        {"id": "svc-ssh-a", "name": "SSH", "type": "系统服务", "state": "running",
                         "at": "2027-01-01T10:00:00+00:00", "source": "合成采集"}
                    ],
                },
            )
            self.assertEqual(c1["device"]["revision"], 1)

            # 只改 IP、Wi-Fi、别名、位置的一部分：不重建身份、不覆盖未提交字段、不篡改观测时间。
            _, _, u1 = request_json(
                addr, "PUT", "/api/devices/dev-a", token=TEST_TOKEN,
                body={
                    "revision": 1,
                    "addresses": ["192.0.2.11", "198.51.100.11"],
                    "connection": "Wi-Fi",
                    "aliases": ["alpha", "alpha-wifi"],
                    "placement": {"zone": "机柜"},
                },
            )
            dev_a = u1["device"]
            self.assertEqual(dev_a["id"], "dev-a")
            self.assertEqual(dev_a["revision"], 2)
            self.assertEqual(dev_a["addresses"], ["192.0.2.11", "198.51.100.11"])
            self.assertEqual(dev_a["placement"], {"zone": "机柜", "slot": "A1"})
            self.assertEqual(dev_a["room"], "书房")
            self.assertEqual(dev_a["seenAt"], "2027-01-01T10:00:00+00:00")
            self.assertEqual(len(dev_a["services"]), 1)
            self.assertEqual(dev_a["services"][0]["id"], "svc-ssh-a")
            self.assertEqual(dev_a["services"][0]["at"], "2027-01-01T10:00:00+00:00")

            # 未分配设备仍可按 ID 定位；复用 dev-a 的地址时不自动合并，而是告警提示。
            _, _, c2 = request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                body={"id": "dev-b", "name": "合成设备 B", "addresses": ["192.0.2.11"]},
            )
            self.assertEqual(c2["device"]["placement"], {"zone": None, "slot": None})
            self.assertIsNone(c2["device"]["room"])
            self.assertTrue(any(c["type"] == "address_reuse" for c in c2["conflicts"]))
            self.assertTrue(c2["warnings"])

            # 跨设备复用 service.id 被拒绝 (409)。
            request_json(
                addr, "PUT", "/api/devices/dev-b", token=TEST_TOKEN, expected=409,
                body={"revision": 1, "services": [{"id": "svc-ssh-a", "name": "hijack"}]},
            )
            # 未受影响。
            _, _, detail_b = request_json(addr, "GET", "/api/devices/dev-b", token=TEST_TOKEN)
            self.assertEqual(detail_b["device"]["revision"], 1)
            self.assertEqual(detail_b["device"]["services"], [])

    def test_links_validation_and_transaction_rollback(self):
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-r", "name": "合成路由", "group": "网络设备"})
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-h", "name": "合成主机", "group": "服务主机"})

            # 自环被拒 (422)。
            request_json(addr, "PUT", "/api/devices/dev-h", token=TEST_TOKEN, expected=422,
                         body={"revision": 1, "links": [{"from": "dev-h", "to": "dev-h"}]})

            # 事务回滚：同一请求里合法的 services 变更 + 非法悬空 link，应全部回滚。
            request_json(addr, "PUT", "/api/devices/dev-h", token=TEST_TOKEN, expected=422,
                         body={
                             "revision": 1,
                             "services": [{"id": "svc-tmp", "name": "Temp"}],
                             "links": [{"from": "dev-missing", "to": "dev-h"}],
                         })
            _, _, detail = request_json(addr, "GET", "/api/devices/dev-h", token=TEST_TOKEN)
            self.assertEqual(detail["device"]["revision"], 1)
            self.assertEqual(detail["device"]["services"], [])
            self.assertEqual(detail["links"], [])

            # 合法接入关系保存成功。
            _, _, upd = request_json(
                addr, "PUT", "/api/devices/dev-h", token=TEST_TOKEN,
                body={
                    "revision": 1,
                    "links": [{
                        "from": "dev-r", "to": "dev-h", "label": "以太网",
                        "evidence": "manual", "source": "人工连线",
                        "at": "2027-01-01T11:00:00+00:00",
                    }],
                },
            )
            self.assertEqual(upd["device"]["revision"], 2)
            self.assertEqual(len(upd["links"]), 1)

            # 更新名称不覆盖 links。
            _, _, upd2 = request_json(
                addr, "PUT", "/api/devices/dev-h", token=TEST_TOKEN,
                body={"revision": 2, "name": "合成主机 H2"},
            )
            self.assertEqual(len(upd2["links"]), 1)

    def test_revision_conflict_and_concurrent_writes(self):
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-c", "name": "并发测试"})
            # 缺少 revision 返回 422；错误 revision 返回 409。
            request_json(addr, "PUT", "/api/devices/dev-c", token=TEST_TOKEN, expected=422,
                         body={"name": "缺版本"})
            request_json(addr, "PUT", "/api/devices/dev-c", token=TEST_TOKEN, expected=409,
                         body={"revision": 99, "name": "旧版本"})

            barrier = Barrier(2)
            statuses = []

            def worker(idx):
                barrier.wait()
                code, _, _ = request_json(
                    addr, "PUT", "/api/devices/dev-c", token=TEST_TOKEN,
                    body={"revision": 1, "name": f"并发-{idx}"}, expected=None,
                )
                statuses.append(code)

            t1 = Thread(target=worker, args=(1,))
            t2 = Thread(target=worker, args=(2,))
            t1.start(); t2.start()
            t1.join(); t2.join()
            self.assertEqual(sorted(statuses), [200, 409])

    def test_reports_macos_linux_windows_duplicate_stale_conflict(self):
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            # 1) macOS（含 Rosetta 进程架构与硬件架构分离，不猜 hardware model）
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-mac", "name": "合成 Mac", "group": "服务主机"})
            _, _, r_mac = request_json(
                addr, "POST", "/api/devices/dev-mac/reports", token=TEST_TOKEN,
                body={
                    "revision": 1,
                    "provenance": "collected",
                    "source": "synthetic-macos",
                    "reportedAt": "2027-01-01T12:00:00+00:00",
                    "report": {
                        "platform": "macos",
                        "hardwareModel": "Mac16,10",
                        "addresses": [{"address": "192.0.2.21", "interface": "en0"}],
                        "os": {
                            "productName": "macOS",
                            "productVersion": "15.4.1",
                            "buildVersion": "24E263",
                            "kernel": "Darwin 24.4.0",
                            "cpuArch": "arm64",
                            "processArch": "x86_64",
                        },
                        "servicesCollected": True,
                        "services": [],
                    },
                },
            )
            self.assertEqual(r_mac["status"], "applied")
            mac = r_mac["device"]
            self.assertEqual(mac["os"]["id"], "macos")
            self.assertEqual(mac["os"]["version"], "15.4.1")
            self.assertEqual(mac["os"]["build"], "24E263")
            self.assertEqual(mac["os"]["kernel"], "Darwin 24.4.0")
            self.assertEqual(mac["os"]["cpuArch"], "arm64")
            self.assertEqual(mac["os"]["processArch"], "x86_64")
            self.assertEqual(mac["os"]["confidence"], "confirmed")
            self.assertIsNone(mac["model"])  # 不把系统猜为硬件。
            self.assertIsNone(mac["photo"])
            self.assertTrue(mac["servicesCollected"])  # 已采集空清单。
            self.assertEqual(mac["services"], [])

            # 重复报告 -> duplicate，不改 revision。
            mac_payload = {
                "revision": mac["revision"],
                "provenance": "collected",
                "source": "synthetic-macos",
                "reportedAt": "2027-01-01T12:00:00+00:00",
                "report": {
                    "platform": "macos",
                    "hardwareModel": "Mac16,10",
                    "addresses": [{"address": "192.0.2.21", "interface": "en0"}],
                    "os": {
                        "productName": "macOS",
                        "productVersion": "15.4.1",
                        "buildVersion": "24E263",
                        "kernel": "Darwin 24.4.0",
                        "cpuArch": "arm64",
                        "processArch": "x86_64",
                    },
                    "servicesCollected": True,
                    "services": [],
                },
            }
            _, _, r_dup = request_json(addr, "POST", "/api/devices/dev-mac/reports", token=TEST_TOKEN, body=mac_payload)
            self.assertEqual(r_dup["status"], "duplicate")
            self.assertFalse(r_dup["applied"])
            self.assertEqual(r_dup["device"]["revision"], mac["revision"])

            # 较旧报告（+08:00 19:00 == UTC 11:00 < UTC 12:00）-> stale_ignored，不覆盖新快照。
            _, _, r_old = request_json(
                addr, "POST", "/api/devices/dev-mac/reports", token=TEST_TOKEN,
                body={
                    "revision": mac["revision"],
                    "provenance": "collected",
                    "source": "synthetic-macos",
                    "reportedAt": "2027-01-01T19:00:00+08:00",
                    "report": {
                        "platform": "macos",
                        "os": {"productName": "macOS", "productVersion": "14.7", "buildVersion": "23H124"},
                    },
                },
            )
            self.assertEqual(r_old["status"], "stale_ignored")
            self.assertEqual(r_old["device"]["os"]["version"], "15.4.1")

            # 手工报告与已确认系统冲突 -> conflict，保留原已确认结果。
            _, _, r_conf = request_json(
                addr, "POST", "/api/devices/dev-mac/reports", token=TEST_TOKEN,
                body={
                    "revision": mac["revision"],
                    "provenance": "manual",
                    "source": "manual-paste",
                    "reportedAt": "2027-01-01T13:00:00+00:00",
                    "report": {
                        "platform": "macos",
                        "os": {"productName": "macOS", "productVersion": "15.0", "buildVersion": "24A335"},
                    },
                },
            )
            self.assertEqual(r_conf["status"], "conflict")
            self.assertEqual(r_conf["device"]["os"]["version"], "15.4.1")
            self.assertEqual(r_conf["device"]["os"]["confidence"], "confirmed")
            self.assertTrue(r_conf["device"]["os"]["conflicts"])

            # 升级报告（较新 collected）保留旧值历史并更新。
            _, _, r_upg = request_json(
                addr, "POST", "/api/devices/dev-mac/reports", token=TEST_TOKEN,
                body={
                    "revision": r_conf["device"]["revision"],
                    "provenance": "collected",
                    "source": "synthetic-macos",
                    "reportedAt": "2027-01-01T14:00:00+00:00",
                    "report": {
                        "platform": "macos",
                        "os": {"productName": "macOS", "productVersion": "15.5", "buildVersion": "24F74",
                               "kernel": "Darwin 24.5.0", "cpuArch": "arm64"},
                    },
                },
            )
            self.assertEqual(r_upg["status"], "applied")
            self.assertEqual(r_upg["device"]["os"]["version"], "15.5")
            _, _, hist = request_json(addr, "GET", "/api/devices/dev-mac/history", token=TEST_TOKEN)
            self.assertTrue(any(e["field"] == "os" and e["oldValue"] and e["oldValue"].get("version") == "15.4.1"
                                for e in hist["history"]))

            # 命令字段被拒绝 (422)。
            request_json(
                addr, "POST", "/api/devices/dev-mac/reports", token=TEST_TOKEN, expected=422,
                body={
                    "revision": r_upg["device"]["revision"],
                    "provenance": "manual",
                    "report": {"platform": "macos", "command": "uname -a"},
                },
            )

            # 2) Linux os-release 与内核分开，未知 ID 不被 ID_LIKE 劫持。
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-lnx", "name": "合成 Linux"})
            _, _, r_lnx = request_json(
                addr, "POST", "/api/devices/dev-lnx/reports", token=TEST_TOKEN,
                body={
                    "revision": 1,
                    "provenance": "collected",
                    "source": "synthetic-linux",
                    "reportedAt": "2027-01-01T12:00:00+00:00",
                    "report": {
                        "platform": "linux",
                        "os": {"ID": "customlinux", "ID_LIKE": "debian", "VERSION_ID": "2027.1",
                               "PRETTY_NAME": "CustomLinux 2027.1", "kernel": "6.12.1-amd64", "cpuArch": "x86_64"},
                    },
                },
            )
            self.assertEqual(r_lnx["device"]["os"]["id"], "linux")
            self.assertEqual(r_lnx["device"]["os"]["version"], "2027.1")
            self.assertEqual(r_lnx["device"]["os"]["kernel"], "6.12.1-amd64")
            self.assertEqual(r_lnx["device"]["os"]["release"], "debian")

            # 3) Windows 26100：缺 ProductType 保持 pending 不猜桌面/Server。
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-win-amb", "name": "合成 Win 未知"})
            _, _, r_amb = request_json(
                addr, "POST", "/api/devices/dev-win-amb/reports", token=TEST_TOKEN,
                body={
                    "revision": 1,
                    "provenance": "collected",
                    "source": "synthetic-win",
                    "reportedAt": "2027-01-01T12:00:00+00:00",
                    "report": {
                        "platform": "windows",
                        "os": {"Caption": "Microsoft Windows", "BuildNumber": "26100", "OSArchitecture": "64-bit"},
                    },
                },
            )
            self.assertIsNone(r_amb["device"]["os"]["id"])
            self.assertIsNone(r_amb["device"]["os"]["version"])
            self.assertEqual(r_amb["device"]["os"]["confidence"], "pending")
            self.assertIn("26100", r_amb["device"]["os"]["candidate"])

            # Windows 26100：ProductType 与 Caption 矛盾 -> conflict。
            _, _, r_wconf = request_json(
                addr, "POST", "/api/devices/dev-win-amb/reports", token=TEST_TOKEN,
                body={
                    "revision": r_amb["device"]["revision"],
                    "provenance": "collected",
                    "source": "synthetic-win",
                    "reportedAt": "2027-01-01T12:05:00+00:00",
                    "report": {
                        "platform": "windows",
                        "os": {"Caption": "Microsoft Windows 11 Pro", "ProductType": 3, "BuildNumber": "26100"},
                    },
                },
            )
            self.assertEqual(r_wconf["status"], "conflict")
            self.assertIsNone(r_wconf["device"]["os"]["id"])
            self.assertEqual(r_wconf["device"]["os"]["confidence"], "pending")

            # Windows 26100 确认桌面版 vs Server。
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-win-srv", "name": "合成 Win Server"})
            _, _, r_srv = request_json(
                addr, "POST", "/api/devices/dev-win-srv/reports", token=TEST_TOKEN,
                body={
                    "revision": 1,
                    "provenance": "collected",
                    "source": "synthetic-win",
                    "reportedAt": "2027-01-01T12:00:00+00:00",
                    "report": {
                        "platform": "windows",
                        "os": {"Caption": "Microsoft Windows Server 2025 Datacenter",
                               "ProductType": 3, "DisplayVersion": "24H2", "BuildNumber": "26100"},
                    },
                },
            )
            self.assertEqual(r_srv["device"]["os"]["id"], "server")
            self.assertEqual(r_srv["device"]["os"]["confidence"], "confirmed")

            # 缺失 reportedAt 不伪造观测时间，保持 pending。
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-notime", "name": "合成无时间"})
            _, _, r_nt = request_json(
                addr, "POST", "/api/devices/dev-notime/reports", token=TEST_TOKEN,
                body={
                    "revision": 1,
                    "provenance": "manual",
                    "report": {"platform": "linux", "os": {"ID": "debian", "VERSION_ID": "12"}},
                },
            )
            self.assertIsNone(r_nt["device"]["os"]["at"])
            self.assertIsNone(r_nt["device"]["seenAt"])
            self.assertEqual(r_nt["device"]["os"]["confidence"], "pending")

            # 手动设置非白名单 os.id 被拒 (422)。
            request_json(addr, "PUT", "/api/devices/dev-notime", token=TEST_TOKEN, expected=422,
                         body={"revision": r_nt["device"]["revision"], "os": {"id": "not-in-whitelist"}})

    def test_auth_same_origin_and_mode_boundaries(self):
        # 弱令牌在启动校验时拒绝且不回显。
        with self.assertRaises(ValueError) as ctx:
            validate_admin_token("short-secret")
        self.assertNotIn("short-secret", str(ctx.exception))

        # 演示模式只读，不可写，仍可读取演示清单。
        with serving(demo=True) as addr:
            _, _, ov = request_json(addr, "GET", "/api/overview")
            self.assertEqual(ov["capabilities"], {"inventoryWrite": False, "reportImport": False, "sshCollect": False})
            _, _, devs = request_json(addr, "GET", "/api/devices")
            self.assertTrue(devs["devices"])
            request_json(addr, "POST", "/api/devices", expected=403, body={"name": "不允许"})

        # 未配置普通模式：/api/overview 返回空清单，/api/devices* 与写入均返回 403。
        with serving() as addr:
            _, _, ov = request_json(addr, "GET", "/api/overview")
            self.assertEqual(ov["capabilities"], {"inventoryWrite": False, "reportImport": False, "sshCollect": False})
            self.assertEqual(ov["devices"], [])
            request_json(addr, "GET", "/api/devices", expected=403)
            request_json(addr, "GET", "/api/devices/dev-x", expected=403)
            request_json(addr, "GET", "/api/devices/dev-x/history", expected=403)
            request_json(addr, "GET", "/api/devices/dev-x/reports", expected=403)
            request_json(addr, "POST", "/api/devices", expected=403, body={"name": "不允许"})

        # 仅配置 LAN_DATA_DIR 没有 LAN_ADMIN_TOKEN 时不创建、不读取真实数据库。
        with serving(data_dir=self.data_dir) as addr:
            _, _, ov = request_json(addr, "GET", "/api/overview")
            self.assertEqual(ov["capabilities"], {"inventoryWrite": False, "reportImport": False, "sshCollect": False})
            request_json(addr, "GET", "/api/devices", expected=403)
            request_json(addr, "POST", "/api/devices", expected=403, body={"name": "不允许"})
            self.assertFalse((self.data_dir / "lan.db").exists())

        # 仅配置 LAN_ADMIN_TOKEN 没有 LAN_DATA_DIR：先强制 401，带令牌后 /api/overview 空，/api/devices* 与写 403。
        with serving(admin_token=TEST_TOKEN) as addr:
            request_json(addr, "GET", "/api/overview", expected=401)
            _, _, ov = request_json(addr, "GET", "/api/overview", token=TEST_TOKEN)
            self.assertEqual(ov["devices"], [])
            self.assertEqual(ov["capabilities"], {"inventoryWrite": False, "reportImport": False, "sshCollect": False})
            request_json(addr, "GET", "/api/devices", token=TEST_TOKEN, expected=403)
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=403, body={"name": "不允许"})

        # 真实数据保护回归：已配置写入 -> 漏配令牌重启拒绝读取且不清库 -> 恢复配置完整回读。
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                body={"id": "dev-secret", "name": "受保护设备", "addresses": ["192.0.2.77"]},
            )
            request_json(
                addr, "POST", "/api/devices/dev-secret/reports", token=TEST_TOKEN, expected=200,
                body={
                    "revision": 1, "provenance": "collected", "source": "synthetic-test",
                    "reportedAt": "2027-01-01T12:00:00+00:00",
                    "report": {"platform": "linux", "os": {"ID": "debian", "VERSION_ID": "12"}},
                },
            )
        db_bytes_before = (self.data_dir / "lan.db").read_bytes()
        with serving(data_dir=self.data_dir) as addr:
            _, _, ov = request_json(addr, "GET", "/api/overview")
            self.assertEqual(ov["devices"], [])
            self.assertEqual(ov["events"], [])
            self.assertEqual(ov["capabilities"], {"inventoryWrite": False, "reportImport": False, "sshCollect": False})
            for path in ("/api/devices", "/api/devices/dev-secret",
                         "/api/devices/dev-secret/history", "/api/devices/dev-secret/reports"):
                request_json(addr, "GET", path, expected=403)
            request_json(addr, "POST", "/api/devices", expected=403, body={"name": "不允许"})
        self.assertEqual((self.data_dir / "lan.db").read_bytes(), db_bytes_before)
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            _, _, ov = request_json(addr, "GET", "/api/overview", token=TEST_TOKEN)
            self.assertEqual([d["id"] for d in ov["devices"]], ["dev-secret"])
            _, _, hist = request_json(addr, "GET", "/api/devices/dev-secret/history", token=TEST_TOKEN)
            self.assertTrue(hist["history"])
            _, _, rpts = request_json(addr, "GET", "/api/devices/dev-secret/reports", token=TEST_TOKEN)
            self.assertEqual(len(rpts["reports"]), 1)

        # HTTPS 反向代理同源方案：不信任客户端伪造 X-Forwarded-*，仅放行显式 LAN_ALLOWED_ORIGINS。
        with self.assertRaises(ValueError):
            from lan.auth import parse_allowed_origins
            parse_allowed_origins("https://*.example")
        with self.assertRaises(ValueError):
            from lan.auth import parse_allowed_origins
            parse_allowed_origins("https://lan.example/path")
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            # 未配置 LAN_ALLOWED_ORIGINS 时，即使伪造 X-Forwarded-Proto/Host 也被拒 (403)。
            request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=403,
                headers={
                    "Origin": "https://lan.example",
                    "Sec-Fetch-Site": "same-origin",
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-Host": "lan.example",
                },
                body={"id": "dev-forged", "name": "伪造转发头"},
            )
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN,
                     allowed_origins="https://lan.example, https://lan.example:8443") as addr:
            request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                headers={"Origin": "https://lan.example", "Sec-Fetch-Site": "same-origin"},
                body={"id": "dev-https-ok", "name": "HTTPS 代理同源"},
            )
            request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=403,
                headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "same-origin"},
                body={"id": "dev-evil", "name": "非白名单源"},
            )
            request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=403,
                headers={"Origin": "https://lan.example", "Sec-Fetch-Site": "cross-site"},
                body={"id": "dev-cross", "name": "跨站标记"},
            )

        # 已配置普通模式：鉴权、URL 凭据拦截、同源校验、Content-Type 与体大小。
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            request_json(addr, "GET", "/healthz", expected=200)
            _, hdrs, _ = request_json(addr, "GET", "/api/overview", expected=401)
            self.assertIn("Bearer", hdrs.get("WWW-Authenticate", ""))
            request_json(addr, "GET", "/api/overview", token="wrong-token-value-12345", expected=401)
            request_json(addr, "GET", "/api/overview?token=bad", token=TEST_TOKEN, expected=400)
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=403,
                         headers={"Origin": "https://evil.example"}, body={"name": "跨站"})
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=403,
                         headers={"Origin": "null"}, body={"name": "空源"})
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=403,
                         headers={"Sec-Fetch-Site": "cross-site"}, body={"name": "跨站2"})
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=415,
                         headers={"Content-Type": "text/plain"}, body=b'{"name":"x"}')
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=413,
                         headers={"Content-Type": "application/json"}, body=b" " * (262144 + 10))
            # 同源合法写入通过。
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         headers={"Origin": f"http://{addr[0]}:{addr[1]}", "Sec-Fetch-Site": "same-origin"},
                         body={"id": "dev-ok", "name": "同源设备"})

    def test_backup_restore_and_newer_schema_guard(self):
        store = InventoryStore(self.data_dir)
        store.create_device({"id": "dev-bk", "name": "备份设备", "addresses": ["192.0.2.99"]})
        backup_file = Path(self.tmp.name) / "backup" / "lan-backup.db"
        store.backup_to(backup_file)
        self.assertTrue(backup_file.exists())

        restore_dir = Path(self.tmp.name) / "restored"
        restore_dir.mkdir()
        (restore_dir / "lan.db").write_bytes(backup_file.read_bytes())
        restored = InventoryStore(restore_dir, read_only=True)
        devs = restored.list_devices()
        self.assertEqual([d["id"] for d in devs], ["dev-bk"])

        # 未来高版本 schema 拒绝打开。
        future_dir = Path(self.tmp.name) / "future"
        future_dir.mkdir()
        conn = sqlite3.connect(str(future_dir / "lan.db"))
        conn.execute("PRAGMA user_version = 99")
        conn.close()
        with self.assertRaises(RuntimeError):
            InventoryStore(future_dir)

    def test_issue11_report_regressions(self):
        """复现并验证 #11 报告的四项问题修复。"""
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            # 1) 已确认 Windows 11 24H2 后收到较新 collected 但 Caption/ProductType 矛盾的报告：
            #    保留已确认快照、原观测时间、此前冲突、device.state 与独立服务；记录双方证据。
            request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                body={"id": "dev-w11", "name": "合成 Win11", "group": "服务主机"},
            )
            _, _, r1 = request_json(
                addr, "POST", "/api/devices/dev-w11/reports", token=TEST_TOKEN,
                body={
                    "revision": 1,
                    "provenance": "collected",
                    "source": "collector-a",
                    "reportedAt": "2027-01-01T12:00:00+00:00",
                    "report": {
                        "platform": "windows",
                        "os": {
                            "Caption": "Microsoft Windows 11 Pro",
                            "ProductType": 1,
                            "DisplayVersion": "24H2",
                            "BuildNumber": "26100",
                            "OSArchitecture": "64-bit",
                        },
                        "servicesCollected": True,
                        "services": [{"id": "svc-rdp-w11", "name": "RDP", "state": "running"}],
                    },
                },
            )
            w11 = r1["device"]
            self.assertEqual(w11["os"]["id"], "windows-11")
            self.assertEqual(w11["os"]["version"], "24H2")
            self.assertEqual(w11["os"]["confidence"], "confirmed")
            self.assertEqual(w11["state"], "unknown")
            self.assertEqual([s["id"] for s in w11["services"]], ["svc-rdp-w11"])

            # 先制造一条此前冲突（manual 覆盖），验证后续矛盾报告会保留这条旧冲突。
            _, _, r_prev = request_json(
                addr, "POST", "/api/devices/dev-w11/reports", token=TEST_TOKEN,
                body={
                    "revision": w11["revision"],
                    "provenance": "manual",
                    "source": "manual-note",
                    "reportedAt": "2027-01-01T12:30:00+00:00",
                    "report": {
                        "platform": "windows",
                        "os": {"Caption": "Microsoft Windows 10 Pro", "ProductType": 1, "BuildNumber": "19045"},
                    },
                },
            )
            self.assertEqual(r_prev["status"], "conflict")
            self.assertEqual(len(r_prev["device"]["os"]["conflicts"]), 1)

            # 较新 collected 但 Caption=Windows 11 且 ProductType=3 的矛盾报告（附带空服务清单不应破坏既有服务）。
            _, _, r_bad = request_json(
                addr, "POST", "/api/devices/dev-w11/reports", token=TEST_TOKEN,
                body={
                    "revision": r_prev["device"]["revision"],
                    "provenance": "collected",
                    "source": "collector-b",
                    "reportedAt": "2027-01-01T13:00:00+00:00",
                    "report": {
                        "platform": "windows",
                        "os": {
                            "Caption": "Microsoft Windows 11 Pro",
                            "ProductType": 3,
                            "DisplayVersion": "24H2",
                            "BuildNumber": "26100",
                        },
                        "servicesCollected": True,
                        "services": [],
                    },
                },
            )
            self.assertEqual(r_bad["status"], "conflict")
            self.assertFalse(r_bad["applied"])
            after_bad = r_bad["device"]
            self.assertEqual(after_bad["os"]["id"], "windows-11")
            self.assertEqual(after_bad["os"]["version"], "24H2")
            self.assertEqual(after_bad["os"]["confidence"], "confirmed")
            self.assertEqual(after_bad["os"]["source"], "collector-a")
            self.assertEqual(after_bad["os"]["at"], "2027-01-01T12:00:00+00:00")
            self.assertEqual(after_bad["seenAt"], "2027-01-01T12:00:00+00:00")
            self.assertEqual(after_bad["state"], "unknown")
            # 既有独立服务未被破坏。
            self.assertEqual([s["id"] for s in after_bad["services"]], ["svc-rdp-w11"])
            # 保留此前冲突并追加本次双证据冲突。
            self.assertEqual(len(after_bad["os"]["conflicts"]), 2)
            latest_c = after_bad["os"]["conflicts"][-1]
            self.assertEqual(latest_c["oldSource"], "collector-a")
            self.assertEqual(latest_c["oldAt"], "2027-01-01T12:00:00+00:00")
            self.assertEqual(latest_c["newSource"], "collector-b")
            self.assertEqual(latest_c["newAt"], "2027-01-01T13:00:00+00:00")
            self.assertEqual(latest_c["oldValue"]["version"], "24H2")
            self.assertEqual(latest_c["newValue"]["productType"], 3)

            # 后续正常无矛盾的较新 collected 升级仍可成功应用并保留历史记录。
            _, _, r_ok_upg = request_json(
                addr, "POST", "/api/devices/dev-w11/reports", token=TEST_TOKEN,
                body={
                    "revision": after_bad["revision"],
                    "provenance": "collected",
                    "source": "collector-a",
                    "reportedAt": "2027-01-01T14:00:00+00:00",
                    "report": {
                        "platform": "windows",
                        "os": {
                            "Caption": "Microsoft Windows 11 Pro",
                            "ProductType": 1,
                            "DisplayVersion": "25H2",
                            "BuildNumber": "26200",
                        },
                    },
                },
            )
            self.assertEqual(r_ok_upg["status"], "applied")
            self.assertTrue(r_ok_upg["applied"])
            self.assertEqual(r_ok_upg["device"]["os"]["version"], "25H2")
            self.assertEqual(r_ok_upg["device"]["os"]["conflicts"], [])
            # 独立服务仍保留。
            self.assertEqual([s["id"] for s in r_ok_upg["device"]["services"]], ["svc-rdp-w11"])

            # 2) 不同 ISO 时区偏移写法表示同一 UTC 瞬时 -> duplicate，无 revision 或观测变化，保留真实来源时间。
            request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                body={"id": "dev-tz", "name": "合成时区测试", "group": "服务主机"},
            )
            base_body = {
                "revision": 1,
                "provenance": "collected",
                "source": "tz-collector",
                "reportedAt": "2027-01-01T12:00:00+00:00",
                "report": {
                    "platform": "macos",
                    "hardwareModel": "Mac16,10",
                    "os": {"productName": "macOS", "productVersion": "15.4.1", "buildVersion": "24E263"},
                },
            }
            _, _, rt1 = request_json(addr, "POST", "/api/devices/dev-tz/reports", token=TEST_TOKEN, body=base_body)
            self.assertEqual(rt1["status"], "applied")
            # 3) hardwareModel 在设备详情与报告摘要中公开，且不自动修改商品型号 model。
            self.assertEqual(rt1["device"]["hardwareModel"], "Mac16,10")
            self.assertIsNone(rt1["device"]["model"])
            self.assertEqual(rt1["report"]["hardwareModel"], "Mac16,10")
            _, _, det_tz = request_json(addr, "GET", "/api/devices/dev-tz", token=TEST_TOKEN)
            self.assertEqual(det_tz["device"]["hardwareModel"], "Mac16,10")
            self.assertIsNone(det_tz["device"]["model"])
            self.assertEqual(det_tz["reports"][0]["hardwareModel"], "Mac16,10")

            # 改写为 +08:00 20:00（同一 UTC 瞬时）-> duplicate。
            dup_body = {**base_body, "revision": rt1["device"]["revision"], "reportedAt": "2027-01-01T20:00:00+08:00"}
            _, _, rt2 = request_json(addr, "POST", "/api/devices/dev-tz/reports", token=TEST_TOKEN, body=dup_body)
            self.assertEqual(rt2["status"], "duplicate")
            self.assertFalse(rt2["applied"])
            self.assertEqual(rt2["device"]["revision"], rt1["device"]["revision"])
            self.assertEqual(rt2["device"]["os"]["at"], "2027-01-01T12:00:00+00:00")
            self.assertEqual(rt2["report"]["reportedAt"], "2027-01-01T12:00:00+00:00")

            # 4) 兼容旧指纹：直接把 DB 中已有行的 fingerprint 改成旧值，再次以不同偏移提交仍识别为 duplicate。
            conn = sqlite3.connect(str(self.data_dir / "lan.db"))
            conn.execute("UPDATE reports SET fingerprint = 'legacy-raw-offset-fp' WHERE device_id = 'dev-tz'")
            conn.commit()
            conn.close()
            _, _, rt3 = request_json(addr, "POST", "/api/devices/dev-tz/reports", token=TEST_TOKEN, body=dup_body)
            self.assertEqual(rt3["status"], "duplicate")
            self.assertEqual(rt3["device"]["revision"], rt1["device"]["revision"])

            # 5) servicesCollected 与 services 语义矛盾校验（报告 + 设备 CRUD）。
            rev_tz = rt3["device"]["revision"]
            # servicesCollected=true 缺 services -> 422
            request_json(
                addr, "POST", "/api/devices/dev-tz/reports", token=TEST_TOKEN, expected=422,
                body={
                    "revision": rev_tz, "provenance": "collected", "source": "s",
                    "reportedAt": "2027-01-01T15:00:00+00:00",
                    "report": {"platform": "macos", "servicesCollected": True},
                },
            )
            # servicesCollected=false + services: [] -> 422
            request_json(
                addr, "POST", "/api/devices/dev-tz/reports", token=TEST_TOKEN, expected=422,
                body={
                    "revision": rev_tz, "provenance": "collected", "source": "s",
                    "reportedAt": "2027-01-01T15:00:00+00:00",
                    "report": {"platform": "macos", "servicesCollected": False, "services": []},
                },
            )
            # servicesCollected=false + 非空 services -> 422
            request_json(
                addr, "POST", "/api/devices/dev-tz/reports", token=TEST_TOKEN, expected=422,
                body={
                    "revision": rev_tz, "provenance": "collected", "source": "s",
                    "reportedAt": "2027-01-01T15:00:00+00:00",
                    "report": {"platform": "macos", "servicesCollected": False, "services": [{"name": "SSH"}]},
                },
            )
            # 未传 servicesCollected + 空 services: [] -> 422
            request_json(
                addr, "POST", "/api/devices/dev-tz/reports", token=TEST_TOKEN, expected=422,
                body={
                    "revision": rev_tz, "provenance": "collected", "source": "s",
                    "reportedAt": "2027-01-01T15:00:00+00:00",
                    "report": {"platform": "macos", "services": []},
                },
            )
            # 设备未受影响。
            _, _, det_after = request_json(addr, "GET", "/api/devices/dev-tz", token=TEST_TOKEN)
            self.assertEqual(det_after["device"]["revision"], rev_tz)
            # 创建设备时语义矛盾同样返回 422。
            request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=422,
                body={"name": "矛盾设备", "servicesCollected": True},
            )
            request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=422,
                body={"name": "矛盾设备2", "servicesCollected": False, "services": [{"name": "X"}]},
            )

    def test_service_ownership_and_freshness_regressions(self):
        """实证回归：手动 Home Assistant + 采集 SSH，更新/去重/空清单/新旧来源/同 ID/同名/重启回读 + 无时间/过期报告判定。"""
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            # 1) 用户手工登记设备与 Home Assistant 服务。
            _, _, created = request_json(
                addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                body={
                    "id": "dev-ha",
                    "name": "家庭主节点",
                    "group": "服务主机",
                    "services": [
                        {"id": "svc-ha", "name": "Home Assistant", "type": "应用",
                         "endpoint": "192.0.2.21:8123", "state": "registered", "source": "手动登记"}
                    ],
                },
            )
            rev = created["device"]["revision"]
            self.assertEqual(created["device"]["services"][0]["origin"], "manual")
            self.assertIsNone(created["device"]["services"][0]["managedSource"])

            # 2) collector-a 导入完整清单（仅 SSH）-> Home Assistant 必须保留。
            ssh_report = {
                "revision": rev,
                "provenance": "collected",
                "source": "collector-a",
                "reportedAt": "2027-01-01T12:00:00+00:00",
                "report": {
                    "platform": "linux",
                    "os": {"ID": "debian", "VERSION_ID": "12", "kernel": "6.1.0-30-amd64"},
                    "servicesCollected": True,
                    "services": [
                        {"id": "svc-ssh", "name": "SSH", "type": "系统服务",
                         "endpoint": "192.0.2.21:22", "state": "running", "version": "9.2"}
                    ],
                },
            }
            _, _, r1 = request_json(addr, "POST", "/api/devices/dev-ha/reports", token=TEST_TOKEN, body=ssh_report)
            self.assertEqual(r1["status"], "applied")
            by_id = {s["id"]: s for s in r1["device"]["services"]}
            self.assertEqual(set(by_id), {"svc-ha", "svc-ssh"})
            self.assertEqual(by_id["svc-ha"]["origin"], "manual")
            self.assertEqual(by_id["svc-ssh"]["origin"], "report")
            self.assertEqual(by_id["svc-ssh"]["managedSource"], "collector-a")
            rev = r1["device"]["revision"]

            # 3) 重复导入（UTC 等价偏移）-> duplicate，不删服务、不改 revision。
            _, _, r_dup = request_json(
                addr, "POST", "/api/devices/dev-ha/reports", token=TEST_TOKEN,
                body={**ssh_report, "revision": rev, "reportedAt": "2027-01-01T20:00:00+08:00"},
            )
            self.assertEqual(r_dup["status"], "duplicate")
            self.assertEqual(r_dup["device"]["revision"], rev)
            self.assertEqual({s["id"] for s in r_dup["device"]["services"]}, {"svc-ha", "svc-ssh"})

            # 4) collector-a 更新 SSH 版本并新增 Nginx -> 更新 SSH、新增 Nginx，保留 Home Assistant。
            _, _, r_upd = request_json(
                addr, "POST", "/api/devices/dev-ha/reports", token=TEST_TOKEN,
                body={
                    "revision": rev,
                    "provenance": "collected",
                    "source": "collector-a",
                    "reportedAt": "2027-01-01T12:02:00+00:00",
                    "report": {
                        "platform": "linux",
                        "servicesCollected": True,
                        "services": [
                            {"id": "svc-ssh", "name": "SSH", "version": "9.8", "state": "running"},
                            {"id": "svc-nginx", "name": "Nginx", "endpoint": "192.0.2.21:80", "state": "running"},
                        ],
                    },
                },
            )
            by_id = {s["id"]: s for s in r_upd["device"]["services"]}
            self.assertEqual(set(by_id), {"svc-ha", "svc-ssh", "svc-nginx"})
            self.assertEqual(by_id["svc-ssh"]["version"], "9.8")
            rev = r_upd["device"]["revision"]

            # 5) 新来源 collector-b 部分报告（未声明 servicesCollected）：新增 Docker，不删 collector-a 或手工服务。
            _, _, r_b = request_json(
                addr, "POST", "/api/devices/dev-ha/reports", token=TEST_TOKEN,
                body={
                    "revision": rev,
                    "provenance": "collected",
                    "source": "collector-b",
                    "reportedAt": "2027-01-01T12:03:00+00:00",
                    "report": {
                        "platform": "linux",
                        "services": [{"id": "svc-docker", "name": "Docker", "state": "running"}],
                    },
                },
            )
            self.assertEqual({s["id"] for s in r_b["device"]["services"]},
                             {"svc-ha", "svc-ssh", "svc-nginx", "svc-docker"})
            rev = r_b["device"]["revision"]

            # 6) 跨来源同 ID 冲突（collector-b 企图用 svc-ha 或 svc-ssh）-> 保留已有数据并标记 conflict。
            _, _, r_id_conf = request_json(
                addr, "POST", "/api/devices/dev-ha/reports", token=TEST_TOKEN,
                body={
                    "revision": rev,
                    "provenance": "collected",
                    "source": "collector-b",
                    "reportedAt": "2027-01-01T12:04:00+00:00",
                    "report": {
                        "platform": "linux",
                        "services": [
                            {"id": "svc-ha", "name": "Hijacked HA", "state": "stopped"},
                            {"id": "svc-ssh", "name": "Hijacked SSH", "state": "stopped"},
                        ],
                    },
                },
            )
            self.assertEqual(r_id_conf["status"], "conflict")
            self.assertFalse(r_id_conf["applied"])
            by_id = {s["id"]: s for s in r_id_conf["device"]["services"]}
            self.assertEqual(by_id["svc-ha"]["name"], "Home Assistant")
            self.assertEqual(by_id["svc-ssh"]["name"], "SSH")
            self.assertTrue(any(c["type"] == "service_id_conflict" for c in r_id_conf["conflicts"]))
            rev = r_id_conf["device"]["revision"]

            # 7) 同名/同入口但不同 ID -> 不盲合并，并给出告警提示。
            _, _, r_name_dup = request_json(
                addr, "POST", "/api/devices/dev-ha/reports", token=TEST_TOKEN,
                body={
                    "revision": rev,
                    "provenance": "collected",
                    "source": "collector-b",
                    "reportedAt": "2027-01-01T12:05:00+00:00",
                    "report": {
                        "platform": "linux",
                        "services": [
                            {"id": "svc-ha-discovered", "name": "Home Assistant",
                             "endpoint": "192.0.2.21:8123", "state": "running"},
                        ],
                    },
                },
            )
            self.assertIn("svc-ha", {s["id"] for s in r_name_dup["device"]["services"]})
            self.assertIn("svc-ha-discovered", {s["id"] for s in r_name_dup["device"]["services"]})
            self.assertTrue(any("未自动合并" in w for w in r_name_dup["warnings"]))
            rev = r_name_dup["device"]["revision"]

            # 8) collector-a 提交显式完整空清单（servicesCollected=true, services=[]）：
            #    仅清理 collector-a 的 svc-ssh/svc-nginx，保留手动 svc-ha 和 collector-b 的 svc-docker/svc-ha-discovered。
            _, _, r_empty_a = request_json(
                addr, "POST", "/api/devices/dev-ha/reports", token=TEST_TOKEN,
                body={
                    "revision": rev,
                    "provenance": "collected",
                    "source": "collector-a",
                    "reportedAt": "2027-01-01T12:06:00+00:00",
                    "report": {"platform": "linux", "servicesCollected": True, "services": []},
                },
            )
            self.assertEqual(r_empty_a["status"], "applied")
            self.assertEqual({s["id"] for s in r_empty_a["device"]["services"]},
                             {"svc-ha", "svc-docker", "svc-ha-discovered"})
            rev = r_empty_a["device"]["revision"]

        # 9) 重启回读确认持久化一致，且用户可通过 PUT 显式删除 Home Assistant。
        with serving(data_dir=self.data_dir, admin_token=TEST_TOKEN) as addr:
            _, _, det = request_json(addr, "GET", "/api/devices/dev-ha", token=TEST_TOKEN)
            self.assertEqual({s["id"] for s in det["device"]["services"]},
                             {"svc-ha", "svc-docker", "svc-ha-discovered"})
            remaining = [s for s in det["device"]["services"] if s["id"] != "svc-ha"]
            # 只保留需要传的字段（模拟前端 PUT）。
            put_services = [
                {k: s[k] for k in ("id", "name", "type", "version", "environment", "endpoint",
                                   "source", "at", "pinned", "state", "confirmation", "checks")}
                for s in remaining
            ]
            _, _, after_del = request_json(
                addr, "PUT", "/api/devices/dev-ha", token=TEST_TOKEN,
                body={"revision": det["device"]["revision"], "services": put_services},
            )
            self.assertEqual({s["id"] for s in after_del["device"]["services"]},
                             {"svc-docker", "svc-ha-discovered"})

            # 10) 无时间与过期报告不得误判在线/运行中，且明确标明过期。
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-fresh", "name": "新鲜度测试"})
            # 无时间报告：服务 state=running 必须降为 unknown，设备 state=unknown，freshness=unknown。
            _, _, r_notime = request_json(
                addr, "POST", "/api/devices/dev-fresh/reports", token=TEST_TOKEN,
                body={
                    "revision": 1, "provenance": "collected", "source": "s-notime",
                    "report": {
                        "platform": "linux",
                        "os": {"ID": "ubuntu", "VERSION_ID": "24.04"},
                        "servicesCollected": True,
                        "services": [{"id": "svc-nt", "name": "Web", "state": "running"}],
                    },
                },
            )
            nt_dev = r_notime["device"]
            self.assertEqual(nt_dev["state"], "unknown")
            self.assertEqual(nt_dev["freshness"], "unknown")
            self.assertIsNone(nt_dev["seenAt"])
            self.assertEqual(nt_dev["os"]["confidence"], "pending")
            self.assertEqual(nt_dev["services"][0]["state"], "unknown")
            self.assertEqual(nt_dev["services"][0]["confirmation"], "pending")

            # 明显过期报告（30 天前）：设备 state 仍为 unknown，freshness=stale，inventory=stale，
            # os.stale=True 且保留版本，service.stale=True、state=unknown、lastState=running。
            request_json(addr, "POST", "/api/devices", token=TEST_TOKEN, expected=201,
                         body={"id": "dev-stale", "name": "过期测试"})
            _, _, r_stale = request_json(
                addr, "POST", "/api/devices/dev-stale/reports", token=TEST_TOKEN,
                body={
                    "revision": 1, "provenance": "collected", "source": "s-stale",
                    "reportedAt": "2026-12-01T00:00:00+00:00",
                    "report": {
                        "platform": "linux",
                        "os": {"ID": "debian", "VERSION_ID": "12", "kernel": "6.1.0-30-amd64"},
                        "servicesCollected": True,
                        "services": [{"id": "svc-old", "name": "API", "state": "running"}],
                    },
                },
            )
            st_dev = r_stale["device"]
            self.assertEqual(st_dev["state"], "unknown")
            self.assertEqual(st_dev["freshness"], "stale")
            self.assertTrue(st_dev["stale"])
            self.assertEqual(st_dev["inventory"], "stale")
            self.assertTrue(st_dev["os"]["stale"])
            self.assertEqual(st_dev["os"]["version"], "12")
            self.assertTrue(st_dev["services"][0]["stale"])
            self.assertEqual(st_dev["services"][0]["state"], "unknown")
            self.assertEqual(st_dev["services"][0]["lastState"], "running")

            # 11) 旧表结构兼容：模拟不含 origin/managed_source 的旧 v1 库，升级后旧服务默认 manual 不被报告删除。
            legacy_dir = Path(self.tmp.name) / "legacy"
            legacy_dir.mkdir()
            lconn = sqlite3.connect(str(legacy_dir / "lan.db"))
            lconn.executescript("""
                CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL, note TEXT NOT NULL);
                CREATE TABLE devices (
                    id TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 1, name TEXT NOT NULL, kind TEXT,
                    device_group TEXT NOT NULL, model TEXT, photo TEXT, room TEXT, zone TEXT, slot TEXT,
                    connection TEXT, gateway TEXT, dns TEXT, state TEXT NOT NULL DEFAULT 'unknown', seen_at TEXT,
                    inventory TEXT NOT NULL DEFAULT 'uncollected', services_collected INTEGER NOT NULL DEFAULT 0,
                    services_collected_at TEXT, services_source TEXT, aliases_json TEXT NOT NULL DEFAULT '[]',
                    addresses_json TEXT NOT NULL DEFAULT '[]', os_json TEXT NOT NULL, notes TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE services (
                    id TEXT PRIMARY KEY, device_id TEXT NOT NULL, name TEXT NOT NULL, type TEXT,
                    version TEXT, environment TEXT, endpoint TEXT, source TEXT, at TEXT,
                    pinned INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'unknown',
                    confirmation TEXT NOT NULL DEFAULT 'manual', checks_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE links (
                    id TEXT PRIMARY KEY, from_device_id TEXT NOT NULL, to_device_id TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT 'manual', source TEXT, at TEXT
                );
                CREATE TABLE reports (
                    id TEXT PRIMARY KEY, device_id TEXT NOT NULL, fingerprint TEXT NOT NULL, source TEXT NOT NULL,
                    provenance TEXT NOT NULL, confirmation_status TEXT NOT NULL, reported_at TEXT,
                    received_at TEXT NOT NULL, applied INTEGER NOT NULL, status TEXT NOT NULL, summary TEXT NOT NULL,
                    conflicts_json TEXT NOT NULL DEFAULT '[]', payload_json TEXT NOT NULL
                );
                CREATE TABLE history_events (
                    id TEXT PRIMARY KEY, at TEXT NOT NULL, observed_at TEXT, device_id TEXT, service_id TEXT,
                    path_id TEXT, category TEXT NOT NULL, field TEXT, old_value_json TEXT, new_value_json TEXT,
                    source TEXT, text TEXT NOT NULL
                );
                INSERT INTO devices(id, name, device_group, os_json, created_at, updated_at)
                VALUES ('dev-leg', '旧库设备', '服务主机', '{}', '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00');
                INSERT INTO services(id, device_id, name, source, state, confirmation, created_at, updated_at)
                VALUES ('svc-leg-ha', 'dev-leg', 'Home Assistant', '手动登记', 'registered', 'manual',
                        '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00');
                PRAGMA user_version = 1;
            """)
            lconn.commit()
            lconn.close()
            lstore = InventoryStore(legacy_dir)
            lres = lstore.import_report("dev-leg", {
                "revision": 1, "provenance": "collected", "source": "collector-leg",
                "reportedAt": "2027-01-01T12:00:00+00:00",
                "report": {"platform": "linux", "servicesCollected": True, "services": []},
            })
            self.assertEqual([s["id"] for s in lres["device"]["services"]], ["svc-leg-ha"])
            self.assertEqual(lres["device"]["services"][0]["origin"], "manual")
