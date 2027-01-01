import * as THREE from "../vendor/three/three.module.js";
import { OrbitControls } from "../vendor/three/controls/OrbitControls.js";
import { RoomEnvironment } from "../vendor/three/environments/RoomEnvironment.js";
import { el, clear, svgEl } from "./dom.js";
import {
  resolveModelKey,
  getVisualSpec,
  loadModelManifest,
  loadNormalizedGlb,
  buildProxyModel,
  getModelPngPath,
  getModelStatus,
  hasModelGlb,
} from "./models.js";
import {
  deviceStateInfo,
  deviceAnomalyCount,
  deviceHasStale,
  discoveryPresenceMeta,
  isDevicePendingDiscovery,
  isDeviceRecentlyDeparted,
  isDeviceTrulyOnline,
  evidenceInfo,
  checkStateInfo,
  getPathFailureIndex,
  isOverviewStale,
  isInternetExitPath,
  TOPO_VIEW_LABELS,
} from "./format.js";
import { resolveZoneKey } from "./catalog.js";

// Architectural zone layout (demonstration diorama — NOT a real floor plan).
// Coordinates are in meters (+Y up, +Z front).
export const ZONES = Object.freeze({
  remote: { key: "remote", label: "独立远程区域", x: -8.0, z: -0.2, w: 3.6, d: 5.4, h: 0.36, y: 0 },
  living: { key: "living", label: "客厅", x: -2.4, z: -1.4, w: 5.0, d: 4.1, h: 0.38, y: 0 },
  entry: { key: "entry", label: "玄关", x: -2.4, z: 2.15, w: 5.0, d: 2.6, h: 0.38, y: 0 },
  study: { key: "study", label: "书房", x: 2.9, z: -1.0, w: 5.2, d: 4.9, h: 0.38, y: 0 },
  unassigned: { key: "unassigned", label: "未分配区", x: 2.9, z: 2.5, w: 5.2, d: 1.9, h: 0.38, y: 0 },
});

const DESK_TOP_Y = 0.42;
const CONSOLE_TOP_Y = 0.34;

export const ZONE_SLOTS = Object.freeze({
  living: [
    { key: "console-left", label: "控制台左位", x: -3.45, y: CONSOLE_TOP_Y, z: -2.05, rotY: 0.18 },
    { key: "console-right", label: "控制台右位", x: -1.3, y: CONSOLE_TOP_Y, z: -2.05, rotY: -0.05 },
    { key: "wall-shelf", label: "墙面架位", x: -2.35, y: 0.85, z: -2.95, rotY: 0 },
    { key: "floor-left", label: "地面左位", x: -3.6, y: 0, z: -0.35, rotY: 0.25 },
    { key: "floor-right", label: "地面右位", x: -1.1, y: 0, z: -0.35, rotY: -0.15 },
  ],
  study: [
    { key: "desk-back-left", label: "书桌后左", x: 1.55, y: DESK_TOP_Y, z: -1.65, rotY: -0.1 },
    { key: "desk-front-left", label: "书桌前左", x: 1.55, y: DESK_TOP_Y, z: -0.35, rotY: 0.05 },
    { key: "desk-center", label: "书桌中位", x: 3.0, y: DESK_TOP_Y, z: -1.1, rotY: -0.05 },
    { key: "desk-right", label: "书桌右位", x: 4.35, y: DESK_TOP_Y, z: -1.35, rotY: -0.2 },
    { key: "floor-1", label: "地面 1 位", x: 1.55, y: 0, z: 0.8, rotY: 0 },
    { key: "floor-2", label: "地面 2 位", x: 2.95, y: 0, z: 0.8, rotY: 0 },
    { key: "floor-3", label: "地面 3 位", x: 4.35, y: 0, z: 0.8, rotY: 0 },
  ],
  entry: [
    { key: "shelf-main", label: "置物架位", x: -2.9, y: 0.24, z: 2.05, rotY: 0.35 },
    { key: "floor-left", label: "地面左位", x: -4.0, y: 0, z: 2.05, rotY: 0.2 },
    { key: "floor-right", label: "地面右位", x: -1.2, y: 0, z: 2.05, rotY: -0.15 },
  ],
  remote: [
    { key: "north", label: "北位", x: -8.0, y: 0, z: -1.75, rotY: 0.55 },
    { key: "center", label: "中位", x: -8.0, y: 0, z: 0.05, rotY: 0.48 },
    { key: "south", label: "南位", x: -8.0, y: 0, z: 1.85, rotY: 0.42 },
  ],
  unassigned: [
    { key: "slot-1", label: "待分配 1", x: 1.15, y: 0, z: 2.45, rotY: -0.1 },
    { key: "slot-2", label: "待分配 2", x: 2.3, y: 0, z: 2.45, rotY: -0.1 },
    { key: "slot-3", label: "待分配 3", x: 3.45, y: 0, z: 2.45, rotY: -0.1 },
    { key: "slot-4", label: "待分配 4", x: 4.6, y: 0, z: 2.45, rotY: -0.1 },
  ],
});

function zoneKeyForDevice(device) {
  return resolveZoneKey(device);
}

function getSlotByKey(zoneKey, slotKey) {
  const slots = ZONE_SLOTS[zoneKey] || [];
  if (typeof slotKey !== "string" || !slotKey.trim()) return null;
  const trimmed = slotKey.trim();
  const byKey = slots.find((s) => s.key === trimmed);
  if (byKey) return byKey;
  // Also accept 1-based numeric index strings like "1", "2"
  if (/^\d+$/.test(trimmed)) {
    const idx = Number(trimmed) - 1;
    if (idx >= 0 && idx < slots.length) return slots[idx];
  }
  return null;
}

// Non-overlapping deterministic overflow grid positions outside preset slots.
function computeOverflowSlot(zoneKey, overflowIdx) {
  const spacing = 1.25;
  if (zoneKey === "remote") {
    const col = Math.floor(overflowIdx / 3) + 1;
    const row = overflowIdx % 3;
    return {
      x: -8.0 - col * 1.45,
      y: 0,
      z: -1.75 + row * 1.8,
      rotY: 0.48,
      zone: "remote",
      slot: `overflow-${overflowIdx + 1}`,
      isOverflow: true,
    };
  }
  if (zoneKey === "living") {
    const row = Math.floor(overflowIdx / 4);
    const col = overflowIdx % 4;
    return {
      x: -4.25 + col * spacing,
      y: 0,
      z: -4.55 - row * 1.35,
      rotY: 0.08,
      zone: "living",
      slot: `overflow-${overflowIdx + 1}`,
      isOverflow: true,
    };
  }
  if (zoneKey === "study") {
    const row = Math.floor(overflowIdx / 4);
    const col = overflowIdx % 4;
    return {
      x: 0.95 + col * spacing,
      y: 0,
      z: -4.55 - row * 1.35,
      rotY: -0.05,
      zone: "study",
      slot: `overflow-${overflowIdx + 1}`,
      isOverflow: true,
    };
  }
  if (zoneKey === "entry") {
    const row = Math.floor(overflowIdx / 4);
    const col = overflowIdx % 4;
    return {
      x: -4.25 + col * spacing,
      y: 0,
      z: 4.35 + row * 1.35,
      rotY: 0.1,
      zone: "entry",
      slot: `overflow-${overflowIdx + 1}`,
      isOverflow: true,
    };
  }
  // unassigned: expand neatly below the unassigned strip in a 4-column grid
  const row = Math.floor(overflowIdx / 4);
  const col = overflowIdx % 4;
  return {
    x: 1.0 + col * spacing,
    y: 0,
    z: 4.35 + row * 1.35,
    rotY: -0.08,
    zone: "unassigned",
    slot: `overflow-${overflowIdx + 1}`,
    isOverflow: true,
  };
}

function preferredSlotForUnassigned(zoneKey, device) {
  const id = (device.id || "").toLowerCase();
  const k = (device.kind || "").toLowerCase();
  if (zoneKey === "living" && (k.includes("接入点") || k.includes("ap"))) return "wall-shelf";
  if (zoneKey === "study") {
    if (id === "mint") return "desk-back-left";
    if (id === "switch" || k.includes("交换机")) return "desk-front-left";
    if (k.includes("迷你")) return "desk-center";
    if (k.includes("台式")) return "desk-right";
  }
  return null;
}

// Compute clean, deterministic, STABLE, non-overlapping 3D positions for every device.
// Pass 1: honor explicit valid placement.zone + placement.slot (first claimant wins).
// Pass 2: assign remaining devices sorted by stable id so editing one device's IP/name/services
//         never shifts other devices, and overflow devices tile onto visible extension pads.
export function computeDeviceLayout(devices) {
  const buckets = { remote: [], living: [], entry: [], study: [], unassigned: [] };
  for (const d of devices || []) {
    buckets[zoneKeyForDevice(d)].push(d);
  }

  const posMap = new Map();

  for (const zoneKey of Object.keys(buckets)) {
    const list = buckets[zoneKey];
    if (list.length === 0) continue;
    const slots = ZONE_SLOTS[zoneKey] || [];
    const usedSlots = new Set();
    const unplaced = [];

    // Pass 1: explicit slot assignments sorted by stable ID
    const sorted = [...list].sort((a, b) => String(a.id).localeCompare(String(b.id)));
    for (const d of sorted) {
      const reqSlot = d?.placement?.slot ? getSlotByKey(zoneKey, d.placement.slot) : null;
      if (reqSlot && !usedSlots.has(reqSlot.key)) {
        usedSlots.add(reqSlot.key);
        posMap.set(d.id, {
          x: reqSlot.x,
          y: reqSlot.y,
          z: reqSlot.z,
          rotY: reqSlot.rotY,
          zone: zoneKey,
          slot: reqSlot.key,
          isOverflow: false,
          explicit: true,
        });
      } else {
        unplaced.push(d);
      }
    }

    // Pass 2a: preferred semantic slots (e.g. AP on wall shelf, mint/switch on desk)
    const stillUnplaced = [];
    for (const d of unplaced) {
      const prefKey = preferredSlotForUnassigned(zoneKey, d);
      const prefSlot = prefKey ? getSlotByKey(zoneKey, prefKey) : null;
      if (prefSlot && !usedSlots.has(prefSlot.key)) {
        usedSlots.add(prefSlot.key);
        posMap.set(d.id, {
          x: prefSlot.x,
          y: prefSlot.y,
          z: prefSlot.z,
          rotY: prefSlot.rotY,
          zone: zoneKey,
          slot: prefSlot.key,
          isOverflow: false,
          explicit: false,
        });
      } else {
        stillUnplaced.push(d);
      }
    }

    // Pass 2b: remaining free preset slots, then deterministic overflow grid
    let overflowIdx = 0;
    for (const d of stillUnplaced) {
      const freeSlot = slots.find((s) => !usedSlots.has(s.key));
      if (freeSlot) {
        usedSlots.add(freeSlot.key);
        posMap.set(d.id, {
          x: freeSlot.x,
          y: freeSlot.y,
          z: freeSlot.z,
          rotY: freeSlot.rotY,
          zone: zoneKey,
          slot: freeSlot.key,
          isOverflow: false,
          explicit: false,
        });
      } else {
        posMap.set(d.id, computeOverflowSlot(zoneKey, overflowIdx++));
      }
    }
  }

  return posMap;
}

