import { el, svgEl, clear } from "./dom.js";
import { getLocalOsIcon } from "./assets.js";
import { resolveZoneKey } from "./catalog.js";
import { resolveModelKey } from "./models.js";
import { createFlowUiIconEl } from "./flow-ui-icons.js";
import {
  deviceRoleInfo,
  deviceStateInfo,
  deviceAnomalyCount,
  isDevicePendingDiscovery,
  isDeviceRecentlyDeparted,
  isDeviceTrulyOnline,
  matchesRoomFilterKey,
  resolveDeviceDisplayName,
  summarizeDeviceServices,
  getExplicitPrimaryRoles,
} from "./format.js";
import { isHiddenOfflineUnknown } from "./command-panel.js";

// Logical studio canvas size (aspect 2:1 balanced wide view)
export const ISO_STAGE_WIDTH = 1440;
export const ISO_STAGE_HEIGHT = 760;

// Exact palette matching legend & network semantics
export const ISO_LINK_COLORS = Object.freeze({
  overlay: "#0d9488", // EasyTier P2P / overlay
  proxy: "#7c3aed",   // Mihomo proxy / DNS
  route: "#2563eb",   // Default exit / route
  access: "#64748b",  // LAN access
  manual: "#7c3aed",  // Manual declared link
  failed: "#dc2626",  // Fault / anomaly
});

// Bounded cache of failed studio asset URLs so re-renders never spam 404s
const failedAssetUrls = new Set();
const MAX_FAILED_CACHE = 256;

function markAssetFailed(url) {
  if (!url || failedAssetUrls.has(url)) return;
  if (failedAssetUrls.size >= MAX_FAILED_CACHE) {
    const first = failedAssetUrls.values().next().value;
    if (first !== undefined) failedAssetUrls.delete(first);
  }
  failedAssetUrls.add(url);
}

/**
 * Pure helper: resolve primary Google Flow studio render path with automatic fallback
 * to existing Blender model render PNG.
 */
export function resolveStudioAssetPaths(device) {
  const key = resolveModelKey(device);
  const safeKey = key && /^[a-z0-9-]+$/i.test(key) ? key : "unknown";
  return {
    key: safeKey,
    studioUrl: `assets/studio/${safeKey}.png`,
    fallbackUrl: `assets/models/${safeKey}.png`,
  };
}

function getRoleKeySet(device) {
  const info = getExplicitPrimaryRoles(device);
  const set = new Set();
  for (const item of info?.confirmed || []) {
    if (item?.role) set.add(item.role);
  }
  return set;
}

/**
 * Pure helper: classify a device into one of the 3 architectural columns:
 * - "remote":  EasyTier remote nodes / relays / projected peers
 * - "core":    Main router, secondary proxy gateway, switches, APs
 * - "lan":     Workstations, desktops, laptops, phones, tablets, NAS, IoT
 */
export function classifyIsoColumn(device, overview = null) {
  if (!device || typeof device !== "object") return "lan";
  const roles = getRoleKeySet(device, overview);
  const id = String(device.id || "").toLowerCase();
  const kind = String(device.kind || "").toLowerCase();
  const name = String(device.name || "").toLowerCase();
  const group = String(device.group || "");

  if (
    device.isProjected
    || device.easytierPeer
    || group === "远程节点"
    || device?.placement?.zone === "remote"
    || kind.includes("中转")
    || id.includes("relay")
    || name.includes("relay")
    || id.includes("k70")
    || name.includes("k70")
  ) {
    return "remote";
  }

  if (
    roles.has("main_router")
    || roles.has("proxy_node")
    || roles.has("dns_server")
    || group === "核心网络"
    || group === "网络设备"
    || kind.includes("路由")
    || kind.includes("网关")
    || kind.includes("交换机")
    || kind.includes("接入点")
    || id === "router"
    || id === "mint"
    || (name.includes("主路由") && !name.includes("分支"))
    || (id.includes("router") && !id.includes("sub"))
  ) {
    return "core";
  }

  return "lan";
}

function getCoreRoleBadge(device, overview) {
  const roles = getRoleKeySet(device, overview);
  const id = String(device.id || "").toLowerCase();
  const kind = String(device.kind || "").toLowerCase();
  const name = String(device.name || "").toLowerCase();
  if (roles.has("main_router") || id === "router" || kind.includes("主路由") || name.includes("主路由")) {
    return { label: "主路由", tone: "is-route" };
  }
  if (roles.has("proxy_node") || roles.has("dns_server") || id === "mint" || kind.includes("旁路由") || kind.includes("网关")) {
    return { label: "旁路网关", tone: "is-proxy" };
  }
  if (kind.includes("中转") || id.includes("relay") || name.includes("relay")) {
    return { label: "中转节点", tone: "is-overlay" };
  }
  if (device.easytierPeer || device.isProjected || device.group === "远程节点") {
    return { label: "P2P 远端", tone: "is-overlay" };
  }
  if (kind.includes("交换机")) return { label: "交换机", tone: "is-access" };
  if (kind.includes("接入点")) return { label: "AP", tone: "is-access" };
  const svc = summarizeDeviceServices(device);
  if (svc.coreCount > 0) {
    return { label: `${svc.coreCount} 服务`, tone: "is-service" };
  }
  return null;
}

function isPrimaryLanHero(device) {
  const id = String(device?.id || "").toLowerCase();
  const name = String(device?.name || "").toLowerCase();
  const model = String(device?.model || "").toLowerCase();
  const hay = `${id} ${name} ${model}`;
  if (hay.includes("mac mini") || hay.includes("macmini")) return 0;
  if (hay.includes("天选") || hay.includes("tianxuan")) return 1;
  if (hay.includes("macbook")) return 2;
  if (hay.includes("focus") || hay.includes("台式")) return 3;
  if (hay.includes("nas") || hay.includes("qnap")) return 4;
  return 10;
}

function sortCoreDevices(list, overview) {
  return [...list].sort((a, b) => {
    const ra = getRoleKeySet(a, overview);
    const rb = getRoleKeySet(b, overview);
    const score = (d, r) => {
      const id = String(d.id || "").toLowerCase();
      const k = String(d.kind || "").toLowerCase();
      if (r.has("main_router") || id === "router" || k.includes("主路由")) return 0;
      if (r.has("proxy_node") || id === "mint" || k.includes("旁路由") || k.includes("网关")) return 1;
      if (k.includes("交换机")) return 2;
      if (k.includes("接入点")) return 3;
      return 4;
    };
    const diff = score(a, ra) - score(b, rb);
    return diff !== 0 ? diff : String(a.id).localeCompare(String(b.id));
  });
}

