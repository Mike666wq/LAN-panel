import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {
  IsoCanvasController,
  resolveStudioAssetPaths,
  classifyIsoColumn,
  computeIsoCanvasLayout,
  computeBezierEdge,
  buildIsoEdges,
  ISO_LINK_COLORS,
  ISO_STAGE_WIDTH,
  ISO_STAGE_HEIGHT,
} from "../web/js/iso-canvas.js";
import {
  classifyDeviceOsEligibility,
  buildSshBindingPayload,
  normalizeAutoPollSeconds,
} from "../web/js/linux-ssh.js";
import { collectDeviceSsh, collectDeviceLinuxSsh } from "../web/js/api.js";

function testStudioAssetResolution() {
  const mini = resolveStudioAssetPaths({ id: "mac-mini", name: "bbben的Mac Mini", kind: "迷你主机" });
  assert.equal(mini.key, "mac-mini-m4");
  assert.equal(mini.studioUrl, "assets/studio/mac-mini-m4.png");
  assert.equal(mini.fallbackUrl, "assets/models/mac-mini-m4.png");

  const tianxuan = resolveStudioAssetPaths({ id: "tx5", name: "华硕天选 5 Pro", kind: "笔记本" });
  assert.equal(tianxuan.key, "asus-tianxuan-5-pro");
  assert.equal(tianxuan.studioUrl, "assets/studio/asus-tianxuan-5-pro.png");
  assert.equal(tianxuan.fallbackUrl, "assets/models/asus-tianxuan-5-pro.png");

  const mb = resolveStudioAssetPaths({ id: "mb-m1", name: "MacBook M1", kind: "笔记本" });
  assert.equal(mb.key, "macbook-m1");
  assert.equal(mb.studioUrl, "assets/studio/macbook-m1.png");
  assert.equal(mb.fallbackUrl, "assets/models/macbook-m1.png");

  const router = resolveStudioAssetPaths({ id: "router", name: "小米路由器 BE3600", kind: "主路由" });
  assert.equal(router.key, "xiaomi-be3600");
  assert.equal(router.studioUrl, "assets/studio/xiaomi-be3600.png");
  assert.equal(router.fallbackUrl, "assets/models/xiaomi-be3600.png");

  const relay = resolveStudioAssetPaths({ id: "relay-shouer", name: "relay-shouer", kind: "中转节点" });
  assert.equal(relay.key, "relay");
  assert.equal(relay.studioUrl, "assets/studio/relay.png");
  assert.equal(relay.fallbackUrl, "assets/models/relay.png");

  const phone = resolveStudioAssetPaths({ id: "k70pro", name: "Redmi K70 Pro", kind: "手机" });
  assert.equal(phone.key, "galaxy-s24-ultra");
  assert.equal(phone.studioUrl, "assets/studio/galaxy-s24-ultra.png");
  assert.equal(phone.fallbackUrl, "assets/models/galaxy-s24-ultra.png");

  const unknown = resolveStudioAssetPaths({ id: "mystery", name: "未知终端 (abcd)", kind: "其他设备" });
  assert.equal(unknown.key, "unknown");
  assert.equal(unknown.studioUrl, "assets/studio/unknown.png");
  assert.equal(unknown.fallbackUrl, "assets/models/unknown.png");
}