export function getOccupiedSlotMap(devices, zoneKey, excludeDeviceId = null) {
  const layout = computeDeviceLayout(devices || []);
  const map = new Map();
  for (const d of devices || []) {
    if (excludeDeviceId && d.id === excludeDeviceId) continue;
    const p = layout.get(d.id);
    if (p && p.zone === zoneKey && p.slot) {
      map.set(p.slot, d);
    }
  }
  return map;
}

function getVisibleLinksAndPaths(overview, layer) {
  const links = overview?.links || [];
  const paths = overview?.paths || [];

  if (layer === "all") {
    return { showLinks: true, paths, links };
  }
  if (layer === "access") {
    return { showLinks: true, paths: [], links };
  }
  if (layer === "route") {
    return { showLinks: false, paths: paths.filter((p) => p.view === "route"), links: [] };
  }
  if (layer === "proxy") {
    return { showLinks: false, paths: paths.filter((p) => p.view === "proxy" || p.view === "dns"), links: [] };
  }
  if (layer === "overlay") {
    return { showLinks: false, paths: paths.filter((p) => p.view === "overlay"), links: [] };
  }

  // Default "key" layer: keep the 3D miniature super clean — show only active fault paths,
  // per-client EasyTier P2P/relay links (plus 1 DNS 1053 contrast if DNS failed),
  // AND any manual access links so manually registered topology is immediately visible.
  const hasDnsFail = paths.some((p) => p.view === "dns" && p.state === "failed");
  const keyPaths = paths.filter((p) => {
    if (p.state === "failed") return true;
    if (p.id === "p2p" || p.id === "relay") return true;
    if (hasDnsFail && p.id === "dns-local") return true;
    return false;
  });
  const manualLinks = links.filter((l) => l.evidence === "manual");
  return { showLinks: manualLinks.length > 0, paths: keyPaths, links: manualLinks };
}

function edgePaletteColor(evidence, state) {
  if (state === "failed") return 0xdc2626;
  if (state === "stale") return 0xd97706;
  if (evidence === "observed") return 0x059669;
  if (evidence === "probed") return 0x2563eb;
  if (evidence === "manual") return 0x7c3aed;
  if (evidence === "configured") return 0x64748b;
  return 0x94a3b8;
}

function edgeCssColor(evidence, state) {
  if (state === "failed") return "#dc2626";
  if (state === "stale") return "#d97706";
  return evidenceInfo(evidence).color;
}

function buildPathAnchorSegments(path, posMap, targetAnchors) {
  const hops = Array.isArray(path.hops) ? path.hops : [];
  const entries = [];
  if (path.from && posMap.has(path.from)) {
    entries.push({ nodeId: path.from, pos: posMap.get(path.from), hopIndex: -1, hop: null });
  }
  hops.forEach((hop, idx) => {
    if (hop.deviceId && posMap.has(hop.deviceId)) {
      const prev = entries[entries.length - 1];
      if (!prev || prev.nodeId !== hop.deviceId) {
        entries.push({ nodeId: hop.deviceId, pos: posMap.get(hop.deviceId), hopIndex: idx, hop });
      } else if (hop.state === "failed" || hop.state === "stale") {
        prev.failAfter = hop;
        prev.failAfterIndex = idx;
      }
    }
  });
  const tAnchor = targetAnchors.get(path.id);
  const failIdx = getPathFailureIndex(path);
  const failHop = failIdx >= 0 ? hops[failIdx] : null;

  if (tAnchor) {
    const prev = entries[entries.length - 1];
    if (!prev || prev.nodeId !== tAnchor.id) {
      entries.push({ nodeId: tAnchor.id, pos: tAnchor, hopIndex: hops.length, hop: hops[hops.length - 1] || null, isTarget: true });
    }
  }

  const segments = [];
  for (let i = 0; i < entries.length - 1; i++) {
    const cur = entries[i];
    const nxt = entries[i + 1];
    let segState = nxt.hop ? nxt.hop.state : path.state;
    let segEvidence = nxt.hop ? nxt.hop.evidence : "unknown";

    if (nxt.isTarget && failHop) {
      if (cur.failAfter) {
        segState = cur.failAfter.state;
        segEvidence = cur.failAfter.evidence;
      } else if (failIdx >= cur.hopIndex) {
        segState = failHop.state;
        segEvidence = failHop.evidence;
      } else {
        segState = "unknown";
        segEvidence = "configured";
      }
    } else if (nxt.hop && nxt.hop.state === "failed") {
      segState = "failed";
      segEvidence = nxt.hop.evidence;
    } else if (failIdx >= 0 && cur.hopIndex >= failIdx) {
      segState = "unknown";
      segEvidence = "configured";
    }

    segments.push({
      fromPos: cur.pos,
      toPos: nxt.pos,
      fromId: cur.nodeId,
      toId: nxt.nodeId,
      state: segState,
      evidence: segEvidence,
      isRelay: Boolean((nxt.hop?.label || "").includes("中转") || (cur.hop?.label || "").includes("中转")),
    });
  }
  return segments;
}

function computeTargetAnchors(paths, deviceAddressesSet = new Set()) {
  const anchors = new Map();
  const unique = new Map();
  for (const p of paths) {
    if (!p.target) continue;
    // Skip creating an external beacon when the target is simply an overlay/LAN IP
    // already belonging to a placed device (e.g. mint's 10.42.0.60).
    if (deviceAddressesSet.has(p.target.trim())) continue;
    // Group clean external target beacons on the back-right architectural edge
    const short = p.target.includes("127.0.0.1:1053")
      ? "DNS 1053"
      : p.target.includes(":53")
        ? "DNS 53"
        : p.target.includes("board.example.org")
          ? "board.example.org"
          : p.target.includes("www.example.org")
            ? "互联网出口"
            : p.target;
    if (!unique.has(short)) {
      unique.set(short, {
        id: `__ext_${unique.size}`,
        label: short,
        full: p.target,
        state: p.state,
      });
    } else if (p.state === "failed") {
      unique.get(short).state = "failed";
    }
    anchors.set(p.id, unique.get(short));
  }
  const list = Array.from(unique.values()).slice(0, 5);
  const total = list.length;
  const startZ = -((total - 1) * 1.15) / 2;
  list.forEach((item, i) => {
    item.x = 6.35;
    item.y = 0.04;
    item.z = startZ + i * 1.15;
  });
  // Filter map to only placed anchors
  const kept = new Set(list.map((x) => x.id));
  const out = new Map();
  for (const [pid, a] of anchors.entries()) {
    if (kept.has(a.id)) out.set(pid, a);
  }
  return { list, map: out };
}

function detectWebGLSupport() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("nowebgl") === "1" || params.get("renderer") === "svg") return false;
  try {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2") || canvas.getContext("webgl") || canvas.getContext("experimental-webgl");
    return Boolean(gl);
  } catch {
    return false;
  }
}

export class SpatialSceneController {
  constructor(mountEl, callbacks) {
    this.mountEl = mountEl;
    this.callbacks = callbacks || {};
    this.overview = null;
    this.layer = "key";
    this.selectedDeviceId = null;
    this.selectedPathId = null;
    this.highlightedDeviceIds = new Set();
    this.hoveredDeviceId = null;
    this.presenceFilter = "all"; // all | online | pending | departed
    this.stickyPositions = new Map(); // devId -> last assigned slot object (prevents jumping during auto-refresh)
    this.svgZoom = 1;
    this.showLabels = true;
    this.theme = "light";
    this.mode = "none"; // webgl | svg
    this.destroyed = false;
    this.posMap = new Map();
    this.deviceGroups = new Map();
    this.deviceMeta = new Map();
    this.pickables = [];
    this.linkPickables = [];
    this.labelButtons = new Map();
    this.targetMarkers = [];
    this.rafId = 0;
    this.needsRender = true;
    this.cameraInitialized = false;
    this.modelProgress = { done: 0, total: 0, usingGlb: false };

    this._init();
  }

  _init() {
    clear(this.mountEl);
    this.stage = el("div", { class: "spatial-stage" });
    this.labelsLayer = el("div", { class: "spatial-labels", "aria-label": "空间设备标签" });
    this.progressEl = el("div", { class: "spatial-progress", hidden: true });
    this.mountEl.append(this.stage, this.labelsLayer, this.progressEl);

    if (detectWebGLSupport()) {
      try {
        this._initThree();
        this.mode = "webgl";
      } catch {
        this.mode = "svg";
      }
    } else {
      this.mode = "svg";
    }

    if (this.mode === "svg") {
      this._initSvgFallback();
    }

    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(this.mountEl);
  }

