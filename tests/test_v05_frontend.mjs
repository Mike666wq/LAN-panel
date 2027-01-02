import assert from "node:assert/strict";
import {
  ApiError,
  clearAdminToken,
  createAdminSession,
  createDeviceToken,
  destroyAdminSession,
  hasAdminSession,
  hasAdminToken,
  listDeviceTokens,
  revokeDeviceToken,
  setAdminSessionActive,
} from "../web/js/api.js";
import {
  INVENTORY_FILTER_CHIPS,
  matchesInventoryFilterChip,
} from "../web/js/wall.js";
import {
  TOPOLOGY_2D_LAYERS,
  compute2DTopologyLayout,
} from "../web/js/topology.js";
import { buildCollectorCommand } from "../web/js/detail.js";

function makeJsonResponse(payload, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Map([["Content-Type", "application/json"]]),
    text: async () => JSON.stringify(payload),
  };
}

async function testAdminSessionAuth() {
  const prevFetch = globalThis.fetch;
  const prevLoc = globalThis.location;
  const calls = [];

  Object.defineProperty(globalThis, "location", {
    value: { protocol: "http:", hostname: "192.168.31.60", origin: "http://192.168.31.60:8765" },
    configurable: true,
    writable: true,
  });

  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    if (url === "/api/auth/session" && init.method === "POST") {
      return makeJsonResponse({ ok: true, authenticated: true, expiresAt: "2027-02-01T00:00:00Z" }, 200);
    }
    if (url === "/api/auth/session" && init.method === "DELETE") {
      return makeJsonResponse({ ok: true, authenticated: false }, 200);
    }
    return makeJsonResponse({ error: "unexpected" }, 500);
  };

  try {
    clearAdminToken();
    setAdminSessionActive(false);

    const created = await createAdminSession("secret-admin-tok");
    assert.equal(created.authenticated, true);
    assert.equal(hasAdminSession(), true);
    // Must NOT persist raw token into module Bearer slot
    assert.equal(hasAdminToken(), false);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "/api/auth/session");
    assert.equal(calls[0].init.method, "POST");
    assert.equal(calls[0].init.credentials, "same-origin");
    assert.deepEqual(JSON.parse(calls[0].init.body), { token: "secret-admin-tok" });
    assert.equal(calls[0].init.headers.Authorization, undefined);

    const destroyed = await destroyAdminSession();
    assert.equal(destroyed.authenticated, false);
    assert.equal(hasAdminSession(), false);
    assert.equal(hasAdminToken(), false);
    assert.equal(calls.length, 2);
    assert.equal(calls[1].url, "/api/auth/session");
    assert.equal(calls[1].init.method, "DELETE");
    assert.equal(calls[1].init.credentials, "same-origin");

    // Must block POST /api/auth/session on untrusted non-private plain HTTP
    calls.length = 0;
    Object.defineProperty(globalThis, "location", {
      value: { protocol: "http:", hostname: "192.0.2.99", origin: "http://192.0.2.99:8765" },
      configurable: true,
      writable: true,
    });
    await assert.rejects(
      () => createAdminSession("secret-admin-tok"),
      (err) => err instanceof ApiError && err.code === "insecure_transport",
    );
    assert.equal(calls.length, 0);
  } finally {
    clearAdminToken();
    setAdminSessionActive(false);
    globalThis.fetch = prevFetch;
    Object.defineProperty(globalThis, "location", {
      value: prevLoc,
      configurable: true,
      writable: true,
    });
  }
}