function sortRemoteDevices(list) {
  return [...list].sort((a, b) => {
    const isRelay = (d) => {
      const id = String(d.id || "").toLowerCase();
      const k = String(d.kind || "").toLowerCase();
      return k.includes("中转") || id.includes("relay") ? 1 : 0;
    };
    const diff = isRelay(a) - isRelay(b);
    return diff !== 0 ? diff : String(a.id).localeCompare(String(b.id));
  });
}

function sortLanDevices(list) {
  return [...list].sort((a, b) => {
    const diff = isPrimaryLanHero(a) - isPrimaryLanHero(b);
    if (diff !== 0) return diff;
    return String(resolveDeviceDisplayName(a)).localeCompare(String(resolveDeviceDisplayName(b)), "zh-CN");
  });
}

/**
 * Pure helper: compute deterministic, zero-overlap 3-column architectural positions
 * for all active studio nodes plus the collapsible unconfirmed corner list.
 */
export function computeIsoCanvasLayout(devices, overview = null, { includePendingOnStage = false } = {}) {
  const input = Array.isArray(devices) ? devices.filter((d) => d && d.id) : [];
  const pendingCorner = [];
  const stageDevices = [];

  for (const d of input) {
    const isPending = isDevicePendingDiscovery(d);
    if (isPending && !includePendingOnStage && overview?.mode === "live") {
      pendingCorner.push(d);
    } else {
      stageDevices.push(d);
    }
  }

  const buckets = { remote: [], core: [], lan: [] };
  for (const d of stageDevices) {
    buckets[classifyIsoColumn(d, overview)].push(d);
  }

  buckets.remote = sortRemoteDevices(buckets.remote);
  buckets.core = sortCoreDevices(buckets.core, overview);
  buckets.lan = sortLanDevices(buckets.lan);

  const positions = new Map();
  // Reserve generous top padding inside every .iso-zone-pad so tall studio renders
  // (e.g. galaxy-s24-ultra) never poke into the zone header text.
  const zoneTopPad = 76;
  const zoneBottomPad = 34;
  const centerY = 401;

  // Column 1: Remote nodes (left side)
  const remoteZone = { key: "remote", label: "远端节点", sublabel: "EasyTier P2P · 中继", x: 70, y: 92, w: 290, h: 576 };
  if (buckets.remote.length > 0) {
    const count = buckets.remote.length;
    const usableTop = remoteZone.y + zoneTopPad;
    const usableBottom = remoteZone.y + remoteZone.h - zoneBottomPad;
    const usableSpan = usableBottom - usableTop;
    const size = count <= 2 ? "lg" : "md";
    const cardHalfH = size === "lg" ? 84 : 74;
    const maxCenterSpan = Math.max(0, usableSpan - cardHalfH * 2);
    const gap = count === 1 ? 0 : Math.min(206, Math.max(152, maxCenterSpan / (count - 1)));
    const startY = centerY - ((count - 1) * gap) / 2;
    const clampedStartY = Math.max(startY, usableTop + cardHalfH);
    buckets.remote.forEach((d, idx) => {
      positions.set(d.id, {
        x: remoteZone.x + remoteZone.w / 2,
        y: clampedStartY + idx * gap,
        column: "remote",
        size,
      });
    });
  }

  // Column 2: Core Network & Proxy Gateway (center — router & mint side-by-side with generous breathing room)
  const coreZone = { key: "core", label: "核心网络与旁路网关", sublabel: "主路由 · 代理出口 · DNS", x: 420, y: 122, w: 500, h: 516 };
  if (buckets.core.length === 1) {
    positions.set(buckets.core[0].id, {
      x: coreZone.x + coreZone.w / 2,
      y: centerY,
      column: "core",
      size: "xl",
    });
  } else if (buckets.core.length === 2) {
    // Primary router on left, mint gateway on right with generous 240px spacing
    positions.set(buckets.core[0].id, {
      x: coreZone.x + 132,
      y: centerY,
      column: "core",
      size: "xl",
    });
    positions.set(buckets.core[1].id, {
      x: coreZone.x + coreZone.w - 132,
      y: centerY,
      column: "core",
      size: "xl",
    });
  } else if (buckets.core.length > 2) {
    // First 2 heroes side-by-side on top row, extras cleanly centered underneath
    const topY = Math.max(centerY - 92, coreZone.y + zoneTopPad + 84);
    positions.set(buckets.core[0].id, { x: coreZone.x + 132, y: topY, column: "core", size: "lg" });
    positions.set(buckets.core[1].id, { x: coreZone.x + coreZone.w - 132, y: topY, column: "core", size: "lg" });
    const extras = buckets.core.slice(2);
    const cols = Math.min(extras.length, 3);
    const cellW = Math.min(180, (coreZone.w - 60) / cols);
    extras.forEach((d, idx) => {
      const r = Math.floor(idx / cols);
      const c = idx % cols;
      const rowItems = Math.min(cols, extras.length - r * cols);
      const rowW = (rowItems - 1) * cellW;
      positions.set(d.id, {
        x: coreZone.x + coreZone.w / 2 - rowW / 2 + c * cellW,
        y: topY + 196 + r * 140,
        column: "core",
        size: "md",
      });
    });
  }

  // Column 3: LAN Hero Devices (right/front side)
  const lanZone = { key: "lan", label: "局域网主力设备", sublabel: "工作站 · 终端 · 存储", x: 980, y: 72, w: 396, h: 616 };
  if (buckets.lan.length > 0) {
    const count = buckets.lan.length;
    const usableTop = lanZone.y + zoneTopPad;
    const usableBottom = lanZone.y + lanZone.h - zoneBottomPad;
    const usableSpan = usableBottom - usableTop;
    if (count <= 3) {
      const cardHalfH = 84;
      const maxCenterSpan = Math.max(0, usableSpan - cardHalfH * 2);
      const gap = count === 1 ? 0 : Math.min(186, Math.max(152, maxCenterSpan / (count - 1)));
      const startY = Math.max(centerY - ((count - 1) * gap) / 2, usableTop + cardHalfH);
      buckets.lan.forEach((d, idx) => {
        // Subtle isometric stagger for depth while preserving zero overlap
        const staggerX = count >= 2 ? (idx % 2 === 0 ? -18 : 22) : 0;
        positions.set(d.id, {
          x: lanZone.x + lanZone.w / 2 + staggerX,
          y: startY + idx * gap,
          column: "lan",
          size: "lg",
        });
      });
    } else {
      const cols = count <= 6 ? 2 : 3;
      const rows = Math.ceil(count / cols);
      const xPad = cols === 2 ? 98 : 66;
      const usableW = lanZone.w - xPad * 2;
      const size = count <= 6 ? "md" : "sm";
      const cardHalfH = size === "md" ? 74 : 66;
      const maxCenterSpan = Math.max(0, usableSpan - cardHalfH * 2);
      const usableH = Math.min(maxCenterSpan, Math.max(220, (rows - 1) * 168));
      const stepX = cols > 1 ? usableW / (cols - 1) : 0;
      const stepY = rows > 1 ? usableH / (rows - 1) : 0;
      const startY = Math.max(centerY - usableH / 2, usableTop + cardHalfH);
      buckets.lan.forEach((d, idx) => {
        const r = Math.floor(idx / cols);
        const c = idx % cols;
        const rowItems = Math.min(cols, count - r * cols);
        const rowStartX = lanZone.x + lanZone.w / 2 - ((rowItems - 1) * stepX) / 2;
        positions.set(d.id, {
          x: rowStartX + c * stepX,
          y: startY + r * stepY,
          column: "lan",
          size,
        });
      });
    }
  }

  return {
    positions,
    zones: [remoteZone, coreZone, lanZone],
    buckets,
    pendingCorner,
    stageWidth: ISO_STAGE_WIDTH,
    stageHeight: ISO_STAGE_HEIGHT,
  };
}

