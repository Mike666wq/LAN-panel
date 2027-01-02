import assert from "node:assert/strict";
import { resolveModelKey } from "../web/js/models.js";
import {
  buildHeartbeatBars,
  findMatchingProbe,
  formatTrafficBytes,
  computeLinkVisualStyle,
  isHiddenOfflineUnknown,
  countHiddenOfflineUnknown,
} from "../web/js/command-panel.js";
import { fetchOverview } from "../web/js/api.js";

function testResolveModelKeySmartMatching() {
  // Real mint Mac mini (observedHostname & hardwareModel -> mac-mini-m4 GLB in manifest.json)
  assert.equal(
    resolveModelKey({
      id: "dev-18dbb7e61443",
      name: "未知终端 (1443)",
      discovery: { observedHostname: "bbben的Mac Mini" },
    }),
    "mac-mini-m4",
  );
  assert.equal(
    resolveModelKey({
      id: "dev-mac18",
      name: "未知终端",
      hardwareModel: "Mac18,5",
    }),
    "mac-mini-m4",
  );
  assert.equal(
    resolveModelKey({
      id: "dev-mac-old",
      name: "Mac mini 2018",
    }),
    "mac-mini-2018",
  );
  assert.equal(resolveModelKey({ id: "dev-mb1", name: "MacBook M1" }), "macbook-m1");
  assert.equal(resolveModelKey({ id: "dev-mb2", name: "MacBook Air" }), "macbook-m1");
  assert.equal(resolveModelKey({ id: "dev-mb3", name: "MacBook Pro" }), "macbook-m1");
  assert.equal(resolveModelKey({ id: "dev-mb4", model: "MacBookAir10,1" }), "macbook-m1");
  assert.equal(resolveModelKey({ id: "dev-mb5", model: "MacBookPro17,1" }), "macbook-m1");
  assert.equal(resolveModelKey({ id: "dev-mb6", name: "Apple M1" }), "macbook-m1");
  assert.equal(resolveModelKey({ id: "dev-mm1", name: "Mac mini M1" }), "mac-mini-m4");

  // Phones & EasyTier relay nodes
  assert.equal(
    resolveModelKey({
      id: "et-k70pro",
      name: "k70pro",
      group: "远程节点",
    }),
    "galaxy-s24-ultra",
  );
  assert.equal(
    resolveModelKey({
      id: "dev-iphone",
      name: "iPhone",
    }),
    "iphone-15-pro",
  );
  assert.equal(
    resolveModelKey({
      id: "dev-generic-phone",
      name: "My Phone",
    }),
    "phone",
  );
  assert.equal(
    resolveModelKey({
      id: "et-relay-shouer",
      name: "relay-shouer",
      group: "远程节点",
    }),
    "relay",
  );
  assert.equal(
    resolveModelKey({
      id: "dev-rtr",
      name: "小米路由器",
    }),
    "xiaomi-be3600",
  );
  // Explicit photo whitelist still wins
  assert.equal(
    resolveModelKey({
      id: "x",
      name: "relay-shouer",
      photo: "server",
    }),
    "server",
  );
}

function testBuildHeartbeatBars() {
  const empty = buildHeartbeatBars([], 12);
  assert.equal(empty.length, 12);
  assert.ok(empty.every((b) => b.state === "empty"));

  const bars = buildHeartbeatBars(
    [
      { at: "2027-01-02T10:00:00Z", ok: true, latencyMs: 12.4 },
      { at: "2027-01-02T10:01:00Z", ok: false, latencyMs: null },
      { at: "2027-01-02T10:02:00Z", ok: true, latencyMs: 8.9 },
    ],
    6,
  );
  assert.equal(bars.length, 6);
  assert.equal(bars[0].state, "empty");
  assert.equal(bars[2].state, "empty");
  assert.equal(bars[3].state, "ok");
  assert.equal(bars[3].latencyMs, 12);
  assert.equal(bars[4].state, "err");
  assert.equal(bars[5].state, "ok");
  assert.equal(bars[5].latencyMs, 9);
}

function testFindMatchingProbe() {
  const ov = {
    probes: {
      probes: [
        { id: "open-webui", label: "Open WebUI", targetDeviceId: "mint", serviceName: "open-webui", latencyMs: 14, history: [{ ok: true, latencyMs: 14 }] },
        { id: "dns-53", label: "DNS :53", targetDeviceId: "mint", serviceName: "mint-client-dns", latencyMs: 2, history: [] },
      ],
    },
  };
  assert.equal(findMatchingProbe(ov, { deviceId: "mint", serviceName: "open-webui" })?.id, "open-webui");
  assert.equal(findMatchingProbe(ov, { deviceId: "mint", serviceName: "mint-client-dns" })?.latencyMs, 2);
  assert.equal(findMatchingProbe(ov, { deviceId: "router", serviceName: "open-webui" }), null);
  assert.equal(findMatchingProbe({}, { deviceId: "mint", serviceName: "open-webui" }), null);
}