function testThreeColumnLayoutAndZeroOverlap() {
  const devices = [
    { id: "k70pro", name: "k70pro", group: "远程节点", easytierPeer: { ipv4: "10.126.126.2" } },
    { id: "relay-shouer", name: "relay-shouer", kind: "中转节点", group: "远程节点" },
    { id: "router", name: "主路由 BE3600", kind: "主路由", networkRoles: [{ role: "main_router", confirmation: "confirmed" }] },
    { id: "mint", name: "mint 网关", kind: "旁路由/网关", networkRoles: [{ role: "proxy_node", confirmation: "confirmed" }] },
    { id: "mac-mini", name: "bbben的Mac Mini", kind: "迷你主机" },
    { id: "tx5", name: "华硕天选 5 Pro", kind: "笔记本" },
    { id: "mb-m1", name: "MacBook M1", kind: "笔记本" },
    { id: "unk-1", name: "未知终端 (1a2b)", discovery: { tracked: true, confirmation: "pending" } },
  ];
  const overview = { mode: "live", devices };

  assert.equal(classifyIsoColumn(devices[0], overview), "remote");
  assert.equal(classifyIsoColumn(devices[1], overview), "remote");
  assert.equal(classifyIsoColumn(devices[2], overview), "core");
  assert.equal(classifyIsoColumn(devices[3], overview), "core");
  assert.equal(classifyIsoColumn(devices[4], overview), "lan");

  const layout = computeIsoCanvasLayout(devices, overview);
  assert.equal(layout.buckets.remote.length, 2);
  assert.equal(layout.buckets.core.length, 2);
  assert.equal(layout.buckets.lan.length, 3);
  assert.equal(layout.pendingCorner.length, 1);
  assert.equal(layout.pendingCorner[0].id, "unk-1");

  // Router and mint sit side-by-side with generous horizontal spacing
  const rPos = layout.positions.get("router");
  const mPos = layout.positions.get("mint");
  assert.equal(rPos.y, mPos.y);
  assert.ok(Math.abs(mPos.x - rPos.x) >= 200, "router and mint must have generous breathing room");

  // Remote < Core < LAN horizontally
  assert.ok(layout.positions.get("k70pro").x < rPos.x);
  assert.ok(mPos.x < layout.positions.get("mac-mini").x);

  // Zero overlapping positions across all placed devices
  const placed = Array.from(layout.positions.entries());
  for (let i = 0; i < placed.length; i += 1) {
    for (let j = i + 1; j < placed.length; j += 1) {
      const [idA, a] = placed[i];
      const [idB, b] = placed[j];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      assert.ok(dist >= 130, `Devices ${idA} and ${idB} too close: ${dist.toFixed(1)}px`);
    }
  }
}

function testBezierEdgesAndColors() {
  const curve = computeBezierEdge({ x: 200, y: 300 }, { x: 600, y: 300 });
  assert.match(curve.d, /^M 200\.0 300\.0 C /);
  assert.equal(Math.round(curve.mx), 400);
  assert.equal(Math.round(curve.my), 300);

  const devices = [
    { id: "k70pro", name: "k70pro", group: "远程节点", easytierPeer: { ipv4: "10.126.126.2", latencyMs: 72 } },
    { id: "router", name: "主路由", kind: "主路由", networkRoles: [{ role: "main_router", confirmation: "confirmed" }] },
    { id: "mint", name: "mint", kind: "旁路由/网关", networkRoles: [{ role: "proxy_node", confirmation: "confirmed" }] },
    { id: "mac-mini", name: "Mac Mini", kind: "迷你主机" },
  ];
  const overview = {
    mode: "live",
    devices,
    links: [
      { id: "l-et", from: "k70pro", to: "mint", label: "P2P", layer: "overlay", latencyMs: 72, state: "ok" },
      { id: "l-lan", from: "router", to: "mac-mini", label: "wlo1", layer: "access", latencyMs: 8, state: "ok" },
      { id: "l-fail", from: "router", to: "mint", label: "故障", layer: "route", state: "failed" },
    ],
    gateway: {
      mihomo: { ok: true, activeConnections: 40 },
    },
  };
  const allEdges = buildIsoEdges(overview, devices, "all");
  const etEdge = allEdges.find((e) => e.id === "l-et");
  assert.equal(etEdge.color, ISO_LINK_COLORS.overlay);
  assert.equal(etEdge.label, "P2P 72ms");

  const lanEdge = allEdges.find((e) => e.id === "l-lan");
  assert.equal(lanEdge.color, ISO_LINK_COLORS.access);
  assert.equal(lanEdge.label, "wlo1 8ms");

  const failEdge = allEdges.find((e) => e.id === "l-fail");
  assert.equal(failEdge.color, ISO_LINK_COLORS.failed);
  assert.match(failEdge.label, /40连/);

  const overlayOnly = buildIsoEdges(overview, devices, "overlay");
  assert.ok(overlayOnly.some((e) => e.id === "l-et"));
  assert.ok(overlayOnly.some((e) => e.id === "l-fail"), "failed edges stay visible across filters");
  assert.equal(overlayOnly.some((e) => e.id === "l-lan"), false);
}

