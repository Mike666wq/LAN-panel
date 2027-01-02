from datetime import datetime, timedelta
import unittest

from lan.demo import SCENARIOS, overview


def by_id(items):
    return {item["id"]: item for item in items}


class OverviewTests(unittest.TestCase):
    def test_references_and_timestamps(self):
        baseline = None
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                data = overview(scenario)
                self.assertEqual((data["mode"], data["scenario"]), ("demo", scenario))
                updated = datetime.fromisoformat(data["updatedAt"])
                self.assertIsNotNone(updated.utcoffset())
                for key in ("devices", "links", "paths", "events"):
                    self.assertEqual(len(by_id(data[key])), len(data[key]))
                devices = by_id(data["devices"])
                paths = by_id(data["paths"])
                owners = {}
                checked = set()

                def check_time(value):
                    timestamp = datetime.fromisoformat(value)
                    self.assertIsNotNone(timestamp.utcoffset())
                    self.assertLessEqual(timestamp, updated)

                for device in devices.values():
                    check_time(device["seenAt"])
                    system = device["os"]
                    if system["at"]:
                        check_time(system["at"])
                        self.assertIn("演示", system["source"])
                    for service in device["services"]:
                        sid = service["id"]
                        self.assertNotIn(sid, owners)
                        owners[sid] = device["id"]
                        check_time(service["at"])
                        self.assertIn("演示", service["source"])
                        for check in service["checks"]:
                            pid = check["pathId"]
                            self.assertNotIn(pid, checked)
                            checked.add(pid)
                            path = paths[pid]
                            self.assertEqual(path["serviceId"], sid)
                            self.assertEqual(check["location"], devices[path["from"]]["name"])
                            for key in ("at", "target", "protocol", "state"):
                                self.assertEqual(check[key], path[key])
                self.assertEqual(checked, set(paths))
                for link in data["links"]:
                    self.assertIn(link["from"], devices)
                    self.assertIn(link["to"], devices)
                    self.assertIn("演示", link["source"])
                    check_time(link["at"])
                for path in paths.values():
                    check_time(path["at"])
                    hops = path["hops"]
                    self.assertEqual(hops[0]["deviceId"], path["from"])
                    self.assertIn(owners[path["serviceId"]], {h["deviceId"] for h in hops})
                    for hop in hops:
                        if hop["deviceId"]:
                            self.assertIn(hop["deviceId"], devices)
                        self.assertIn("演示", hop["source"])
                        check_time(hop["at"])
                    results = [h for h in hops if h["evidence"] == "probed"]
                    self.assertEqual([h["state"] for h in results], [path["state"]])
                for event in data["events"]:
                    check_time(event["at"])
                    self.assertIn(event["deviceId"], devices)
                    if event["serviceId"]:
                        self.assertEqual(owners[event["serviceId"]], event["deviceId"])
                    if event["pathId"]:
                        self.assertEqual(paths[event["pathId"]]["serviceId"], event["serviceId"])
                identity = (list(devices), list(owners.items()), list(paths), list(by_id(data["links"])))
                if baseline is None:
                    baseline = identity
                self.assertEqual(identity, baseline)

    def test_inventory_and_dns(self):
        data = overview()
        self.assertEqual(data["scenario"], "dns")
        devices = by_id(data["devices"])
        mint = devices["mint"]
        self.assertEqual(mint["addresses"], ["192.168.1.60", "10.42.0.60"])
        self.assertEqual(mint["model"], "华硕无畏二合一")
        self.assertEqual(mint["photo"], "asus-vivobook-2in1")
        self.assertEqual(mint["os"]["id"], "linuxmint")
        self.assertEqual(mint["os"]["name"], "Linux Mint")
        self.assertIsNone(mint["os"]["version"])
        self.assertEqual(mint["os"]["confidence"], "confirmed")
        self.assertIsNone(mint["os"]["kernel"])
        self.assertEqual({r["role"] for r in mint["networkRoles"]},
                         {"proxy_node", "dns_server", "overlay_node"})
        self.assertEqual(len(mint["services"]), 12)
        laptop = devices["laptop"]
        self.assertEqual(laptop["model"], "华硕天选 5 Pro")
        self.assertEqual(laptop["photo"], "asus-tianxuan-5-pro")
        self.assertIsNone(laptop["os"]["id"])
        self.assertIsNone(laptop["os"]["name"])
        self.assertIsNone(laptop["os"]["version"])
        self.assertEqual(laptop["os"]["confidence"], "unknown")
        self.assertIsNone(laptop["os"]["at"])
        self.assertIsNone(devices["unknown"]["photo"])
        self.assertIsNone(devices["unknown"]["os"]["id"])
        self.assertEqual(devices["unknown"]["inventory"], "uncollected")
        self.assertEqual(devices["mini"]["photo"], "mac-mini-m4")
        self.assertEqual(devices["desktop"]["os"]["id"], "windows-11")
        entry = mint["services"][-1]
        self.assertEqual(entry["id"], "dns-entry")
        client = next(c for c in entry["checks"] if c["pathId"] == "dns-lan")
        local, = by_id(mint["services"])["dns-core"]["checks"]
        self.assertEqual(client["state"], "failed")
        self.assertIn("超时", client["detail"])
        self.assertIn(":53", client["target"])
        self.assertEqual(local["state"], "ok")
        self.assertIn("应答", local["detail"])
        self.assertIn(":1053", local["target"])
        self.assertEqual(client["target"].split(" · ")[1], local["target"].split(" · ")[1])
        self.assertNotEqual(client["location"], local["location"])
        self.assertNotEqual(client["pathId"], local["pathId"])
        self.assertIn("unknown", [h["state"] for h in by_id(data["paths"])["dns-lan"]["hops"]])

    def test_normal_and_remote(self):
        normal = overview("normal")
        self.assertTrue(all(p["state"] == "ok" for p in normal["paths"]))
        for device in normal["devices"]:
            for service in device["services"]:
                self.assertEqual(service["state"], "running")
                self.assertTrue(all(c["state"] == "ok" for c in service["checks"]))
        remote = overview("remote")
        mint = by_id(remote["devices"])["mint"]
        container = by_id(mint["services"])["dashboard"]
        self.assertEqual((container["environment"], container["state"]), ("容器", "running"))
        lan, external = container["checks"]
        self.assertEqual((lan["state"], external["state"]), ("ok", "failed"))
        self.assertIn("200", lan["detail"])
        self.assertIn("502", external["detail"])
        self.assertEqual([p["id"] for p in remote["paths"] if p["state"] == "failed"], ["docker-remote"])

    def test_stale(self):
        data = overview("stale")
        updated = datetime.fromisoformat(data["updatedAt"])
        mint = by_id(data["devices"])["mint"]
        self.assertEqual(mint["inventory"], "stale")
        self.assertEqual(updated - datetime.fromisoformat(mint["os"]["at"]), timedelta(minutes=15))
        self.assertEqual(mint["os"]["id"], "linuxmint")
        self.assertEqual(mint["os"]["name"], "Linux Mint")
        self.assertIsNone(mint["os"]["version"])
        self.assertIn(mint["os"]["at"], data["events"][0]["text"])
        for device in data["devices"]:
            self.assertEqual(device["state"], "unknown")
            for service in device["services"]:
                self.assertEqual(service["state"], "unknown")
                for check in service["checks"]:
                    self.assertEqual(check["state"], "stale")
                    self.assertIn("上次结果", check["detail"])
        self.assertTrue(all(p["state"] == "stale" for p in data["paths"]))

    def test_route_steps(self):
        paths = by_id(overview("normal")["paths"])
        expected = {
            "direct": ["主路由", "互联网"],
            "transparent": [".60", "2022", "转发守卫", "Meta TUN", "Mihomo", "主路由"],
            "pac-download": ["8080"], "pac-direct": ["DIRECT", "主路由"],
            "pac-proxy": ["PROXY", "7897", "代理节点"],
            "desktop-tun": ["本地 TUN", "SOCKS5", "7897"], "explicit": ["应用代理", "7897"],
            "dns-lan": ["53", "dnsmasq", "1053", "Mihomo DNS", "上游"],
            "p2p": ["P2P", "10.42.0.60"], "relay": ["中转", "10.42.0.60"],
            "exit": ["et0", "Meta TUN"], "subnet": ["et0 → wlo1", "SNAT", "文件共享"],
            "home": ["mapdns", "SOCKS5", "端口转发", "7897"],
            "uu-proxy": ["7898", "转发设备", "7897"], "uu-dns": ["15353", "转发设备", "53"],
            "docker-lan": ["同网段", "3000", "端口映射", "容器看板"],
            "docker-remote": ["中转", "反向代理", "3000", "端口映射", "容器看板"],
        }
        for pid, steps in expected.items():
            with self.subTest(path=pid):
                labels = iter(h["label"] for h in paths[pid]["hops"])
                for step in steps:
                    self.assertTrue(any(step in label for label in labels), step)