async function testDeviceCollectorTokenApis() {
  const prevFetch = globalThis.fetch;
  const calls = [];

  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    if (url === "/api/devices/mac-mini/tokens" && init.method === "POST") {
      return makeJsonResponse({
        ok: true,
        token: "lan_dev_example_token_123",
        record: {
          id: "tok-1",
          deviceId: "mac-mini",
          label: "Mac mini 采集",
          scope: "device:report",
          createdAt: "2027-01-02T12:00:00Z",
          lastUsedAt: null,
          revokedAt: null,
        },
      }, 201);
    }
    if (url === "/api/devices/mac-mini/tokens" && init.method === "GET") {
      return makeJsonResponse({
        tokens: [
          {
            id: "tok-1",
            deviceId: "mac-mini",
            label: "Mac mini 采集",
            scope: "device:report",
            createdAt: "2027-01-02T12:00:00Z",
            lastUsedAt: "2027-01-02T12:05:00Z",
            revokedAt: null,
          },
        ],
      }, 200);
    }
    if (url === "/api/devices/mac-mini/tokens/tok-1" && init.method === "DELETE") {
      return makeJsonResponse({ ok: true, revoked: true }, 200);
    }
    return makeJsonResponse({ error: "not found" }, 404);
  };

  try {
    const created = await createDeviceToken("mac-mini", { label: "Mac mini 采集" });
    assert.equal(created.ok, true);
    assert.equal(created.token, "lan_dev_example_token_123");
    assert.equal(created.record?.id, "tok-1");
    assert.equal(calls[0].init.credentials, "same-origin");
    assert.deepEqual(JSON.parse(calls[0].init.body), { label: "Mac mini 采集" });

    const tokens = await listDeviceTokens("mac-mini");
    assert.equal(tokens.length, 1);
    assert.equal(tokens[0].id, "tok-1");
    assert.equal(tokens[0].lastUsedAt, "2027-01-02T12:05:00Z");
    assert.equal(calls[1].init.credentials, "same-origin");

    const revoked = await revokeDeviceToken("mac-mini", "tok-1");
    assert.equal(revoked.ok, true);
    assert.equal(revoked.revoked, true);
    assert.equal(calls[2].init.method, "DELETE");
    assert.equal(calls[2].init.credentials, "same-origin");
  } finally {
    globalThis.fetch = prevFetch;
  }
}

function testInventoryFilterChips() {
  assert.deepEqual(
    INVENTORY_FILTER_CHIPS.map((c) => c.label),
    ["全部", "在线", "核心网关", "系统待确认", "待认领", "远端节点"],
  );

  const router = {
    id: "router",
    name: "小米路由器",
    group: "核心网络",
    kind: "主路由",
    state: "online",
    os: { confidence: "confirmed" },
    networkRoles: [{ role: "main_router", confirmation: "confirmed" }],
  };
  const pendingMac = {
    id: "mac-1",
    name: "未知终端",
    group: "个人终端",
    state: "online",
    os: { confidence: "pending" },
    discovery: { tracked: true, managedState: true, confirmation: "pending", presence: "online" },
  };
  const offlineUnknown = {
    id: "unk-1",
    name: "旧设备",
    group: "智能设备",
    state: "offline",
    os: { confidence: "unknown" },
    discovery: { tracked: true, managedState: true, confirmation: "pending", presence: "offline" },
  };
  const remoteNode = {
    id: "et-relay",
    name: "relay-shouer",
    group: "远程节点",
    state: "online",
    isProjected: true,
    os: { confidence: "unknown" },
    easytierPeer: { ipv4: "10.144.144.1/24", isP2p: true },
  };
  const ov = { mode: "live", devices: [router, pendingMac, offlineUnknown, remoteNode] };

  assert.equal(matchesInventoryFilterChip(router, "all", ov), true);
  assert.equal(matchesInventoryFilterChip(router, "online", ov), true);
  assert.equal(matchesInventoryFilterChip(offlineUnknown, "online", ov), false);
  assert.equal(matchesInventoryFilterChip(router, "core-gateway", ov), true);
  assert.equal(matchesInventoryFilterChip(pendingMac, "core-gateway", ov), false);
  assert.equal(matchesInventoryFilterChip(pendingMac, "os-pending", ov), true);
  assert.equal(matchesInventoryFilterChip(router, "os-pending", ov), false);
  assert.equal(matchesInventoryFilterChip(pendingMac, "pending-claim", ov), true);
  assert.equal(matchesInventoryFilterChip(router, "pending-claim", ov), false);
  assert.equal(matchesInventoryFilterChip(remoteNode, "remote", ov), true);
  assert.equal(matchesInventoryFilterChip(router, "remote", ov), false);
}

