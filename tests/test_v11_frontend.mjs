import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {
  formatLatencyMs,
  formatLatency,
  formatVitalDisplayValue,
} from "../web/js/format.js";
import {
  formatTrafficBytesCompact,
  partitionProbesForPanel,
  partitionPolicyGroups,
  buildHeartbeatBars,
} from "../web/js/command-panel.js";

function testFormatLatencyMs() {
  assert.equal(formatLatencyMs(0), "<1 ms");
  assert.equal(formatLatencyMs(0.3), "<1 ms");
  assert.equal(formatLatencyMs(0.99), "<1 ms");
  assert.equal(formatLatencyMs(1), "1.0 ms");
  assert.equal(formatLatencyMs(7.5), "7.5 ms");
  assert.equal(formatLatencyMs(10), "10 ms");
  assert.equal(formatLatencyMs(72.4), "72 ms");
  assert.equal(formatLatencyMs(148.6), "149 ms");
  assert.equal(formatLatencyMs(null), "—");
  assert.equal(formatLatencyMs(undefined), "—");
  assert.equal(formatLatencyMs(""), "—");
  assert.equal(formatLatencyMs(NaN), "—");
  assert.equal(formatLatencyMs(-2), "—");
  assert.equal(formatLatencyMs(true), "—");

  // formatLatency delegates to formatLatencyMs
  assert.equal(formatLatency(0.4), "<1 ms");
  assert.equal(formatLatency(7.5), "7.5 ms");
  assert.equal(formatLatency(72.4), "72 ms");
  assert.equal(formatLatency(null), "—");
}

function testFormatVitalDisplayValue() {
  assert.equal(formatVitalDisplayValue("0ms"), "<1 ms");
  assert.equal(formatVitalDisplayValue("0.4ms"), "<1 ms");
  assert.equal(formatVitalDisplayValue("0.4 ms"), "<1 ms");
  assert.equal(formatVitalDisplayValue("7.5ms"), "7.5 ms");
  assert.equal(formatVitalDisplayValue("72ms"), "72 ms");
  assert.equal(formatVitalDisplayValue("114连"), "114连");
  assert.equal(formatVitalDisplayValue("正常"), "正常");
  assert.equal(formatVitalDisplayValue(""), "");
  assert.equal(formatVitalDisplayValue(null), "");
}

function testHeartbeatSubMsTitle() {
  const bars = buildHeartbeatBars([{ at: "2027-01-02T10:00:00Z", ok: true, latencyMs: 0.4 }], 1);
  assert.equal(bars.length, 1);
  assert.match(bars[0].title, /<1 ms/);
}

function testTrafficCompactFormatting() {
  assert.equal(formatTrafficBytesCompact(22.36 * 1024 * 1024 * 1024), "22.4 GB");
  assert.equal(formatTrafficBytesCompact(75.82 * 1024 * 1024 * 1024), "75.8 GB");
  assert.equal(formatTrafficBytesCompact(12 * 1024 * 1024), "12.0 MB");
  assert.equal(formatTrafficBytesCompact(null), "—");
}

function testPartitionProbesForPanel() {
  const probes = [
    { id: "samba", label: "Samba", state: "ok" },
    { id: "magpie", label: "Magpie", state: "ok" },
    { id: "ssh", label: "SSH", state: "ok" },
    { id: "tail", label: "Misc App", state: "ok" },
    { id: "router", label: "主路由 Web", state: "ok" },
    { id: "dns", label: "DNS 入口 (:53)", state: "ok" },
    { id: "mihomo", label: "Mihomo 混合端口", state: "ok" },
    { id: "panel", label: "LAN Panel", state: "ok" },
    { id: "webui", label: "Open WebUI", state: "ok" },
    { id: "exit", label: "外网出口探测", state: "ok" },
  ];
  const res = partitionProbesForPanel(probes, { limit: 6 });
  assert.equal(res.primary.length, 6);
  assert.equal(res.secondary.length, 4);
  assert.equal(res.secondaryAllOk, true);
  assert.deepEqual(
    res.primary.map((p) => p.id),
    ["router", "dns", "mihomo", "panel", "webui", "exit"],
  );

  // Failed probe always auto-promoted even when 6 priority probes are healthy
  const withFail = [...probes, { id: "broken", label: "Backup Cron", state: "failed" }];
  const resFail = partitionProbesForPanel(withFail, { limit: 6 });
  assert.equal(resFail.primary[0].id, "broken");
  assert.equal(resFail.primary.length, 6);
  assert.equal(resFail.secondary.length, 5);

  // Unknown probe in secondary flips secondaryAllOk to false
  const withUnknown = [...probes, { id: "unk", label: "Unknown Svc", state: "unknown" }];
  const resUnk = partitionProbesForPanel(withUnknown, { limit: 6 });
  assert.equal(resUnk.secondaryAllOk, false);
}

function testPartitionPolicyGroups() {
  const groups = Array.from({ length: 8 }, (_, i) => ({ name: `G${i + 1}`, now: `N${i + 1}` }));
  const res = partitionPolicyGroups(groups, { limit: 5 });
  assert.equal(res.visible.length, 5);
  assert.equal(res.hiddenCount, 3);
  assert.equal(res.total, 8);
}

function testLegendAndSecurityGuards() {
  const root = process.cwd();
  const html = fs.readFileSync(path.join(root, "web/index.html"), "utf8");
  assert.match(html, /is-overlay"><\/i>EasyTier 组网/);
  assert.match(html, /is-proxy"><\/i>Mihomo 代理/);
  assert.match(html, /is-route"><\/i>默认出口/);
  assert.match(html, /is-access"><\/i>局域网接入/);
  assert.match(html, /is-failed"><\/i>异常/);

  for (const rel of [
    "web/js/app.js",
    "web/js/command-panel.js",
    "web/js/detail.js",
    "web/js/format.js",
  ]) {
    const src = fs.readFileSync(path.join(root, rel), "utf8");
    assert.equal(/\binnerHTML\b/.test(src), false, `${rel} must not use innerHTML`);
    assert.equal(/\blocalStorage\.setItem\([^)]*token/i.test(src), false, `${rel} must not persist tokens in localStorage`);
  }
}

testFormatLatencyMs();
testFormatVitalDisplayValue();
testHeartbeatSubMsTitle();
testTrafficCompactFormatting();
testPartitionProbesForPanel();
testPartitionPolicyGroups();
testLegendAndSecurityGuards();
console.log("test_v11_frontend: ALL PASSED");