function testComputeLinkVisualStyle() {
  const proxy = computeLinkVisualStyle({ layer: "proxy", label: "Mihomo · 42连", evidence: "observed" });
  assert.equal(proxy.kind, "proxy");
  assert.equal(proxy.cssColor, "#7c3aed");
  assert.equal(proxy.dashed, false);
  assert.equal(proxy.isKeyLink, true);
  assert.equal(proxy.labelText, "Mihomo · 42连");

  const p2p = computeLinkVisualStyle({ layer: "overlay", label: "P2P", latencyMs: 92.8, evidence: "observed" });
  assert.equal(p2p.kind, "overlay");
  assert.equal(p2p.cssColor, "#0d9488");
  assert.equal(p2p.dashed, false);
  assert.equal(p2p.isRelay, false);
  assert.equal(p2p.labelText, "P2P 93ms");

  const relay = computeLinkVisualStyle({ layer: "overlay", label: "Relay", latencyMs: 148, evidence: "configured" });
  assert.equal(relay.kind, "overlay");
  assert.equal(relay.cssColor, "#d97706");
  assert.equal(relay.dashed, true);
  assert.equal(relay.isRelay, true);
  assert.equal(relay.labelText, "Relay 148ms");

  const route = computeLinkVisualStyle({ layer: "route", label: "默认出口", evidence: "observed" });
  assert.equal(route.kind, "route");
  assert.equal(route.cssColor, "#2563eb");
  assert.equal(route.dashed, false);
  assert.equal(route.isKeyLink, true);

  const access = computeLinkVisualStyle({ layer: "access", evidence: "observed" });
  assert.equal(access.kind, "access");
  assert.equal(access.isKeyLink, false);
}

function testOfflineUnknownDeclutter() {
  const ov = {
    mode: "live",
    devices: [
      { id: "mint", state: "online", discovery: null },
      { id: "mac", state: "online", discovery: { tracked: true, confirmation: "pending", presence: "online" } },
      { id: "unk1", state: "offline", discovery: { tracked: true, confirmation: "pending", presence: "offline" } },
      { id: "unk2", state: "unknown", discovery: { tracked: true, confirmation: "pending", presence: "unknown" } },
      { id: "et1", state: "online", isProjected: true, discovery: null },
    ],
  };
  assert.equal(isHiddenOfflineUnknown(ov.devices[0], ov, true), false);
  assert.equal(isHiddenOfflineUnknown(ov.devices[1], ov, true), false);
  assert.equal(isHiddenOfflineUnknown(ov.devices[2], ov, true), true);
  assert.equal(isHiddenOfflineUnknown(ov.devices[3], ov, true), true);
  assert.equal(isHiddenOfflineUnknown(ov.devices[4], ov, true), false);
  assert.equal(isHiddenOfflineUnknown(ov.devices[2], ov, false), false);
  assert.equal(countHiddenOfflineUnknown(ov), 2);
  assert.equal(countHiddenOfflineUnknown({ ...ov, mode: "demo" }), 0);
}

function testFormatTrafficBytes() {
  assert.equal(formatTrafficBytes(512), "512 B");
  assert.equal(formatTrafficBytes(2048), "2.0 KB");
  assert.equal(formatTrafficBytes(5 * 1024 * 1024), "5.0 MB");
  assert.equal(formatTrafficBytes(1.5 * 1024 * 1024 * 1024), "1.50 GB");
  assert.equal(formatTrafficBytes(null), "—");
}

async function testNormalizeOverviewPreservesV04Fields() {
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(
    JSON.stringify({
      mode: "live",
      updatedAt: "2027-01-02T12:00:00Z",
      diagnostics: {
        status: "degraded",
        headline: "DNS :53 响应超时",
        pills: [{ id: "dns", label: "DNS", value: "异常", tone: "err", targetDeviceId: "mint" }],
        alerts: [{ id: "a1", severity: "err", message: "DNS :53 timeout", targetDeviceId: "mint" }],
      },
      gateway: {
        collectedAt: "2027-01-02T12:00:00Z",
        stale: false,
        mihomo: { ok: true, mode: "rule", activeConnections: 114 },
        easytier: { ok: true, virtualIp: "10.144.144.13/24", peers: [] },
      },
      probes: {
        collectedAt: "2027-01-02T12:00:00Z",
        stale: false,
        vantage: "host",
        probes: [{ id: "webui", label: "Open WebUI", state: "ok", latencyMs: 11, history: [] }],
      },
      devices: [
        { id: "et-relay", name: "relay-shouer", group: "远程节点", isProjected: true, easytierPeer: { ipv4: "10.144.144.1/24", isP2p: true } },
      ],
      links: [
        { id: "l1", from: "mint", to: "et-relay", label: "P2P", layer: "overlay", latencyMs: 93, evidence: "observed" },
      ],
      paths: [],
      events: [],
    }),
    { status: 200, headers: { "Content-Type": "application/json" } },
  );
  try {
    const ov = await fetchOverview();
    assert.equal(ov.diagnostics?.status, "degraded");
    assert.equal(ov.diagnostics?.pills?.length, 1);
    assert.equal(ov.gateway?.mihomo?.activeConnections, 114);
    assert.equal(ov.probes?.vantage, "host");
    assert.equal(ov.devices[0].isProjected, true);
    assert.equal(ov.devices[0].easytierPeer?.isP2p, true);
    assert.equal(ov.links[0].layer, "overlay");
    assert.equal(ov.links[0].latencyMs, 93);
  } finally {
    globalThis.fetch = origFetch;
  }
}

testResolveModelKeySmartMatching();
testBuildHeartbeatBars();
testFindMatchingProbe();
testComputeLinkVisualStyle();
testOfflineUnknownDeclutter();
testFormatTrafficBytes();
await testNormalizeOverviewPreservesV04Fields();
console.log("test_v04_frontend: ALL PASSED");