  _initThree() {
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(32, 16 / 10, 0.2, 120);

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false,
      powerPreference: "high-performance",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.NeutralToneMapping;
    this.renderer.toneMappingExposure = 1.02;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.domElement.className = "spatial-canvas";
    this.renderer.domElement.setAttribute("role", "img");
    this.renderer.domElement.setAttribute("aria-label", "3D 等距局域网空间视图");

    this.stage.append(this.renderer.domElement);

    // Studio IBL environment matching Blender Khronos PBR Neutral lighting
    this.pmrem = new THREE.PMREMGenerator(this.renderer);
    this.envTex = this.pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    this.scene.environment = this.envTex;

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.maxPolarAngle = Math.PI * 0.47;
    this.controls.minPolarAngle = 0.22;
    this.controls.minDistance = 4.2;
    this.controls.maxDistance = 42;
    this.controls.screenSpacePanning = true;
    this.controls.addEventListener("change", () => {
      this.needsRender = true;
    });

    // Soft warm-neutral studio lights with crisp clearcoat reflections & contact shadows
    this.hemiLight = new THREE.HemisphereLight(0xfffdf9, 0x94a3b8, 0.72);
    this.scene.add(this.hemiLight);

    this.keyLight = new THREE.DirectionalLight(0xfffaf0, 1.85);
    this.keyLight.position.set(10, 15, 11);
    this.keyLight.castShadow = true;
    this.keyLight.shadow.mapSize.set(2048, 2048);
    this.keyLight.shadow.camera.near = 2;
    this.keyLight.shadow.camera.far = 48;
    this.keyLight.shadow.camera.left = -12;
    this.keyLight.shadow.camera.right = 11;
    this.keyLight.shadow.camera.top = 9;
    this.keyLight.shadow.camera.bottom = -9;
    this.keyLight.shadow.bias = -0.0004;
    this.keyLight.shadow.normalBias = 0.02;
    this.keyLight.shadow.radius = 2.0;
    this.scene.add(this.keyLight);

    this.rimLight = new THREE.DirectionalLight(0xcfe0f7, 0.75);
    this.rimLight.position.set(-11, 7, -9);
    this.scene.add(this.rimLight);

    // Subtle cool-white front-side fill so dark plastics, optical lenses & front ports stay legible
    this.fillLight = new THREE.DirectionalLight(0xeef5ff, 0.68);
    this.fillLight.position.set(-7, 5, 12);
    this.scene.add(this.fillLight);

    // Scene containers
    this.archGroup = new THREE.Group();
    this.deviceLayer = new THREE.Group();
    this.linkLayer = new THREE.Group();
    this.targetLayer = new THREE.Group();
    this.scene.add(this.archGroup, this.deviceLayer, this.targetLayer, this.linkLayer);

    this._applyThemeThree();
    this._buildArchitecture();

    // Pointer raycasting (distinguish click from drag)
    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2();
    let downX = 0;
    let downY = 0;
    const domEl = this.renderer.domElement;

    domEl.addEventListener("pointerdown", (e) => {
      downX = e.clientX;
      downY = e.clientY;
    });
    domEl.addEventListener("pointermove", (e) => this._handleHover(e));
    domEl.addEventListener("pointerup", (e) => {
      if (Math.hypot(e.clientX - downX, e.clientY - downY) > 6) return;
      this._handleClick(e);
    });
    domEl.addEventListener("pointerleave", () => {
      if (this.hoveredDeviceId) {
        this.hoveredDeviceId = null;
        this._updateSelectionRings();
        this.needsRender = true;
      }
      domEl.style.cursor = "grab";
    });

    this.resize();
    this._startLoop();
  }

  _initSvgFallback() {
    this.svgWrap = el("div", { class: "spatial-svg-wrap" });
    this.stage.append(this.svgWrap);
  }

  _applyThemeThree() {
    if (!this.scene) return;
    const dark = this.theme === "dark";
    this.scene.background = new THREE.Color(dark ? 0x101722 : 0xe1e6ee);
    this.scene.environmentIntensity = dark ? 1.05 : 0.85;
    this.hemiLight.intensity = dark ? 0.68 : 0.72;
    this.keyLight.intensity = dark ? 1.75 : 1.85;
    this.rimLight.intensity = dark ? 0.88 : 0.65;
  }