/**
 * Pure helper: compute smooth cubic Bezier curve and exact midpoint pill coordinate.
 */
export function computeBezierEdge(from, to, { offsetIndex = 0, totalParallel = 1, verticalArc = 0 } = {}) {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const dist = Math.hypot(dx, dy) || 1;
  const nx = -dy / dist;
  const ny = dx / dist;
  const spread = totalParallel > 1 ? (offsetIndex - (totalParallel - 1) / 2) * 44 : 0;

  let c1x; let c1y; let c2x; let c2y;
  if (Math.abs(dx) >= Math.abs(dy) * 0.65) {
    // Horizontal-dominant architectural S-curve between columns
    const pull = Math.min(Math.max(Math.abs(dx) * 0.44, 60), 180);
    const sign = dx >= 0 ? 1 : -1;
    c1x = from.x + sign * pull + nx * spread;
    c1y = from.y + ny * spread + verticalArc;
    c2x = to.x - sign * pull + nx * spread;
    c2y = to.y + ny * spread + verticalArc;
  } else {
    // Vertical-dominant smooth bow (e.g. stacked remote nodes or LAN nodes)
    const bow = Math.max(54, Math.min(110, dist * 0.34)) + Math.abs(spread) * 0.6;
    const dir = spread !== 0 ? Math.sign(spread) : (from.x < ISO_STAGE_WIDTH / 2 ? -1 : 1);
    c1x = from.x + dir * bow;
    c1y = from.y + dy * 0.3;
    c2x = to.x + dir * bow;
    c2y = to.y - dy * 0.3;
  }

  // Exact cubic Bezier midpoint at t = 0.5
  const t = 0.5;
  const u = 1 - t;
  const mx = (u * u * u * from.x) + (3 * u * u * t * c1x) + (3 * u * t * t * c2x) + (t * t * t * to.x);
  const my = (u * u * u * from.y) + (3 * u * u * t * c1y) + (3 * u * t * t * c2y) + (t * t * t * to.y);

  const d = `M ${from.x.toFixed(1)} ${from.y.toFixed(1)} C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${to.x.toFixed(1)} ${to.y.toFixed(1)}`;
  return { d, mx, my, c1x, c1y, c2x, c2y };
}

function classifyIsoEdgeStyle(link) {
  const state = String(link?.state || "").toLowerCase();
  const label = String(link?.label || "").trim();
  const labelLow = label.toLowerCase();
  const layer = String(link?.layer || "").toLowerCase();
  const medium = String(link?.medium || "").toLowerCase();
  const evidence = String(link?.evidence || "").toLowerCase();

  if (state === "failed" || state === "err" || state === "down") {
    return { kind: "failed", color: ISO_LINK_COLORS.failed, dashed: false, pulse: true, layer: "all" };
  }
  if (layer === "proxy" || labelLow.includes("mihomo") || labelLow.includes("代理") || labelLow.includes("dns")) {
    return { kind: "proxy", color: ISO_LINK_COLORS.proxy, dashed: false, pulse: true, layer: "proxy" };
  }
  if (layer === "overlay" || labelLow.includes("easytier") || labelLow.includes("p2p") || labelLow.includes("relay") || labelLow.includes("中继")) {
    return {
      kind: "overlay",
      color: ISO_LINK_COLORS.overlay,
      dashed: labelLow.includes("relay") || labelLow.includes("中继"),
      pulse: true,
      layer: "overlay",
    };
  }
  if (layer === "route" || medium.includes("default") || labelLow.includes("默认") || labelLow.includes("出口") || labelLow.includes("route") || labelLow.includes("wan")) {
    return { kind: "route", color: ISO_LINK_COLORS.route, dashed: false, pulse: true, layer: "route" };
  }
  if (evidence === "manual") {
    return { kind: "manual", color: ISO_LINK_COLORS.manual, dashed: true, pulse: false, layer: "route" };
  }
  return { kind: "access", color: ISO_LINK_COLORS.access, dashed: evidence === "inferred", pulse: false, layer: "access" };
}

function formatEdgeLabel(link) {
  const base = String(link?.label || "").trim();
  const lat = typeof link?.latencyMs === "number" && Number.isFinite(link.latencyMs)
    ? (link.latencyMs > 0 && link.latencyMs < 1 ? "<1ms" : `${Math.round(link.latencyMs)}ms`)
    : null;
  if (base && lat && !base.toLowerCase().includes("ms")) return `${base} ${lat}`;
  if (base) return base;
  if (lat) return lat;
  return "";
}

function findAnchorNodeIds(devices, overview) {
  let routerId = null;
  let mintId = null;
  for (const d of devices) {
    const roles = getRoleKeySet(d, overview);
    const id = String(d.id || "").toLowerCase();
    const kind = String(d.kind || "").toLowerCase();
    if (!routerId && (roles.has("main_router") || id === "router" || kind.includes("主路由"))) {
      routerId = d.id;
    }
    if (!mintId && (roles.has("proxy_node") || roles.has("dns_server") || id === "mint" || kind.includes("旁路由") || kind.includes("网关"))) {
      mintId = d.id;
    }
  }
  return { routerId, mintId };
}

/**
 * Pure helper: derive crisp topology edges from live overview links + gateway telemetry.
 */