function testMultiOsSshEligibilityAndAutoPoll() {
  const linux = classifyDeviceOsEligibility({ os: { id: "debian", name: "Debian 12" } });
  assert.equal(linux.status, "linux_confirmed");
  assert.equal(linux.osFamily, "linux");
  assert.equal(linux.supported, true);

  const macos = classifyDeviceOsEligibility({ os: { id: "macos", name: "macOS 15" } });
  assert.equal(macos.status, "multi_os_supported");
  assert.equal(macos.osFamily, "macos");
  assert.equal(macos.supported, true);

  const win = classifyDeviceOsEligibility({ os: { id: "windows-11", name: "Windows 11 Pro" } });
  assert.equal(win.status, "multi_os_supported");
  assert.equal(win.osFamily, "windows");
  assert.equal(win.supported, true);

  const unk = classifyDeviceOsEligibility({ os: { id: "", name: "", confidence: "unknown" } });
  assert.equal(unk.status, "unknown");
  assert.equal(unk.supported, true);

  const ios = classifyDeviceOsEligibility({ os: { id: "ios", name: "iOS 18" } });
  assert.equal(ios.status, "non_linux");
  assert.equal(ios.supported, false);

  assert.equal(normalizeAutoPollSeconds(0), 0);
  assert.equal(normalizeAutoPollSeconds(300), 300);
  assert.equal(normalizeAutoPollSeconds(10), 60);
  assert.equal(normalizeAutoPollSeconds(9999), 3600);

  const dev = { id: "mac-mini", revision: 2, addresses: ["192.168.31.10"] };
  const fp = `SHA256:${"A".repeat(43)}`;
  const okRes = buildSshBindingPayload({
    device: dev,
    host: "192.168.31.10",
    port: "22",
    username: "bbben",
    expectedFingerprint: fp,
    fingerprintVerified: true,
    linuxVerified: true,
    autoPollSeconds: 300,
  });
  assert.equal(okRes.ok, true);
  assert.equal(okRes.payload.autoPollSeconds, 300);

  const badPoll = buildSshBindingPayload({
    device: dev,
    host: "192.168.31.10",
    port: "22",
    username: "bbben",
    expectedFingerprint: fp,
    fingerprintVerified: true,
    autoPollSeconds: 15,
  });
  assert.equal(badPoll.ok, false);
}

