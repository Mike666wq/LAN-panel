import assert from "node:assert/strict";
import {
  resolveDeviceDisplayName,
  classifyServiceTier,
  summarizeDeviceServices,
  isSafeHttpEndpoint,
  formatRelativeFreshness,
} from "../web/js/format.js";
import {
  normalizeDevice,
  mergeDevices,
  undoDeviceMerge,
  bindDeviceMac,
  setAdminToken,
  clearAdminToken,
} from "../web/js/api.js";

function testResolveDeviceDisplayName() {
  assert.equal(
    resolveDeviceDisplayName({ name: "未知终端 (1443)", discovery: { observedHostname: "bbben的Mac Mini" } }),
    "bbben的Mac Mini",
  );
  assert.equal(
    resolveDeviceDisplayName({ name: "未知终端 (93CD)", discovery: { observedHostname: "LAPTOP-78V1DCUH" } }),
    "LAPTOP-78V1DCUH",
  );
  assert.equal(
    resolveDeviceDisplayName({ name: "mint", discovery: { observedHostname: "mint.local" } }),
    "mint",
  );
  assert.equal(
    resolveDeviceDisplayName({ name: "未知终端 (AAAA)", discovery: { observedHostname: null } }),
    "未知终端 (AAAA)",
  );
  assert.equal(resolveDeviceDisplayName({}), "未知设备");
}

function testClassifyServiceTier() {
  // Explicit backend tier wins
  assert.equal(classifyServiceTier({ tier: "core", type: "系统服务", state: "running" }), "core");
  assert.equal(classifyServiceTier({ tier: "system", type: "Docker", state: "running" }), "system");

  // Client-side fallback rules when tier is absent
  assert.equal(classifyServiceTier({ type: "容器", state: "running" }), "core");
  assert.equal(classifyServiceTier({ type: "系统服务", pinned: true, state: "running" }), "core");
  assert.equal(classifyServiceTier({ type: "系统服务", state: "failed" }), "core");
  assert.equal(classifyServiceTier({ type: "系统服务", state: "running", endpoint: "http://192.168.31.60:8080" }), "core");
  assert.equal(classifyServiceTier({ type: "系统服务", state: "running", endpoint: null }), "system");
  assert.equal(classifyServiceTier({ type: "系统服务", state: "idle" }), "system");
  assert.equal(classifyServiceTier({ type: "系统服务", state: "completed" }), "system");
}

function testSummarizeDeviceServices() {
  // Prefers valid backend serviceSummary
  const withSummary = {
    serviceSummary: {
      coreCount: 8,
      systemCount: 159,
      systemFailedCount: 0,
      systemRunningCount: 41,
      systemIdleCount: 85,
      systemCompletedCount: 33,
    },
    services: [{ id: "s1", type: "系统服务", state: "idle" }],
  };
  assert.deepEqual(summarizeDeviceServices(withSummary), withSummary.serviceSummary);

  // Client-side fallback when serviceSummary is absent
  const withoutSummary = {
    services: [
      { id: "a", type: "容器", state: "running", endpoint: "http://192.168.31.60:3000" },
      { id: "b", type: "系统服务", state: "failed" },
      { id: "c", type: "系统服务", state: "running" },
      { id: "d", type: "系统服务", state: "idle" },
      { id: "e", type: "系统服务", state: "completed" },
    ],
  };
  assert.deepEqual(summarizeDeviceServices(withoutSummary), {
    coreCount: 2,
    systemCount: 3,
    systemFailedCount: 0,
    systemRunningCount: 1,
    systemIdleCount: 1,
    systemCompletedCount: 1,
  });
}

function testIsSafeHttpEndpoint() {
  assert.equal(isSafeHttpEndpoint("http://192.168.31.60:3000"), "http://192.168.31.60:3000/");
  assert.equal(isSafeHttpEndpoint("https://router.local:8443/ui"), "https://router.local:8443/ui");

  // Loopback & unsafe schemes rejected
  assert.equal(isSafeHttpEndpoint("http://127.0.0.1:9090"), null);
  assert.equal(isSafeHttpEndpoint("http://127.0.1.1:53"), null);
  assert.equal(isSafeHttpEndpoint("http://localhost:8080"), null);
  assert.equal(isSafeHttpEndpoint("http://0.0.0.0:8080"), null);
  assert.equal(isSafeHttpEndpoint("http://[::1]:8080"), null);
  assert.equal(isSafeHttpEndpoint("javascript:alert(1)"), null);
  assert.equal(isSafeHttpEndpoint("file:///etc/passwd"), null);
  assert.equal(isSafeHttpEndpoint("tcp://192.168.31.60:445"), null);
  assert.equal(isSafeHttpEndpoint(""), null);
  assert.equal(isSafeHttpEndpoint(null), null);
}