  _buildArchitecture() {
    if (!this.archGroup) return;
    clearGroup(this.archGroup);
    const dark = this.theme === "dark";

    const plinthMat = new THREE.MeshStandardMaterial({
      color: dark ? 0x1c2635 : 0xf4f5f7,
      roughness: 0.85,
      metalness: 0.02,
    });
    const wallMat = new THREE.MeshStandardMaterial({
      color: dark ? 0x2c394d : 0xd7dce3,
      roughness: 0.82,
      metalness: 0.02,
    });
    const wallCapMat = new THREE.MeshStandardMaterial({
      color: dark ? 0x3b4b63 : 0xbec7d4,
      roughness: 0.72,
      metalness: 0.05,
    });
    const deskMat = new THREE.MeshStandardMaterial({
      color: dark ? 0x303f54 : 0xf2f4f8,
      roughness: 0.62,
      metalness: 0.06,
    });
    const legMat = new THREE.MeshStandardMaterial({
      color: dark ? 0x182230 : 0x64748b,
      roughness: 0.55,
      metalness: 0.35,
    });
    const oakMat = new THREE.MeshStandardMaterial({
      color: dark ? 0x5c4b39 : 0xc0a482,
      roughness: 0.78,
      metalness: 0.02,
    });

    // Subtle ground shadow receiver plane below floating plinths
    const ground = new THREE.Mesh(
      new THREE.PlaneGeometry(80, 80),
      new THREE.ShadowMaterial({ opacity: dark ? 0.38 : 0.14 }),
    );
    ground.rotation.x = -Math.PI / 2;
    ground.position.y = -0.39;
    ground.receiveShadow = true;
    this.archGroup.add(ground);

    // Home main slab plinth
    const homeSlab = new THREE.Mesh(new THREE.BoxGeometry(11.0, 0.36, 7.2), plinthMat);
    homeSlab.position.set(0.25, -0.2, 0.0);
    homeSlab.receiveShadow = true;
    homeSlab.castShadow = true;
    this.archGroup.add(homeSlab);

    // Zone colored matte floor tiles (warmer & stronger contrast so rooms read instantly)
    const zoneColors = dark
      ? { living: 0x302f32, study: 0x223144, entry: 0x2f3134, unassigned: 0x232c38, remote: 0x1c2f47 }
      : { living: 0xe6dfd3, study: 0xd8e1ec, entry: 0xded9cf, unassigned: 0xd9dfe7, remote: 0xcbd8e8 };

    for (const z of Object.values(ZONES)) {
      if (z.key === "remote") {
        // Physically separated outdoor floating plinth
        const rSlab = new THREE.Mesh(new THREE.BoxGeometry(z.w, z.h, z.d), new THREE.MeshStandardMaterial({
          color: zoneColors.remote,
          roughness: 0.84,
          metalness: 0.03,
        }));
        rSlab.position.set(z.x, -z.h / 2, z.z);
        rSlab.receiveShadow = true;
        rSlab.castShadow = true;
        this.archGroup.add(rSlab);
      } else {
        const tile = new THREE.Mesh(
          new THREE.BoxGeometry(z.w - 0.12, 0.025, z.d - 0.12),
          new THREE.MeshStandardMaterial({ color: zoneColors[z.key], roughness: 0.9, metalness: 0.01 }),
        );
        tile.position.set(z.x, 0.0, z.z);
        tile.receiveShadow = true;
        this.archGroup.add(tile);
      }
    }

    // Subtle low-contrast dashed border around unassigned zone
    const u = ZONES.unassigned;
    const uEdges = new THREE.LineLoop(
      new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(u.x - u.w / 2 + 0.14, 0.02, u.z - u.d / 2 + 0.14),
        new THREE.Vector3(u.x + u.w / 2 - 0.14, 0.02, u.z - u.d / 2 + 0.14),
        new THREE.Vector3(u.x + u.w / 2 - 0.14, 0.02, u.z + u.d / 2 - 0.14),
        new THREE.Vector3(u.x - u.w / 2 + 0.14, 0.02, u.z + u.d / 2 - 0.14),
      ]),
      new THREE.LineDashedMaterial({ color: dark ? 0x64748b : 0x94a3b8, dashSize: 0.22, gapSize: 0.16, transparent: true, opacity: 0.7 }),
    );
    uEdges.computeLineDistances();
    this.archGroup.add(uEdges);

    // Subtle low-contrast floor grid inside home plinth
    const grid = new THREE.GridHelper(10.6, 14, dark ? 0x334155 : 0xcbd5e1, dark ? 0x263244 : 0xdbe2ea);
    grid.position.set(0.25, 0.016, 0);
    if (Array.isArray(grid.material)) {
      grid.material.forEach((m) => { m.transparent = true; m.opacity = dark ? 0.22 : 0.28; });
    } else {
      grid.material.transparent = true;
      grid.material.opacity = dark ? 0.22 : 0.28;
    }
    this.archGroup.add(grid);

    // Half-height architectural back walls with crisp coping caps
    const backWall = new THREE.Mesh(new THREE.BoxGeometry(10.8, 1.38, 0.16), wallMat);
    backWall.position.set(0.25, 0.69, -3.45);
    backWall.castShadow = true;
    backWall.receiveShadow = true;
    this.archGroup.add(backWall);

    const backCap = new THREE.Mesh(new THREE.BoxGeometry(10.82, 0.04, 0.2), wallCapMat);
    backCap.position.set(0.25, 1.4, -3.45);
    this.archGroup.add(backCap);

    const dividerWall = new THREE.Mesh(new THREE.BoxGeometry(0.14, 1.0, 3.6), wallMat);
    dividerWall.position.set(0.2, 0.5, -1.65);
    dividerWall.castShadow = true;
    dividerWall.receiveShadow = true;
    this.archGroup.add(dividerWall);

    const dividerCap = new THREE.Mesh(new THREE.BoxGeometry(0.18, 0.035, 3.62), wallCapMat);
    dividerCap.position.set(0.2, 1.015, -1.65);
    this.archGroup.add(dividerCap);

    // Living room low oak console bench
    const bench = new THREE.Mesh(new THREE.BoxGeometry(3.4, CONSOLE_TOP_Y, 0.96), oakMat);
    bench.position.set(-2.38, CONSOLE_TOP_Y / 2, -2.05);
    bench.castShadow = true;
    bench.receiveShadow = true;
    this.archGroup.add(bench);

    // Living room subtle wall shelf for AP
    const apShelf = new THREE.Mesh(new THREE.BoxGeometry(0.95, 0.06, 0.62), deskMat);
    apShelf.position.set(-2.35, 0.82, -3.02);
    apShelf.castShadow = true;
    apShelf.receiveShadow = true;
    this.archGroup.add(apShelf);

    // Entry slim console shelf for camera
    const entryShelf = new THREE.Mesh(new THREE.BoxGeometry(1.1, 0.24, 0.72), oakMat);
    entryShelf.position.set(-2.9, 0.12, 2.05);
    entryShelf.castShadow = true;
    entryShelf.receiveShadow = true;
    this.archGroup.add(entryShelf);

    // Study work desk (top surface at y = DESK_TOP_Y) with darker steel legs
    const deskTop = new THREE.Mesh(new THREE.BoxGeometry(4.1, 0.08, 2.2), deskMat);
    deskTop.position.set(2.95, DESK_TOP_Y - 0.04, -1.1);
    deskTop.castShadow = true;
    deskTop.receiveShadow = true;
    this.archGroup.add(deskTop);
    for (const [lx, lz] of [[1.05, -2.02], [4.85, -2.02], [1.05, -0.18], [4.85, -0.18]]) {
      const leg = new THREE.Mesh(new THREE.BoxGeometry(0.08, DESK_TOP_Y - 0.08, 0.08), legMat);
      leg.position.set(lx, (DESK_TOP_Y - 0.08) / 2, lz);
      leg.castShadow = true;
      this.archGroup.add(leg);
    }
  }

  setTheme(theme) {
    if (this.theme === theme) return;
    this.theme = theme;
    if (this.mode === "webgl") {
      this._applyThemeThree();
      this._buildArchitecture();
      if (this.overview) this._syncDevices(this.overview);
      this.needsRender = true;
    } else if (this.overview) {
      this._renderSvgFallback();
    }
  }

  setShowLabels(show) {
    this.showLabels = Boolean(show);
    this.labelsLayer.hidden = !this.showLabels;
    this.needsRender = true;
  }

  _fitCameraToBox(box, margin = 1.12) {
    if (!this.camera || !this.controls) return;
    const w = this.mountEl.clientWidth || 1055;
    const h = this.mountEl.clientHeight || 560;
    const aspect = w / Math.max(h, 1);
    this.camera.aspect = aspect;
    this.camera.updateProjectionMatrix();

    const center = new THREE.Vector3();
    box.getCenter(center);
    // Slight downward target bias positions diorama visually centered or gently above center
    center.y -= 0.08;

    const dir = new THREE.Vector3(0.22, 0.56, 0.80).normalize();
    const worldUp = new THREE.Vector3(0, 1, 0);
    const right = new THREE.Vector3().crossVectors(worldUp, dir).normalize();
    const camUp = new THREE.Vector3().crossVectors(dir, right).normalize();

    let minR = Infinity, maxR = -Infinity;
    let minU = Infinity, maxU = -Infinity;
    let minD = Infinity, maxD = -Infinity;
    const corners = [
      [box.min.x, box.min.y, box.min.z],
      [box.min.x, box.min.y, box.max.z],
      [box.min.x, box.max.y, box.min.z],
      [box.min.x, box.max.y, box.max.z],
      [box.max.x, box.min.y, box.min.z],
      [box.max.x, box.min.y, box.max.z],
      [box.max.x, box.max.y, box.min.z],
      [box.max.x, box.max.y, box.max.z],
    ];
    const tmp = new THREE.Vector3();
    for (const [cx, cy, cz] of corners) {
      tmp.set(cx - center.x, cy - center.y, cz - center.z);
      const r = tmp.dot(right);
      const u = tmp.dot(camUp);
      const d = tmp.dot(dir);
      if (r < minR) minR = r;
      if (r > maxR) maxR = r;
      if (u < minU) minU = u;
      if (u > maxU) maxU = u;
      if (d < minD) minD = d;
      if (d > maxD) maxD = d;
    }

    const spanW = maxR - minR;
    const spanH = maxU - minU;
    const vFov = THREE.MathUtils.degToRad(this.camera.fov);
    const hFov = 2 * Math.atan(Math.tan(vFov / 2) * aspect);
    const distV = (spanH / 2) / Math.tan(vFov / 2);
    const distH = (spanW / 2) / Math.tan(hFov / 2);
    const dist = Math.max(distV, distH) * margin + (maxD - minD) * 0.25;

    this.camera.position.copy(center).addScaledVector(dir, dist);
    this.controls.target.copy(center);
    this.controls.update();
    this.cameraInitialized = true;
    this.needsRender = true;
  }

  setPresenceFilter(filter) {
    this.presenceFilter = filter || "all";
    if (this.mode === "webgl" && this.overview) {
      this._updateSelectionRings();
      this._syncLabelButtons(this.overview.devices || []);
      this.needsRender = true;
    } else if (this.overview) {
      this._renderSvgFallback();
    }
  }

  _matchesPresenceFilter(dev) {
    if (!this.presenceFilter || this.presenceFilter === "all") return true;
    if (this.presenceFilter === "online") return isDeviceTrulyOnline(dev, this.overview);
    if (this.presenceFilter === "pending") return isDevicePendingDiscovery(dev);
    if (this.presenceFilter === "departed") return isDeviceRecentlyDeparted(dev);
    return true;
  }

  zoomSvg(delta) {
    if (this.mode !== "svg" || !this.svgWrap) return;
    this.svgZoom = Math.min(2.4, Math.max(0.7, Number((this.svgZoom + delta).toFixed(2))));
    const svg = this.svgWrap.querySelector("svg");
    if (svg) {
      svg.style.transform = `scale(${this.svgZoom})`;
      svg.style.transformOrigin = "center center";
    }
  }

  resetCamera() {
    if (this.mode === "svg") {
      this.svgZoom = 1;
      const svg = this.svgWrap?.querySelector("svg");
      if (svg) {
        svg.style.transform = "";
      }
      return;
    }
    if (this.mode !== "webgl" || !this.camera || !this.controls) return;
    // Dynamically include any overflow devices so none ever disappear off-frame
    const box = new THREE.Box3(
      new THREE.Vector3(-9.9, -0.36, -3.55),
      new THREE.Vector3(6.65, 1.55, 3.65),
    );
    for (const pos of this.posMap.values()) {
      box.expandByPoint(new THREE.Vector3(pos.x - 0.85, Math.min(-0.36, pos.y), pos.z - 0.85));
      box.expandByPoint(new THREE.Vector3(pos.x + 0.85, Math.max(1.55, pos.y + 1.0), pos.z + 0.85));
    }
    const w = this.mountEl.clientWidth || 1055;
    this._fitCameraToBox(box, w < 640 ? 1.04 : 1.1);
  }

  focusZone(zoneKey) {
    if (this.mode !== "webgl" || !this.camera || !this.controls) return;
    if (!zoneKey || zoneKey === "all" || !ZONES[zoneKey]) {
      this.resetCamera();
      return;
    }
    const z = ZONES[zoneKey];
    const box = new THREE.Box3(
      new THREE.Vector3(z.x - z.w / 2 - 0.35, -0.2, z.z - z.d / 2 - 0.35),
      new THREE.Vector3(z.x + z.w / 2 + 0.35, 1.4, z.z + z.d / 2 + 0.35),
    );
    for (const pos of this.posMap.values()) {
      if (pos.zone === zoneKey) {
        box.expandByPoint(new THREE.Vector3(pos.x - 0.75, pos.y, pos.z - 0.75));
        box.expandByPoint(new THREE.Vector3(pos.x + 0.75, pos.y + 1.0, pos.z + 0.75));
      }
    }
    this._fitCameraToBox(box, 1.18);
  }

  focusDevice(deviceId) {
    if (!deviceId || !this.posMap.has(deviceId)) return;
    if (this.mode !== "webgl" || !this.camera || !this.controls) return;
    const p = this.posMap.get(deviceId);
    const destTarget = new THREE.Vector3(p.x, p.y + 0.35, p.z);
    const offset = this.camera.position.clone().sub(this.controls.target);
    const clampedLen = Math.min(Math.max(offset.length(), 7.5), 14.5);
    offset.normalize().multiplyScalar(clampedLen);
    this.controls.target.copy(destTarget);
    this.camera.position.copy(destTarget).add(offset);
    this.controls.update();
    this.needsRender = true;
  }

  setSelection({ deviceId = null, pathId = null, highlightedIds = [] } = {}) {
    this.selectedDeviceId = deviceId;
    this.selectedPathId = pathId;
    this.highlightedDeviceIds = new Set(highlightedIds || []);
    if (this.mode === "webgl") {
      this._updateSelectionRings();
      if (this.overview) this._syncLinks(this.overview);
      this.needsRender = true;
    } else if (this.overview) {
      this._renderSvgFallback();
    }
  }

  setLayer(layer) {
    this.layer = layer || "key";
    if (this.mode === "webgl" && this.overview) {
      this._syncLinks(this.overview);
      this._syncLabelButtons(this.overview.devices || []);
      this.needsRender = true;
    } else if (this.overview) {
      this._renderSvgFallback();
    }
  }

  _stabilizeLayout(devices) {
    // 先计算基础布局，然后锁定已存在且区域/显式槽位未改变设备的坐标，
    // 确保新设备上线或 30s 自动刷新时，已有设备绝不跳位！
    const rawMap = computeDeviceLayout(devices || []);
    const finalMap = new Map();
    const occupied = new Set();
    const aliveIds = new Set((devices || []).map((d) => d.id));
    for (const oldId of Array.from(this.stickyPositions.keys())) {
      if (!aliveIds.has(oldId)) this.stickyPositions.delete(oldId);
    }

    const posKey = (p) => `${p.zone}:${p.slot || `${p.x.toFixed(2)},${p.z.toFixed(2)}`}`;

    // Pass 1: keep explicit slots and sticky slots whose zone didn't change
    for (const d of devices || []) {
      const target = rawMap.get(d.id);
      if (!target) continue;
      if (target.explicit) {
        finalMap.set(d.id, target);
        occupied.add(posKey(target));
        continue;
      }
      const prev = this.stickyPositions.get(d.id);
      if (prev && prev.zone === target.zone && !occupied.has(posKey(prev))) {
        finalMap.set(d.id, prev);
        occupied.add(posKey(prev));
      }
    }

    // Pass 2: place new devices (or zone-moved devices) into free preset slots, then overflow grid
    for (const d of devices || []) {
      if (finalMap.has(d.id)) continue;
      const target = rawMap.get(d.id);
      if (!target) continue;
      if (!occupied.has(posKey(target))) {
        finalMap.set(d.id, target);
        occupied.add(posKey(target));
        continue;
      }
      const slots = ZONE_SLOTS[target.zone] || [];
      let chosen = null;
      for (const s of slots) {
        const cand = { x: s.x, y: s.y, z: s.z, rotY: s.rotY, zone: target.zone, slot: s.key, isOverflow: false, explicit: false };
        if (!occupied.has(posKey(cand))) {
          chosen = cand;
          break;
        }
      }
      if (!chosen) {
        let ovIdx = 0;
        while (ovIdx < 64) {
          const cand = computeOverflowSlot(target.zone, ovIdx++);
          if (!occupied.has(posKey(cand))) {
            chosen = cand;
            break;
          }
        }
      }
      finalMap.set(d.id, chosen || target);
      occupied.add(posKey(chosen || target));
    }

    this.stickyPositions = new Map(finalMap);
    return finalMap;
  }

  _ensureNewDevicesVisible(newDeviceIds) {
    if (!newDeviceIds || newDeviceIds.length === 0) return;
    if (this.mode !== "webgl" || !this.camera || !this.controls || !this.cameraInitialized) return;
    this.camera.updateMatrixWorld();
    const frustum = new THREE.Frustum();
    const projScreen = new THREE.Matrix4().multiplyMatrices(
      this.camera.projectionMatrix,
      this.camera.matrixWorldInverse,
    );
    frustum.setFromProjectionMatrix(projScreen);

    let needExpand = false;
    for (const id of newDeviceIds) {
      const pos = this.posMap.get(id);
      if (!pos) continue;
      const box = new THREE.Box3(
        new THREE.Vector3(pos.x - 0.8, pos.y, pos.z - 0.8),
        new THREE.Vector3(pos.x + 0.8, pos.y + 1.0, pos.z + 0.8),
      );
      if (!frustum.intersectsBox(box)) {
        needExpand = true;
        break;
      }
    }
    if (!needExpand) return;

    // 仅在新增设备超出当前视野时扩大包络至可见，尽量保持用户当前视角方向。
    const box = new THREE.Box3(
      new THREE.Vector3(-9.9, -0.36, -3.55),
      new THREE.Vector3(6.65, 1.55, 3.65),
    );
    for (const pos of this.posMap.values()) {
      box.expandByPoint(new THREE.Vector3(pos.x - 0.85, Math.min(-0.36, pos.y), pos.z - 0.85));
      box.expandByPoint(new THREE.Vector3(pos.x + 0.85, Math.max(1.55, pos.y + 1.0), pos.z + 0.85));
    }
    const w = this.mountEl.clientWidth || 1055;
    this._fitCameraToBox(box, w < 640 ? 1.04 : 1.1);
  }

  async updateData(overview, { isRefresh = false } = {}) {
    const prevIds = new Set(this.stickyPositions.keys());
    this.overview = overview;
    this.posMap = this._stabilizeLayout(overview?.devices || []);
    const newDeviceIds = (overview?.devices || [])
      .map((d) => d.id)
      .filter((id) => !prevIds.has(id));

    if (this.mode === "webgl") {
      await loadModelManifest();
      await this._syncDevices(overview);
      this._syncLinks(overview);
      this._syncLabelButtons(overview?.devices || []);
      if (!this.cameraInitialized && !isRefresh) {
        this.resetCamera();
      } else if (this.cameraInitialized && isRefresh && newDeviceIds.length > 0) {
        this._ensureNewDevicesVisible(newDeviceIds);
      }
      this.needsRender = true;
    } else {
      await loadModelManifest();
      this._renderSvgFallback();
    }
  }

  _updateProgress() {
    const { done, total, usingGlb } = this.modelProgress;
    if (usingGlb && total > 0 && done < total) {
      this.progressEl.hidden = false;
      this.progressEl.textContent = `加载 3D 模型 ${done}/${total}…`;
    } else if (usingGlb && total > 0) {
      this.progressEl.hidden = false;
      this.progressEl.textContent = `已载入 ${done}/${total} 个原创模型`;
    } else {
      const st = getModelStatus();
      this.progressEl.hidden = false;
      this.progressEl.textContent = st.manifestLoaded && st.glbCount > 0
        ? `已载入 ${st.glbCount} 个原创模型`
        : "示意代理体 · 待接入 GLB 清单";
    }
  }

  async _syncDevices(overview) {
    if (!this.deviceLayer) return;
    const devices = overview?.devices || [];
    const alive = new Set(devices.map((d) => d.id));

    // Remove departed devices
    for (const [id, grp] of this.deviceGroups.entries()) {
      if (!alive.has(id)) {
        this.deviceLayer.remove(grp);
        this.deviceGroups.delete(id);
        this.deviceMeta.delete(id);
      }
    }

    const keys = devices.map((d) => resolveModelKey(d));
    const glbKeys = keys.filter(hasModelGlb);
    this.modelProgress = { done: 0, total: glbKeys.length, usingGlb: glbKeys.length > 0 };
    this._updateProgress();

    const dark = this.theme === "dark";
    const staleAll = isOverviewStale(overview);

    for (const dev of devices) {
      const pos = this.posMap.get(dev.id) || { x: 0, y: 0, z: 0, rotY: 0 };
      const modelKey = resolveModelKey(dev);
      let grp = this.deviceGroups.get(dev.id);
      let meta = this.deviceMeta.get(dev.id);

      if (!grp || meta?.modelKey !== modelKey || meta?.dark !== dark) {
        if (grp) this.deviceLayer.remove(grp);
        grp = new THREE.Group();
        grp.name = `device-${dev.id}`;
        grp.userData.deviceId = dev.id;

        // Ground selection / status ring
        const ringGeo = new THREE.RingGeometry(0.42, 0.52, 32);
        ringGeo.rotateX(-Math.PI / 2);
        const ringMat = new THREE.MeshBasicMaterial({
          color: 0x2563eb,
          transparent: true,
          opacity: 0.0,
          side: THREE.DoubleSide,
          depthWrite: false,
        });
        const ring = new THREE.Mesh(ringGeo, ringMat);
        ring.position.y = 0.025;
        ring.name = "status-ring";
        grp.add(ring);

        // Start with clean proxy silhouette immediately so scene is never empty
        const proxy = buildProxyModel(modelKey, { dark });
        grp.add(proxy);

        // Measure anchor height for projected label
        const box = new THREE.Box3().setFromObject(proxy);
        grp.userData.labelY = Math.max(box.max.y, 0.35) + 0.18;

        this.deviceLayer.add(grp);
        this.deviceGroups.set(dev.id, grp);
        meta = { modelKey, dark, hasRealGlb: false, currentChild: proxy };
        this.deviceMeta.set(dev.id, meta);

        // Load real Blender GLB asynchronously if listed in manifest
        if (hasModelGlb(modelKey)) {
          loadNormalizedGlb(modelKey).then((glb) => {
            this.modelProgress.done += 1;
            this._updateProgress();
            if (!glb || this.destroyed) return;
            const latestGrp = this.deviceGroups.get(dev.id);
            const latestMeta = this.deviceMeta.get(dev.id);
            if (!latestGrp || !latestMeta || latestMeta.modelKey !== modelKey) return;
            latestGrp.remove(latestMeta.currentChild);
            latestGrp.add(glb);
            latestMeta.currentChild = glb;
            latestMeta.hasRealGlb = true;
            const nb = new THREE.Box3().setFromObject(glb);
            latestGrp.userData.labelY = Math.max(nb.max.y, 0.35) + 0.18;
            this._rebuildPickables();
            this.needsRender = true;
          });
        }
      } else if (meta?.hasRealGlb) {
        this.modelProgress.done += 1;
        this._updateProgress();
      }

      // Render subtle extension pad when device occupies an overflow slot so it never floats
      let pad = grp.getObjectByName("overflow-pad");
      if (pos.isOverflow) {
        if (!pad) {
          pad = new THREE.Mesh(
            new THREE.BoxGeometry(1.08, 0.16, 1.08),
            new THREE.MeshStandardMaterial({
              color: dark ? 0x253245 : 0xe2e8f0,
              roughness: 0.85,
              metalness: 0.04,
            }),
          );
          pad.position.set(0, -0.08, 0);
          pad.receiveShadow = true;
          pad.castShadow = true;
          pad.name = "overflow-pad";
          grp.add(pad);
        }
      } else if (pad) {
        grp.remove(pad);
      }

      grp.position.set(pos.x, pos.y, pos.z);
      // Use signature hardware viewing angle (phones expose rear cameras, laptops expose keyboard,
      // desktop exposes front+side window, router exposes beveled top+antennas) instead of uniform yaw.
      const spec = getVisualSpec(modelKey);
      grp.rotation.y = typeof spec.rotY === "number" ? spec.rotY : (pos.rotY || 0);
      grp.userData.state = staleAll ? "stale" : dev.state;
      grp.userData.anom = deviceAnomalyCount(dev);
      grp.userData.stale = staleAll || deviceHasStale(dev);
      grp.userData.isOverflow = Boolean(pos.isOverflow);
      grp.userData.zone = pos.zone;
    }

    this._rebuildPickables();
    this._updateSelectionRings();
    this._syncLabelButtons(devices);
  }

  _rebuildPickables() {
    this.pickables = [];
    for (const [devId, grp] of this.deviceGroups.entries()) {
      grp.traverse((obj) => {
        if (obj.isMesh && obj.name !== "status-ring") {
          obj.userData.deviceId = devId;
          this.pickables.push(obj);
        }
      });
    }
  }

  _updateSelectionRings() {
    const devicesById = new Map((this.overview?.devices || []).map((d) => [d.id, d]));
    for (const [devId, grp] of this.deviceGroups.entries()) {
      const dev = devicesById.get(devId);
      const matches = !dev || this._matchesPresenceFilter(dev);
      grp.visible = true;
      grp.traverse((obj) => {
        if (obj.isMesh && obj.name !== "status-ring" && obj.material) {
          if (obj.userData._baseOpacity === undefined) {
            obj.userData._baseOpacity = obj.material.opacity ?? 1;
            obj.userData._baseTransparent = Boolean(obj.material.transparent);
          }
          if (matches || this.presenceFilter === "all") {
            obj.material.opacity = obj.userData._baseOpacity;
            obj.material.transparent = obj.userData._baseTransparent;
          } else {
            obj.material.transparent = true;
            obj.material.opacity = Math.min(obj.userData._baseOpacity, 0.2);
          }
        }
      });

      const ring = grp.getObjectByName("status-ring");
      if (!ring) continue;
      const isSel = devId === this.selectedDeviceId;
      const isHover = devId === this.hoveredDeviceId;
      const isHi = this.highlightedDeviceIds.has(devId);
      const anom = grp.userData.anom || 0;
      const stale = Boolean(grp.userData.stale);
      const isPending = Boolean(dev && isDevicePendingDiscovery(dev));

      if (isSel) {
        ring.material.color.setHex(0x2563eb);
        ring.material.opacity = 0.92;
        ring.scale.setScalar(1.18);
      } else if (isHi) {
        ring.material.color.setHex(0x2563eb);
        ring.material.opacity = 0.72;
        ring.scale.setScalar(1.08);
      } else if (isHover) {
        ring.material.color.setHex(0x3b82f6);
        ring.material.opacity = 0.52;
        ring.scale.setScalar(1.05);
      } else if (!matches && this.presenceFilter !== "all") {
        ring.material.opacity = 0.0;
        ring.scale.setScalar(1.0);
      } else if (anom > 0) {
        ring.material.color.setHex(0xdc2626);
        ring.material.opacity = 0.7;
        ring.scale.setScalar(1.04);
      } else if (isPending) {
        ring.material.color.setHex(0xd97706);
        ring.material.opacity = 0.62;
        ring.scale.setScalar(1.05);
      } else if (stale) {
        ring.material.color.setHex(0xd97706);
        ring.material.opacity = 0.45;
        ring.scale.setScalar(1.0);
      } else {
        ring.material.opacity = 0.0;
        ring.scale.setScalar(1.0);
      }
    }
  }

  _syncLinks(overview) {
    if (!this.linkLayer || !this.targetLayer) return;
    clearGroup(this.linkLayer);
    clearGroup(this.targetLayer);
    this.linkPickables = [];
    this.targetMarkers = [];

    const { showLinks, paths, links } = getVisibleLinksAndPaths(overview, this.layer);
    const devAddrs = new Set((overview?.devices || []).flatMap((d) => d.addresses || []));
    const { list: extList, map: targetAnchors } = computeTargetAnchors(paths, devAddrs);

    // Subtle external target beacons (clean flat architectural discs)
    const dark = this.theme === "dark";
    for (const t of extList) {
      const color = t.state === "failed" ? 0xdc2626 : t.state === "stale" ? 0xd97706 : t.state === "ok" ? 0x059669 : 0x64748b;
      const disc = new THREE.Mesh(
        new THREE.CylinderGeometry(0.26, 0.3, 0.08, 24),
        new THREE.MeshStandardMaterial({ color: dark ? 0x263448 : 0xf8fafc, roughness: 0.7, metalness: 0.1 }),
      );
      disc.position.set(t.x, t.y, t.z);
      disc.receiveShadow = true;
      disc.castShadow = true;
      const rim = new THREE.Mesh(
        new THREE.TorusGeometry(0.26, 0.028, 10, 28),
        new THREE.MeshBasicMaterial({ color }),
      );
      rim.rotation.x = Math.PI / 2;
      rim.position.set(t.x, t.y + 0.045, t.z);
      this.targetLayer.add(disc, rim);
      this.targetMarkers.push(t);
    }

    // Access links
    if (showLinks) {
      for (const l of links) {
        const a = this.posMap.get(l.from);
        const b = this.posMap.get(l.to);
        if (!a || !b) continue;
        const p0 = new THREE.Vector3(a.x, a.y + 0.12, a.z);
        const p2 = new THREE.Vector3(b.x, b.y + 0.12, b.z);
        const mid = p0.clone().lerp(p2, 0.5);
        mid.y = Math.max(p0.y, p2.y) + (a.zone !== b.zone ? 0.9 : 0.35);
        const curve = new THREE.QuadraticBezierCurve3(p0, mid, p2);
        const pts = curve.getPoints(28);
        const color = edgePaletteColor(l.evidence, null);
        const isSolid = l.evidence === "observed" || l.evidence === "probed";
        const mat = isSolid
          ? new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.6 })
          : new THREE.LineDashedMaterial({ color, dashSize: 0.16, gapSize: 0.12, transparent: true, opacity: 0.65 });
        const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), mat);
        if (!isSolid) line.computeLineDistances();
        this.linkLayer.add(line);
      }
    }

    // Logical paths with segment-accurate colors & arrowheads
    const seenSeg = new Map();
    paths.forEach((p, idx) => {
      const segs = buildPathAnchorSegments(p, this.posMap, targetAnchors);
      const isSelected = p.id === this.selectedPathId;
      const touchesSelDev = this.selectedDeviceId && (p.from === this.selectedDeviceId || (p.hops || []).some((h) => h.deviceId === this.selectedDeviceId));
      const dim = Boolean((this.selectedPathId && !isSelected) || (!this.selectedPathId && this.selectedDeviceId && !touchesSelDev));

      segs.forEach((seg) => {
        const key = `${seg.fromId}->${seg.toId}`;
        const slot = seenSeg.get(key) || 0;
        seenSeg.set(key, slot + 1);

        const p0 = new THREE.Vector3(seg.fromPos.x, seg.fromPos.y + 0.24, seg.fromPos.z);
        const p2 = new THREE.Vector3(seg.toPos.x, seg.toPos.y + 0.24, seg.toPos.z);
        const dist = p0.distanceTo(p2);
        const mid = p0.clone().lerp(p2, 0.5);
        mid.y += Math.min(2.2, 0.55 + dist * 0.12) + slot * 0.26;
        // Fan out slightly horizontally when multiple curves share endpoints
        if (slot > 0) {
          mid.z += (slot % 2 === 0 ? 1 : -1) * 0.28;
        }

        const curve = new THREE.QuadraticBezierCurve3(p0, mid, p2);
        const color = edgePaletteColor(seg.evidence, seg.state);
        const solid = seg.evidence === "observed" || seg.evidence === "probed" || seg.state === "failed";
        const opacity = dim ? 0.14 : isSelected ? 0.98 : seg.state === "failed" ? 0.95 : 0.82;

        if (solid) {
          const tube = new THREE.Mesh(
            new THREE.TubeGeometry(curve, 32, isSelected ? 0.055 : seg.state === "failed" ? 0.048 : 0.028, 8, false),
            new THREE.MeshBasicMaterial({ color, transparent: true, opacity }),
          );
          tube.userData.pathId = p.id;
          this.linkLayer.add(tube);
          this.linkPickables.push(tube);
        } else {
          const pts = curve.getPoints(32);
          const line = new THREE.Line(
            new THREE.BufferGeometry().setFromPoints(pts),
            new THREE.LineDashedMaterial({
              color,
              dashSize: seg.evidence === "unknown" ? 0.08 : 0.2,
              gapSize: 0.12,
              transparent: true,
              opacity,
            }),
          );
          line.computeLineDistances();
          line.userData.pathId = p.id;
          this.linkLayer.add(line);
          this.linkPickables.push(line);
        }

        // Small clean arrowhead cone near destination
        if (!dim) {
          const tip = curve.getPoint(0.76);
          const tangent = curve.getTangent(0.76).normalize();
          const cone = new THREE.Mesh(
            new THREE.ConeGeometry(isSelected ? 0.11 : 0.085, isSelected ? 0.28 : 0.22, 10),
            new THREE.MeshBasicMaterial({ color, transparent: true, opacity }),
          );
          cone.position.copy(tip);
          cone.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), tangent);
          cone.userData.pathId = p.id;
          this.linkLayer.add(cone);
          this.linkPickables.push(cone);
        }
      });
    });
  }

  _syncLabelButtons(devices) {
    clear(this.labelsLayer);
    this.labelButtons.clear();

    // Zone caption pills (subtle architectural floor markers outside device bases)
    this.zoneLabelEls = [];
    for (const z of Object.values(ZONES)) {
      const node = el("span", { class: "zone-label", text: z.label });
      this.labelsLayer.append(node);
      this.zoneLabelEls.push({
        el: node,
        worldPos: new THREE.Vector3(z.x, 0.02, z.z + z.d / 2 + 0.36),
      });
    }

    // External target captions
    this.targetLabelEls = [];
    for (const t of this.targetMarkers) {
      const cls = `target-label ${t.state === "failed" ? "is-err" : t.state === "stale" ? "is-warn" : t.state === "ok" ? "is-ok" : ""}`;
      const node = el("span", { class: cls, text: t.label, title: t.full });
      this.labelsLayer.append(node);
      this.targetLabelEls.push({
        el: node,
        worldPos: new THREE.Vector3(t.x, t.y + 0.34, t.z),
      });
    }

    const staleAll = isOverviewStale(this.overview);
    for (const dev of devices) {
      const st = discoveryPresenceMeta(dev, staleAll);
      const anom = deviceAnomalyCount(dev);
      const isPending = Boolean(dev.discovery?.tracked && dev.discovery.confirmation === "pending");
      const matches = this._matchesPresenceFilter(dev);
      const dotCls = `dot ${anom > 0 ? "is-err" : staleAll || st.tone === "warn" || isPending ? "is-warn" : st.tone === "ok" ? "is-ok" : st.tone === "err" ? "is-err" : "is-muted"}`;
      const btn = el(
        "button",
        {
          type: "button",
          class: `spatial-label-btn${anom > 0 ? " is-err" : ""}${isPending ? " is-pending" : ""}${!matches && this.presenceFilter !== "all" ? " is-dimmed" : ""}`,
          dataset: { deviceId: dev.id },
          "aria-label": `${dev.name}（${st.label}${isPending ? "，待确认" : ""}${anom > 0 ? `，异常 ${anom}` : ""}）`,
          onClick: () => this.callbacks.onSelectDevice && this.callbacks.onSelectDevice(dev.id),
          onMouseenter: () => {
            this.hoveredDeviceId = dev.id;
            this._updateSelectionRings();
            this.needsRender = true;
          },
          onMouseleave: () => {
            if (this.hoveredDeviceId === dev.id) {
              this.hoveredDeviceId = null;
              this._updateSelectionRings();
              this.needsRender = true;
            }
          },
        },
        [
          el("i", { class: dotCls, "aria-hidden": "true" }),
          el("span", { class: "spatial-label-text", text: dev.name }),
          isPending ? el("span", { class: "spatial-label-pending", text: "待确认" }) : null,
          anom > 0 ? el("span", { class: "spatial-label-err", text: String(anom) }) : null,
        ],
      );
      this.labelsLayer.append(btn);
      this.labelButtons.set(dev.id, btn);
    }
  }

  _updateProjectedLabels() {
    if (!this.showLabels || !this.camera || this.mode !== "webgl") return;
    const w = this.mountEl.clientWidth;
    const h = this.mountEl.clientHeight;
    if (!w || !h) return;

    const proj = new THREE.Vector3();
    const toScreen = (v) => {
      proj.copy(v).project(this.camera);
      if (proj.z > 1 || proj.z < -1) return null;
      return {
        x: (proj.x * 0.5 + 0.5) * w,
        y: (-proj.y * 0.5 + 0.5) * h,
      };
    };

    // Zone labels
    for (const zl of this.zoneLabelEls || []) {
      const s = toScreen(zl.worldPos);
      if (!s || s.x < 10 || s.x > w - 10 || s.y < 10 || s.y > h - 10) {
        zl.el.style.opacity = "0";
      } else {
        zl.el.style.opacity = "1";
        zl.el.style.transform = `translate(${Math.round(s.x)}px, ${Math.round(s.y)}px) translate(-50%, -50%)`;
      }
    }

    // Target beacons — always show labels clamped cleanly inside viewport edges (no right-side clipping!)
    for (const tl of this.targetLabelEls || []) {
      const s = toScreen(tl.worldPos);
      if (!s) {
        tl.el.style.opacity = "0";
      } else {
        const bw = tl.el.offsetWidth || 68;
        const clampedX = Math.max(bw / 2 + 8, Math.min(w - bw / 2 - 8, s.x));
        const clampedY = Math.max(24, Math.min(h - 8, s.y));
        tl.el.style.opacity = "1";
        tl.el.style.transform = `translate(${Math.round(clampedX)}px, ${Math.round(clampedY)}px) translate(-50%, -100%)`;
      }
    }

    // Sort device labels by priority so selected/hovered/anomalous NEVER disappear
    const entries = [];
    for (const [devId, btn] of this.labelButtons.entries()) {
      const grp = this.deviceGroups.get(devId);
      if (!grp) continue;
      const world = new THREE.Vector3(grp.position.x, grp.position.y + (grp.userData.labelY || 0.7), grp.position.z);
      const s = toScreen(world);
      const isSel = devId === this.selectedDeviceId;
      const isHover = devId === this.hoveredDeviceId;
      const isHi = this.highlightedDeviceIds.has(devId);
      const anom = grp.userData.anom || 0;
      const isCore = devId === "mint" || devId === "router" || devId === "mini" || devId === "phone" || devId === "remote";
      const prio = isSel ? 0 : isHover ? 1 : isHi ? 2 : anom > 0 ? 3 : isCore ? 4 : 5;
      entries.push({ devId, btn, s, prio, isSel, isHover, isHi, anom });
    }
    entries.sort((a, b) => a.prio - b.prio);

    // Greedy 2D box collision check — hide lower-priority overlapping labels cleanly
    const placed = [];
    const padX = w < 640 ? 4 : 6;
    const padY = 4;
    for (const item of entries) {
      item.btn.classList.toggle("is-selected", item.isSel || item.isHi);
      if (!item.s || item.s.x < 16 || item.s.x > w - 16 || item.s.y < 16 || item.s.y > h - 16) {
        item.btn.style.opacity = "0";
        item.btn.style.pointerEvents = "none";
        continue;
      }
      const bw = item.btn.offsetWidth || 72;
      const bh = item.btn.offsetHeight || 22;
      const rect = {
        l: item.s.x - bw / 2 - padX,
        r: item.s.x + bw / 2 + padX,
        t: item.s.y - bh - padY,
        b: item.s.y + padY,
      };
      const mustShow = item.prio <= 3;
      const overlaps = placed.some((p) => !(rect.r < p.l || rect.l > p.r || rect.b < p.t || rect.t > p.b));
      if (!mustShow && overlaps) {
        item.btn.style.opacity = "0";
        item.btn.style.pointerEvents = "none";
        continue;
      }
      placed.push(rect);
      item.btn.style.opacity = "1";
      item.btn.style.pointerEvents = "auto";
      item.btn.style.transform = `translate(${Math.round(item.s.x)}px, ${Math.round(item.s.y)}px) translate(-50%, -100%)`;
    }
  }

  _handleHover(e) {
    if (!this.renderer || !this.camera) return;
    const rect = this.renderer.domElement.getBoundingClientRect();
    this.pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    this.pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    this.raycaster.setFromCamera(this.pointer, this.camera);

    const devHits = this.raycaster.intersectObjects(this.pickables, false);
    const nextId = devHits.length > 0 ? devHits[0].object.userData.deviceId : null;
    if (nextId !== this.hoveredDeviceId) {
      this.hoveredDeviceId = nextId;
      this._updateSelectionRings();
      this.needsRender = true;
    }
    if (nextId) {
      this.renderer.domElement.style.cursor = "pointer";
    } else {
      const linkHits = this.raycaster.intersectObjects(this.linkPickables, false);
      this.renderer.domElement.style.cursor = linkHits.length > 0 ? "pointer" : "grab";
    }
  }

  _handleClick(e) {
    if (!this.renderer || !this.camera) return;
    const rect = this.renderer.domElement.getBoundingClientRect();
    this.pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    this.pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    this.raycaster.setFromCamera(this.pointer, this.camera);

    const devHits = this.raycaster.intersectObjects(this.pickables, false);
    if (devHits.length > 0) {
      const devId = devHits[0].object.userData.deviceId;
      if (devId && this.callbacks.onSelectDevice) {
        this.callbacks.onSelectDevice(devId);
      }
      return;
    }
    const linkHits = this.raycaster.intersectObjects(this.linkPickables, false);
    if (linkHits.length > 0) {
      const pathId = linkHits[0].object.userData.pathId;
      if (pathId && this.callbacks.onSelectPath) {
        this.callbacks.onSelectPath(pathId);
      }
    }
  }

  // Deterministic SVG isometric fallback when WebGL is unavailable — same rooms,
  // same device layout, local transparent Blender PNGs when available, interactive links!
  _renderSvgFallback() {
    if (!this.svgWrap) return;
    clear(this.svgWrap);
    clear(this.labelsLayer);
    this.progressEl.hidden = false;
    this.progressEl.textContent = "无 WebGL 环境 · 已切换为等距空间视图";

    const devices = this.overview?.devices || [];
    if (devices.length === 0) {
      this.svgWrap.append(el("div", { class: "topo-empty-inline", text: "暂无空间设备数据" }));
      return;
    }

    const dark = this.theme === "dark";
    const iso = (x, y, z) => ({
      sx: (x - z) * 42 + 640,
      sy: (x + z) * 21 - y * 42 + 300,
    });
    const polyPts = (corners) => corners.map(([x, y, z]) => {
      const p = iso(x, y, z);
      return `${p.sx.toFixed(1)},${p.sy.toFixed(1)}`;
    }).join(" ");

    // Compute dynamic viewBox to include overflow devices & all zones without clipping
    let minSX = 80, maxSX = 1060, minSY = 40, maxSY = 580;
    for (const z of Object.values(ZONES)) {
      for (const [cx, cz] of [
        [z.x - z.w / 2, z.z - z.d / 2],
        [z.x + z.w / 2, z.z + z.d / 2],
        [z.x - z.w / 2, z.z + z.d / 2],
        [z.x + z.w / 2, z.z - z.d / 2],
      ]) {
        const pt = iso(cx, 0, cz);
        minSX = Math.min(minSX, pt.sx - 60);
        maxSX = Math.max(maxSX, pt.sx + 60);
        minSY = Math.min(minSY, pt.sy - 60);
        maxSY = Math.max(maxSY, pt.sy + 60);
      }
    }
    for (const pos of this.posMap.values()) {
      const pt = iso(pos.x, pos.y + 0.08, pos.z);
      minSX = Math.min(minSX, pt.sx - 56);
      maxSX = Math.max(maxSX, pt.sx + 56);
      minSY = Math.min(minSY, pt.sy - 56);
      maxSY = Math.max(maxSY, pt.sy + 48);
    }
    const vbW = Math.max(1120, Math.round(maxSX - minSX));
    const vbH = Math.max(620, Math.round(maxSY - minSY));

    const svg = svgEl("svg", {
      class: "spatial-fallback-svg",
      viewBox: `${Math.round(minSX)} ${Math.round(minSY)} ${vbW} ${vbH}`,
      role: "img",
      "aria-label": "等距空间布局（无 WebGL 回退视图）",
    });

    // Draw plinths in back-to-front order
    const zoneColors = dark
      ? { remote: "#1d2c3f", living: "#262c36", study: "#212d3d", entry: "#282d34", unassigned: "#202732" }
      : { remote: "#dde6f1", living: "#eeece6", study: "#e6ecf3", entry: "#ebe9e3", unassigned: "#e7ebf0" };
    const sideColor = dark ? "#161e2b" : "#d3dae4";

    const zoneLabelQueue = [];
    for (const z of [ZONES.remote, ZONES.living, ZONES.study, ZONES.entry, ZONES.unassigned]) {
      const x1 = z.x - z.w / 2;
      const x2 = z.x + z.w / 2;
      const z1 = z.z - z.d / 2;
      const z2 = z.z + z.d / 2;
      const top = polyPts([[x1, 0, z1], [x2, 0, z1], [x2, 0, z2], [x1, 0, z2]]);
      const front = polyPts([[x1, 0, z2], [x2, 0, z2], [x2, -0.35, z2], [x1, -0.35, z2]]);
      const right = polyPts([[x2, 0, z1], [x2, 0, z2], [x2, -0.35, z2], [x2, -0.35, z1]]);
      svg.append(
        svgEl("polygon", { points: front, fill: sideColor }),
        svgEl("polygon", { points: right, fill: dark ? "#121924" : "#c6cfdb" }),
        svgEl("polygon", {
          points: top,
          fill: zoneColors[z.key],
          stroke: dark ? "#334155" : "#cbd5e1",
          "stroke-width": z.key === "unassigned" ? "1.4" : "1",
          "stroke-dasharray": z.key === "unassigned" ? "5 4" : null,
        }),
      );
      // Place room captions outside the device-occupied interior edges so labels stay readable
      let lp;
      if (z.key === "remote") lp = iso(x1 - 0.15, 0, z2 + 0.35);
      else if (z.key === "living") lp = iso(x1 + 0.7, 0, z1 - 0.55);
      else if (z.key === "study") lp = iso(x2 + 0.45, 0, z1 + 0.9);
      else lp = iso(z.x, 0, z2 + 0.82);
      zoneLabelQueue.push({ label: z.label, sx: lp.sx, sy: lp.sy });
    }

    // Draw access links + curves for active layer
    const { showLinks, links, paths } = getVisibleLinksAndPaths(this.overview, this.layer);
    if (showLinks) {
      for (const l of links) {
        const pa = this.posMap.get(l.from);
        const pb = this.posMap.get(l.to);
        if (!pa || !pb) continue;
        const a = iso(pa.x, pa.y + 0.14, pa.z);
        const b = iso(pb.x, pb.y + 0.14, pb.z);
        const mx = (a.sx + b.sx) / 2;
        const my = (a.sy + b.sy) / 2 - (pa.zone !== pb.zone ? 34 : 18);
        const color = edgeCssColor(l.evidence, null);
        const isSolid = l.evidence === "observed" || l.evidence === "probed";
        svg.append(svgEl("path", {
          d: `M ${a.sx.toFixed(1)} ${a.sy.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${b.sx.toFixed(1)} ${b.sy.toFixed(1)}`,
          fill: "none",
          stroke: color,
          "stroke-width": l.evidence === "manual" ? "2.0" : "1.6",
          "stroke-dasharray": isSolid ? null : "4 3",
          opacity: "0.78",
        }));
      }
    }
    // Draw external target beacons in SVG fallback too
    const devAddrs = new Set((this.overview?.devices || []).flatMap((d) => d.addresses || []));
    const { list: extList, map: targetAnchors } = computeTargetAnchors(paths, devAddrs);
    for (const t of extList) {
      const tp = iso(t.x, t.y, t.z);
      const tColor = t.state === "failed" ? "#dc2626" : t.state === "stale" ? "#d97706" : t.state === "ok" ? "#059669" : "#64748b";
      svg.append(
        svgEl("ellipse", { cx: tp.sx.toFixed(1), cy: tp.sy.toFixed(1), rx: "11", ry: "5.5", fill: dark ? "#263448" : "#ffffff", stroke: tColor, "stroke-width": "2" }),
        svgEl("text", { x: tp.sx.toFixed(1), y: (tp.sy + 15).toFixed(1), "text-anchor": "middle", "font-size": "9.5", "font-weight": "600", fill: tColor, text: t.label }),
      );
    }
    for (const p of paths) {
      const segs = buildPathAnchorSegments(p, this.posMap, targetAnchors);
      const isSel = p.id === this.selectedPathId;
      for (const seg of segs) {
        const a = iso(seg.fromPos.x, seg.fromPos.y + 0.25, seg.fromPos.z);
        const b = iso(seg.toPos.x, seg.toPos.y + 0.25, seg.toPos.z);
        const mx = (a.sx + b.sx) / 2;
        const my = (a.sy + b.sy) / 2 - 28;
        const color = edgeCssColor(seg.evidence, seg.state);
        const pathEl = svgEl("path", {
          d: `M ${a.sx.toFixed(1)} ${a.sy.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${b.sx.toFixed(1)} ${b.sy.toFixed(1)}`,
          fill: "none",
          stroke: color,
          "stroke-width": String(isSel ? 3.2 : seg.state === "failed" ? 2.6 : 1.8),
          "stroke-dasharray": seg.evidence === "configured" || seg.evidence === "manual" ? "5 4" : seg.state === "stale" ? "5 4" : null,
          cursor: "pointer",
          onClick: () => this.callbacks.onSelectPath && this.callbacks.onSelectPath(p.id),
        });
        svg.append(pathEl);
      }
    }

    // Draw devices sorted back-to-front
    const staleAll = isOverviewStale(this.overview);
    const sorted = [...devices].sort((a, b) => {
      const pa = this.posMap.get(a.id) || { x: 0, z: 0 };
      const pb = this.posMap.get(b.id) || { x: 0, z: 0 };
      return (pa.x + pa.z) - (pb.x + pb.z);
    });

    const devBoxes = [];
    for (const dev of sorted) {
      const pos = this.posMap.get(dev.id) || { x: 0, y: 0, z: 0 };
      const pt = iso(pos.x, pos.y + 0.08, pos.z);
      devBoxes.push({ l: pt.sx - 34, r: pt.sx + 34, t: pt.sy - 36, b: pt.sy + 26 });
      const anom = deviceAnomalyCount(dev);
      const stMeta = discoveryPresenceMeta(dev, staleAll);
      const isPending = Boolean(dev.discovery?.tracked && dev.discovery.confirmation === "pending");
      const matches = this._matchesPresenceFilter(dev);
      const isSel = dev.id === this.selectedDeviceId || this.highlightedDeviceIds.has(dev.id);
      const png = getModelPngPath(dev);
      const stroke = isSel ? "#2563eb" : anom > 0 ? "#dc2626" : isPending || staleAll || stMeta.tone === "warn" ? "#d97706" : stMeta.tone === "ok" ? "#059669" : stMeta.tone === "err" ? "#dc2626" : (dark ? "#475569" : "#94a3b8");

      const g = svgEl("g", {
        transform: `translate(${pt.sx.toFixed(1)}, ${pt.sy.toFixed(1)})`,
        role: "button",
        tabindex: "0",
        cursor: "pointer",
        opacity: !matches && this.presenceFilter !== "all" ? "0.24" : "1",
        "aria-label": `${dev.name}（${stMeta.label}${isPending ? "，待确认" : ""}）`,
        onClick: () => this.callbacks.onSelectDevice && this.callbacks.onSelectDevice(dev.id),
      });
      g.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          if (this.callbacks.onSelectDevice) this.callbacks.onSelectDevice(dev.id);
        }
      });

      if (pos.isOverflow) {
        g.append(svgEl("polygon", {
          points: "0,-12 24,0 0,12 -24,0",
          fill: dark ? "#253245" : "#e2e8f0",
          stroke: dark ? "#475569" : "#94a3b8",
          "stroke-width": "1",
        }));
      }
      g.append(svgEl("ellipse", { cx: "0", cy: "4", rx: "18", ry: "9", fill: isSel ? "#dbeafe" : dark ? "#2b384c" : "#ffffff", stroke, "stroke-width": isSel ? "2.4" : "1.4" }));
      if (png) {
        g.append(svgEl("image", { href: png, x: "-18", y: "-34", width: "36", height: "36", preserveAspectRatio: "xMidYMax meet" }));
      } else {
        g.append(svgEl("rect", { x: "-11", y: "-19", width: "22", height: "19", rx: "4", fill: dark ? "#475569" : "#64748b", stroke: dark ? "#94a3b8" : "#f8fafc", "stroke-width": "1" }));
      }
      g.append(svgEl("text", {
        x: "0",
        y: "21",
        "text-anchor": "middle",
        "font-size": "10.5",
        "font-weight": isSel ? "700" : "600",
        fill: anom > 0 ? "#dc2626" : dark ? "#e2e8f0" : "#0f172a",
        text: dev.name,
      }));
      svg.append(g);
    }

    // Draw room labels last with simple vertical nudge so they never collide with devices
    for (const zl of zoneLabelQueue) {
      const halfW = Math.max(22, zl.label.length * 6.5);
      let sy = zl.sy;
      for (let attempt = 0; attempt < 4; attempt++) {
        const box = { l: zl.sx - halfW, r: zl.sx + halfW, t: sy - 11, b: sy + 4 };
        const hits = devBoxes.some((d) => !(box.r < d.l || box.l > d.r || box.b < d.t || box.t > d.b));
        if (!hits) break;
        sy += 16;
      }
      svg.append(svgEl("text", {
        x: zl.sx.toFixed(1),
        y: sy.toFixed(1),
        "text-anchor": "middle",
        "font-size": "11",
        "font-weight": "700",
        fill: dark ? "#94a3b8" : "#64748b",
        text: zl.label,
      }));
    }

    this.svgWrap.append(svg);
    if (this.svgZoom !== 1) {
      svg.style.transform = `scale(${this.svgZoom})`;
      svg.style.transformOrigin = "center center";
    }
  }

  resize() {
    if (this.mode !== "webgl" || !this.renderer || !this.camera) return;
    const w = this.mountEl.clientWidth;
    const h = this.mountEl.clientHeight;
    if (!w || !h) return;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
    if (!this.cameraInitialized && this.overview) {
      this.resetCamera();
    }
    this.needsRender = true;
  }

  _startLoop() {
    const tick = () => {
      if (this.destroyed) return;
      this.rafId = window.requestAnimationFrame(tick);
      if (this.controls) {
        const changed = this.controls.update();
        if (changed) this.needsRender = true;
      }
      if (this.needsRender && this.renderer && this.scene && this.camera) {
        this.renderer.render(this.scene, this.camera);
        this._updateProjectedLabels();
        this.needsRender = false;
      }
    };
    this.rafId = window.requestAnimationFrame(tick);
  }

  clearScene() {
    this.overview = null;
    this.selectedDeviceId = null;
    this.selectedPathId = null;
    this.highlightedDeviceIds.clear();
    this.hoveredDeviceId = null;
    this.stickyPositions.clear();
    this.svgZoom = 1;
    this.posMap.clear();
    this.deviceGroups.clear();
    this.deviceMeta.clear();
    this.pickables = [];
    this.linkPickables = [];
    this.labelButtons.clear();
    this.targetMarkers = [];
    this.zoneLabelEls = [];
    this.targetLabelEls = [];
    this.cameraInitialized = false;
    this.modelProgress = { done: 0, total: 0, usingGlb: false };
    if (this.labelsLayer) clear(this.labelsLayer);
    if (this.svgWrap) clear(this.svgWrap);
    if (this.progressEl) {
      this.progressEl.hidden = true;
      this.progressEl.textContent = "";
    }
    if (this.deviceLayer) clearGroup(this.deviceLayer);
    if (this.linkLayer) clearGroup(this.linkLayer);
    if (this.targetLayer) clearGroup(this.targetLayer);
    if (this.mode === "webgl" && this.renderer && this.scene && this.camera) {
      this.renderer.render(this.scene, this.camera);
    }
    this.needsRender = true;
  }

  dispose() {
    this.destroyed = true;
    if (this.rafId) window.cancelAnimationFrame(this.rafId);
    if (this._ro) this._ro.disconnect();
    if (this.controls) this.controls.dispose();
    if (this.pmrem) this.pmrem.dispose();
    if (this.renderer) this.renderer.dispose();
  }
}

function clearGroup(group) {
  while (group.children.length > 0) {
    const ch = group.children[0];
    group.remove(ch);
  }
}