export function buildIsoEdges(overview, visibleDevices, layer = "key") {
  const list = Array.isArray(visibleDevices) ? visibleDevices : [];
  const visSet = new Set(list.map((d) => d.id));
  const rawLinks = Array.isArray(overview?.links) ? overview.links : [];
  const edges = [];
  const seenPairs = new Set();

  const pushEdge = (edge) => {
    if (!edge || !visSet.has(edge.from) || !visSet.has(edge.to) || edge.from === edge.to) return;
    if (layer && layer !== "all" && layer !== "key") {
      if (edge.kind !== "failed" && edge.layer !== layer) return;
    }
    edges.push(edge);
    const k = [edge.from, edge.to].sort().join("|");
    seenPairs.add(k);
  };

  for (let i = 0; i < rawLinks.length; i += 1) {
    const l = rawLinks[i];
    if (!l || !l.from || !l.to) continue;
    const style = classifyIsoEdgeStyle(l);
    pushEdge({
      id: l.id || `link-${i}-${l.from}-${l.to}`,
      linkId: l.id || null,
      from: l.from,
      to: l.to,
      label: formatEdgeLabel(l),
      kind: style.kind,
      color: style.color,
      dashed: style.dashed,
      pulse: style.pulse,
      layer: style.layer,
      latencyMs: typeof l.latencyMs === "number" ? l.latencyMs : null,
    });
  }

  // Enrich with real Mihomo/gateway & EasyTier telemetry when explicit link records are sparse
  const { routerId, mintId } = findAnchorNodeIds(list, overview);
  const gw = overview?.gateway || overview?.diagnostics?.gateway || null;
  const mhConns = Number(gw?.mihomo?.activeConnections ?? gw?.mihomo?.connections ?? 0);
  const hasCorePair = routerId && mintId && seenPairs.has([routerId, mintId].sort().join("|"));
  if (routerId && mintId && !hasCorePair) {
    pushEdge({
      id: `core-proxy-${routerId}-${mintId}`,
      linkId: null,
      from: routerId,
      to: mintId,
      label: mhConns > 0 ? `Mihomo · ${mhConns}连` : "Mihomo 代理",
      kind: "proxy",
      color: ISO_LINK_COLORS.proxy,
      dashed: false,
      pulse: true,
      layer: "proxy",
      synthetic: true,
    });
  } else if (routerId && mintId && mhConns > 0) {
    // Annotate existing core edge with active connection count if not already labelled
    const coreEdge = edges.find((e) => [e.from, e.to].sort().join("|") === [routerId, mintId].sort().join("|"));
    if (coreEdge && !String(coreEdge.label || "").includes("连")) {
      coreEdge.label = coreEdge.label ? `${coreEdge.label} · ${mhConns}连` : `Mihomo · ${mhConns}连`;
    }
  }

  // Add EasyTier peer links if peer devices are visible and not yet connected
  const etPeers = Array.isArray(gw?.easytier?.peers) ? gw.easytier.peers : [];
  if (mintId && etPeers.length > 0) {
    for (const peer of etPeers) {
      const peerHost = String(peer?.hostname || "").trim().toLowerCase();
      const peerIp = String(peer?.ipv4 || "").split("/")[0].trim();
      const dev = list.find((d) => {
        if (d.id === mintId) return false;
        const dName = String(d.name || "").toLowerCase();
        const dId = String(d.id || "").toLowerCase();
        const dPeerIp = String(d.easytierPeer?.ipv4 || "").split("/")[0].trim();
        return (peerIp && dPeerIp === peerIp) || (peerHost && (dName.includes(peerHost) || dId.includes(peerHost)));
      });
      if (!dev) continue;
      const pk = [mintId, dev.id].sort().join("|");
      if (seenPairs.has(pk)) continue;
      const isRelay = String(peer?.cost || "").toLowerCase().includes("relay") || String(peer?.tunnelProto || "").toLowerCase().includes("relay");
      const latMs = typeof peer?.latencyMs === "number" && Number.isFinite(peer.latencyMs) ? Math.round(peer.latencyMs) : null;
      const lblParts = [isRelay ? "中继" : "P2P"];
      if (latMs !== null) lblParts.push(`${latMs}ms`);
      pushEdge({
        id: `et-${mintId}-${dev.id}`,
        linkId: null,
        from: dev.id,
        to: mintId,
        label: lblParts.join(" "),
        kind: "overlay",
        color: ISO_LINK_COLORS.overlay,
        dashed: isRelay,
        pulse: true,
        layer: "overlay",
        latencyMs: latMs,
        synthetic: true,
      });
    }
  }

  // Connect unassigned remote nodes to mint/router gently if still unconnected
  for (const d of list) {
    const col = classifyIsoColumn(d, overview);
    const hasAny = edges.some((e) => e.from === d.id || e.to === d.id);
    if (hasAny) continue;
    if (col === "remote" && (mintId || routerId)) {
      const target = mintId || routerId;
      const lat = typeof d.easytierPeer?.latencyMs === "number" ? Math.round(d.easytierPeer.latencyMs) : null;
      const cost = String(d.easytierPeer?.cost || "").toLowerCase();
      const isRelay = cost.includes("relay") || String(d.id || "").toLowerCase().includes("relay");
      pushEdge({
        id: `auto-et-${d.id}-${target}`,
        linkId: null,
        from: d.id,
        to: target,
        label: lat !== null ? `${isRelay ? "中继" : "P2P"} ${lat}ms` : (isRelay ? "中继" : "P2P"),
        kind: "overlay",
        color: ISO_LINK_COLORS.overlay,
        dashed: isRelay,
        pulse: true,
        layer: "overlay",
        synthetic: true,
      });
    } else if (col === "lan" && (routerId || mintId)) {
      const target = routerId || mintId;
      const conn = String(d.connection || "").toLowerCase();
      const isWifi = conn.includes("wi-fi") || conn.includes("wifi");
      const lat = typeof d.latencyMs === "number" ? Math.round(d.latencyMs) : null;
      pushEdge({
        id: `auto-lan-${target}-${d.id}`,
        linkId: null,
        from: target,
        to: d.id,
        label: lat !== null ? `${isWifi ? "Wi-Fi" : "LAN"} ${lat}ms` : "",
        kind: "access",
        color: ISO_LINK_COLORS.access,
        dashed: isWifi,
        pulse: false,
        layer: "access",
        synthetic: true,
      });
    }
  }

  return edges;
}