async function testCollectDeviceSshRoutingAndFallback() {
  assert.equal(typeof collectDeviceSsh, "function");
  assert.equal(typeof collectDeviceLinuxSsh, "function");

  const origFetch = globalThis.fetch;
  const called = [];
  try {
    globalThis.fetch = async (url) => {
      called.push(String(url));
      if (called.length === 1) {
        return new Response(JSON.stringify({ error: "not found" }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ ok: true, collection: { servicesComplete: true } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    };

    const res = await collectDeviceSsh("dev-1", { deviceId: "dev-1" });
    assert.equal(res.ok, true);
    assert.deepEqual(called, [
      "/api/devices/dev-1/collect/ssh",
      "/api/devices/dev-1/collect/linux-ssh",
    ]);
  } finally {
    globalThis.fetch = origFetch;
  }
}

function testHtmlLayoutAndSecurityGuards() {
  const root = process.cwd();
  const html = fs.readFileSync(path.join(root, "web/index.html"), "utf8");
  assert.match(html, /id="spatial-engine-switch"/);
  assert.match(html, /data-spatial-engine="3d"/);
  assert.match(html, /data-spatial-engine="iso"/);
  assert.match(html, /class="spatial-toolbar is-floating-hud"/);

  // True 3D ("3d") must be first and active by default in #spatial-engine-switch
  const idx3d = html.indexOf('data-spatial-engine="3d"');
  const idxIso = html.indexOf('data-spatial-engine="iso"');
  assert.ok(idx3d >= 0 && idxIso > idx3d, "3D 场景 must appear before 2.5D 画布");
  assert.match(html, /class="spatial-engine-btn is-active" data-spatial-engine="3d" aria-pressed="true"/);

  // app.js must bump engine storage key to v2 and default to "3d"
  const appSrc = fs.readFileSync(path.join(root, "web/js/app.js"), "utf8");
  assert.match(appSrc, /localStorage\.getItem\("lan-panel-spatial-engine-v2"\)/);
  assert.match(appSrc, /localStorage\.setItem\("lan-panel-spatial-engine-v2"/);
  assert.match(appSrc, /spatialEngine:\s*"3d"/);

  // spatial.js & spatial-scene.js must use ACESFilmicToneMapping and MeshPhysicalMaterial decks
  const spatialSrc = fs.readFileSync(path.join(root, "web/js/spatial.js"), "utf8");
  assert.match(spatialSrc, /THREE\.ACESFilmicToneMapping/);
  assert.match(spatialSrc, /toneMappingExposure\s*=\s*(?:this\.theme === "dark"|dark)\s*\?\s*1\.22\s*:\s*1\.10/);
  const sceneSrc = fs.readFileSync(path.join(root, "web/js/spatial-scene.js"), "utf8");
  assert.match(sceneSrc, /THREE\.MeshPhysicalMaterial/);
  assert.match(sceneSrc, /environmentIntensity\s*=\s*dark\s*\?\s*1\.38\s*:\s*1\.15/);

  // spatial-toolbar must live INSIDE spatial-viewport-card (eliminating 3rd header row)
  const cardIdx = html.indexOf('class="spatial-viewport-card"');
  const toolbarIdx = html.indexOf('id="spatial-toolbar"');
  assert.ok(cardIdx >= 0 && toolbarIdx > cardIdx, "spatial-toolbar must be inside spatial-viewport-card");

  for (const rel of [
    "web/js/iso-canvas.js",
    "web/js/app.js",
    "web/js/api.js",
    "web/js/linux-ssh.js",
    "web/js/detail.js",
  ]) {
    const src = fs.readFileSync(path.join(root, rel), "utf8");
    assert.equal(/\binnerHTML\b/.test(src), false, `${rel} must not use innerHTML`);
    assert.equal(/\blocalStorage\.setItem\([^)]*token/i.test(src), false, `${rel} must not persist tokens in localStorage`);
  }
}

async function testIsoCanvasCspSafePositioning() {
  const root = process.cwd();
  const isoSrc = fs.readFileSync(path.join(root, "web/js/iso-canvas.js"), "utf8");
  assert.equal(
    /\bel\s*\([^)]*\{[^}]*\bstyle\s*:/s.test(isoSrc),
    false,
    "iso-canvas.js must not pass inline style attributes to el() (blocked by CSP style-src 'self')",
  );
  assert.equal(
    /setAttribute\(\s*["']style["']/.test(isoSrc),
    false,
    "iso-canvas.js must not call setAttribute('style', ...) (blocked by CSP style-src 'self')",
  );
  assert.equal(
    /\bcssText\b/.test(isoSrc),
    false,
    "iso-canvas.js must not assign cssText (prefer explicit CSSOM properties)",
  );

  // Also ensure no JS module passes a raw style object to el() (which would stringify to [object Object])
  const jsDir = path.join(root, "web/js");
  for (const name of fs.readdirSync(jsDir).filter((f) => f.endsWith(".js"))) {
    const src = fs.readFileSync(path.join(jsDir, name), "utf8");
    assert.equal(
      /\bstyle\s*:\s*\{/.test(src),
      false,
      `web/js/${name} must not pass raw object style: { ... } (dom.js el() calls String(v) -> [object Object])`,
    );
  }

  // Exercise IsoCanvasController against a lightweight DOM mock to verify CSSOM coordinates & zero inline style attrs
  class FakeNode {
    constructor(tag, ns = null) {
      this.tagName = tag.toUpperCase();
      this.namespaceURI = ns;
      this.attributes = new Map();
      this.children = [];
      this.style = {};
      this.dataset = {};
      this.className = "";
      this.textContent = "";
      this.hidden = false;
      this.clientWidth = 1280;
      this.clientHeight = 720;
      this.classList = {
        add: (...cls) => {
          const s = new Set(this.className.split(/\s+/).filter(Boolean));
          cls.forEach((c) => s.add(c));
          this.className = Array.from(s).join(" ");
        },
        remove: (...cls) => {
          const s = new Set(this.className.split(/\s+/).filter(Boolean));
          cls.forEach((c) => s.delete(c));
          this.className = Array.from(s).join(" ");
        },
        toggle: (c, force) => {
          const s = new Set(this.className.split(/\s+/).filter(Boolean));
          const has = s.has(c);
          const next = force === undefined ? !has : Boolean(force);
          if (next) s.add(c);
          else s.delete(c);
          this.className = Array.from(s).join(" ");
          return next;
        },
      };
    }
    get firstChild() { return this.children[0] || null; }
    setAttribute(k, v) { this.attributes.set(k, String(v)); }
    getAttribute(k) { return this.attributes.get(k) ?? null; }
    append(...nodes) { this.children.push(...nodes); }
    prepend(...nodes) { this.children.unshift(...nodes); }
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) this.children.splice(idx, 1);
    }
    remove() {}
    querySelectorAll() { return []; }
    addEventListener() {}
    removeEventListener() {}
    closest() { return null; }
  }

  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevNode = globalThis.Node;
  try {
    globalThis.Node = FakeNode;
    globalThis.document = {
      createElement: (tag) => new FakeNode(tag),
      createElementNS: (ns, tag) => new FakeNode(tag, ns),
      createTextNode: (text) => ({ nodeType: 3, textContent: String(text) }),
    };
    globalThis.window = {
      addEventListener() {},
      removeEventListener() {},
    };

    const mount = new FakeNode("div");
    const ctrl = new IsoCanvasController(mount);
    const devices = [
      { id: "k70pro", name: "k70pro", group: "远程节点", easytierPeer: { ipv4: "10.126.126.2", latencyMs: 72 } },
      { id: "router", name: "主路由 BE3600", kind: "主路由", networkRoles: [{ role: "main_router", confirmation: "confirmed" }] },
      { id: "mint", name: "mint 网关", kind: "旁路由/网关", networkRoles: [{ role: "proxy_node", confirmation: "confirmed" }] },
      { id: "mac-mini", name: "bbben的Mac Mini", kind: "迷你主机" },
    ];
    const overview = {
      mode: "live",
      devices,
      links: [
        { id: "l-et", from: "k70pro", to: "mint", label: "P2P", layer: "overlay", latencyMs: 72, state: "ok" },
        { id: "l-lan", from: "router", to: "mac-mini", label: "LAN", layer: "access", latencyMs: 3, state: "ok" },
      ],
      gateway: { mihomo: { ok: true, activeConnections: 12 } },
    };

    await ctrl.updateData(overview);
    assert.equal(ctrl.stageEl.style.width, `${ISO_STAGE_WIDTH}px`);
    assert.equal(ctrl.stageEl.style.height, `${ISO_STAGE_HEIGHT}px`);

    // Walk every rendered DOM node: zero inline style attributes, zero [object Object]
    const walk = (n) => {
      if (!(n instanceof FakeNode)) return;
      assert.equal(n.getAttribute("style"), null, `<${n.tagName.toLowerCase()} class="${n.className}"> must not set inline style attribute`);
      for (const [k, v] of n.attributes.entries()) {
        assert.equal(String(v).includes("[object Object]"), false, `attribute ${k} must not contain [object Object]`);
      }
      for (const c of n.children) walk(c);
    };
    walk(mount);

    // Every zone, node, and edge pill must have numeric CSSOM left/top matching computeIsoCanvasLayout
    const expected = computeIsoCanvasLayout(devices, overview);
    assert.equal(ctrl.zonesLayerEl.children.length, expected.zones.length);
    for (let i = 0; i < expected.zones.length; i += 1) {
      const z = expected.zones[i];
      const pad = ctrl.zonesLayerEl.children[i];
      assert.equal(pad.style.left, `${z.x}px`);
      assert.equal(pad.style.top, `${z.y}px`);
      assert.equal(pad.style.width, `${z.w}px`);
      assert.equal(pad.style.height, `${z.h}px`);
    }

    assert.equal(ctrl._nodeEls.size, devices.length);
    for (const d of devices) {
      const pos = expected.positions.get(d.id);
      const card = ctrl._nodeEls.get(d.id);
      assert.equal(card.style.left, `${pos.x.toFixed(1)}px`);
      assert.equal(card.style.top, `${pos.y.toFixed(1)}px`);
      // Pedestal should live inside .iso-node-media so it tracks the studio PNG cleanly
      const media = card.children[0];
      assert.equal(media.className, "iso-node-media");
      assert.equal(media.children[0].className, "iso-node-pedestal");
    }

    assert.ok(ctrl._pillEls.size >= 2);
    for (const pill of ctrl._pillEls.values()) {
      assert.match(pill.style.left, /^\d+\.\d+px$/);
      assert.match(pill.style.top, /^\d+\.\d+px$/);
      assert.ok(parseFloat(pill.style.left) > 0 && parseFloat(pill.style.top) > 0);
    }

    ctrl.dispose();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    globalThis.Node = prevNode;
  }
}

testStudioAssetResolution();
testThreeColumnLayoutAndZeroOverlap();
testBezierEdgesAndColors();
testMultiOsSshEligibilityAndAutoPoll();
await testCollectDeviceSshRoutingAndFallback();
await testIsoCanvasCspSafePositioning();
testHtmlLayoutAndSecurityGuards();
console.log("test_v20_frontend: ALL PASSED");