function testFormatRelativeFreshness() {
  const now = Date.parse("2027-01-02T12:00:00Z");
  assert.equal(formatRelativeFreshness("2027-01-02T11:59:58Z", now), "刚刚更新");
  assert.equal(formatRelativeFreshness("2027-01-02T11:59:30Z", now), "更新于 30s 前");
  assert.equal(formatRelativeFreshness("2027-01-02T11:55:00Z", now), "更新于 5m 前");
  assert.equal(formatRelativeFreshness("2027-01-02T09:00:00Z", now), "更新于 3h 前");
  assert.equal(formatRelativeFreshness("2026-12-31T12:00:00Z", now), "更新于 2d 前");
  assert.equal(formatRelativeFreshness(null, now), "无观测时间");
}

function testNormalizeDevicePreservesV03Fields() {
  const norm = normalizeDevice({
    id: "dev-1",
    name: "未知终端 (1443)",
    discovery: {
      tracked: true,
      observedHostname: "bbben的Mac Mini",
      vendor: "Apple, Inc.",
      macs: [{ mac: "aa:bb:cc:dd:ee:ff" }],
    },
    serviceSummary: {
      coreCount: 4,
      systemCount: 10,
      systemFailedCount: 1,
      systemRunningCount: 5,
      systemIdleCount: 3,
      systemCompletedCount: 1,
    },
    services: [
      { id: "s1", name: "open-webui", tier: "core", state: "running", endpoint: "http://192.168.31.60:3000" },
      { id: "s2", name: "cron", tier: "system", state: "running" },
      { id: "s3", name: "legacy", state: "running" },
    ],
  });
  assert.equal(norm.discovery.vendor, "Apple, Inc.");
  assert.equal(norm.discovery.observedHostname, "bbben的Mac Mini");
  assert.deepEqual(norm.serviceSummary, {
    coreCount: 4,
    systemCount: 10,
    systemFailedCount: 1,
    systemRunningCount: 5,
    systemIdleCount: 3,
    systemCompletedCount: 1,
  });
  assert.equal(norm.services[0].tier, "core");
  assert.equal(norm.services[1].tier, "system");
  assert.equal(norm.services[2].tier, null);

  // Defensive defaults when absent
  const bare = normalizeDevice({ id: "dev-2", name: "router" });
  assert.equal(bare.serviceSummary, null);
  assert.equal(bare.discovery, null);
}

async function testNewWriteApiHelpers() {
  const calls = [];
  const origFetch = globalThis.fetch;
  const origWindow = globalThis.window;
  const origLocation = globalThis.location;
  const mockLocation = { protocol: "http:", hostname: "127.0.0.1", origin: "http://127.0.0.1:8765" };
  globalThis.window = { location: mockLocation };
  Object.defineProperty(globalThis, "location", { value: mockLocation, configurable: true, writable: true });
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, method: init.method || "GET", body: init.body ? JSON.parse(init.body) : null });
    return new Response(
      JSON.stringify({
        ok: true,
        mergeId: "m-123",
        restoredDeviceId: "src-1",
        targetDeviceId: "dst-1",
        device: { id: "dst-1", name: "laptop" },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  };

  try {
    setAdminToken("test-token");
    const merged = await mergeDevices("dst-1", { sourceDeviceId: "src-1" });
    assert.equal(merged.ok, true);
    assert.equal(merged.mergeId, "m-123");
    assert.equal(merged.device.id, "dst-1");

    const undone = await undoDeviceMerge("m-123");
    assert.equal(undone.ok, true);
    assert.equal(undone.restoredDeviceId, "src-1");

    const bound = await bindDeviceMac("router", { mac: "a4:ba:70:7c:59:5c", pendingId: "pend-1" });
    assert.equal(bound.ok, true);
    assert.equal(bound.device.id, "dst-1");

    assert.deepEqual(calls, [
      { url: "/api/devices/dst-1/merge", method: "POST", body: { sourceDeviceId: "src-1" } },
      { url: "/api/devices/merges/m-123/undo", method: "POST", body: {} },
      { url: "/api/devices/router/bind-mac", method: "POST", body: { mac: "a4:ba:70:7c:59:5c", pendingId: "pend-1" } },
    ]);
  } finally {
    clearAdminToken();
    globalThis.fetch = origFetch;
    if (origWindow === undefined) delete globalThis.window;
    else globalThis.window = origWindow;
    if (origLocation === undefined) delete globalThis.location;
    else Object.defineProperty(globalThis, "location", { value: origLocation, configurable: true, writable: true });
  }
}

testResolveDeviceDisplayName();
testClassifyServiceTier();
testSummarizeDeviceServices();
testIsSafeHttpEndpoint();
testFormatRelativeFreshness();
testNormalizeDevicePreservesV03Fields();
await testNewWriteApiHelpers();
console.log("test_v03_frontend: ALL PASSED");