function createInlineFallbackGlyph(device) {
  const role = deviceRoleInfo(device);
  const k = role?.key || "unknown";
  const svg = svgEl("svg", {
    viewBox: "0 0 64 64",
    width: "64",
    height: "64",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "2.4",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    class: "iso-fallback-glyph",
    "aria-hidden": "true",
  });
  if (k === "network") {
    svg.append(
      svgEl("rect", { x: "10", y: "28", width: "44", height: "20", rx: "5" }),
      svgEl("line", { x1: "20", y1: "28", x2: "16", y2: "12" }),
      svgEl("line", { x1: "32", y1: "28", x2: "32", y2: "10" }),
      svgEl("line", { x1: "44", y1: "28", x2: "48", y2: "12" }),
      svgEl("circle", { cx: "20", cy: "38", r: "2", fill: "currentColor" }),
      svgEl("circle", { cx: "29", cy: "38", r: "2", fill: "currentColor" }),
    );
  } else if (k === "host") {
    svg.append(
      svgEl("rect", { x: "14", y: "10", width: "36", height: "18", rx: "4" }),
      svgEl("rect", { x: "14", y: "34", width: "36", height: "18", rx: "4" }),
      svgEl("circle", { cx: "22", cy: "19", r: "2", fill: "currentColor" }),
      svgEl("circle", { cx: "22", cy: "43", r: "2", fill: "currentColor" }),
    );
  } else if (k === "remote") {
    svg.append(
      svgEl("circle", { cx: "32", cy: "32", r: "20" }),
      svgEl("ellipse", { cx: "32", cy: "32", rx: "9", ry: "20" }),
      svgEl("line", { x1: "12", y1: "32", x2: "52", y2: "32" }),
    );
  } else {
    svg.append(
      svgEl("rect", { x: "10", y: "14", width: "44", height: "28", rx: "4" }),
      svgEl("line", { x1: "6", y1: "48", x2: "58", y2: "48" }),
    );
  }
  return svg;
}

function buildStudioImage(device, altText) {
  const { studioUrl, fallbackUrl } = resolveStudioAssetPaths(device);
  const wrap = el("div", { class: "iso-node-media" });

  const tryUrl = (url, next) => {
    if (!url || failedAssetUrls.has(url)) {
      next();
      return;
    }
    const img = el("img", {
      class: "iso-node-img",
      src: url,
      alt: altText,
      loading: "eager",
      decoding: "async",
      draggable: "false",
    });
    img.addEventListener("error", () => {
      markAssetFailed(url);
      next();
    }, { once: true });
    for (const child of Array.from(wrap.querySelectorAll(".iso-node-img, .iso-fallback-glyph"))) {
      child.remove();
    }
    wrap.append(img);
  };

  const mountInline = () => {
    for (const child of Array.from(wrap.querySelectorAll(".iso-node-img, .iso-fallback-glyph"))) {
      child.remove();
    }
    wrap.append(createInlineFallbackGlyph(device));
  };

  tryUrl(studioUrl, () => {
    tryUrl(fallbackUrl, mountInline);
  });
  return wrap;
}

function createOsMiniBadge(device) {
  const osId = String(device?.os?.id || "").trim();
  const icon = osId ? getLocalOsIcon(osId) : null;
  if (icon && icon.src) {
    return el("img", {
      class: `iso-os-icon${icon.mono ? " is-mono" : ""}${icon.wide ? " is-wide" : ""}`,
      src: icon.src,
      alt: "",
      "aria-hidden": "true",
    });
  }
  if (device?.os?.name) {
    return createFlowUiIconEl("os-unknown", { sizeClass: "iso-os-fallback-icon", allowLegacyFallback: false });
  }
  return null;
}

/**
 * 2.5D Precision Isometric Studio Canvas Controller.
 * Pure DOM + crisp animated SVG Bezier flow overlay with 60fps pan & zoom.
 * Exposes the same core interface as SpatialSceneController for seamless switching.
 */
export class IsoCanvasController {
  constructor(mountEl, callbacks = {}) {
    this.mountEl = mountEl;
    this.mode = "iso";
    this.onSelectDevice = callbacks.onSelectDevice || (() => {});
    this.onSelectPath = callbacks.onSelectPath || (() => {});
    this.onSelectNetworkPath = callbacks.onSelectNetworkPath || (() => {});
    this.onLabelStats = callbacks.onLabelStats || (() => {});

    this.overview = null;
    this.theme = "light";
    this.layer = "key";
    this.presenceFilter = "all";
    this.roomFilter = "all";
    this.hideOfflineUnknown = true;
    this.showLabels = true;
    this.selectedDeviceId = null;
    this.selectedPathId = null;
    this.networkPath = null;
    this.highlightedIds = new Set();
    this.filterActive = false;
    this.hoveredDeviceId = null;
    this.pendingExpanded = false;

    // GPU-composited pan/zoom state
    this.tx = 0;
    this.ty = 0;
    this.scale = 1;
    this.minScale = 0.45;
    this.maxScale = 2.4;
    this._userInteracted = false;
    this._dragging = false;
    this._dragStart = null;
    this._edgeEls = new Map();
    this._nodeEls = new Map();
    this._pillEls = new Map();
    this._edges = [];
    this._disposed = false;

    this._buildShell();
    this._bindEvents();
  }

  _buildShell() {
    clear(this.mountEl);
    this.rootEl = el("div", { class: "iso-studio-root", dataset: { theme: this.theme } });
    this.viewportEl = el("div", { class: "iso-viewport", role: "region", "aria-label": "2.5D 等距网络工作室画布" });
    this.stageEl = el("div", { class: "iso-stage" });
    this.stageEl.style.width = `${ISO_STAGE_WIDTH}px`;
    this.stageEl.style.height = `${ISO_STAGE_HEIGHT}px`;
    this.zonesLayerEl = el("div", { class: "iso-zones-layer", "aria-hidden": "true" });
    this.svgLayerEl = svgEl("svg", {
      class: "iso-edges-svg",
      viewBox: `0 0 ${ISO_STAGE_WIDTH} ${ISO_STAGE_HEIGHT}`,
      width: String(ISO_STAGE_WIDTH),
      height: String(ISO_STAGE_HEIGHT),
      "aria-hidden": "true",
    });
    this.pillsLayerEl = el("div", { class: "iso-edge-pills-layer" });
    this.nodesLayerEl = el("div", { class: "iso-nodes-layer" });
    this.pendingCornerEl = el("div", { class: "iso-pending-corner", hidden: true });

    this.stageEl.append(this.zonesLayerEl, this.svgLayerEl, this.pillsLayerEl, this.nodesLayerEl);
    this.viewportEl.append(this.stageEl);

    // Compact bottom-right zoom controls
    this.zoomScaleReadout = el("span", { class: "iso-zoom-readout mono", text: "100%" });
    this.zoomControlsEl = el("div", { class: "iso-zoom-controls", role: "group", "aria-label": "画布缩放" }, [
      el("button", {
        type: "button",
        class: "iso-zoom-btn",
        title: "缩小",
        "aria-label": "缩小画布",
        text: "−",
        onClick: () => this.zoomBy(-0.15),
      }),
      this.zoomScaleReadout,
      el("button", {
        type: "button",
        class: "iso-zoom-btn",
        title: "放大",
        "aria-label": "放大画布",
        text: "+",
        onClick: () => this.zoomBy(0.15),
      }),
      el("button", {
        type: "button",
        class: "iso-zoom-btn is-fit",
        title: "适应画布",
        "aria-label": "复位并适应画布",
        text: "适应",
        onClick: () => this.resetCamera(),
      }),
    ]);

    this.rootEl.append(this.viewportEl, this.pendingCornerEl, this.zoomControlsEl);
    this.mountEl.append(this.rootEl);
  }

