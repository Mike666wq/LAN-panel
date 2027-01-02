import * as THREE from "../vendor/three/three.module.js";
import { OrbitControls } from "../vendor/three/controls/OrbitControls.js";
import { RoomEnvironment } from "../vendor/three/environments/RoomEnvironment.js";
import { el, clear, svgEl } from "./dom.js";
import { getLocalOsIcon } from "./assets.js";
import { createFlowUiIconEl } from "./flow-ui-icons.js";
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
  deviceRoleInfo,
  deviceStateInfo,
  deviceAnomalyCount,
  deviceHasStale,
  discoveryPresenceMeta,
  getExplicitPrimaryRoles,
  isDevicePendingDiscovery,
  isDeviceRecentlyDeparted,
  isDeviceTrulyOnline,
  matchesRoomFilterKey,
  evidenceInfo,
  checkStateInfo,
  getPathFailureIndex,
  isOverviewStale,
  isInternetExitPath,
  resolveDeviceDisplayName,
  summarizeDeviceServices,
  TOPO_VIEW_LABELS,
} from "./format.js";
import {
  computeLinkVisualStyle,
  isHiddenOfflineUnknown,
} from "./command-panel.js";
import { createRoleGlyph } from "./wall.js";
import { resolveZoneKey } from "./catalog.js";
import {
  CONCEPT_DEMO_ZONE_LABELS,
  CONCEPT_ZONE_ICON_MAP,
  getTargetIconKey,
  buildConceptScene,
  updateConceptAnchors,
  applyConceptTheme,
  createOverflowPadMesh,
  buildConceptFallbackSvg,
  disposeConceptGroup,
} from "./spatial-scene.js";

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
  // unassigned: expand neatly below the unassigned strip in a 5-column grid (supports 31+ devices cleanly)
  const cols = 5;
  const row = Math.floor(overflowIdx / cols);
  const col = overflowIdx % cols;
  return {
    x: 0.75 + col * 1.18,
    y: 0,
    z: 4.35 + row * 1.22,
    rotY: -0.06,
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

// Display-only role classification for devices WITHOUT a persisted real room or placement.
// Strictly honors confirmed/manual networkRoles first; pending discovery devices without
// confirmed infrastructure roles ALWAYS stay in the independent unlocated unknown area.
function isUnlocatedDevice(device) {
  if (!device) return true;
  if (device.group === "远程节点") return false;
  const rawRoom = typeof device.room === "string" ? device.room.trim() : "";
  if (rawRoom) return false;
  const expZone = typeof device.placement?.zone === "string" ? device.placement.zone.trim() : "";
  if (expZone && expZone !== "unassigned") return false;
  const expSlot = typeof device.placement?.slot === "string" ? device.placement.slot.trim() : "";
  if (expSlot) return false;
  return resolveZoneKey(device) === "unassigned";
}

function classifyUnlocatedDisplayGroup(device) {
  if (!device) return "unlocated_unknown";
  const kind = String(device.kind || "").trim().toLowerCase();
  const name = String(device.name || "").trim().toLowerCase();
  const modelKey = resolveModelKey(device);
  const isPending = isDevicePendingDiscovery(device);
  const hasNamedUnknown = name.includes("未知终端") || name.includes("未知设备") || name === "unknown";
  const isExplicitUnknown =
    (!device.kind && modelKey === "unknown")
    || kind.includes("未知")
    || (kind === "其他设备" && modelKey === "unknown")
    || device.model === "unknown"
    || device.id === "unknown"
    || hasNamedUnknown;

  const explicitRoles = getExplicitPrimaryRoles(device);
  const confirmedSet = new Set((explicitRoles?.confirmed || []).map((r) => r.role));

  if (confirmedSet.has("main_router")) return "derived_core_router";
  if (confirmedSet.has("ap")) return "derived_core_ap";
  if (confirmedSet.has("switch")) return "derived_core_switch";
  if (confirmedSet.has("proxy_node") || confirmedSet.has("dns_server")) return "derived_bypass";

  // Pending discovery devices without confirmed infra roles stay in unlocated unknown area
  if (isPending) return "unlocated_unknown";

  if (kind.includes("主路由") || (kind.includes("路由") && !kind.includes("旁路由"))) return "derived_core_router";
  if (kind.includes("接入点") || kind === "ap") return "derived_core_ap";
  if (kind.includes("交换机")) return "derived_core_switch";
  if (kind.includes("旁路由") || kind.includes("网关") || kind.includes("代理")) return "derived_bypass";
  if (device.group === "服务主机" || kind.includes("服务器") || kind.includes("nas") || kind.includes("迷你")) return "derived_bypass";

  // Identified/confirmed laptop or workstation models belong in the LAN terminals zone (never 待认领)
  if (!hasNamedUnknown && ["asus-tianxuan-5-pro", "asus-vivobook-2in1", "macbook-pro-16", "thinkpad-t460", "focus-g"].includes(modelKey)) {
    return "derived_terminal";
  }

  if (isExplicitUnknown) return "unlocated_unknown";

  if (
    device.group === "个人终端"
    || device.group === "智能设备"
    || kind.includes("笔记本")
    || kind.includes("台式")
    || kind.includes("手机")
    || kind.includes("平板")
    || kind.includes("音箱")
    || kind.includes("摄像头")
    || kind.includes("电视")
    || kind.includes("打印")
  ) {
    return "derived_terminal";
  }
  return "unlocated_unknown";
}

function isPosTooClose(cand, usedList, minDist = 0.85) {
  for (const u of usedList) {
    if (Math.hypot(cand.x - u.x, cand.z - u.z) < minDist) return true;
  }
  return false;
}

// Compute display-only layout for SpatialSceneController WITHOUT mutating device records
// or altering computeDeviceLayout / getOccupiedSlotMap (persisted real room/slot contracts).
export function computeDisplayLayout(devices, overview = null) {
  const list = Array.isArray(devices) ? devices : [];
  const baseMap = computeDeviceLayout(list);
  const mode = overview?.mode || "live";

  if (mode === "demo") {
    const out = new Map();
    for (const [id, p] of baseMap.entries()) {
      out.set(id, { ...p, realZone: p.zone, displayZone: p.zone, derived: false, labelSide: "top" });
    }
    return {
      posMap: out,
      hasDerived: false,
      derivedCount: 0,
      showRemote: true,
      overflowBounds: null,
      occupiedZones: new Set(Array.from(out.values()).map((p) => p.displayZone)),
    };
  }

  const realDevices = [];
  const unlocatedByGroup = {
    derived_core_router: [],
    derived_core_ap: [],
    derived_core_switch: [],
    derived_bypass: [],
    derived_terminal: [],
    unlocated_unknown: [],
  };

  for (const d of list) {
    if (isUnlocatedDevice(d)) {
      unlocatedByGroup[classifyUnlocatedDisplayGroup(d)].push(d);
    } else {
      realDevices.push(d);
    }
  }

  // Sort every group deterministically by stable id so auto-refresh never shifts positions
  for (const key of Object.keys(unlocatedByGroup)) {
    unlocatedByGroup[key].sort((a, b) => String(a.id).localeCompare(String(b.id)));
  }

  const posMap = new Map();
  const occupiedPts = [];
  const occupiedZones = new Set();

  // Keep all real-room / explicitly placed devices in their exact persisted coordinates
  for (const d of realDevices) {
    const p = baseMap.get(d.id);
    if (!p) continue;
    posMap.set(d.id, {
      ...p,
      realZone: p.zone,
      displayZone: p.zone,
      derived: false,
      labelSide: "top",
    });
    occupiedPts.push({ x: p.x, z: p.z });
    occupiedZones.add(p.zone);
  }

  const claimCandidate = (dev, candidates, fallbackFn) => {
    for (const c of candidates) {
      if (!isPosTooClose(c, occupiedPts, 0.85)) {
        const entry = {
          ...c,
          realZone: "unassigned",
          derived: true,
          explicit: false,
          zone: "unassigned",
          labelSide: c.labelSide || "top",
        };
        posMap.set(dev.id, entry);
        occupiedPts.push({ x: entry.x, z: entry.z });
        occupiedZones.add(entry.displayZone);
        return entry;
      }
    }
    let idx = 0;
    while (idx < 64) {
      const c = fallbackFn(idx++);
      if (!isPosTooClose(c, occupiedPts, 0.85)) {
        const entry = {
          ...c,
          realZone: "unassigned",
          derived: true,
          explicit: false,
          zone: "unassigned",
          labelSide: c.labelSide || "top",
        };
        posMap.set(dev.id, entry);
        occupiedPts.push({ x: entry.x, z: entry.z });
        occupiedZones.add(entry.displayZone);
        return entry;
      }
    }
    return null;
  };

  let derivedCount = 0;
  const totalUnlocated = Object.values(unlocatedByGroup).reduce((s, arr) => s + arr.length, 0);
  const placeGroup = (groupKey, candidates, fallbackFn) => {
    for (const d of unlocatedByGroup[groupKey]) {
      if (claimCandidate(d, candidates, fallbackFn)) derivedCount += 1;
    }
  };

  // 1) Core infrastructure -> living terrace (hero pedestal / AP shelf / companion pad)
  const coreRouterCands = [
    { x: -3.45, y: CONSOLE_TOP_Y, z: -2.05, rotY: 0.18, displayZone: "living", slot: "derived-router", isOverflow: false },
    { x: -1.30, y: CONSOLE_TOP_Y, z: -2.05, rotY: -0.05, displayZone: "living", slot: "derived-router-2", isOverflow: false },
    { x: -3.55, y: 0, z: -0.35, rotY: 0.2, displayZone: "living", slot: "derived-core-f1", isOverflow: false },
    { x: -1.20, y: 0, z: -0.35, rotY: -0.15, displayZone: "living", slot: "derived-core-f2", isOverflow: false },
  ];
  const coreApCands = [
    { x: -2.35, y: 0.85, z: -2.95, rotY: 0, displayZone: "living", slot: "derived-ap", isOverflow: false },
    { x: -3.55, y: 0, z: -0.35, rotY: 0.2, displayZone: "living", slot: "derived-ap-f1", isOverflow: false },
    { x: -1.20, y: 0, z: -0.35, rotY: -0.15, displayZone: "living", slot: "derived-ap-f2", isOverflow: false },
  ];
  const coreSwCands = [
    { x: -1.30, y: CONSOLE_TOP_Y, z: -2.05, rotY: -0.05, displayZone: "living", slot: "derived-switch", isOverflow: false },
    { x: -1.20, y: 0, z: -0.35, rotY: -0.15, displayZone: "living", slot: "derived-sw-f1", isOverflow: false },
    { x: -3.55, y: 0, z: -0.35, rotY: 0.2, displayZone: "living", slot: "derived-sw-f2", isOverflow: false },
  ];
  const livingOv = (i) => ({
    x: -4.25 + (i % 4) * 1.25,
    y: 0,
    z: -4.55 - Math.floor(i / 4) * 1.35,
    rotY: 0.08,
    displayZone: "living",
    slot: `derived-living-ov-${i + 1}`,
    isOverflow: true,
  });
  placeGroup("derived_core_router", coreRouterCands, livingOv);
  placeGroup("derived_core_ap", coreApCands, livingOv);
  placeGroup("derived_core_switch", coreSwCands, livingOv);

  // 2) Bypass / Proxy / DNS / Service hosts -> study elevated terrace
  const bypassList = unlocatedByGroup.derived_bypass;
  const bypassCands = bypassList.length === 1
    ? [
      { x: 2.95, y: DESK_TOP_Y, z: -1.08, rotY: -0.06, displayZone: "study", slot: "derived-bypass-center", isOverflow: false },
      { x: 1.65, y: DESK_TOP_Y, z: -1.15, rotY: -0.1, displayZone: "study", slot: "derived-bypass-1", isOverflow: false },
      { x: 4.25, y: DESK_TOP_Y, z: -1.15, rotY: -0.15, displayZone: "study", slot: "derived-bypass-2", isOverflow: false },
      { x: 2.95, y: 0, z: 0.78, rotY: 0, displayZone: "study", slot: "derived-bypass-f1", isOverflow: false },
    ]
    : [
      { x: 1.65, y: DESK_TOP_Y, z: -1.20, rotY: -0.1, displayZone: "study", slot: "derived-bypass-1", isOverflow: false },
      { x: 3.10, y: DESK_TOP_Y, z: -1.20, rotY: -0.05, displayZone: "study", slot: "derived-bypass-2", isOverflow: false },
      { x: 4.45, y: DESK_TOP_Y, z: -1.20, rotY: -0.16, displayZone: "study", slot: "derived-bypass-3", isOverflow: false },
      { x: 1.65, y: 0, z: 0.78, rotY: 0, displayZone: "study", slot: "derived-bypass-f1", isOverflow: false },
      { x: 3.05, y: 0, z: 0.78, rotY: 0, displayZone: "study", slot: "derived-bypass-f2", isOverflow: false },
      { x: 4.45, y: 0, z: 0.78, rotY: 0, displayZone: "study", slot: "derived-bypass-f3", isOverflow: false },
    ];
  const studyOv = (i) => ({
    x: 0.95 + (i % 4) * 1.25,
    y: 0,
    z: -4.55 - Math.floor(i / 4) * 1.35,
    rotY: -0.05,
    displayZone: "study",
    slot: `derived-study-ov-${i + 1}`,
    isOverflow: true,
  });
  placeGroup("derived_bypass", bypassCands, studyOv);

  // 3) Known non-pending terminals -> entry terrace (front-left)
  const termList = unlocatedByGroup.derived_terminal;
  const termCands = termList.length === 1
    ? [
      { x: -2.90, y: 0.24, z: 2.05, rotY: 0.28, displayZone: "entry", slot: "derived-term-center", isOverflow: false, labelSide: "bottom" },
      { x: -4.05, y: 0, z: 2.15, rotY: 0.2, displayZone: "entry", slot: "derived-term-1", isOverflow: false, labelSide: "bottom" },
      { x: -1.35, y: 0, z: 2.15, rotY: -0.15, displayZone: "entry", slot: "derived-term-2", isOverflow: false, labelSide: "bottom" },
    ]
    : [
      { x: -4.05, y: 0, z: 2.25, rotY: 0.2, displayZone: "entry", slot: "derived-term-1", isOverflow: false, labelSide: "bottom" },
      { x: -2.70, y: 0.24, z: 2.25, rotY: 0.25, displayZone: "entry", slot: "derived-term-2", isOverflow: false, labelSide: "bottom" },
      { x: -1.30, y: 0, z: 2.25, rotY: -0.15, displayZone: "entry", slot: "derived-term-3", isOverflow: false, labelSide: "bottom" },
      { x: -3.55, y: 0, z: 1.25, rotY: 0.16, displayZone: "entry", slot: "derived-term-4", isOverflow: false, labelSide: "top" },
      { x: -1.90, y: 0, z: 1.25, rotY: -0.1, displayZone: "entry", slot: "derived-term-5", isOverflow: false, labelSide: "top" },
    ];
  const entryOv = (i) => ({
    x: -4.25 + (i % 4) * 1.25,
    y: 0,
    z: 4.55 + Math.floor(i / 4) * 1.55,
    rotY: 0.1,
    displayZone: "entry",
    slot: `derived-entry-ov-${i + 1}`,
    isOverflow: true,
    labelSide: "bottom",
  });
  placeGroup("derived_terminal", termCands, entryOv);

  // 4) Unknown / pending discovery terminals -> independent unlocated area (front-right, wide balanced spread)
  const unkList = unlocatedByGroup.unlocated_unknown;
  let overflowBounds = null;
  if (unkList.length > 0) {
    if (unkList.length <= 5) {
      // Staggered 2-row spread right inside the unassigned staging terrace (1.47m-2.05m spacing!)
      const staggered = [
        { x: 0.85, y: 0, z: 2.00, rotY: -0.05, displayZone: "unassigned", slot: "derived-unk-1", isOverflow: false, labelSide: "top" },
        { x: 2.90, y: 0, z: 2.00, rotY: -0.08, displayZone: "unassigned", slot: "derived-unk-2", isOverflow: false, labelSide: "top" },
        { x: 4.95, y: 0, z: 2.00, rotY: -0.12, displayZone: "unassigned", slot: "derived-unk-3", isOverflow: false, labelSide: "top" },
        { x: 1.88, y: 0, z: 3.05, rotY: -0.06, displayZone: "unassigned", slot: "derived-unk-4", isOverflow: false, labelSide: "bottom" },
        { x: 3.92, y: 0, z: 3.05, rotY: -0.10, displayZone: "unassigned", slot: "derived-unk-5", isOverflow: false, labelSide: "bottom" },
      ];
      placeGroup("unlocated_unknown", staggered, (i) => ({
        x: 0.80 + (i % 5) * 1.25,
        y: 0,
        z: 4.55 + Math.floor(i / 5) * 1.55,
        rotY: -0.06,
        displayZone: "unassigned",
        slot: `derived-unk-ov-${i + 1}`,
        isOverflow: true,
        labelSide: "bottom",
      }));
    } else {
      // High-density stress layout (6..31+ devices): 4 spaced on right terrace row + wide balanced
      // stepping-stone rows below the main island so aspect ratio stays readable on 320/390/847/1440.
      const terraceRow = [
        { x: 0.80, y: 0, z: 2.15, rotY: -0.04, displayZone: "unassigned", slot: "derived-unk-t1", isOverflow: false, labelSide: "top" },
        { x: 2.20, y: 0, z: 2.15, rotY: -0.06, displayZone: "unassigned", slot: "derived-unk-t2", isOverflow: false, labelSide: "top" },
        { x: 3.60, y: 0, z: 2.15, rotY: -0.08, displayZone: "unassigned", slot: "derived-unk-t3", isOverflow: false, labelSide: "top" },
        { x: 5.00, y: 0, z: 2.15, rotY: -0.10, displayZone: "unassigned", slot: "derived-unk-t4", isOverflow: false, labelSide: "top" },
      ];
      const remCount = Math.max(0, unkList.length - terraceRow.length);
      const cols = remCount <= 5 ? Math.max(1, remCount) : remCount <= 12 ? 6 : remCount <= 21 ? 7 : 8;
      const dx = remCount <= 5 ? 1.80 : remCount <= 12 ? 1.72 : remCount <= 21 ? 1.62 : 1.54;
      const dz = 1.62;
      const centerX = 0.25;
      const totalRows = Math.ceil(remCount / cols);
      const gridCands = [...terraceRow];
      for (let i = 0; i < remCount; i++) {
        const row = Math.floor(i / cols);
        const col = i % cols;
        const rowItems = row === totalRows - 1 ? remCount - row * cols : cols;
        const rowWidth = (rowItems - 1) * dx;
        const x = centerX - rowWidth / 2 + col * dx;
        const z = 4.65 + row * dz;
        gridCands.push({
          x,
          y: 0,
          z,
          rotY: -0.06,
          displayZone: "unassigned",
          slot: `derived-unk-g${row + 1}-${col + 1}`,
          isOverflow: true,
          labelSide: row === totalRows - 1 ? "bottom" : "top",
        });
      }
      placeGroup("unlocated_unknown", gridCands, (i) => {
        const row = Math.floor(i / cols) + totalRows;
        const col = i % cols;
        return {
          x: centerX - ((cols - 1) * dx) / 2 + col * dx,
          y: 0,
          z: 4.65 + row * dz,
          rotY: -0.06,
          displayZone: "unassigned",
          slot: `derived-unk-ov-${i + 1}`,
          isOverflow: true,
          labelSide: "bottom",
        };
      });
    }

    // Compute bounds of overflow stepping-stone pads belonging to unassigned unknown area
    let oMinX = Infinity, oMaxX = -Infinity, oMinZ = Infinity, oMaxZ = -Infinity;
    for (const p of posMap.values()) {
      if (p.displayZone === "unassigned" && p.isOverflow) {
        oMinX = Math.min(oMinX, p.x);
        oMaxX = Math.max(oMaxX, p.x);
        oMinZ = Math.min(oMinZ, p.z);
        oMaxZ = Math.max(oMaxZ, p.z);
      }
    }
    if (oMinX < Infinity) {
      overflowBounds = {
        minX: oMinX - 0.85,
        maxX: oMaxX + 0.85,
        minZ: oMinZ - 0.82,
        maxZ: oMaxZ + 0.82,
      };
    }
  }

  const showRemote = occupiedZones.has("remote");
  return {
    posMap,
    hasDerived: derivedCount > 0 && totalUnlocated > 0,
    derivedCount,
    showRemote,
    overflowBounds,
    occupiedZones,
  };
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
  const links = Array.isArray(overview?.links) ? overview.links : [];
  const paths = Array.isArray(overview?.paths) ? overview.paths : [];

  if (layer === "all") {
    return { showLinks: links.length > 0, paths, links };
  }
  if (layer === "access") {
    const accessLinks = links.filter((l) => !l.layer || l.layer === "access");
    return { showLinks: accessLinks.length > 0, paths: [], links: accessLinks };
  }
  if (layer === "route") {
    const routeLinks = links.filter((l) => l.layer === "route");
    return { showLinks: routeLinks.length > 0, paths: paths.filter((p) => p.view === "route"), links: routeLinks };
  }
  if (layer === "proxy") {
    const proxyLinks = links.filter((l) => l.layer === "proxy");
    return { showLinks: proxyLinks.length > 0, paths: paths.filter((p) => p.view === "proxy" || p.view === "dns"), links: proxyLinks };
  }
  if (layer === "overlay") {
    const overlayLinks = links.filter((l) => l.layer === "overlay");
    return { showLinks: overlayLinks.length > 0, paths: paths.filter((p) => p.view === "overlay"), links: overlayLinks };
  }

  // Default "key" layer: show ALL live overview.links (route, proxy, overlay, access, manual)
  // alongside active fault paths and key P2P/relay/DNS contrast paths.
  const hasDnsFail = paths.some((p) => p.view === "dns" && p.state === "failed");
  const keyPaths = paths.filter((p) => {
    if (p.state === "failed") return true;
    if (p.id === "p2p" || p.id === "relay") return true;
    if (hasDnsFail && p.id === "dns-local") return true;
    return false;
  });
  return { showLinks: links.length > 0, paths: keyPaths, links };
}

function getVisibleNetworkPaths(overview, layer) {
  const all = Array.isArray(overview?.networkPaths) ? overview.networkPaths : [];
  if (all.length === 0) return [];
  if (layer === "all") return all;
  if (layer === "route") return all.filter((p) => ["lan_direct", "router_direct", "gateway_mint"].includes(p.mode));
  if (layer === "proxy") return all.filter((p) => ["gateway_mint", "explicit_proxy", "pac_rule", "dns_only"].includes(p.mode));
  if (layer === "overlay") return all.filter((p) => p.mode === "device_tunnel");
  return [];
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
    this.selectedNetworkPath = null;
    this.highlightedDeviceIds = new Set();
    this.filterActive = false; // true when search/room filter should dim non-matching items
    this.roomFilter = "all";
    this.hoveredDeviceId = null;
    this.presenceFilter = "all"; // all | online | pending | departed
    this.hideOfflineUnknown = true;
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
    this.labelSignatures = new Map();
    this.zoneLabelEls = [];
    this.targetLabelEls = [];
    this.targetMarkers = [];
    this.linkLabelEls = [];
    this.linkLabelMarkers = [];
    this.flowPulses = [];
    this._pulseGeo = null;
    this._pulseHaloGeo = null;
    this._prefersReducedMotion = typeof window !== "undefined"
      && typeof window.matchMedia === "function"
      && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    this._lastPulseTime = 0;
    this.rafId = 0;
    this.needsRender = true;
    this.cameraInitialized = false;
    this._cameraUserMoved = false;
    this._programmaticCamera = false;
    this._lastFitAspect = 0;
    this._lastFitBreakpoint = "";
    this.modelProgress = { done: 0, total: 0, usingGlb: false };
    this._lastLabelStats = { visible: 0, total: 0 };
    this.layoutInfo = { hasDerived: false, derivedCount: 0, showRemote: true, overflowBounds: null, occupiedZones: new Set() };
    this._sceneConfigKey = "";

    this._init();
  }

  _init() {
    clear(this.mountEl);
    this.stage = el("div", { class: "spatial-stage" });
    this.labelsLayer = el("div", { class: "spatial-labels", "aria-label": "空间设备标签" });
    this.derivedNoteEl = el("div", { class: "spatial-derived-note", role: "note", hidden: true });
    this.progressEl = el("div", { class: "spatial-progress", hidden: true });
    this.mountEl.append(this.stage, this.labelsLayer, this.derivedNoteEl, this.progressEl);

    window.__LAN_SPATIAL_DIAG = () => this._getDiagnostics();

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

    this._updateHintText();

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
      if (this.cameraInitialized && !this._programmaticCamera) {
        this._cameraUserMoved = true;
      }
      this.needsRender = true;
    });
    this.renderer.domElement.addEventListener("wheel", () => {
      if (this.cameraInitialized) this._cameraUserMoved = true;
    }, { passive: true });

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

    // Pointer raycasting (strictly distinguish click from 360° drag & multi-touch pinch)
    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2();
    let downX = 0;
    let downY = 0;
    let dragged = false;
    let multiTouch = false;
    const activePointers = new Set();
    const domEl = this.renderer.domElement;

    domEl.addEventListener("pointerdown", (e) => {
      activePointers.add(e.pointerId);
      if (activePointers.size === 1) {
        downX = e.clientX;
        downY = e.clientY;
        dragged = false;
        multiTouch = false;
      } else {
        multiTouch = true;
        dragged = true;
      }
    });
    domEl.addEventListener("pointermove", (e) => {
      if (activePointers.size > 0 && Math.hypot(e.clientX - downX, e.clientY - downY) > 6) {
        dragged = true;
      }
      if (e.pointerType !== "touch") this._handleHover(e);
    });
    domEl.addEventListener("pointerup", (e) => {
      activePointers.delete(e.pointerId);
      const isClick = !dragged && !multiTouch && activePointers.size === 0 && Math.hypot(e.clientX - downX, e.clientY - downY) <= 6;
      if (activePointers.size === 0) {
        dragged = false;
        multiTouch = false;
      }
      if (isClick) this._handleClick(e);
    });
    domEl.addEventListener("pointercancel", (e) => {
      activePointers.delete(e.pointerId);
      dragged = true;
      if (activePointers.size === 0) multiTouch = false;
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

  _updateHintText() {
    const hintEl = document.getElementById("spatial-hint");
    if (!hintEl) return;
    hintEl.textContent = this.mode === "webgl"
      ? "360° 拖拽环绕 · 滚轮/双指缩放 · 点击设备或连线 · / 检索"
      : "无 WebGL 抽象平面图 · 右上 +/- 缩放 · 点击设备或连线（不支持 360° 旋转）";
  }

  _syncOrbitAttrs() {
    if (!this.renderer || !this.controls) return;
    const elNode = this.renderer.domElement;
    elNode.dataset.orbitAzimuth = (THREE.MathUtils.radToDeg(this.controls.getAzimuthalAngle())).toFixed(1);
    elNode.dataset.orbitPolar = (THREE.MathUtils.radToDeg(this.controls.getPolarAngle())).toFixed(1);
    elNode.dataset.orbitDistance = this.controls.getDistance().toFixed(2);
  }

  _applyThemeThree() {
    if (!this.scene) return;
    const dark = this.theme === "dark";
    applyConceptTheme(
      this.scene,
      { hemiLight: this.hemiLight, keyLight: this.keyLight, rimLight: this.rimLight, fillLight: this.fillLight },
      dark,
    );
  }

  _buildArchitecture() {
    if (!this.archGroup) return;
    const dark = this.theme === "dark";
    const info = this.layoutInfo || { hasDerived: false, showRemote: true, overflowBounds: null };
    const ovKey = info.overflowBounds
      ? `${info.overflowBounds.minX.toFixed(1)},${info.overflowBounds.maxX.toFixed(1)},${info.overflowBounds.minZ.toFixed(1)},${info.overflowBounds.maxZ.toFixed(1)}`
      : "";
    this._sceneConfigKey = `${dark ? "d" : "l"}|${info.showRemote ? 1 : 0}|${info.hasDerived ? 1 : 0}|${ovKey}`;
    this._conceptStats = buildConceptScene(this.archGroup, {
      dark,
      zones: ZONES,
      devices: this.overview?.devices || [],
      posMap: this.posMap,
      overviewMode: this.overview?.mode || "live",
      getExplicitPrimaryRoles,
      scene: this.scene,
      showRemote: info.showRemote,
      derivedLayout: info.hasDerived,
      overflowBounds: info.overflowBounds,
    });
  }

  _syncDerivedNote() {
    if (!this.derivedNoteEl) return;
    // Live mode hides defensive "derived layout / non-real room" clutter.
    this.derivedNoteEl.hidden = true;
    this.derivedNoteEl.textContent = "";
  }

  _getDiagnostics() {
    const w = this.mountEl?.clientWidth || 0;
    const h = this.mountEl?.clientHeight || 0;
    const devicesOut = [];
    const proj = new THREE.Vector3();
    for (const dev of this.overview?.devices || []) {
      const p = this.posMap.get(dev.id);
      const grp = this.deviceGroups.get(dev.id);
      let cx = null, cy = null, rect = null;
      if (this.mode === "webgl" && this.camera && grp && w > 0 && h > 0) {
        this.camera.updateMatrixWorld();
        const box = new THREE.Box3().setFromObject(grp);
        const corners = [
          [box.min.x, box.min.y, box.min.z], [box.min.x, box.min.y, box.max.z],
          [box.min.x, box.max.y, box.min.z], [box.min.x, box.max.y, box.max.z],
          [box.max.x, box.min.y, box.min.z], [box.max.x, box.min.y, box.max.z],
          [box.max.x, box.max.y, box.min.z], [box.max.x, box.max.y, box.max.z],
        ];
        let minSx = Infinity, maxSx = -Infinity, minSy = Infinity, maxSy = -Infinity;
        for (const [x, y, z] of corners) {
          proj.set(x, y, z).project(this.camera);
          const sx = (proj.x * 0.5 + 0.5) * w;
          const sy = (-proj.y * 0.5 + 0.5) * h;
          minSx = Math.min(minSx, sx); maxSx = Math.max(maxSx, sx);
          minSy = Math.min(minSy, sy); maxSy = Math.max(maxSy, sy);
        }
        cx = Number(((minSx + maxSx) / 2).toFixed(1));
        cy = Number(((minSy + maxSy) / 2).toFixed(1));
        rect = { l: Math.round(minSx), r: Math.round(maxSx), t: Math.round(minSy), b: Math.round(maxSy) };
      }
      devicesOut.push({
        id: dev.id,
        name: dev.name,
        x: p ? Number(p.x.toFixed(2)) : null,
        y: p ? Number(p.y.toFixed(2)) : null,
        z: p ? Number(p.z.toFixed(2)) : null,
        zone: p?.zone || null,
        displayZone: p?.displayZone || p?.zone || null,
        derived: Boolean(p?.derived),
        isOverflow: Boolean(p?.isOverflow),
        cx,
        cy,
        rect,
      });
    }
    return {
      mode: this.mode,
      hasDerived: Boolean(this.layoutInfo?.hasDerived),
      derivedCount: this.layoutInfo?.derivedCount || 0,
      showRemote: Boolean(this.layoutInfo?.showRemote),
      occupiedZones: Array.from(this.layoutInfo?.occupiedZones || []),
      mountSize: { w, h },
      devices: devicesOut,
    };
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

  _fitCameraToBox(box, margin = 1.04) {
    if (!this.camera || !this.controls) return;
    const w = this.mountEl.clientWidth || 1055;
    const h = this.mountEl.clientHeight || 560;
    const aspect = w / Math.max(h, 1);
    this.camera.aspect = aspect;
    this.camera.updateProjectionMatrix();

    const center = new THREE.Vector3();
    box.getCenter(center);
    // Keep vertical framing balanced right around hardware/slab height (no huge empty sky band above!)
    center.y = Math.min(center.y, 0.14);

    const isPortrait = aspect < 1.0;
    const dir = isPortrait
      ? new THREE.Vector3(0.08, 0.72, 0.69).normalize()
      : new THREE.Vector3(0.14, 0.62, 0.77).normalize();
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
    const dist = Math.max(distV, distH) * margin + (maxD - minD) * 0.14;

    // Slight vertical centering keeps diorama prominently centered between top HUD and bottom legend
    const vShift = isPortrait ? -0.15 : -0.18;
    const framedTarget = center.clone().addScaledVector(camUp, vShift);
    const prevDamp = this.controls.enableDamping;
    this._programmaticCamera = true;
    try {
      this.controls.enableDamping = false;
      this.controls.update(); // flush any residual drag/zoom inertia
      this.camera.position.copy(framedTarget).addScaledVector(dir, dist);
      this.controls.target.copy(framedTarget);
      this.controls.update();
    } finally {
      this.controls.enableDamping = prevDamp;
      this._programmaticCamera = false;
    }
    this._syncOrbitAttrs();
    this._lastFitAspect = aspect;
    this._lastFitBreakpoint = w < 640 ? "mobile" : "desktop";
    this.cameraInitialized = true;
    this.needsRender = true;
  }

  _getVisibleDevices(overview) {
    const all = Array.isArray(overview?.devices) ? overview.devices : [];
    if (!this.hideOfflineUnknown || overview?.mode !== "live") return all;
    if (this.presenceFilter === "pending" || this.presenceFilter === "departed") return all;
    return all.filter((d) => d.id === this.selectedDeviceId || !isHiddenOfflineUnknown(d, overview, true));
  }

  setHideOfflineUnknown(hide) {
    const next = Boolean(hide);
    if (this.hideOfflineUnknown === next) return;
    this.hideOfflineUnknown = next;
    if (this.overview) {
      this.updateData(this.overview, { isRefresh: true });
    }
  }

  setPresenceFilter(filter) {
    const prevShowAll = this.presenceFilter === "pending" || this.presenceFilter === "departed";
    this.presenceFilter = filter || "all";
    const nextShowAll = this.presenceFilter === "pending" || this.presenceFilter === "departed";
    if (this.overview && this.hideOfflineUnknown && this.overview.mode === "live" && prevShowAll !== nextShowAll) {
      this.updateData(this.overview, { isRefresh: true });
      return;
    }
    if (this.mode === "webgl" && this.overview) {
      this._updateSelectionRings();
      this._syncLabelButtons(this._getVisibleDevices(this.overview));
      this.needsRender = true;
    } else if (this.overview) {
      this._renderSvgFallback();
    }
  }

  setRoomFilter(roomFilterKey) {
    this.roomFilter = roomFilterKey || "all";
    if (this.mode === "webgl" && this.overview) {
      this._updateSelectionRings();
      this._syncLabelButtons(this._getVisibleDevices(this.overview));
      this.needsRender = true;
    } else if (this.overview) {
      this._renderSvgFallback();
    }
  }

  _matchesActiveFilters(dev) {
    if (!dev) return true;
    if (this.presenceFilter && this.presenceFilter !== "all") {
      if (this.presenceFilter === "online" && !isDeviceTrulyOnline(dev, this.overview)) return false;
      if (this.presenceFilter === "pending" && !isDevicePendingDiscovery(dev)) return false;
      if (this.presenceFilter === "departed" && !isDeviceRecentlyDeparted(dev)) return false;
    }
    if (this.roomFilter && this.roomFilter !== "all") {
      if (!matchesRoomFilterKey(dev, this.roomFilter, resolveZoneKey)) return false;
    }
    return true;
  }

  _isDeviceVisuallyActive(dev) {
    if (!this._matchesActiveFilters(dev)) return false;
    if (this.filterActive && this.highlightedDeviceIds.size >= 0 && !this.highlightedDeviceIds.has(dev.id)) {
      return false;
    }
    return true;
  }

  _resolveZoneDisplayLabel(zoneKey) {
    // Demo mode uses concept cluster labels (keeping stored keys & live user room names untouched)
    if (this.overview?.mode === "demo") {
      return CONCEPT_DEMO_ZONE_LABELS[zoneKey] || ZONES[zoneKey]?.label || zoneKey;
    }
    const devices = this.overview?.devices || [];
    const inZone = devices.filter((d) => {
      const p = this.posMap.get(d.id);
      return (p?.displayZone || p?.zone) === zoneKey;
    });
    const realDevs = inZone.filter((d) => !this.posMap.get(d.id)?.derived);
    const derivedDevs = inZone.filter((d) => Boolean(this.posMap.get(d.id)?.derived));
    const realRooms = Array.from(
      new Set(
        realDevs
          .map((d) => (typeof d.room === "string" ? d.room.trim() : ""))
          .filter(Boolean),
      ),
    );

    if (zoneKey === "unassigned") {
      if (realRooms.length === 0) {
        return derivedDevs.length > 0 ? `待认领 (${derivedDevs.length})` : "待认领";
      }
      const label = realRooms.slice(0, 2).join(" / ") + (realRooms.length > 2 ? "…" : "");
      return derivedDevs.length > 0 ? `${label} · 待认领 (${derivedDevs.length})` : label;
    }
    if (realRooms.length > 0) {
      return realRooms.slice(0, 2).join(" / ") + (realRooms.length > 2 ? "…" : "");
    }
    if (realDevs.length === 0 && derivedDevs.length > 0) {
      if (zoneKey === "living") return "核心网络";
      if (zoneKey === "study") return "旁路与服务";
      if (zoneKey === "entry") return "局域网终端";
    }
    return zoneKey === "remote" ? "远程区域" : `${CONCEPT_DEMO_ZONE_LABELS[zoneKey] || ZONES[zoneKey]?.label || zoneKey}`;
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
    // Dynamically fit ONLY actually occupied zones + placed devices + visible external target beacons!
    const info = this.layoutInfo || { showRemote: true, hasDerived: false, overflowBounds: null };
    const box = new THREE.Box3();
    let hasBounds = false;

    const expandZone = (zk) => {
      const z = ZONES[zk];
      if (!z) return;
      box.expandByPoint(new THREE.Vector3(z.x - z.w / 2 - 0.15, -0.32, z.z - z.d / 2 - 0.15));
      box.expandByPoint(new THREE.Vector3(z.x + z.w / 2 + 0.15, 1.15, z.z + z.d / 2 + 0.15));
      hasBounds = true;
    };

    if (this.overview?.mode === "demo" || info.showRemote) {
      expandZone("remote");
    }
    // Always include the main island core footprint when main island has any device
    const hasMainDevs = Array.from(this.posMap.values()).some((p) => (p.displayZone || p.zone) !== "remote");
    if (hasMainDevs || this.overview?.mode === "demo") {
      expandZone("living");
      expandZone("study");
      expandZone("entry");
      expandZone("unassigned");
    }

    for (const pos of this.posMap.values()) {
      box.expandByPoint(new THREE.Vector3(pos.x - 0.85, Math.min(-0.32, pos.y), pos.z - 0.72));
      box.expandByPoint(new THREE.Vector3(pos.x + 0.85, Math.max(1.15, pos.y + 0.85), pos.z + 0.85));
      hasBounds = true;
    }
    if (info.overflowBounds) {
      box.expandByPoint(new THREE.Vector3(info.overflowBounds.minX, -0.32, info.overflowBounds.minZ));
      box.expandByPoint(new THREE.Vector3(info.overflowBounds.maxX, 0.9, info.overflowBounds.maxZ));
      hasBounds = true;
    }
    for (const tm of this.targetMarkers || []) {
      box.expandByPoint(new THREE.Vector3(tm.x - 0.6, 0, tm.z - 0.6));
      box.expandByPoint(new THREE.Vector3(tm.x + 0.6, 0.8, tm.z + 0.6));
    }

    if (!hasBounds) {
      box.set(new THREE.Vector3(-5.5, -0.36, -3.6), new THREE.Vector3(5.8, 1.25, 3.6));
    }
    const w = this.mountEl.clientWidth || 1055;
    const isHighDensity = this.posMap.size > 16;
    const margin = w < 640 ? (isHighDensity ? 1.06 : 1.08) : (isHighDensity ? 1.08 : 1.06);
    this._cameraUserMoved = false;
    this._fitCameraToBox(box, margin);
  }

  focusRoom(roomFilterKey) {
    if (this.mode !== "webgl" || !this.camera || !this.controls) return;
    if (!roomFilterKey || roomFilterKey === "all") {
      this.resetCamera();
      return;
    }
    if (ZONES[roomFilterKey]) {
      this.focusZone(roomFilterKey);
      return;
    }
    const devices = (this.overview?.devices || []).filter((d) => matchesRoomFilterKey(d, roomFilterKey, resolveZoneKey));
    if (devices.length === 0) {
      this.resetCamera();
      return;
    }
    const box = new THREE.Box3();
    let any = false;
    for (const dev of devices) {
      const pos = this.posMap.get(dev.id);
      if (!pos) continue;
      box.expandByPoint(new THREE.Vector3(pos.x - 1.1, Math.min(-0.1, pos.y), pos.z - 1.1));
      box.expandByPoint(new THREE.Vector3(pos.x + 1.1, Math.max(1.2, pos.y + 1.1), pos.z + 1.1));
      any = true;
    }
    if (any) {
      this._fitCameraToBox(box, 1.2);
      this._cameraUserMoved = true;
    } else this.resetCamera();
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
      if ((pos.displayZone || pos.zone) === zoneKey) {
        box.expandByPoint(new THREE.Vector3(pos.x - 0.75, pos.y, pos.z - 0.75));
        box.expandByPoint(new THREE.Vector3(pos.x + 0.75, pos.y + 1.0, pos.z + 0.75));
      }
    }
    this._fitCameraToBox(box, 1.18);
    this._cameraUserMoved = true;
  }

  focusDevice(deviceId) {
    if (!deviceId || !this.posMap.has(deviceId)) return;
    if (this.mode !== "webgl" || !this.camera || !this.controls) return;
    const p = this.posMap.get(deviceId);
    const destTarget = new THREE.Vector3(p.x, p.y + 0.35, p.z);
    const offset = this.camera.position.clone().sub(this.controls.target);
    const clampedLen = Math.min(Math.max(offset.length(), 7.5), 14.5);
    offset.normalize().multiplyScalar(clampedLen);
    this._programmaticCamera = true;
    try {
      this.controls.target.copy(destTarget);
      this.camera.position.copy(destTarget).add(offset);
      this.controls.update();
    } finally {
      this._programmaticCamera = false;
    }
    this._cameraUserMoved = true;
    this.needsRender = true;
  }

  setNetworkPath(networkPath) {
    this.selectedNetworkPath = networkPath || null;
    if (networkPath && Array.isArray(networkPath.hops)) {
      const ids = networkPath.hops.map((h) => h?.deviceId).filter(Boolean);
      this.highlightedDeviceIds = new Set(ids);
      this.filterActive = ids.length > 0;
    } else {
      this.highlightedDeviceIds = this.selectedDeviceId ? new Set([this.selectedDeviceId]) : new Set();
      this.filterActive = false;
    }
    if (this.mode === "webgl") {
      this._updateSelectionRings();
      if (this.overview) {
        this._syncLinks(this.overview);
        this._syncLabelButtons(this._getVisibleDevices(this.overview));
      }
      this.needsRender = true;
    } else if (this.overview) {
      this._renderSvgFallback();
    }
  }

  setSelection({ deviceId = null, pathId = null, highlightedIds = [], filterActive = false } = {}) {
    this.selectedDeviceId = deviceId;
    this.selectedPathId = pathId;
    this.highlightedDeviceIds = new Set(highlightedIds || []);
    this.filterActive = Boolean(filterActive);
    if (this.mode === "webgl") {
      this._updateSelectionRings();
      if (this.overview) {
        this._syncLinks(this.overview);
        this._syncLabelButtons(this._getVisibleDevices(this.overview));
      }
      this.needsRender = true;
    } else if (this.overview) {
      this._renderSvgFallback();
    }
  }

  setLayer(layer) {
    this.layer = layer || "key";
    if (this.mode === "webgl" && this.overview) {
      this._syncLinks(this.overview);
      this._syncLabelButtons(this._getVisibleDevices(this.overview));
      this.needsRender = true;
    } else if (this.overview) {
      this._renderSvgFallback();
    }
  }

  _stabilizeLayout(devices, overview = null) {
    // Compute deterministic display-only layout (real-room persisted placements stay untouched!).
    // Keep sticky coordinates for devices whose real zone, explicit slot, and display bucket did not change.
    const layoutRes = computeDisplayLayout(devices || [], overview);
    this.layoutInfo = layoutRes;
    const rawMap = layoutRes.posMap;
    const finalMap = new Map();
    const aliveIds = new Set((devices || []).map((d) => d.id));
    for (const oldId of Array.from(this.stickyPositions.keys())) {
      if (!aliveIds.has(oldId)) this.stickyPositions.delete(oldId);
    }

    for (const d of devices || []) {
      const target = rawMap.get(d.id);
      if (!target) continue;
      finalMap.set(d.id, target);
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
    this.resetCamera();
  }

  async updateData(overview, { isRefresh = false } = {}) {
    const prevIds = new Set(this.stickyPositions.keys());
    this.overview = overview;
    const visibleDevices = this._getVisibleDevices(overview);
    this.posMap = this._stabilizeLayout(visibleDevices, overview);
    this._syncDerivedNote();
    const newDeviceIds = visibleDevices
      .map((d) => d.id)
      .filter((id) => !prevIds.has(id));

    if (this.mode === "webgl") {
      const dark = this.theme === "dark";
      const info = this.layoutInfo || { showRemote: true, hasDerived: false, overflowBounds: null };
      const ovKey = info.overflowBounds
        ? `${info.overflowBounds.minX.toFixed(1)},${info.overflowBounds.maxX.toFixed(1)},${info.overflowBounds.minZ.toFixed(1)},${info.overflowBounds.maxZ.toFixed(1)}`
        : "";
      const nextConfigKey = `${dark ? "d" : "l"}|${info.showRemote ? 1 : 0}|${info.hasDerived ? 1 : 0}|${ovKey}`;
      if (this._sceneConfigKey !== nextConfigKey) {
        this._buildArchitecture();
      }
      await loadModelManifest();
      await this._syncDevices({ ...overview, devices: visibleDevices });
      this._syncLinks(overview);
      this._syncLabelButtons(visibleDevices);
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

      const spec = getVisualSpec(modelKey);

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

        // Subtle dark contrast pedestal mat under white routers (e.g. xiaomi-be3600) so silhouette pops crisply
        if (spec.baseMat) {
          const matGroup = new THREE.Group();
          matGroup.name = "contrast-base-mat";
          const padMesh = new THREE.Mesh(
            new THREE.BoxGeometry(0.98, 0.028, 0.44),
            new THREE.MeshStandardMaterial({
              color: dark ? 0x0f172a : 0x263142,
              roughness: 0.58,
              metalness: 0.18,
            }),
          );
          padMesh.position.y = 0.014;
          padMesh.receiveShadow = true;
          padMesh.castShadow = true;
          const trimMesh = new THREE.Mesh(
            new THREE.BoxGeometry(1.01, 0.008, 0.47),
            new THREE.MeshStandardMaterial({
              color: dark ? 0x475569 : 0x64748b,
              roughness: 0.35,
              metalness: 0.58,
            }),
          );
          trimMesh.position.y = 0.004;
          matGroup.add(trimMesh, padMesh);
          grp.add(matGroup);
        }

        // Subtle minimalist dark dock stand for upright tilted phones (e.g. galaxy-s24-ultra / iphone-15-pro)
        if (spec.phoneStand) {
          const standGroup = new THREE.Group();
          standGroup.name = "phone-dock-stand";
          const base = new THREE.Mesh(
            new THREE.BoxGeometry(0.46, 0.028, 0.38),
            new THREE.MeshStandardMaterial({
              color: dark ? 0x0f172a : 0x242f40,
              roughness: 0.52,
              metalness: 0.32,
            }),
          );
          base.position.set(0, 0.014, 0.02);
          base.receiveShadow = true;
          base.castShadow = true;
          const lip = new THREE.Mesh(
            new THREE.BoxGeometry(0.46, 0.055, 0.03),
            new THREE.MeshStandardMaterial({
              color: dark ? 0x334155 : 0x3b485c,
              roughness: 0.42,
              metalness: 0.45,
            }),
          );
          lip.position.set(0, 0.038, 0.16);
          lip.rotation.x = -0.22;
          lip.castShadow = true;
          standGroup.add(base, lip);
          grp.add(standGroup);
        }

        // Start with clean proxy silhouette immediately so scene is never empty
        const proxy = buildProxyModel(modelKey, { dark });
        if (spec.baseMat) proxy.position.y = 0.028;
        else if (spec.phoneStand) proxy.position.y = 0.01;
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

            let mountNode = glb;
            if (spec.dioramaTiltX) {
              // Tilt upright phone in diorama without altering cached GLB used by 360° viewer
              const tiltWrap = new THREE.Group();
              tiltWrap.name = `diorama-tilt-${modelKey}`;
              glb.rotation.x = spec.dioramaTiltX;
              tiltWrap.add(glb);
              const tb = new THREE.Box3().setFromObject(tiltWrap);
              glb.position.y -= tb.min.y;
              tiltWrap.position.y = spec.phoneStand ? 0.03 : 0;
              mountNode = tiltWrap;
            } else if (spec.baseMat) {
              glb.position.y = 0.028;
            }

            latestGrp.remove(latestMeta.currentChild);
            latestGrp.add(mountNode);
            latestMeta.currentChild = mountNode;
            latestMeta.hasRealGlb = true;
            const nb = new THREE.Box3().setFromObject(mountNode);
            latestGrp.userData.labelY = Math.max(nb.max.y, 0.35) + 0.18;
            this._rebuildPickables();
            this.needsRender = true;
          });
        }
      } else if (meta?.hasRealGlb) {
        this.modelProgress.done += 1;
        this._updateProgress();
      }

      // Render beveled floating coaster when device occupies an overflow slot so it never floats
      let pad = grp.getObjectByName("overflow-pad");
      if (pos.isOverflow) {
        if (!pad || pad.userData._dark !== dark) {
          if (pad) {
            disposeConceptGroup(pad);
            grp.remove(pad);
          }
          pad = createOverflowPadMesh(dark);
          pad.userData._dark = dark;
          grp.add(pad);
        }
      } else if (pad) {
        disposeConceptGroup(pad);
        grp.remove(pad);
      }

      grp.position.set(pos.x, pos.y, pos.z);
      // Use signature hardware viewing angle (phones expose rear cameras, laptops expose keyboard,
      // desktop exposes front+side window, router exposes beveled top+antennas) instead of uniform yaw.
      grp.rotation.y = typeof spec.rotY === "number" ? spec.rotY : (pos.rotY || 0);
      grp.userData.state = staleAll ? "stale" : dev.state;
      grp.userData.anom = deviceAnomalyCount(dev);
      grp.userData.stale = staleAll || deviceHasStale(dev);
      grp.userData.isOverflow = Boolean(pos.isOverflow);
      grp.userData.zone = pos.displayZone || pos.zone;
      grp.userData.labelSide = pos.labelSide || "top";
    }

    if (this.archGroup) {
      updateConceptAnchors(this.archGroup, {
        dark,
        devices,
        posMap: this.posMap,
        overviewMode: overview?.mode || "live",
        getExplicitPrimaryRoles,
      });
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
    const anyFilter = this.presenceFilter !== "all" || this.roomFilter !== "all" || this.filterActive;
    for (const [devId, grp] of this.deviceGroups.entries()) {
      const dev = devicesById.get(devId);
      const matches = !dev || this._isDeviceVisuallyActive(dev);
      grp.visible = true;
      grp.traverse((obj) => {
        if (obj.isMesh && obj.name !== "status-ring" && obj.material) {
          if (obj.userData._baseOpacity === undefined) {
            obj.userData._baseOpacity = obj.material.opacity ?? 1;
            obj.userData._baseTransparent = Boolean(obj.material.transparent);
          }
          if (matches || !anyFilter) {
            obj.material.opacity = obj.userData._baseOpacity;
            obj.material.transparent = obj.userData._baseTransparent;
          } else {
            obj.material.transparent = true;
            obj.material.opacity = Math.min(obj.userData._baseOpacity, 0.16);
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
        ring.material.opacity = 0.94;
        ring.scale.setScalar(1.2);
      } else if (isHi) {
        ring.material.color.setHex(0x2563eb);
        ring.material.opacity = 0.78;
        ring.scale.setScalar(1.1);
      } else if (isHover) {
        ring.material.color.setHex(0x3b82f6);
        ring.material.opacity = 0.56;
        ring.scale.setScalar(1.06);
      } else if (!matches && anyFilter) {
        ring.material.opacity = 0.0;
        ring.scale.setScalar(1.0);
      } else if (anom > 0) {
        ring.material.color.setHex(0xdc2626);
        ring.material.opacity = 0.76;
        ring.scale.setScalar(1.06);
      } else if (isPending) {
        ring.material.color.setHex(0xd97706);
        ring.material.opacity = 0.66;
        ring.scale.setScalar(1.05);
      } else if (stale) {
        ring.material.color.setHex(0xd97706);
        ring.material.opacity = 0.48;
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

    // Routing/proxy relation paths (layer-filtered + actively traced path, with hop-by-hop solid/dashed/dotted encoding)
    const layerNetPaths = getVisibleNetworkPaths(overview, this.layer);
    const renderNetPaths = [];
    const seenNpIds = new Set();
    for (const np of layerNetPaths) {
      if (!np || !Array.isArray(np.hops)) continue;
      const key = np.id || np.relationId;
      if (this.selectedNetworkPath && (this.selectedNetworkPath.id === np.id || (np.relationId && this.selectedNetworkPath.relationId === np.relationId))) continue;
      if (key && seenNpIds.has(key)) continue;
      if (key) seenNpIds.add(key);
      renderNetPaths.push({ np, isActive: false });
    }
    if (this.selectedNetworkPath && Array.isArray(this.selectedNetworkPath.hops)) {
      renderNetPaths.push({ np: this.selectedNetworkPath, isActive: true });
    }

    let nrExtRow = 0;
    for (const { np, isActive } of renderNetPaths) {
      const npHops = np.hops;
      const npEdges = Array.isArray(np.edges) ? np.edges : [];
      const hopPositions = [];
      const touchesSelDev = this.selectedDeviceId && npHops.some((h) => h?.deviceId === this.selectedDeviceId);
      const dimNp = !isActive && Boolean(this.selectedNetworkPath || (this.selectedDeviceId && !touchesSelDev));
      const npOpacity = dimNp ? 0.16 : isActive ? 0.96 : 0.78;
      const tubeRadius = isActive ? 0.062 : 0.032;

      for (let i = 0; i < npHops.length; i++) {
        const hop = npHops[i];
        if (hop?.deviceId && this.posMap.has(hop.deviceId)) {
          const p = this.posMap.get(hop.deviceId);
          hopPositions.push({ x: p.x, y: p.y + (isActive ? 0.28 : 0.22), z: p.z, deviceId: hop.deviceId });
        } else if (isActive) {
          const prev = hopPositions[hopPositions.length - 1] || { x: 0, y: 0.28, z: 0 };
          const bx = Math.min(6.9, Math.max(prev.x + 1.4, 5.9));
          const bz = prev.z + nrExtRow * 0.9;
          nrExtRow += 1;
          const color = hop?.state === "failed" || hop?.state === "conflict" ? 0xdc2626 : hop?.state === "stale" ? 0xd97706 : hop?.state === "ok" ? 0x059669 : 0x64748b;
          const disc = new THREE.Mesh(
            new THREE.CylinderGeometry(0.24, 0.28, 0.08, 24),
            new THREE.MeshStandardMaterial({ color: dark ? 0x263448 : 0xf8fafc, roughness: 0.7 }),
          );
          disc.position.set(bx, 0.04, bz);
          const rim = new THREE.Mesh(
            new THREE.TorusGeometry(0.24, 0.028, 10, 28),
            new THREE.MeshBasicMaterial({ color }),
          );
          rim.rotation.x = Math.PI / 2;
          rim.position.set(bx, 0.085, bz);
          this.targetLayer.add(disc, rim);
          this.targetMarkers.push({
            id: `__nr_ext_${nrExtRow}_${i}`,
            label: hop?.label || "目标",
            full: `${hop?.label || "目标"}${hop?.detail ? ` · ${hop.detail}` : ""}`,
            state: hop?.state === "conflict" ? "failed" : (hop?.state || "unknown"),
            x: bx,
            y: 0.04,
            z: bz,
          });
          hopPositions.push({ x: bx, y: 0.22, z: bz, deviceId: null });
        }
      }

      for (let i = 0; i < hopPositions.length - 1; i++) {
        const a = hopPositions[i];
        const b = hopPositions[i + 1];
        const edge = npEdges.find((e) => e.from === i && e.to === i + 1) || { style: "dotted", label: "" };
        const hopTo = npHops[i + 1];
        const color = hopTo?.state === "failed" || hopTo?.state === "conflict"
          ? 0xdc2626
          : hopTo?.state === "stale"
            ? 0xd97706
            : np.mode === "dns_only"
              ? 0xd97706
              : edge.style === "solid"
                ? 0x059669
                : edge.style === "dashed"
                  ? 0x2563eb
                  : 0x64748b;

        const p0 = new THREE.Vector3(a.x, a.y, a.z);
        const p2 = new THREE.Vector3(b.x, b.y, b.z);
        const mid = p0.clone().lerp(p2, 0.5);
        mid.y += Math.min(2.1, (isActive ? 0.72 : 0.58) + p0.distanceTo(p2) * 0.14);
        const curve = new THREE.QuadraticBezierCurve3(p0, mid, p2);

        if (edge.style === "solid") {
          const tube = new THREE.Mesh(
            new THREE.TubeGeometry(curve, 36, tubeRadius, 10, false),
            new THREE.MeshBasicMaterial({ color, transparent: true, opacity: npOpacity }),
          );
          tube.userData.networkPath = np;
          tube.userData.segmentIndex = i;
          this.linkLayer.add(tube);
          this.linkPickables.push(tube);
        } else {
          const pts = curve.getPoints(36);
          const line = new THREE.Line(
            new THREE.BufferGeometry().setFromPoints(pts),
            new THREE.LineDashedMaterial({
              color,
              dashSize: edge.style === "dotted" ? 0.09 : 0.24,
              gapSize: edge.style === "dotted" ? 0.13 : 0.14,
              transparent: true,
              opacity: npOpacity,
            }),
          );
          line.computeLineDistances();
          line.userData.networkPath = np;
          line.userData.segmentIndex = i;
          this.linkLayer.add(line);
          this.linkPickables.push(line);
        }
        if (!dimNp) {
          const tip = curve.getPoint(0.75);
          const tangent = curve.getTangent(0.75).normalize();
          const cone = new THREE.Mesh(
            new THREE.ConeGeometry(isActive ? 0.115 : 0.085, isActive ? 0.29 : 0.22, 10),
            new THREE.MeshBasicMaterial({ color, transparent: true, opacity: npOpacity }),
          );
          cone.position.copy(tip);
          cone.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), tangent);
          cone.userData.networkPath = np;
          cone.userData.segmentIndex = i;
          this.linkLayer.add(cone);
          this.linkPickables.push(cone);
        }
      }
    }

    // Live overview links (access, route, proxy, overlay, manual) with collar-anchored endpoints,
    // stratified arc heights, subtle animated flow pulses, and uncluttered floating pills
    this.linkLabelMarkers = [];
    this.flowPulses = [];
    if (!this._pulseGeo) this._pulseGeo = new THREE.SphereGeometry(0.052, 10, 8);
    if (!this._pulseHaloGeo) this._pulseHaloGeo = new THREE.SphereGeometry(0.098, 10, 8);

    const anchorPerimeter = (aPos, bPos, radiusA = 0.5, radiusB = 0.5, yA = 0.08, yB = 0.08) => {
      const dx = bPos.x - aPos.x;
      const dz = bPos.z - aPos.z;
      const horiz = Math.hypot(dx, dz);
      if (horiz < 0.01) {
        return {
          p0: new THREE.Vector3(aPos.x, aPos.y + yA, aPos.z),
          p2: new THREE.Vector3(bPos.x, bPos.y + yB, bPos.z),
        };
      }
      const nx = dx / horiz;
      const nz = dz / horiz;
      const rA = Math.min(radiusA, horiz * 0.28);
      const rB = Math.min(radiusB, horiz * 0.28);
      return {
        p0: new THREE.Vector3(aPos.x + nx * rA, aPos.y + yA, aPos.z + nz * rA),
        p2: new THREE.Vector3(bPos.x - nx * rB, bPos.y + yB, bPos.z - nz * rB),
      };
    };

    if (showLinks) {
      const seenPair = new Map();
      let pulseIdx = 0;
      for (const l of links) {
        const a = this.posMap.get(l.from);
        const b = this.posMap.get(l.to);
        if (!a || !b) continue;
        const baseStyle = computeLinkVisualStyle(l);
        // Align legend colors strictly: 绿=EasyTier组网, 紫=Mihomo代理, 蓝=默认出口, 灰=局域网接入, 红=异常
        const isAccess = baseStyle.kind === "access";
        const style = isAccess
          ? { ...baseStyle, colorHex: 0x64748b, cssColor: "#64748b", isKeyLink: false }
          : baseStyle;

        const pairKey = [l.from, l.to].sort().join("|");
        const slot = seenPair.get(pairKey) || 0;
        seenPair.set(pairKey, slot + 1);

        const collarR = style.isKeyLink ? 0.54 : 0.46;
        const { p0, p2 } = anchorPerimeter(a, b, collarR, collarR, 0.08, 0.08);
        const dist = p0.distanceTo(p2);
        const mid = p0.clone().lerp(p2, 0.5);
        // Stratified arc apex heights by layer prevent tangled spiderweb crossings
        const archBase = style.kind === "overlay"
          ? Math.min(3.15, 1.55 + dist * 0.14)
          : style.kind === "proxy"
            ? Math.min(2.35, 1.12 + dist * 0.12)
            : style.kind === "route"
              ? Math.min(1.65, 0.76 + dist * 0.09)
              : style.kind === "manual"
                ? Math.min(1.38, 0.62 + dist * 0.08)
                : (a.zone !== b.zone ? 0.36 : 0.2);
        mid.y = Math.max(p0.y, p2.y) + archBase + slot * 0.28;
        if (slot > 0) {
          mid.z += (slot % 2 === 0 ? 1 : -1) * 0.34;
        }
        const curve = new THREE.QuadraticBezierCurve3(p0, mid, p2);
        const touchesSelDev = !this.selectedDeviceId || l.from === this.selectedDeviceId || l.to === this.selectedDeviceId;
        const opacity = touchesSelDev ? (style.isKeyLink ? 0.9 : 0.42) : 0.14;

        if (!style.dashed && style.isKeyLink) {
          const tube = new THREE.Mesh(
            new THREE.TubeGeometry(curve, 36, style.kind === "overlay" || style.kind === "proxy" ? 0.036 : 0.028, 10, false),
            new THREE.MeshBasicMaterial({ color: style.colorHex, transparent: true, opacity }),
          );
          tube.userData.linkId = l.id;
          this.linkLayer.add(tube);
        } else {
          const pts = curve.getPoints(32);
          const mat = style.dashed
            ? new THREE.LineDashedMaterial({
                color: style.colorHex,
                dashSize: style.isRelay ? 0.22 : 0.16,
                gapSize: style.isRelay ? 0.14 : 0.12,
                transparent: true,
                opacity,
              })
            : new THREE.LineBasicMaterial({ color: style.colorHex, transparent: true, opacity });
          const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), mat);
          if (style.dashed) line.computeLineDistances();
          this.linkLayer.add(line);
        }

        // Subtle compact arrowhead cone for key live links
        if (style.isKeyLink && touchesSelDev) {
          const tip = curve.getPoint(0.76);
          const tangent = curve.getTangent(0.76).normalize();
          const cone = new THREE.Mesh(
            new THREE.ConeGeometry(0.068, 0.17, 10),
            new THREE.MeshBasicMaterial({ color: style.colorHex, transparent: true, opacity }),
          );
          cone.position.copy(tip);
          cone.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), tangent);
          this.linkLayer.add(cone);
        }

        // Animated glowing flow dot on active observed arcs (overlay / proxy / route)
        const isFlowActive = touchesSelDev
          && l.evidence === "observed"
          && (style.kind === "overlay" || style.kind === "proxy" || style.kind === "route");
        if (isFlowActive && !this._prefersReducedMotion) {
          const pulseGroup = new THREE.Group();
          const core = new THREE.Mesh(
            this._pulseGeo,
            new THREE.MeshBasicMaterial({ color: style.colorHex, transparent: true, opacity: 0.96 }),
          );
          const halo = new THREE.Mesh(
            this._pulseHaloGeo,
            new THREE.MeshBasicMaterial({ color: style.colorHex, transparent: true, opacity: 0.26, depthWrite: false }),
          );
          pulseGroup.add(core, halo);
          const phase = (pulseIdx * 0.29) % 1;
          pulseGroup.position.copy(curve.getPoint(phase));
          this.linkLayer.add(pulseGroup);
          this.flowPulses.push({
            mesh: pulseGroup,
            curve,
            speed: style.kind === "overlay" ? 0.16 : style.kind === "proxy" ? 0.22 : 0.19,
            phase,
          });
          pulseIdx += 1;
        }

        // Collect floating apex label pill (default shows overlay & route; proxy appears on hover/selection/proxy layer)
        if (style.isKeyLink && style.labelText && touchesSelDev) {
          const apex = curve.getPoint(0.5);
          this.linkLabelMarkers.push({
            id: l.id,
            fromId: l.from,
            toId: l.to,
            text: style.labelText,
            kind: style.kind,
            isRelay: style.isRelay,
            cssColor: style.cssColor,
            worldPos: new THREE.Vector3(apex.x, apex.y + 0.12, apex.z),
          });
        }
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
    // Reconcile zone labels in-place (never destroy focused device label DOM nodes on 30s poll!)
    for (const old of this.zoneLabelEls || []) old.el.remove();
    this.zoneLabelEls = [];
    const zoneAnchorOffset = {
      remote: (z) => new THREE.Vector3(z.x - z.w / 2 + 0.72, 0.04, z.z + z.d / 2 - 0.24),
      living: (z) => new THREE.Vector3(z.x - z.w / 2 + 0.85, 0.04, z.z + z.d / 2 - 0.26),
      study: (z) => new THREE.Vector3(z.x - z.w / 2 + 0.95, 0.04, z.z + z.d / 2 - 0.26),
      entry: (z) => new THREE.Vector3(z.x - z.w / 2 + 0.92, 0.04, z.z + z.d / 2 - 0.24),
      unassigned: (z) => new THREE.Vector3(z.x - z.w / 2 + 0.92, 0.04, z.z + z.d / 2 - 0.22),
    };
    for (const z of Object.values(ZONES)) {
      const hasDevs = devices.some((d) => {
        const p = this.posMap.get(d.id);
        return (p?.displayZone || p?.zone) === z.key;
      });
      if (!hasDevs && this.overview?.mode === "live") continue;
      const lbl = this._resolveZoneDisplayLabel(z.key);
      const isDerivedZone = z.key !== "unassigned" && devices.some((d) => {
        const p = this.posMap.get(d.id);
        return (p?.displayZone || p?.zone) === z.key && p?.derived;
      });
      const zoneIconKey = CONCEPT_ZONE_ICON_MAP[z.key] || null;
      const node = el("span", { class: `zone-label${z.key === "unassigned" ? " is-unassigned" : ""}${isDerivedZone ? " is-derived" : ""}` });
      if (zoneIconKey) {
        const zIcon = createFlowUiIconEl(zoneIconKey, { sizeClass: "zone-label-icon" });
        if (zIcon) node.append(zIcon);
      }
      node.append(el("span", { text: lbl }));
      node.style.display = "none";
      node.style.opacity = "0";
      this.labelsLayer.append(node);
      this.zoneLabelEls.push({
        el: node,
        worldPos: (zoneAnchorOffset[z.key] || ((zz) => new THREE.Vector3(zz.x - zz.w / 2 + 0.85, 0.04, zz.z + zz.d / 2 - 0.24)))(z),
      });
    }

    // Reconcile external target captions with strictly evidence-backed Flow status icons
    for (const old of this.targetLabelEls || []) old.el.remove();
    this.targetLabelEls = [];
    for (const t of this.targetMarkers) {
      const stateCls = t.state === "failed" ? "is-err" : t.state === "stale" ? "is-warn" : t.state === "ok" ? "is-ok" : "";
      const iconKey = getTargetIconKey(t);
      const node = el("span", { class: `target-label ${stateCls}`, title: t.full });
      const tIconEl = iconKey ? createFlowUiIconEl(iconKey, { sizeClass: "target-label-icon" }) : null;
      if (tIconEl) {
        node.append(tIconEl);
      } else {
        const glyph = t.state === "failed" ? "▲" : t.state === "stale" ? "◷" : t.state === "ok" ? "●" : "○";
        node.append(el("span", { text: glyph, "aria-hidden": "true" }));
      }
      node.append(el("span", { text: t.label }));
      node.style.display = "none";
      node.style.opacity = "0";
      this.labelsLayer.append(node);
      this.targetLabelEls.push({
        el: node,
        worldPos: new THREE.Vector3(t.x, t.y + 0.34, t.z),
      });
    }

    // Reconcile floating link-label pills for live key links (proxy, overlay, route)
    for (const old of this.linkLabelEls || []) old.el.remove();
    this.linkLabelEls = [];
    for (const m of this.linkLabelMarkers || []) {
      const kindCls = m.isRelay ? "is-relay" : `is-${m.kind}`;
      const node = el("span", {
        class: `link-label-pill ${kindCls}`,
        text: m.text,
      });
      // Hide until _updateProjectedLabels explicitly positions it (prevents top-left flash)
      node.style.display = "none";
      node.style.opacity = "0";
      this.labelsLayer.append(node);
      this.linkLabelEls.push({
        el: node,
        fromId: m.fromId,
        toId: m.toId,
        kind: m.kind,
        worldPos: m.worldPos,
      });
    }

    const aliveIds = new Set(devices.map((d) => d.id));
    for (const [id, btn] of Array.from(this.labelButtons.entries())) {
      if (!aliveIds.has(id)) {
        btn.remove();
        this.labelButtons.delete(id);
        this.labelSignatures.delete(id);
      }
    }

    const staleAll = isOverviewStale(this.overview);
    const anyFilter = this.presenceFilter !== "all" || this.roomFilter !== "all" || this.filterActive;
    for (const dev of devices) {
      const st = discoveryPresenceMeta(dev, staleAll);
      const role = deviceRoleInfo(dev);
      const explicitRoles = getExplicitPrimaryRoles(dev);
      const badgeRole = explicitRoles.confirmed.find((r) => r.role === "main_router" || r.role === "proxy_node")
        || explicitRoles.confirmed[0]
        || null;
      const hasPendingRole = explicitRoles.pending.length > 0 && !badgeRole;
      const anom = deviceAnomalyCount(dev);
      const isPending = Boolean(dev.discovery?.tracked && dev.discovery.confirmation === "pending");
      const matches = this._isDeviceVisuallyActive(dev);
      const markTone = anom > 0 ? "is-err" : staleAll || st.tone === "warn" || isPending ? "is-warn" : st.tone === "ok" ? "is-ok" : st.tone === "err" ? "is-err" : "is-muted";
      const markKind = anom > 0 ? "is-fault" : staleAll || st.tone === "warn" ? "is-stale" : isPending ? "is-pending" : st.tone === "err" ? "is-offline" : st.tone === "ok" ? "is-online" : "is-unknown";
      const cls = `spatial-label-btn is-role-${role.key}${anom > 0 ? " is-err" : ""}${isPending ? " is-pending" : ""}${!matches && anyFilter ? " is-dimmed" : ""}`;
      const roleAria = badgeRole ? `，职责：${badgeRole.label}` : hasPendingRole ? "，职责待核实" : "";
      const displayName = resolveDeviceDisplayName(dev);
      const labelTitle = displayName !== dev.name ? `${displayName}（${dev.name}）` : dev.name;
      const osConf = dev.os?.confidence;
      const hasVerifiedOs = osConf === "confirmed" || osConf === "manual";
      const osIconMeta = hasVerifiedOs ? getLocalOsIcon(dev.os?.id, osConf) : null;
      const svcSummary = summarizeDeviceServices(dev);
      const isHostOrGateway = Boolean(
        badgeRole
        || role.key === "server"
        || role.key === "nas"
        || role.key === "router"
        || role.key === "gateway"
        || dev.group === "服务主机"
        || dev.group === "网络核心"
        || svcSummary.coreCount > 0,
      );
      const coreSvcCount = isHostOrGateway && svcSummary.coreCount > 0 ? svcSummary.coreCount : 0;
      const ariaLabel = `${displayName}（${role.label}${roleAria}，${st.label}${isPending ? "，待确认" : ""}${coreSvcCount > 0 ? `，${coreSvcCount} 个核心服务` : ""}${anom > 0 ? `，异常 ${anom}` : ""}）`;
      const showRoleTag = Boolean(badgeRole && !displayName.includes(badgeRole.label));
      const sig = `${displayName}|${role.key}|${markTone}|${markKind}|${anom}|${isPending ? 1 : 0}|${badgeRole?.role || ""}|${hasPendingRole ? 1 : 0}|${showRoleTag ? 1 : 0}|${osIconMeta?.src || ""}|${coreSvcCount}`;

      let btn = this.labelButtons.get(dev.id);
      if (!btn) {
        btn = el("button", {
          type: "button",
          class: cls,
          dataset: { deviceId: dev.id },
          title: labelTitle,
          "aria-label": ariaLabel,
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
        });
        // Start hidden so an unprojected button never pins to canvas top-left (0, 0)
        btn.style.display = "none";
        btn.style.opacity = "0";
        btn.style.pointerEvents = "none";
        this.labelsLayer.append(btn);
        this.labelButtons.set(dev.id, btn);
      } else {
        btn.className = cls;
        btn.setAttribute("aria-label", ariaLabel);
        btn.setAttribute("title", labelTitle);
      }

      if (this.labelSignatures.get(dev.id) !== sig) {
        clear(btn);
        btn.append(
          el("i", { class: `state-mark ${markTone} ${markKind}`, "aria-hidden": "true" }),
          osIconMeta
            ? el("img", {
                class: `spatial-label-os-icon${osIconMeta.mono ? " is-mono" : ""}`,
                src: osIconMeta.src,
                alt: "",
                "aria-hidden": "true",
                decoding: "async",
              })
            : createRoleGlyph(dev, 11),
          el("span", { class: "spatial-label-text", text: displayName }),
        );
        if (showRoleTag) {
          btn.append(el("span", {
            class: `spatial-role-tag is-${badgeRole.role}`,
            text: badgeRole.label,
          }));
        } else if (hasPendingRole) {
          btn.append(el("span", { class: "spatial-label-pending", text: "职责待核" }));
        }
        if (coreSvcCount > 0) {
          btn.append(el("span", {
            class: "spatial-label-svc-pill",
            text: `${coreSvcCount} 服务`,
          }));
        }
        if (isPending) btn.append(el("span", { class: "spatial-label-pending", text: "待确认" }));
        if (anom > 0) btn.append(el("span", { class: "spatial-label-err", text: String(anom) }));
        this.labelSignatures.set(dev.id, sig);
      }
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

    const isNarrow = w < 640;
    const padX = isNarrow ? 3 : 5;
    const padY = 3;
    const edgePad = isNarrow ? 10 : 16;
    const makeRect = (cx, by, bw, bh, px = 0, py = 0) => ({
      l: cx - bw / 2 - px,
      r: cx + bw / 2 + px,
      t: by - bh - py,
      b: by + py,
    });
    const rectIntersects = (a, b) => !(a.r <= b.l || a.l >= b.r || a.b <= b.t || a.t >= b.b);
    const overlapArea = (a, b) => {
      const ix = Math.max(0, Math.min(a.r, b.r) - Math.max(a.l, b.l));
      const iy = Math.max(0, Math.min(a.b, b.b) - Math.max(a.t, b.t));
      return ix * iy;
    };
    const hitsAny = (rect, list) => list.some((p) => rectIntersects(rect, p));

    // Read-only HUD exclusion boxes so projected labels never collide with viewport overlays
    const hudRects = [];
    const mountRect = this.mountEl.getBoundingClientRect();
    const hudScope = this.mountEl.parentElement || this.mountEl;
    const hudNodes = hudScope.querySelectorAll(
      ".spatial-disclaimer, .spatial-derived-note, .spatial-progress, .spatial-filter-banner, .spatial-svg-zoom, .spatial-legend, .spatial-label-stats",
    );
    for (const node of hudNodes) {
      if (node.hidden) continue;
      const cs = window.getComputedStyle(node);
      if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity || "1") <= 0.05) continue;
      const nr = node.getBoundingClientRect();
      if (nr.width <= 0 || nr.height <= 0) continue;
      hudRects.push({
        l: nr.left - mountRect.left - 3,
        r: nr.right - mountRect.left + 3,
        t: nr.top - mountRect.top - 3,
        b: nr.bottom - mountRect.top + 3,
      });
    }

    const buildOffsets = (maxDx, maxDy, stepX, stepY, biasDown = 1.15) => {
      const out = [];
      for (let dy = -maxDy; dy <= maxDy; dy += stepY) {
        for (let dx = -maxDx; dx <= maxDx; dx += stepX) {
          const cost = dx * dx * 1.15 + dy * dy * (dy > 0 ? biasDown : 1.0);
          out.push({ dx, dy, cost });
        }
      }
      out.sort((a, b) => a.cost - b.cost);
      return out;
    };

    const placedTargets = [];
    const placedDevices = [];
    const placedHard = [...hudRects];

    // 1) Reserve evidence target beacons FIRST (DNS 53 / DNS 1053, etc.) with minimal displacement
    const targetItems = [];
    for (const tl of this.targetLabelEls || []) {
      const s = toScreen(tl.worldPos);
      if (!s) {
        tl.el.style.display = "none";
        tl.el.style.opacity = "0";
        continue;
      }
      tl.el.style.display = "";
      const bw = tl.el.offsetWidth || 68;
      const bh = tl.el.offsetHeight || 22;
      targetItems.push({ tl, s, bw, bh });
    }
    targetItems.sort((a, b) => a.s.y - b.s.y || a.s.x - b.s.x);
    const tgtIdealYs = targetItems.map((it) => Math.max(it.bh + 10, Math.min(h - 10, it.s.y)));
    const tgtOffsets = buildOffsets(isNarrow ? 84 : 96, isNarrow ? 64 : 72, 14, 10, 1.05);

    for (let i = 0; i < targetItems.length; i++) {
      const it = targetItems[i];
      const baseX = Math.max(it.bw / 2 + edgePad, Math.min(w - it.bw / 2 - edgePad, it.s.x));
      let baseY = tgtIdealYs[i];
      const prev = i > 0 ? targetItems[i - 1] : null;
      const next = i < targetItems.length - 1 ? targetItems[i + 1] : null;
      // Split displacement evenly when two evidence targets stack tightly (e.g. DNS 53 & DNS 1053)
      if (next && Math.abs(next.s.x - it.s.x) < (it.bw + next.bw) * 0.65) {
        const gap = tgtIdealYs[i + 1] - baseY;
        const need = next.bh + 5;
        if (gap < need) baseY -= (need - gap) / 2;
      } else if (prev && Math.abs(prev.s.x - it.s.x) < (it.bw + prev.bw) * 0.65) {
        const gap = baseY - tgtIdealYs[i - 1];
        const need = it.bh + 5;
        if (gap < need) baseY += (need - gap) / 2;
      }
      baseY = Math.max(it.bh + 10, Math.min(h - 10, baseY));

      let chosen = null;
      for (const off of tgtOffsets) {
        const cx = Math.max(it.bw / 2 + edgePad, Math.min(w - it.bw / 2 - edgePad, baseX + off.dx));
        const by = Math.max(it.bh + 10, Math.min(h - 10, baseY + off.dy));
        const rect = makeRect(cx, by, it.bw, it.bh, 2, 2);
        if (!hitsAny(rect, placedHard)) {
          chosen = { cx, by, rect };
          break;
        }
      }
      if (!chosen) {
        let bestScore = Infinity;
        for (const off of tgtOffsets) {
          const cx = Math.max(it.bw / 2 + edgePad, Math.min(w - it.bw / 2 - edgePad, baseX + off.dx));
          const by = Math.max(it.bh + 10, Math.min(h - 10, baseY + off.dy));
          const rect = makeRect(cx, by, it.bw, it.bh, 2, 2);
          let score = off.cost * 0.01;
          for (const p of placedTargets) score += overlapArea(rect, p) * 100;
          for (const p of hudRects) score += overlapArea(rect, p) * 50;
          if (score < bestScore) {
            bestScore = score;
            chosen = { cx, by, rect };
          }
        }
      }
      placedTargets.push(chosen.rect);
      placedHard.push(chosen.rect);
      it.tl.el.style.opacity = "1";
      it.tl.el.style.transform = `translate(${Math.round(chosen.cx)}px, ${Math.round(chosen.by)}px) translate(-50%, -100%)`;
    }

    // 2) Precompute zone anchors as soft obstacles so devices avoid covering 网络中心 etc.
    const zoneItems = [];
    const zoneSoftRects = [];
    for (const zl of this.zoneLabelEls || []) {
      const s = toScreen(zl.worldPos);
      if (!s || s.x < 16 || s.x > w - 16 || s.y < 32 || s.y > h - 18) {
        zoneItems.push({ zl, s: null });
        continue;
      }
      const zw = zl.el.offsetWidth || 42;
      const zh = zl.el.offsetHeight || 16;
      const rect = {
        l: s.x - zw / 2 - 2,
        r: s.x + zw / 2 + 2,
        t: s.y - zh / 2 - 2,
        b: s.y + zh / 2 + 2,
      };
      zoneItems.push({ zl, s, zw, zh, rect });
      if (!hitsAny(rect, placedHard)) {
        zoneSoftRects.push(rect);
      }
    }

    // 3) Sort device labels by priority: selected/hovered/searched/anomalous/pending -> router/mint -> other core -> rest
    const entries = [];
    const devicesById = new Map((this.overview?.devices || []).map((d) => [d.id, d]));
    for (const [devId, btn] of this.labelButtons.entries()) {
      const grp = this.deviceGroups.get(devId);
      if (!grp || !grp.visible) {
        btn.style.display = "none";
        btn.style.opacity = "0";
        btn.style.pointerEvents = "none";
        continue;
      }
      let world;
      // On desktop front views, place switch label below its chassis so it never covers mint's keyboard directly behind it
      const mintGrp = devId === "switch" ? this.deviceGroups.get("mint") : null;
      if (
        !isNarrow
        && mintGrp
        && this.camera.position.z > grp.position.z + 0.5
        && Math.abs(mintGrp.position.x - grp.position.x) < 0.75
        && mintGrp.position.z < grp.position.z - 0.5
      ) {
        world = new THREE.Vector3(grp.position.x, grp.position.y + 0.02, grp.position.z + 0.72);
      } else if (grp.userData.labelSide === "bottom") {
        // Place front-row device labels cleanly BELOW chassis so models remain uncovered!
        world = new THREE.Vector3(grp.position.x, Math.max(-0.08, grp.position.y - 0.02), grp.position.z + 0.62);
      } else {
        world = new THREE.Vector3(grp.position.x, grp.position.y + (grp.userData.labelY || 0.7), grp.position.z);
      }
      const s = toScreen(world);
      const isSel = devId === this.selectedDeviceId;
      const isHover = devId === this.hoveredDeviceId;
      const isHi = this.highlightedDeviceIds.has(devId);
      const anom = grp.userData.anom || 0;
      const isPending = btn.classList.contains("is-pending");
      const isDim = btn.classList.contains("is-dimmed");
      const devObj = devicesById.get(devId);
      const explicitCore = devObj ? getExplicitPrimaryRoles(devObj).confirmed.some((r) => ["main_router", "proxy_node", "ap", "switch"].includes(r.role)) : false;
      const isPrimaryCore = explicitCore || devId === "mint" || devId === "router" || devId === "be3600";
      const isKnownTerminal = !isPending && devObj && !String(devObj.kind || "").includes("未知") && devObj.model !== "unknown";
      // Verified core & known terminals ALWAYS rank ahead of bulk pending unknown devices
      const prio = isSel ? 0 : isHover ? 1 : isHi ? 2 : anom > 0 ? 3 : isDim ? 9 : isPrimaryCore ? 4 : isKnownTerminal ? 5 : isPending ? 6 : 7;
      entries.push({ devId, btn, s, prio, isSel, isHover, isHi, anom, isDim, preferBottom: grp.userData.labelSide === "bottom" });
    }
    entries.sort((a, b) => a.prio - b.prio);

    const isHighDensity = entries.length > 16;
    const normalOffsets = buildOffsets(isNarrow ? 34 : 52, isNarrow ? 28 : 38, isNarrow ? 10 : 12, isNarrow ? 6 : 8);
    const coreOffsets = buildOffsets(isNarrow ? 76 : 92, isNarrow ? 56 : 64, isNarrow ? 10 : 12, isNarrow ? 6 : 8);
    const mustShowOffsets = buildOffsets(isNarrow ? 132 : 148, isNarrow ? 104 : 112, 12, 10);
    let visibleCount = 0;

    for (const item of entries) {
      item.btn.classList.toggle("is-selected", item.isSel || (this.filterActive && item.isHi));
      if (!item.s || item.s.x < 8 || item.s.x > w - 8 || item.s.y < 14 || item.s.y > h - 8) {
        item.btn.style.display = "none";
        item.btn.style.opacity = "0";
        item.btn.style.pointerEvents = "none";
        continue;
      }
      item.btn.style.display = "";
      const bw = item.btn.offsetWidth || 72;
      const bh = item.btn.offsetHeight || 22;
      const clampedX = Math.max(bw / 2 + edgePad, Math.min(w - bw / 2 - edgePad, item.s.x));
      // When <= 12 devices, ensure EVERY device label stays visible; in high-density stress tests (31+),
      // force-show only selected/hover/hit/anomaly/primary-core so unknown pills never stack into bricks.
      const mustShow = (item.prio <= 4 || (!isHighDensity && item.prio <= 6)) && !item.isDim;
      const isCore = item.prio <= 5 && !item.isDim;
      const searchOffsets = mustShow ? mustShowOffsets : isCore ? coreOffsets : normalOffsets;
      const minY = bh + 10;
      const maxY = h - 14;
      let chosen = null;

      // Pass A: clear of HUDs, targets, higher-priority devices, AND zone labels
      for (const off of searchOffsets) {
        const cx = Math.max(bw / 2 + edgePad, Math.min(w - bw / 2 - edgePad, clampedX + off.dx));
        const by = Math.max(minY, Math.min(maxY, item.s.y + off.dy));
        const rect = makeRect(cx, by, bw, bh, padX, padY);
        if (!hitsAny(rect, placedHard) && !hitsAny(rect, zoneSoftRects)) {
          chosen = { cx, by, rect };
          break;
        }
      }

      // Pass B: high-priority devices may cross a zone anchor if no zone-free slot fits; zone label will yield in step 4
      if (!chosen && isCore) {
        for (const off of searchOffsets) {
          const cx = Math.max(bw / 2 + edgePad, Math.min(w - bw / 2 - edgePad, clampedX + off.dx));
          const by = Math.max(minY, Math.min(maxY, item.s.y + off.dy));
          const rect = makeRect(cx, by, bw, bh, padX, padY);
          if (!hitsAny(rect, placedHard)) {
            chosen = { cx, by, rect };
            break;
          }
        }
      }

      // Pass C: must-show fallback ONLY for critical items (sel/anom/core) or small scenes (<=12),
      // keeping high-density 31-device views completely free of unreadable overlapping brick stacks!
      if (!chosen && (item.prio <= 3 || (!isHighDensity && mustShow))) {
        let bestScore = Infinity;
        for (const off of mustShowOffsets) {
          const cx = Math.max(bw / 2 + edgePad, Math.min(w - bw / 2 - edgePad, clampedX + off.dx));
          const by = Math.max(minY, Math.min(maxY, item.s.y + off.dy));
          const rect = makeRect(cx, by, bw, bh, padX, padY);
          let score = off.cost * 0.01;
          for (const p of placedTargets) score += overlapArea(rect, p) * 100;
          for (const p of hudRects) score += overlapArea(rect, p) * 50;
          for (const p of placedDevices) score += overlapArea(rect, p) * 12;
          for (const p of zoneSoftRects) score += overlapArea(rect, p) * 2;
          if (score < bestScore) {
            bestScore = score;
            chosen = { cx, by, rect };
          }
        }
      }

      if (!chosen) {
        item.btn.style.display = "none";
        item.btn.style.opacity = "0";
        item.btn.style.pointerEvents = "none";
        continue;
      }
      placedDevices.push(chosen.rect);
      placedHard.push(chosen.rect);
      visibleCount += 1;
      item.btn.style.display = "";
      item.btn.style.opacity = item.isDim ? "0.24" : "1";
      item.btn.style.pointerEvents = "auto";
      item.btn.style.transform = `translate(${Math.round(chosen.cx)}px, ${Math.round(chosen.by)}px) translate(-50%, -100%)`;
    }

    // 4) Finalize zone labels cleanly against HUDs, targets, device pills, and other zone labels
    const zoneOffsets = buildOffsets(isNarrow ? 30 : 36, isNarrow ? 26 : 28, 10, 8, 1.0);
    const placedZones = [];
    for (const zi of zoneItems) {
      if (!zi.s) {
        zi.zl.el.style.display = "none";
        zi.zl.el.style.opacity = "0";
        continue;
      }
      zi.zl.el.style.display = "";
      let chosen = null;
      for (const off of zoneOffsets) {
        const cx = Math.max(zi.zw / 2 + edgePad, Math.min(w - zi.zw / 2 - edgePad, zi.s.x + off.dx));
        const cy = Math.max(zi.zh / 2 + 8, Math.min(h - zi.zh / 2 - 8, zi.s.y + off.dy));
        const rect = {
          l: cx - zi.zw / 2 - 2,
          r: cx + zi.zw / 2 + 2,
          t: cy - zi.zh / 2 - 2,
          b: cy + zi.zh / 2 + 2,
        };
        if (!hitsAny(rect, placedHard) && !hitsAny(rect, placedZones)) {
          chosen = { cx, cy, rect };
          break;
        }
      }
      if (!chosen) {
        zi.zl.el.style.display = "none";
        zi.zl.el.style.opacity = "0";
        continue;
      }
      placedZones.push(chosen.rect);
      zi.zl.el.style.display = "";
      zi.zl.el.style.opacity = "0.92";
      zi.zl.el.style.transform = `translate(${Math.round(chosen.cx)}px, ${Math.round(chosen.cy)}px) translate(-50%, -50%)`;
    }

    // 5) Project compact floating live link-label pills cleanly above arcs.
    // Declutter default overview: always show overlay & route pills; reveal proxy pill on hover/selection or proxy layer.
    const placedLinkLabels = [];
    for (const ll of this.linkLabelEls || []) {
      const endpointActive = Boolean(
        (this.hoveredDeviceId && (ll.fromId === this.hoveredDeviceId || ll.toId === this.hoveredDeviceId))
        || (this.selectedDeviceId && (ll.fromId === this.selectedDeviceId || ll.toId === this.selectedDeviceId)),
      );
      const allowPill = ll.kind === "overlay"
        || ll.kind === "route"
        || this.layer === "proxy"
        || (ll.kind === "proxy" && endpointActive)
        || endpointActive;
      if (!allowPill) {
        ll.el.style.display = "none";
        ll.el.style.opacity = "0";
        continue;
      }
      const s = toScreen(ll.worldPos);
      if (!s || s.x < 24 || s.x > w - 24 || s.y < 24 || s.y > h - 24) {
        ll.el.style.display = "none";
        ll.el.style.opacity = "0";
        continue;
      }
      ll.el.style.display = "";
      const lw = ll.el.offsetWidth || 64;
      const lh = ll.el.offsetHeight || 18;
      const cx = Math.max(lw / 2 + edgePad, Math.min(w - lw / 2 - edgePad, s.x));
      const cy = Math.max(lh / 2 + 10, Math.min(h - lh / 2 - 12, s.y));
      const rect = { l: cx - lw / 2 - 2, r: cx + lw / 2 + 2, t: cy - lh / 2 - 2, b: cy + lh / 2 + 2 };
      if (hitsAny(rect, placedHard) || hitsAny(rect, placedLinkLabels)) {
        const ny = Math.max(lh / 2 + 10, cy - 18);
        const nRect = { l: rect.l, r: rect.r, t: ny - lh / 2 - 2, b: ny + lh / 2 + 2 };
        if (hitsAny(nRect, placedHard) || hitsAny(nRect, placedLinkLabels)) {
          ll.el.style.display = "none";
          ll.el.style.opacity = "0";
          continue;
        }
        placedLinkLabels.push(nRect);
        ll.el.style.display = "";
        ll.el.style.opacity = "0.95";
        ll.el.style.transform = `translate(${Math.round(cx)}px, ${Math.round(ny)}px) translate(-50%, -50%)`;
      } else {
        placedLinkLabels.push(rect);
        ll.el.style.display = "";
        ll.el.style.opacity = "0.95";
        ll.el.style.transform = `translate(${Math.round(cx)}px, ${Math.round(cy)}px) translate(-50%, -50%)`;
      }
    }

    const totalCount = this.labelButtons.size;
    if (this._lastLabelStats.visible !== visibleCount || this._lastLabelStats.total !== totalCount) {
      this._lastLabelStats = { visible: visibleCount, total: totalCount };
      if (this.callbacks.onLabelStats) {
        this.callbacks.onLabelStats(this._lastLabelStats);
        // Re-project once on the next frame so labels clear newly visible/resized stats badge
        this.needsRender = true;
      }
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
      const ud = linkHits[0].object.userData || {};
      if (ud.networkPath && this.callbacks.onSelectNetworkPath) {
        this.callbacks.onSelectNetworkPath(ud.networkPath, { segmentIndex: Number.isInteger(ud.segmentIndex) ? ud.segmentIndex : null });
        return;
      }
      if (ud.pathId && this.callbacks.onSelectPath) {
        this.callbacks.onSelectPath(ud.pathId);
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
    this.progressEl.textContent = "无 WebGL 环境 · 已切换为抽象平面概念图";

    const visibleOverview = this.overview
      ? { ...this.overview, devices: this._getVisibleDevices(this.overview) }
      : this.overview;
    const node = buildConceptFallbackSvg({
      overview: visibleOverview,
      posMap: this.posMap,
      zones: ZONES,
      layer: this.layer,
      theme: this.theme,
      selectedDeviceId: this.selectedDeviceId,
      selectedPathId: this.selectedPathId,
      selectedNetworkPath: this.selectedNetworkPath,
      filterActive: this.filterActive,
      highlightedDeviceIds: this.highlightedDeviceIds,
      presenceFilter: this.presenceFilter,
      roomFilter: this.roomFilter,
      callbacks: this.callbacks,
      showRemote: this.layoutInfo?.showRemote ?? true,
      overflowBounds: this.layoutInfo?.overflowBounds ?? null,
      helpers: {
        getVisibleLinksAndPaths,
        getVisibleNetworkPaths,
        computeTargetAnchors,
        buildPathAnchorSegments,
        edgeCssColor,
        resolveZoneDisplayLabel: (zk) => this._resolveZoneDisplayLabel(zk),
        isDeviceVisuallyActive: (d) => this._isDeviceVisuallyActive(d),
        deviceAnomalyCount,
        deviceRoleInfo,
        getExplicitPrimaryRoles,
        discoveryPresenceMeta,
        isOverviewStale,
        getModelPngPath,
      },
    });
    this.svgWrap.style.background = this.theme === "dark" ? "#111d2c" : "#c4d6de";
    this.svgWrap.append(node);
    if (this.svgZoom !== 1 && node.tagName && node.tagName.toLowerCase() === "svg") {
      node.style.transform = `scale(${this.svgZoom})`;
      node.style.transformOrigin = "center center";
    }
  }

  resize() {
    if (this.mode !== "webgl" || !this.renderer || !this.camera) return;
    const w = this.mountEl.clientWidth;
    const h = this.mountEl.clientHeight;
    if (!w || !h) return;
    const nextAspect = w / Math.max(h, 1);
    const nextBreakpoint = w < 640 ? "mobile" : "desktop";
    this.camera.aspect = nextAspect;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
    if (this.overview) {
      if (!this.cameraInitialized) {
        this.resetCamera();
      } else {
        const isDefaultFraming = !this._cameraUserMoved
          && !this.selectedDeviceId
          && !this.selectedPathId
          && !this.selectedNetworkPath;
        const aspectChanged = this._lastFitAspect > 0
          && (
            (this._lastFitAspect < 1) !== (nextAspect < 1)
            || Math.abs(nextAspect - this._lastFitAspect) / this._lastFitAspect >= 0.12
          );
        const bpChanged = Boolean(this._lastFitBreakpoint && nextBreakpoint !== this._lastFitBreakpoint);
        if (isDefaultFraming && (bpChanged || aspectChanged)) {
          this.resetCamera();
        }
      }
    }
    this.needsRender = true;
  }

  _startLoop() {
    this._lastPulseTime = performance.now();
    const tick = (now) => {
      if (this.destroyed) return;
      this.rafId = window.requestAnimationFrame(tick);
      if (this.controls) {
        const changed = this.controls.update();
        if (changed) this.needsRender = true;
      }

      const dt = Math.min(0.1, Math.max(0, (now - this._lastPulseTime) / 1000));
      this._lastPulseTime = now;
      let pulseMoved = false;
      if (
        !this._prefersReducedMotion
        && typeof document !== "undefined"
        && !document.hidden
        && this.flowPulses.length > 0
      ) {
        for (const p of this.flowPulses) {
          p.phase = (p.phase + p.speed * dt) % 1;
          p.mesh.position.copy(p.curve.getPoint(p.phase));
        }
        pulseMoved = true;
      }

      if ((this.needsRender || pulseMoved) && this.renderer && this.scene && this.camera) {
        this.renderer.render(this.scene, this.camera);
        if (this.needsRender) {
          this._syncOrbitAttrs();
          this._updateProjectedLabels();
          this.needsRender = false;
        }
      }
    };
    this.rafId = window.requestAnimationFrame(tick);
  }

  clearScene() {
    this.overview = null;
    this.selectedDeviceId = null;
    this.selectedPathId = null;
    this.selectedNetworkPath = null;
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
    this.labelSignatures.clear();
    this.targetMarkers = [];
    this.zoneLabelEls = [];
    this.targetLabelEls = [];
    this.linkLabelEls = [];
    this.linkLabelMarkers = [];
    this.flowPulses = [];
    this.filterActive = false;
    this.roomFilter = "all";
    this.presenceFilter = "all";
    this.cameraInitialized = false;
    this._cameraUserMoved = false;
    this._programmaticCamera = false;
    this._lastFitAspect = 0;
    this._lastFitBreakpoint = "";
    this.modelProgress = { done: 0, total: 0, usingGlb: false };
    this._lastLabelStats = { visible: 0, total: 0 };
    if (this.labelsLayer) clear(this.labelsLayer);
    if (this.svgWrap) clear(this.svgWrap);
    if (this.progressEl) {
      this.progressEl.hidden = true;
      this.progressEl.textContent = "";
    }
    if (this.derivedNoteEl) {
      this.derivedNoteEl.hidden = true;
      this.derivedNoteEl.textContent = "";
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
    if (this._pulseGeo) { this._pulseGeo.dispose(); this._pulseGeo = null; }
    if (this._pulseHaloGeo) { this._pulseHaloGeo.dispose(); this._pulseHaloGeo = null; }
    if (this.archGroup) disposeConceptGroup(this.archGroup);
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
