"""v0.4.0 后端单元测试：gateway_collector、probe_runner、diagnostics 与 /api/overview 集成。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import socket
import stat
import struct
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from lan.auth import RuntimeConfig
from lan.diagnostics import project_live_telemetry, read_json_snapshot
from lan.gateway_collector import (
    collect_mihomo_live,
    extract_mihomo_secret_from_config,
    main as gateway_main,
    parse_easytier_node_output,
    parse_easytier_peer_table,
    summarize_mihomo,
)
from lan.probe_runner import (
    HISTORY_LIMIT,
    main as probe_main,
    mint_preset_targets,
    probe_dns,
    probe_http,
    probe_tcp,
    run_probes,
)
from lan.server import Server


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


SAMPLE_EASYTIER_PEER_TABLE = """
┌───────────────────┬───────────────┬──────────┬─────────┬───────┬──────────┬──────────┬─────────┬───────────────────┬─────────┐
│ ipv4              │ hostname      │ cost     │ lat(ms) │ loss  │ rx       │ tx       │ tunnel  │ NAT               │ version │
├───────────────────┼───────────────┼──────────┼─────────┼───────┼──────────┼──────────┼─────────┼───────────────────┼─────────┤
│ 10.144.144.13/24  │ mint          │ Local    │ -       │ -     │ -        │ -        │ -       │ PortRestricted    │ 2.3.2   │
│ 10.144.144.1/24   │ relay-shouer  │ p2p      │ 92.99   │ 0.0%  │ 12.4 MB  │ 8.1 MB   │ tcp,udp │ NoPat             │ 2.3.2   │
│ 10.144.144.20/24  │ k70pro        │ relay(2) │ 148.00  │ 0.5%  │ 3.2 MB   │ 1.9 MB   │ udp     │ Symmetric         │ 2.3.1   │
└───────────────────┴───────────────┴──────────┴─────────┴───────┴──────────┴──────────┴─────────┴───────────────────┴─────────┘
"""


def _sample_mihomo_fixture(secret: str = "super-secret-value-999") -> dict:
    proxies = {
        "DIRECT": {"type": "Direct", "history": []},
        "Node-A": {"type": "Shadowsocks", "history": [{"time": "2027-01-02T00:00:00Z", "delay": 42}]},
        "Node-B": {"type": "Vmess", "history": [{"time": "2027-01-02T00:00:00Z", "delay": 88}]},
        "AI-Claude": {"type": "URLTest", "now": "Node-A", "history": []},
        "AI-Global": {"type": "Selector", "now": "Node-B", "history": [{"time": "2027-01-02T00:00:00Z", "delay": 75}]},
        "Auto-Fallback": {"type": "Fallback", "now": "Node-A", "history": []},
        "GLOBAL": {"type": "Selector", "now": "AI-Global", "history": []},
    }
    # 追加 18 个策略组以验证最多只输出 16 个
    for i in range(18):
        proxies[f"Group-{i:02d}"] = {"type": "Selector", "now": "DIRECT", "history": []}

    connections = [
        {"metadata": {"sourceIP": "192.168.31.203"}, "chains": ["Node-A", "AI-Claude"], "rule": "DomainSuffix", "rulePayload": "claude.ai"},
        {"metadata": {"sourceIP": "192.168.31.203"}, "chains": ["Node-A", "AI-Claude"], "rule": "DomainSuffix", "rulePayload": "claude.ai"},
        {"metadata": {"sourceIP": "192.168.31.203"}, "chains": ["DIRECT"], "rule": "GeoIP", "rulePayload": "CN"},
        {"metadata": {"sourceIP": "10.144.144.20"}, "chains": ["Node-B", "AI-Global"], "rule": "Match", "rulePayload": ""},
        # 以下非 RFC1918 地址必须被过滤
        {"metadata": {"sourceIP": "8.8.8.8"}, "chains": ["DIRECT"], "rule": "Match", "rulePayload": ""},
        {"metadata": {"sourceIP": "127.0.0.1"}, "chains": ["DIRECT"], "rule": "Match", "rulePayload": ""},
        {"metadata": {"sourceIP": "198.18.0.5"}, "chains": ["DIRECT"], "rule": "Match", "rulePayload": ""},
        {"metadata": {"sourceIP": "100.64.0.10"}, "chains": ["DIRECT"], "rule": "Match", "rulePayload": ""},
    ]
    return {
        "version": {"version": "v1.19.33", "meta": True},
        "configs": {"mode": "rule", "mixed-port": 7897, "allow-lan": True, "secret": secret},
        "proxies": {"proxies": proxies},
        "connections": {"uploadTotal": 12345, "downloadTotal": 67890, "connections": connections},
    }


def _make_dns_response(query_packet: bytes, *, answer_ip: str = "93.184.216.34", rcode: int = 0, txid_override: int | None = None) -> bytes:
    txid = struct.unpack("!H", query_packet[:2])[0]
    if txid_override is not None:
        txid = txid_override
    # 找 QNAME 结尾
    offset = 12
    while offset < len(query_packet) and query_packet[offset] != 0:
        offset += 1 + query_packet[offset]
    question = query_packet[12 : offset + 5]
    ancount = 1 if rcode == 0 else 0
    flags = 0x8180 | (rcode & 0x0F)
    header = struct.pack("!HHHHHH", txid, flags, 1, ancount, 0, 0)
    if rcode != 0:
        return header + question
    # 指向偏移 12 的压缩指针 + A 记录
    answer = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + ipaddress.IPv4Address(answer_ip).packed
    return header + question + answer


class _MiniDNSServer:
    def __init__(self, *, rcode: int = 0, wrong_txid: bool = False, answer_ip: str = "93.184.216.34", drop: bool = False):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.rcode = rcode
        self.wrong_txid = wrong_txid
        self.answer_ip = answer_ip
        self.drop = drop
        self._stop = False
        self._thread = Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def _run(self):
        while not self._stop:
            try:
                data, addr = self.sock.recvfrom(2048)
            except TimeoutError:
                continue
            except OSError:
                break
            if self.drop or len(data) < 12:
                continue
            txid_ov = (struct.unpack("!H", data[:2])[0] ^ 0xFFFF) if self.wrong_txid else None
            resp = _make_dns_response(data, answer_ip=self.answer_ip, rcode=self.rcode, txid_override=txid_ov)
            self.sock.sendto(resp, addr)

    def stop(self):
        self._stop = True
        self.sock.close()
        self._thread.join(timeout=1.0)


class GatewayCollectorTests(unittest.TestCase):
    def test_extract_mihomo_secret_from_config(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            cfg = root / "config.yaml"
            cfg.write_text("mixed-port: 7897\nsecret: 'my-secret''key'\nmode: rule\n", encoding="utf-8")
            self.assertEqual(extract_mihomo_secret_from_config(cfg), "my-secret'key")

            cfg2 = root / "config2.yaml"
            cfg2.write_text('secret: "abc-123" # inline comment\n', encoding="utf-8")
            self.assertEqual(extract_mihomo_secret_from_config(cfg2), "abc-123")

            cfg3 = root / "config3.yaml"
            cfg3.write_text("secret: rawtoken # comment\n", encoding="utf-8")
            self.assertEqual(extract_mihomo_secret_from_config(cfg3), "rawtoken")

            cfg4 = root / "config4.yaml"
            cfg4.write_text("mixed-port: 7897\n  secret: nested-not-top-level\n", encoding="utf-8")
            self.assertIsNone(extract_mihomo_secret_from_config(cfg4))

            link = root / "link.yaml"
            link.symlink_to(cfg)
            with self.assertRaises(ValueError):
                extract_mihomo_secret_from_config(link)

    def test_summarize_mihomo_filters_and_redacts_secret(self):
        secret = "ultra-secret-token-xyz"
        fix = _sample_mihomo_fixture(secret=secret)
        summary = summarize_mihomo(fix["version"], fix["configs"], fix["proxies"], fix["connections"])
        serialized = json.dumps(summary, ensure_ascii=False)
        self.assertNotIn(secret, serialized)
        self.assertNotIn("secret", summary)
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["version"], "v1.19.33")
        self.assertEqual(summary["mode"], "rule")
        self.assertEqual(summary["mixedPort"], 7897)
        self.assertTrue(summary["allowLan"])
        self.assertEqual(summary["activeConnections"], 8)
        self.assertEqual(summary["uploadTotal"], 12345)
        self.assertEqual(summary["downloadTotal"], 67890)
        self.assertLessEqual(len(summary["policyGroups"]), 16)
        self.assertEqual(len(summary["policyGroups"]), 16)

        groups_by_name = {g["name"]: g for g in summary["policyGroups"]}
        self.assertEqual(groups_by_name["AI-Claude"]["delayMs"], 42)
        self.assertEqual(groups_by_name["AI-Global"]["delayMs"], 75)

        flows_by_ip = {f["sourceIp"]: f for f in summary["clientFlows"]}
        self.assertEqual(set(flows_by_ip.keys()), {"192.168.31.203", "10.144.144.20"})
        self.assertEqual(flows_by_ip["192.168.31.203"]["connCount"], 3)
        self.assertIn("Node-A → AI-Claude", flows_by_ip["192.168.31.203"]["topChains"])
        self.assertIn("DomainSuffix:claude.ai", flows_by_ip["192.168.31.203"]["topRules"])

    def test_collect_mihomo_live_bearer_auth(self):
        secret = "live-test-bearer-99999"
        fixture = _sample_mihomo_fixture(secret=secret)

        class MockMihomo(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.headers.get("Authorization") != f"Bearer {secret}":
                    self.send_response(401)
                    self.end_headers()
                    return
                key = self.path.lstrip("/")
                if key not in fixture:
                    self.send_response(404)
                    self.end_headers()
                    return
                body = json.dumps(fixture[key]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), MockMihomo)
        t = Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            res = collect_mihomo_live(f"http://127.0.0.1:{srv.server_port}", secret=secret)
            self.assertTrue(res["ok"])
            self.assertEqual(res["version"], "v1.19.33")
            self.assertNotIn(secret, json.dumps(res))
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=1.0)

    def test_parse_easytier_peer_table_and_node(self):
        parsed = parse_easytier_peer_table(SAMPLE_EASYTIER_PEER_TABLE)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["local"], {
            "hostname": "mint",
            "virtualIp": "10.144.144.13",
            "natType": "PortRestricted",
            "version": "2.3.2",
        })
        self.assertEqual(len(parsed["peers"]), 2)
        p1, p2 = parsed["peers"]
        self.assertEqual(p1["ipv4"], "10.144.144.1")
        self.assertEqual(p1["hostname"], "relay-shouer")
        self.assertTrue(p1["isP2p"])
        self.assertFalse(p1["isRelay"])
        self.assertAlmostEqual(p1["latencyMs"], 92.99)
        self.assertAlmostEqual(p1["lossPct"], 0.0)
        self.assertEqual(p1["tunnel"], "tcp,udp")

        self.assertEqual(p2["ipv4"], "10.144.144.20")
        self.assertEqual(p2["cost"], "relay(2)")
        self.assertFalse(p2["isP2p"])
        self.assertTrue(p2["isRelay"])
        self.assertAlmostEqual(p2["latencyMs"], 148.0)
        self.assertAlmostEqual(p2["lossPct"], 0.5)
        self.assertEqual(p2["natType"], "Symmetric")

        node_txt = "Virtual IP: 10.144.144.13/24\nPublic IP: 203.0.113.5\nHostname: mint\nNAT Type: PortRestricted\nVersion: 2.3.2\n"
        node_info = parse_easytier_node_output(node_txt)
        self.assertEqual(node_info["virtualIp"], "10.144.144.13")
        self.assertNotIn("publicIp", node_info)
        self.assertNotIn("203.0.113.5", json.dumps(node_info))

    def test_gateway_cli_offline_fixtures_and_chmod(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            secret = "cli-secret-should-never-appear"
            mfix = root / "mihomo.json"
            mfix.write_text(json.dumps(_sample_mihomo_fixture(secret=secret)), encoding="utf-8")
            etfix = root / "peer.txt"
            etfix.write_text(SAMPLE_EASYTIER_PEER_TABLE, encoding="utf-8")
            out = root / "gw.json"

            rc = gateway_main([
                "--mihomo-fixture", str(mfix),
                "--easytier-peer-file", str(etfix),
                "--out", str(out),
            ])
            self.assertEqual(rc, 0)
            mode = stat.S_IMODE(out.stat().st_mode)
            self.assertEqual(mode, 0o644)
            text = out.read_text(encoding="utf-8")
            self.assertNotIn(secret, text)
            data = json.loads(text)
            self.assertEqual(data["schemaVersion"], 1)
            self.assertTrue(data["mihomo"]["ok"])
            self.assertTrue(data["easytier"]["ok"])
            self.assertEqual(len(data["easytier"]["peers"]), 2)


class ProbeRunnerTests(unittest.TestCase):
    def test_mint_preset_has_all_required_probes(self):
        ids = {t["id"] for t in mint_preset_targets()}
        expected = {
            "router-http", "dns-lan", "dns-core", "pac-http", "mihomo-proxy",
            "app-lan-panel", "app-open-webui", "app-magpie", "app-samba", "internet-exit",
        }
        self.assertEqual(ids, expected)

    def test_http_tcp_and_dns_loopback_probes(self):
        class MockHTTP(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path == "/ok":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"ok")
                elif self.path == "/redir":
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:1/never")
                    self.end_headers()
                elif self.path == "/unauth":
                    self.send_response(401)
                    self.end_headers()
                elif self.path == "/err":
                    self.send_response(500)
                    self.end_headers()
                else:
                    self.send_response(404)
                    self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), MockHTTP)
        t = Thread(target=srv.serve_forever, daemon=True)
        t.start()
        dns_ok = _MiniDNSServer(answer_ip="192.0.2.88").start()
        dns_nx = _MiniDNSServer(rcode=3).start()
        dns_bad_id = _MiniDNSServer(wrong_txid=True).start()
        dns_drop = _MiniDNSServer(drop=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_port}"
            self.assertEqual(probe_http(f"{base}/ok")["state"], "ok")
            r302 = probe_http(f"{base}/redir")
            self.assertEqual(r302["state"], "ok")
            self.assertEqual(r302["statusCode"], 302)
            self.assertEqual(probe_http(f"{base}/unauth")["state"], "ok")
            self.assertEqual(probe_http(f"{base}/err")["state"], "failed")
            self.assertEqual(probe_http(f"{base}/missing")["state"], "failed")
            self.assertEqual(probe_http(f"{base}/missing", ok_statuses={404})["state"], "ok")

            self.assertEqual(probe_tcp("127.0.0.1", srv.server_port)["state"], "ok")
            self.assertIsNotNone(probe_tcp("127.0.0.1", srv.server_port)["latencyMs"])

            # 使用刚关闭的端口测试 TCP 失败
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tmp_s:
                tmp_s.bind(("127.0.0.1", 0))
                closed_port = tmp_s.getsockname()[1]
            self.assertEqual(probe_tcp("127.0.0.1", closed_port, timeout=0.5)["state"], "failed")

            d_ok = probe_dns("127.0.0.1", dns_ok.port, timeout=1.0)
            self.assertEqual(d_ok["state"], "ok")
            self.assertIn("192.0.2.88", d_ok["detail"])
            self.assertEqual(probe_dns("127.0.0.1", dns_nx.port, timeout=1.0)["state"], "failed")
            self.assertEqual(probe_dns("127.0.0.1", dns_bad_id.port, timeout=1.0)["state"], "failed")
            self.assertEqual(probe_dns("127.0.0.1", dns_drop.port, timeout=0.3)["state"], "failed")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=1.0)
            dns_ok.stop()
            dns_nx.stop()
            dns_bad_id.stop()
            dns_drop.stop()

    def test_rolling_20_point_history_and_cli_chmod(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            state_file = root / "state.json"
            out = root / "probes.json"
            cfg = root / "targets.json"
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(5)
                port = listener.getsockname()[1]
                targets = [{"id": "local-tcp", "label": "Local TCP", "kind": "tcp", "host": "127.0.0.1", "port": port, "targetDeviceId": "mint", "serviceName": "lan-panel"}]
                cfg.write_text(json.dumps(targets), encoding="utf-8")
                for i in range(HISTORY_LIMIT + 5):
                    snap = run_probes(
                        targets,
                        vantage="host",
                        state_file=state_file,
                        collected_at=_iso(datetime(2027, 1, 2, 7, 0, i, tzinfo=UTC)),
                    )
                self.assertEqual(len(snap["probes"][0]["history"]), HISTORY_LIMIT)
                self.assertEqual(snap["probes"][0]["history"][0]["at"], _iso(datetime(2027, 1, 2, 7, 0, 5, tzinfo=UTC)))

                rc = probe_main(["--config", str(cfg), "--state-file", str(state_file), "--out", str(out)])
                self.assertEqual(rc, 0)
                self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o644)
                out_data = json.loads(out.read_text(encoding="utf-8"))
                self.assertEqual(out_data["vantage"], "host")
                self.assertEqual(len(out_data["probes"][0]["history"]), HISTORY_LIMIT)


class DiagnosticsAndIntegrationTests(unittest.TestCase):
    def _base_overview(self) -> dict:
        now = _iso(datetime.now(UTC))
        return {
            "mode": "live",
            "scenario": None,
            "updatedAt": now,
            "capabilities": {"inventoryWrite": True, "reportImport": True, "sshCollect": False},
            "devices": [
                {
                    "id": "router",
                    "name": "主路由",
                    "kind": "路由器",
                    "group": "网络设备",
                    "addresses": ["192.168.31.1"],
                    "state": "online",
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
                    "aliases": [],
                    "services": [
                        {"id": "svc-dns", "name": "mint-client-dns.service", "state": "running", "checks": []},
                        {"id": "svc-mihomo", "name": "mihomo.service", "state": "running", "checks": []},
                        {"id": "svc-panel", "name": "lan-panel", "state": "running", "checks": []},
                    ],
                },
                {
                    "id": "mac-mini",
                    "name": "bbben的Mac Mini",
                    "kind": "迷你主机",
                    "group": "服务主机",
                    "addresses": ["192.168.31.203"],
                    "state": "online",
                    "aliases": [],
                    "services": [],
                },
                {
                    "id": "k70pro",
                    "name": "K70 Pro",
                    "kind": "手机",
                    "group": "个人终端",
                    "addresses": ["10.144.144.20"],
                    "state": "online",
                    "aliases": [],
                    "services": [],
                },
            ],
            "links": [
                {"id": "manual-link-1", "from": "router", "to": "mac-mini", "label": "手工记录", "evidence": "manual"}
            ],
            "paths": [],
            "events": [],
        }

    def _fresh_gw(self) -> dict:
        return {
            "schemaVersion": 1,
            "collectedAt": _iso(datetime.now(UTC)),
            "ttlSeconds": 180,
            "stale": False,
            "errors": [],
            "mihomo": {
                "ok": True,
                "version": "v1.19.33",
                "mode": "rule",
                "mixedPort": 7897,
                "allowLan": True,
                "activeConnections": 12,
                "uploadTotal": 100,
                "downloadTotal": 200,
                "policyGroups": [{"name": "AI-Claude", "type": "URLTest", "now": "Node-A", "delayMs": 42}],
                "clientFlows": [{"sourceIp": "192.168.31.203", "connCount": 7, "topChains": ["Node-A → AI-Claude"], "topRules": ["DomainSuffix:claude.ai"]}],
            },
            "easytier": {
                "ok": True,
                "local": {"hostname": "mint", "virtualIp": "10.144.144.13", "natType": "PortRestricted", "version": "2.3.2"},
                "peers": [
                    {"ipv4": "10.144.144.1", "hostname": "relay-shouer", "cost": "p2p", "isP2p": True, "isRelay": False, "latencyMs": 93.0, "lossPct": 0.0, "rx": "1M", "tx": "1M", "tunnel": "udp", "natType": "NoPat", "version": "2.3.2"},
                    {"ipv4": "10.144.144.20", "hostname": "k70pro", "cost": "relay(2)", "isP2p": False, "isRelay": True, "latencyMs": 148.0, "lossPct": 0.0, "rx": "1M", "tx": "1M", "tunnel": "udp", "natType": "Symmetric", "version": "2.3.1"},
                ],
            },
            "defaultRoute": {"gateway": "192.168.31.1", "dev": "wlo1", "src": "192.168.31.60", "metric": 600},
            "services": {
                "mihomo.service": "active",
                "mint-client-dns.service": "active",
                "pac-proxy.service": "active",
                "easytier@default.service": "active",
            },
        }

    def _fresh_probes(self, *, dns_lan_state: str = "ok", dns_core_state: str = "ok") -> dict:
        at = _iso(datetime.now(UTC))
        hist = [{"at": at, "ok": True, "latencyMs": 2.5}]
        return {
            "schemaVersion": 1,
            "collectedAt": at,
            "ttlSeconds": 180,
            "stale": False,
            "vantage": "host",
            "probes": [
                {"id": "internet-exit", "label": "外网出口探测", "kind": "tcp", "targetDeviceId": None, "serviceName": None, "target": "223.5.5.5:53", "state": "ok", "latencyMs": 18.2, "detail": "ok", "at": at, "history": hist},
                {"id": "router-http", "label": "主路由 Web", "kind": "http", "targetDeviceId": "router", "serviceName": None, "target": "http://192.168.31.1/", "url": "http://192.168.31.1/", "state": "ok", "latencyMs": 4.1, "statusCode": 200, "detail": "HTTP 200", "at": at, "history": hist},
                {"id": "dns-lan", "label": "DNS 入口 (:53)", "kind": "dns", "targetDeviceId": "mint", "serviceName": "mint-client-dns", "target": "192.168.31.60:53", "state": dns_lan_state, "latencyMs": 1.2 if dns_lan_state == "ok" else None, "detail": "ok" if dns_lan_state == "ok" else "timeout", "at": at, "history": hist},
                {"id": "dns-core", "label": "Mihomo DNS (:1053)", "kind": "dns", "targetDeviceId": "mint", "serviceName": "mihomo", "target": "127.0.0.1:1053", "state": dns_core_state, "latencyMs": 2.4 if dns_core_state == "ok" else None, "detail": "ok" if dns_core_state == "ok" else "timeout", "at": at, "history": hist},
                {"id": "mihomo-proxy", "label": "Mihomo 混合端口", "kind": "tcp", "targetDeviceId": "mint", "serviceName": "mihomo", "target": "192.168.31.60:7897", "state": "ok", "latencyMs": 0.9, "detail": "ok", "at": at, "history": hist},
                {"id": "app-lan-panel", "label": "LAN Panel", "kind": "http", "targetDeviceId": "mint", "serviceName": "lan-panel", "target": "http://192.168.31.60:8765/healthz", "url": "http://192.168.31.60:8765/healthz", "state": "ok", "latencyMs": 3.0, "statusCode": 200, "detail": "HTTP 200", "at": at, "history": hist},
            ],
        }

    def test_read_json_snapshot_safety_and_staleness(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            now = datetime(2027, 1, 2, 8, 0, 0, tzinfo=UTC)

            fresh = root / "fresh.json"
            fresh.write_text(json.dumps({"collectedAt": _iso(now - timedelta(seconds=30)), "ttlSeconds": 180}), encoding="utf-8")
            self.assertFalse(read_json_snapshot(fresh, now_dt=now)["stale"])

            expired = root / "expired.json"
            expired.write_text(json.dumps({"collectedAt": _iso(now - timedelta(seconds=300)), "ttlSeconds": 180}), encoding="utf-8")
            self.assertTrue(read_json_snapshot(expired, now_dt=now)["stale"])

            symlink = root / "link.json"
            symlink.symlink_to(fresh)
            self.assertIsNone(read_json_snapshot(symlink, now_dt=now))

            big = root / "big.json"
            big.write_bytes(b'{"a": "' + b"x" * 270000 + b'"}')
            self.assertIsNone(read_json_snapshot(big, now_dt=now))

            bad = root / "bad.json"
            bad.write_text("{not-json", encoding="utf-8")
            self.assertIsNone(read_json_snapshot(bad, now_dt=now))

            self.assertIsNone(read_json_snapshot(root / "missing.json", now_dt=now))

    def test_fault_localization_and_read_time_projection(self):
        # 1. 健康态 + 拓扑投影
        projected = project_live_telemetry(self._base_overview(), self._fresh_gw(), self._fresh_probes())
        diag = projected["diagnostics"]
        self.assertEqual(diag["status"], "ok")
        self.assertEqual({p["id"] for p in diag["pills"]}, {"internet", "router", "mint", "mihomo", "dns", "easytier", "core-services"})

        devs = {d["id"]: d for d in projected["devices"]}
        self.assertIn("et-peer-relay-shouer", devs)
        self.assertTrue(devs["et-peer-relay-shouer"]["isProjected"])
        self.assertEqual(devs["et-peer-relay-shouer"]["kind"], "中转节点")
        self.assertEqual(devs["et-peer-relay-shouer"]["placement"]["zone"], "remote")
        # k70pro 已通过 IP 匹配，不重复生成 et-peer-k70pro
        self.assertNotIn("et-peer-k70pro", devs)

        links = {l["id"]: l for l in projected["links"]}
        self.assertIn("manual-link-1", links)
        self.assertEqual(links["live-route-mint-router"]["layer"], "route")
        self.assertEqual(links["live-proxy-mac-mini-mint"]["label"], "Mihomo · 7 连接")
        self.assertIn("live-access-mac-mini-router", links)
        self.assertEqual(links["live-overlay-et-peer-relay-shouer-mint"]["evidence"], "observed")
        self.assertEqual(links["live-overlay-k70pro-mint"]["evidence"], "configured")

        mint_svcs = {s["id"]: s for s in devs["mint"]["services"]}
        self.assertEqual(len(mint_svcs["svc-dns"]["checks"]), 1)
        self.assertEqual(len(mint_svcs["svc-mihomo"]["checks"]), 2)
        self.assertEqual(len(mint_svcs["svc-panel"]["probeHistory"]), 1)

        # 2. DNS 分裂故障 (:53 fail, :1053 ok)
        dns_split = project_live_telemetry(
            self._base_overview(),
            self._fresh_gw(),
            self._fresh_probes(dns_lan_state="failed", dns_core_state="ok"),
        )
        self.assertEqual(dns_split["diagnostics"]["status"], "degraded")
        self.assertIn(":53", dns_split["diagnostics"]["headline"])
        self.assertIn(":1053", dns_split["diagnostics"]["headline"])

        # 3. 全部过期 -> unknown
        stale_gw = {**self._fresh_gw(), "stale": True}
        stale_pb = {**self._fresh_probes(), "stale": True}
        all_stale = project_live_telemetry(self._base_overview(), stale_gw, stale_pb)
        self.assertEqual(all_stale["diagnostics"]["status"], "unknown")

    def test_server_overview_integration_without_db_mutation(self):
        token = "v04-integration-token-0123456789"
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            gw_file = root / "gateway.json"
            pb_file = root / "probes.json"
            gw_file.write_text(json.dumps(self._fresh_gw()), encoding="utf-8")
            pb_file.write_text(json.dumps(self._fresh_probes()), encoding="utf-8")

            with Server(0, data_dir=data_dir, admin_token=token, gateway_file=gw_file, probes_file=pb_file) as srv:
                t = Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01})
                t.start()
                try:
                    # 写入 mint 和 router 设备
                    for payload in (
                        {"id": "router", "name": "主路由", "kind": "路由器", "group": "网络设备", "addresses": ["192.168.31.1"]},
                        {"id": "mint", "name": "mint", "kind": "服务器", "group": "服务主机", "addresses": ["192.168.31.60", "10.144.144.13"], "services": [{"id": "svc-dns", "name": "mint-client-dns.service", "type": "网络功能", "state": "running"}]},
                    ):
                        conn = HTTPConnection(*srv.server_address, timeout=3)
                        conn.request(
                            "POST",
                            "/api/devices",
                            body=json.dumps(payload).encode("utf-8"),
                            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                        )
                        resp = conn.getresponse()
                        resp.read()
                        conn.close()
                        self.assertEqual(resp.status, 201)

                    conn = HTTPConnection(*srv.server_address, timeout=3)
                    conn.request("GET", "/api/overview", headers={"Authorization": f"Bearer {token}"})
                    resp = conn.getresponse()
                    overview = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                    self.assertEqual(resp.status, 200)
                    self.assertIn("gateway", overview)
                    self.assertIn("probes", overview)
                    self.assertEqual(overview["diagnostics"]["status"], "ok")
                    self.assertTrue(any(d["id"] == "et-peer-relay-shouer" for d in overview["devices"]))

                    # 确认 SQLite 绝未被 GET 写入投影节点
                    persisted_ids = {d["id"] for d in srv.dispatcher.store.list_devices()}
                    self.assertEqual(persisted_ids, {"router", "mint"})
                finally:
                    srv.shutdown()
                    t.join(timeout=1.0)

    def test_demo_mode_ignores_gateway_and_probes_env(self):
        with patch.dict(os.environ, {"LAN_GATEWAY_FILE": "/tmp/gw.json", "LAN_PROBES_FILE": "/tmp/pb.json"}):
            cfg = RuntimeConfig.from_env(demo=True)
            self.assertIsNone(cfg.gateway_file)
            self.assertIsNone(cfg.probes_file)

    def test_compose_passes_v04_env_vars(self):
        raw = (Path(__file__).resolve().parents[1] / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("LAN_GATEWAY_FILE: ${LAN_GATEWAY_FILE:-}", raw)
        self.assertIn("LAN_PROBES_FILE: ${LAN_PROBES_FILE:-}", raw)
        self.assertIn("ghcr.io/mike666wq/lan-panel:v0.4.0", raw)


if __name__ == "__main__":
    unittest.main()