  _bindEvents() {
    this._onPointerDown = (ev) => {
      if (ev.button !== 0 && ev.pointerType === "mouse") return;
      if (ev.target.closest(".iso-node-card, .iso-pending-corner, .iso-zoom-controls, .iso-edge-pill, button, a")) return;
      this._dragging = true;
      this._userInteracted = true;
      this._dragStart = { x: ev.clientX, y: ev.clientY, tx: this.tx, ty: this.ty };
      this.viewportEl.classList.add("is-dragging");
      try { this.viewportEl.setPointerCapture(ev.pointerId); } catch { /* ignore */ }
    };
    this._onPointerMove = (ev) => {
      if (!this._dragging || !this._dragStart) return;
      this.tx = this._dragStart.tx + (ev.clientX - this._dragStart.x);
      this.ty = this._dragStart.ty + (ev.clientY - this._dragStart.y);
      this._applyTransform();
    };
    this._onPointerUp = (ev) => {
      if (!this._dragging) return;
      this._dragging = false;
      this._dragStart = null;
      this.viewportEl.classList.remove("is-dragging");
      try { this.viewportEl.releasePointerCapture(ev.pointerId); } catch { /* ignore */ }
    };
    this._onWheel = (ev) => {
      ev.preventDefault();
      this._userInteracted = true;
      const rect = this.viewportEl.getBoundingClientRect();
      const px = ev.clientX - rect.left;
      const py = ev.clientY - rect.top;
      const factor = ev.deltaY < 0 ? 1.1 : 0.9;
      this._zoomAt(px, py, this.scale * factor);
    };
    this._onStageClick = (ev) => {
      if (ev.target === this.viewportEl || ev.target === this.stageEl || ev.target === this.zonesLayerEl) {
        if (this.selectedDeviceId) this.onSelectDevice(null);
      }
    };
    this._onResize = () => this.resize();

    this.viewportEl.addEventListener("pointerdown", this._onPointerDown);
    this.viewportEl.addEventListener("pointermove", this._onPointerMove);
    this.viewportEl.addEventListener("pointerup", this._onPointerUp);
    this.viewportEl.addEventListener("pointercancel", this._onPointerUp);
    this.viewportEl.addEventListener("wheel", this._onWheel, { passive: false });
    this.viewportEl.addEventListener("click", this._onStageClick);
    window.addEventListener("resize", this._onResize);
  }

  _zoomAt(px, py, nextScale) {
    const clamped = Math.max(this.minScale, Math.min(this.maxScale, nextScale));
    const ratio = clamped / this.scale;
    this.tx = px - (px - this.tx) * ratio;
    this.ty = py - (py - this.ty) * ratio;
    this.scale = clamped;
    this._applyTransform();
  }

  _applyTransform() {
    this.stageEl.style.transform = `translate3d(${this.tx.toFixed(1)}px, ${this.ty.toFixed(1)}px, 0) scale(${this.scale.toFixed(4)})`;
    this.zoomScaleReadout.textContent = `${Math.round(this.scale * 100)}%`;
  }

  _fitToViewport() {
    const w = this.mountEl.clientWidth || 1000;
    const h = this.mountEl.clientHeight || 560;
    const padX = 28;
    const padTop = 64; // breathing room beneath floating frosted HUD bar
    const padBottom = 54; // breathing room above floating legend pill
    const availW = Math.max(240, w - padX * 2);
    const availH = Math.max(220, h - padTop - padBottom);
    const s = Math.min(availW / ISO_STAGE_WIDTH, availH / ISO_STAGE_HEIGHT, 1.15);
    this.scale = Math.max(this.minScale, s);
    this.tx = (w - ISO_STAGE_WIDTH * this.scale) / 2;
    this.ty = padTop + (availH - ISO_STAGE_HEIGHT * this.scale) / 2;
    this._applyTransform();
  }

  _getVisibleDevices() {
    const all = Array.isArray(this.overview?.devices) ? this.overview.devices : [];
    return all.filter((d) => {
      if (this.hideOfflineUnknown && this.overview?.mode === "live" && this.presenceFilter !== "pending" && this.presenceFilter !== "departed") {
        if (d.id !== this.selectedDeviceId && isHiddenOfflineUnknown(d, this.overview, true)) return false;
      }
      if (this.presenceFilter === "online" && !isDeviceTrulyOnline(d, this.overview)) return false;
      if (this.presenceFilter === "pending" && !isDevicePendingDiscovery(d)) return false;
      if (this.presenceFilter === "departed" && !isDeviceRecentlyDeparted(d)) return false;
      if (this.roomFilter !== "all" && !matchesRoomFilterKey(d, this.roomFilter, resolveZoneKey)) return false;
      return true;
    });
  }

  _applyHoverHighlight() {
    const activeId = this.hoveredDeviceId || this.selectedDeviceId;
    if (!activeId) {
      for (const nodeEl of this._nodeEls.values()) {
        nodeEl.classList.remove("is-edge-dimmed", "is-edge-connected");
      }
      for (const edgeObj of this._edgeEls.values()) {
        edgeObj.group.classList.remove("is-dimmed", "is-highlighted");
      }
      for (const pillEl of this._pillEls.values()) {
        pillEl.classList.remove("is-dimmed", "is-highlighted");
      }
      return;
    }

    const connectedDevices = new Set([activeId]);
    for (const edge of this._edges) {
      const hit = edge.from === activeId || edge.to === activeId;
      const edgeObj = this._edgeEls.get(edge.id);
      const pillEl = this._pillEls.get(edge.id);
      if (edgeObj) {
        edgeObj.group.classList.toggle("is-highlighted", hit);
        edgeObj.group.classList.toggle("is-dimmed", !hit);
      }
      if (pillEl) {
        pillEl.classList.toggle("is-highlighted", hit);
        pillEl.classList.toggle("is-dimmed", !hit);
      }
      if (hit) {
        connectedDevices.add(edge.from);
        connectedDevices.add(edge.to);
      }
    }

    for (const [id, nodeEl] of this._nodeEls.entries()) {
      nodeEl.classList.toggle("is-edge-connected", connectedDevices.has(id));
      nodeEl.classList.toggle("is-edge-dimmed", !connectedDevices.has(id));
    }
  }