function test2DTopologyLayout() {
  assert.deepEqual(
    TOPOLOGY_2D_LAYERS.map((l) => l.label),
    ["全部", "接入", "路由", "代理·DNS", "远端组网"],
  );

  const ov = {
    mode: "live",
    devices: [
      { id: "et-relay", name: "relay-shouer", group: "远程节点", state: "online", isProjected: true, easytierPeer: { ipv4: "10.144.144.1/24", isP2p: true } },
      { id: "mint", name: "mint", group: "服务主机", kind: "旁路网关", state: "online", addresses: ["192.168.31.60"], networkRoles: [{ role: "proxy_node", confirmation: "confirmed" }] },
      { id: "router", name: "主路由", group: "核心网络", kind: "主路由", state: "online", addresses: ["192.168.31.1"] },
      { id: "mac", name: "Mac mini", group: "个人终端", kind: "迷你主机", state: "online", addresses: ["192.168.31.88"] },
      { id: "unk-off", name: "离线未知", group: "智能设备", state: "offline", discovery: { tracked: true, managedState: true, confirmation: "pending", presence: "offline" } },
    ],
    links: [
      { id: "l-overlay", from: "mint", to: "et-relay", layer: "overlay", label: "P2P", latencyMs: 66.2, evidence: "observed" },
      { id: "l-relay", from: "mint", to: "et-relay", layer: "overlay", label: "Relay", latencyMs: 148, evidence: "configured", isRelay: true },
      { id: "l-proxy", from: "mac", to: "mint", layer: "proxy", label: "Mihomo · 42 连", evidence: "observed" },
      { id: "l-route", from: "mint", to: "router", layer: "route", label: "默认出口", evidence: "observed" },
      { id: "l-access", from: "mac", to: "router", layer: "access", label: "有线", evidence: "observed" },
    ],
  };

  const allLayout = compute2DTopologyLayout(ov, { layer: "all", hideOfflineUnknown: true });
  assert.equal(allLayout.hiddenOfflineCount, 1);
  assert.equal(allLayout.zones.map((z) => z.key).join(","), "remote,core,lan");
  assert.equal(allLayout.nodes.find((n) => n.id === "et-relay")?.zone, "remote");
  assert.equal(allLayout.nodes.find((n) => n.id === "mint")?.zone, "core");
  assert.equal(allLayout.nodes.find((n) => n.id === "router")?.zone, "core");
  assert.equal(allLayout.nodes.find((n) => n.id === "mac")?.zone, "lan");
  assert.equal(allLayout.nodes.find((n) => n.id === "unk-off"), undefined);
  assert.equal(allLayout.edges.length, 5);
  assert.equal(allLayout.edges.find((e) => e.id === "l-overlay")?.labelText, "P2P 66ms");
  assert.equal(allLayout.edges.find((e) => e.id === "l-relay")?.dashed, true);
  assert.equal(allLayout.edges.find((e) => e.id === "l-proxy")?.labelText, "Mihomo · 42 连");

  const overlayOnly = compute2DTopologyLayout(ov, { layer: "overlay", hideOfflineUnknown: true });
  assert.equal(overlayOnly.edges.length, 2);
  assert.ok(overlayOnly.edges.every((e) => e.kind === "overlay"));

  const proxyOnly = compute2DTopologyLayout(ov, { layer: "proxy", hideOfflineUnknown: true });
  assert.equal(proxyOnly.edges.length, 1);
  assert.equal(proxyOnly.edges[0].id, "l-proxy");

  const withHidden = compute2DTopologyLayout(ov, { layer: "all", hideOfflineUnknown: false });
  assert.equal(withHidden.nodes.some((n) => n.id === "unk-off"), true);
}

function testBuildCollectorCommands() {
  const origin = "http://192.168.31.60:8765";
  const tok = "lan_dev_secret_999";

  const macCmd = buildCollectorCommand({ os: "macos", origin, deviceId: "mac-mini", token: tok });
  assert.match(macCmd, /\/scripts\/report-macos\.sh/);
  assert.match(macCmd, /bash /);
  assert.match(macCmd, /LAN_DEVICE_TOKEN=/);
  assert.match(macCmd, /--panel 'http:\/\/192\.168\.31\.60:8765'/);
  assert.match(macCmd, /--device 'mac-mini'/);
  assert.equal(macCmd.match(/http[^'" ]*lan_dev_secret_999/), null, "token must never appear in URL");

  const linuxCmd = buildCollectorCommand({ os: "linux", origin, deviceId: "mint-host", token: tok });
  assert.match(linuxCmd, /\/scripts\/report-linux\.sh/);
  assert.match(linuxCmd, /sh \/tmp\/lan-report-linux\.sh/);
  assert.match(linuxCmd, /LAN_DEVICE_TOKEN=/);
  assert.equal(linuxCmd.match(/http[^'" ]*lan_dev_secret_999/), null, "token must never appear in URL");

  const winCmd = buildCollectorCommand({ os: "windows", origin, deviceId: "win-pc", token: tok });
  assert.match(winCmd, /\/scripts\/report-windows\.ps1/);
  assert.match(winCmd, /\$env:LAN_DEVICE_TOKEN=/);
  assert.match(winCmd, /-PanelUrl 'http:\/\/192\.168\.31\.60:8765'/);
  assert.match(winCmd, /-DeviceId 'win-pc'/);
  assert.equal(winCmd.match(/http[^'" ]*lan_dev_secret_999/), null, "token must never appear in URL");
}

await testAdminSessionAuth();
await testDeviceCollectorTokenApis();
testInventoryFilterChips();
test2DTopologyLayout();
testBuildCollectorCommands();
console.log("test_v05_frontend: ALL PASSED");