  _applyFilterHighlight() {
    const hasFilter = this.filterActive;
    for (const [id, nodeEl] of this._nodeEls.entries()) {
      const isSelected = id === this.selectedDeviceId;
      const isHit = !hasFilter || this.highlightedIds.has(id) || isSelected;
      nodeEl.classList.toggle("is-selected", isSelected);
      nodeEl.classList.toggle("is-filter-dimmed", hasFilter && !isHit);
    }
  }

  _renderPendingCorner(pendingList) {
    clear(this.pendingCornerEl);
    if (!pendingList || pendingList.length === 0) {
      this.pendingCornerEl.hidden = true;
      return;
    }
    this.pendingCornerEl.hidden = false;
    this.pendingCornerEl.classList.toggle("is-expanded", this.pendingExpanded);

    const headBtn = el("button", {
      type: "button",
      class: "iso-pending-toggle",
      "aria-expanded": this.pendingExpanded ? "true" : "false",
      onClick: () => {
        this.pendingExpanded = !this.pendingExpanded;
        this._renderPendingCorner(pendingList);
      },
    }, [
      el("span", { class: "iso-pending-dot", "aria-hidden": "true" }),
      el("span", { text: `待确认终端 (${pendingList.length})` }),
      el("span", { class: "iso-pending-chevron", text: this.pendingExpanded ? "▾" : "▸" }),
    ]);
    this.pendingCornerEl.append(headBtn);

    if (this.pendingExpanded) {
      const listEl = el("div", { class: "iso-pending-list" });
      for (const dev of pendingList) {
        const label = resolveDeviceDisplayName(dev);
        const ip = dev.addresses?.[0] || "无 IP";
        listEl.append(
          el("button", {
            type: "button",
            class: `iso-pending-item${dev.id === this.selectedDeviceId ? " is-selected" : ""}`,
            onClick: () => this.onSelectDevice(dev.id),
          }, [
            el("span", { class: "iso-pending-item-name", text: label }),
            el("span", { class: "iso-pending-item-ip mono", text: ip }),
          ]),
        );
      }
      this.pendingCornerEl.append(listEl);
    }
  }

  _render() {
    if (this._disposed) return;
    clear(this.zonesLayerEl);
    clear(this.svgLayerEl);
    clear(this.pillsLayerEl);
    clear(this.nodesLayerEl);
    this._edgeEls.clear();
    this._nodeEls.clear();
    this._pillEls.clear();

    if (!this.overview) {
      this._renderPendingCorner([]);
      return;
    }

    const visibleDevices = this._getVisibleDevices();
    const layout = computeIsoCanvasLayout(visibleDevices, this.overview, {
      includePendingOnStage: this.presenceFilter === "pending",
    });

    // 1. Subtle architectural studio zone pads
    for (const z of layout.zones) {
      const pad = el("div", { class: `iso-zone-pad is-${z.key}` }, [
        el("div", { class: "iso-zone-header" }, [
          el("span", { class: "iso-zone-title", text: z.label }),
          el("span", { class: "iso-zone-sub", text: z.sublabel }),
        ]),
      ]);
      pad.style.left = `${z.x}px`;
      pad.style.top = `${z.y}px`;
      pad.style.width = `${z.w}px`;
      pad.style.height = `${z.h}px`;
      this.zonesLayerEl.append(pad);
    }

    // 2. Smooth animated glowing Bezier topology SVG layer
    const edges = buildIsoEdges(this.overview, visibleDevices, this.layer);
    this._edges = edges;

    // Group parallel edges between same pair so curves spread neatly
    const pairBuckets = new Map();
    for (const e of edges) {
      const pk = [e.from, e.to].sort().join("|");
      if (!pairBuckets.has(pk)) pairBuckets.set(pk, []);
      pairBuckets.get(pk).push(e);
    }

    const occupiedPills = [];
    for (const e of edges) {
      const fromPos = layout.positions.get(e.from);
      const toPos = layout.positions.get(e.to);
      if (!fromPos || !toPos) continue;
      const pk = [e.from, e.to].sort().join("|");
      const group = pairBuckets.get(pk) || [e];
      const offsetIndex = group.indexOf(e);
      const bez = computeBezierEdge(fromPos, toPos, {
        offsetIndex,
        totalParallel: group.length,
      });

      const edgeGroup = svgEl("g", {
        class: `iso-edge-group is-${e.kind}${e.pulse ? " is-pulsing" : ""}`,
        "data-edge-id": e.id,
      });
      // Soft ambient glow halo
      const halo = svgEl("path", {
        d: bez.d,
        class: "iso-edge-halo",
        stroke: e.color,
        fill: "none",
      });
      // Crisp base curve
      const core = svgEl("path", {
        d: bez.d,
        class: `iso-edge-core${e.dashed ? " is-dashed" : ""}`,
        stroke: e.color,
        fill: "none",
      });
      edgeGroup.append(halo, core);
      if (e.pulse) {
        const pulse = svgEl("path", {
          d: bez.d,
          class: "iso-edge-pulse",
          stroke: e.color,
          fill: "none",
        });
        edgeGroup.append(pulse);
      }
      this.svgLayerEl.append(edgeGroup);
      this._edgeEls.set(e.id, { group: edgeGroup, edge: e });

      // Floating midpoint pill with lightweight collision nudge
      if (e.label && this.showLabels) {
        let px = bez.mx;
        let py = bez.my;
        for (let attempt = 0; attempt < 4; attempt += 1) {
          const overlaps = occupiedPills.some((o) => Math.abs(o.x - px) < 92 && Math.abs(o.y - py) < 28);
          if (!overlaps) break;
          py += attempt % 2 === 0 ? -28 : 28;
        }
        occupiedPills.push({ x: px, y: py });

        const pill = el("button", {
          type: "button",
          class: `iso-edge-pill is-${e.kind}`,
          title: e.label,
          text: e.label,
          onClick: () => {
            if (e.linkId) this.onSelectPath(e.linkId);
            else this.onSelectDevice(e.from);
          },
        });
        pill.style.left = `${px.toFixed(1)}px`;
        pill.style.top = `${py.toFixed(1)}px`;
        this.pillsLayerEl.append(pill);
        this._pillEls.set(e.id, pill);
      }
    }

    // 3. Crisp floating studio product cards
    for (const d of visibleDevices) {
      const pos = layout.positions.get(d.id);
      if (!pos) continue;
      const displayName = resolveDeviceDisplayName(d);
      const st = deviceStateInfo(d.state);
      const isOnline = isDeviceTrulyOnline(d, this.overview);
      const isPending = isDevicePendingDiscovery(d);
      const anomCount = deviceAnomalyCount(d);
      const dotCls = anomCount > 0 ? "is-err" : isOnline ? "is-ok" : isPending ? "is-warn" : "is-muted";
      const roleBadge = getCoreRoleBadge(d, this.overview);
      const primaryIp = Array.isArray(d.addresses) && d.addresses[0] ? d.addresses[0] : "";

      const mediaEl = buildStudioImage(d, `${displayName} 工作室渲染图`);
      mediaEl.prepend(el("div", { class: "iso-node-pedestal", "aria-hidden": "true" }));

      const card = el("button", {
        type: "button",
        class: `iso-node-card is-${pos.column} is-size-${pos.size}${isOnline ? " is-online" : ""}${anomCount > 0 ? " is-fault" : ""}${d.id === this.selectedDeviceId ? " is-selected" : ""}`,
        dataset: { deviceId: d.id },
        "aria-label": `${displayName} · ${st.label}${primaryIp ? ` · ${primaryIp}` : ""}`,
        title: `${displayName}${primaryIp ? `\n${primaryIp}` : ""}\n${st.label}`,
        onClick: () => this.onSelectDevice(d.id),
      }, [
        mediaEl,
        this.showLabels
          ? el("div", { class: "iso-node-pill" }, [
              el("div", { class: "iso-node-pill-main" }, [
                el("span", { class: `iso-status-dot ${dotCls}`, "aria-hidden": "true" }),
                createOsMiniBadge(d),
                el("span", { class: "iso-node-name", text: displayName }),
              ]),
              (roleBadge || anomCount > 0)
                ? el("div", { class: "iso-node-badges" }, [
                    roleBadge ? el("span", { class: `iso-role-badge ${roleBadge.tone}`, text: roleBadge.label }) : null,
                    anomCount > 0 ? el("span", { class: "iso-role-badge is-err", text: `${anomCount} 异常` }) : null,
                  ])
                : null,
            ])
          : null,
      ]);

      card.style.left = `${pos.x.toFixed(1)}px`;
      card.style.top = `${pos.y.toFixed(1)}px`;
      card.addEventListener("pointerenter", () => {
        this.hoveredDeviceId = d.id;
        this._applyHoverHighlight();
      });
      card.addEventListener("pointerleave", () => {
        if (this.hoveredDeviceId === d.id) {
          this.hoveredDeviceId = null;
          this._applyHoverHighlight();
        }
      });

      this.nodesLayerEl.append(card);
      this._nodeEls.set(d.id, card);
    }

    this._renderPendingCorner(layout.pendingCorner);
    this._applyFilterHighlight();
    this._applyHoverHighlight();
    this.onLabelStats({ visible: this._nodeEls.size, total: this._nodeEls.size });

    if (!this._userInteracted) {
      this._fitToViewport();
    } else {
      this._applyTransform();
    }
  }

  async updateData(overview, { isRefresh = false } = {}) {
    this.overview = overview || null;
    if (!isRefresh && !this._userInteracted) {
      this._fitToViewport();
    }
    this._render();
  }

  setTheme(theme) {
    this.theme = theme === "dark" ? "dark" : "light";
    if (this.rootEl) this.rootEl.dataset.theme = this.theme;
  }

  setLayer(layer) {
    this.layer = layer || "key";
    this._render();
  }

  setPresenceFilter(filter) {
    this.presenceFilter = filter || "all";
    this._render();
  }

  setRoomFilter(roomKey) {
    this.roomFilter = roomKey || "all";
    this._render();
  }

  setHideOfflineUnknown(hide) {
    this.hideOfflineUnknown = Boolean(hide);
    this._render();
  }

  setShowLabels(show) {
    this.showLabels = Boolean(show);
    this._render();
  }

  setSelection({ deviceId = null, pathId = null, highlightedIds = [], filterActive = false } = {}) {
    this.selectedDeviceId = deviceId || null;
    this.selectedPathId = pathId || null;
    this.highlightedIds = new Set(Array.isArray(highlightedIds) ? highlightedIds : []);
    this.filterActive = Boolean(filterActive);
    this._applyFilterHighlight();
    this._applyHoverHighlight();
  }

  setNetworkPath(networkPath) {
    this.networkPath = networkPath || null;
    if (networkPath?.hops && networkPath.hops.length > 0) {
      const ids = networkPath.hops.map((h) => h.deviceId).filter(Boolean);
      if (ids.length > 0) {
        this.highlightedIds = new Set(ids);
        this.filterActive = true;
        this._applyFilterHighlight();
      }
    }
  }

  focusDevice(deviceId) {
    const nodeEl = this._nodeEls.get(deviceId);
    if (!nodeEl) return;
    const x = parseFloat(nodeEl.style.left) || ISO_STAGE_WIDTH / 2;
    const y = parseFloat(nodeEl.style.top) || ISO_STAGE_HEIGHT / 2;
    const w = this.mountEl.clientWidth || 1000;
    const h = this.mountEl.clientHeight || 560;
    this._userInteracted = true;
    const targetScale = Math.max(this.scale, 0.92);
    this.scale = Math.min(this.maxScale, targetScale);
    this.tx = w / 2 - x * this.scale;
    this.ty = h / 2 - y * this.scale;
    this._applyTransform();
  }

  focusRoom(roomKey) {
    this.roomFilter = roomKey || "all";
    this._render();
  }

  resetCamera() {
    this._userInteracted = false;
    this._fitToViewport();
  }

  zoomBy(delta) {
    const w = this.mountEl.clientWidth || 1000;
    const h = this.mountEl.clientHeight || 560;
    this._userInteracted = true;
    this._zoomAt(w / 2, h / 2, this.scale + delta);
  }

  zoomSvg(delta) {
    this.zoomBy(delta);
  }

  resize() {
    if (this._disposed) return;
    if (!this._userInteracted) {
      this._fitToViewport();
    } else {
      this._applyTransform();
    }
  }

  clearScene() {
    this.overview = null;
    this._render();
  }

  dispose() {
    if (this._disposed) return;
    this._disposed = true;
    this.viewportEl.removeEventListener("pointerdown", this._onPointerDown);
    this.viewportEl.removeEventListener("pointermove", this._onPointerMove);
    this.viewportEl.removeEventListener("pointerup", this._onPointerUp);
    this.viewportEl.removeEventListener("pointercancel", this._onPointerUp);
    this.viewportEl.removeEventListener("wheel", this._onWheel);
    this.viewportEl.removeEventListener("click", this._onStageClick);
    window.removeEventListener("resize", this._onResize);
    clear(this.mountEl);
  }
}
