// Miniature network archipelago concept scene (standalone visual module).
// Replaces flat monotonous floating slabs with sculpted coastal rock strata, calm water
// with seamless horizon mist, sparse grouped architectural-scale foliage & moss mounds,
// and distant horizon islets — while keeping crystal-clear precision device terraces,
// exact coordinates, roles, zones, link/path states, and a matching flat 2D SVG fallback.
//
// Design guarantees:
// 1. Preserves every existing zone key (living/study/entry/remote/unassigned), slot coordinate,
//    and elevated support height (console 0.34, desk 0.42, shelf 0.85, entry 0.24, floor 0.0).
// 2. Zero residential furniture, zero noisy skybox photos, and zero decorative fake lines
//    implying connectivity, status, or flow direction.
// 3. Role anchor collars (primary router pedestal / secondary proxy pad) only reflect trusted
//    confirmed/manual networkRoles (or demo router/mint in demo mode) — never fabricate roles.
// 4. Static geometry is merged (mergeGeometries) or instanced (InstancedMesh) so total scene
//    draw calls stay even lower than the previous flat-slab baseline.
// 5. All scenery lives strictly outside pickables/linkPickables to guarantee zero mis-picking.

import * as THREE from "../vendor/three/three.module.js";
import { mergeGeometries } from "../vendor/three/utils/BufferGeometryUtils.js";
import { el, svgEl } from "./dom.js";
import { computeLinkVisualStyle } from "./command-panel.js";
import { resolveFlowIconKey } from "./wall.js";
import { resolveUnifiedFlowIcon } from "./flow-ui-icons.js";
import { resolveDeviceDisplayName } from "./format.js";

const GENERIC_MODEL_PNGS = new Set([
  "assets/models/server.png",
  "assets/models/relay.png",
  "assets/models/unknown.png",
]);

// Bounded cache of failed SVG <image> URLs so re-renders never spam duplicate retries
const MAX_FAILED_SVG_URLS = 256;
const failedSvgImageUrls = new Set();

function recordFailedSvgUrl(url) {
  if (!url) return;
  if (failedSvgImageUrls.has(url)) return;
  if (failedSvgImageUrls.size >= MAX_FAILED_SVG_URLS) {
    const oldest = failedSvgImageUrls.values().next().value;
    if (oldest !== undefined) failedSvgImageUrls.delete(oldest);
  }
  failedSvgImageUrls.add(url);
}

// Inline vector glyph fallback for target beacons when flow PNG fails (zero network requests)
function createTargetSvgFallback(target, tColor, tp) {
  const glyph = target?.state === "failed" ? "▲" : target?.state === "stale" ? "◷" : target?.state === "ok" ? "●" : "○";
  return svgEl("text", {
    x: tp.sx.toFixed(1),
    y: (tp.sy + 3.8).toFixed(1),
    "text-anchor": "middle",
    "font-size": "11",
    "font-weight": "700",
    fill: tColor,
    "aria-hidden": "true",
    "data-svg-img-fallback": "target",
    text: glyph,
  });
}

// Inline vector fallback for device nodes when both PNG thumbnail and Flow icon fail
function createDeviceSvgFallback(dev, role, stroke) {
  const raw = String(dev?.name || role?.label || "?").trim();
  const mono = raw ? Array.from(raw)[0].toUpperCase() : "?";
  const g = svgEl("g", {
    "aria-hidden": "true",
    "data-svg-img-fallback": "device",
  });
  const k = role?.key || "unknown";
  if (k === "router" || k === "gateway" || k === "proxy") {
    g.append(
      svgEl("rect", { x: "-9", y: "-2", width: "18", height: "8", rx: "2", fill: "none", stroke, "stroke-width": "1.6" }),
      svgEl("line", { x1: "-5", y1: "-2", x2: "-5", y2: "-8", stroke, "stroke-width": "1.4", "stroke-linecap": "round" }),
      svgEl("line", { x1: "5", y1: "-2", x2: "5", y2: "-8", stroke, "stroke-width": "1.4", "stroke-linecap": "round" }),
    );
  } else if (k === "switch") {
    g.append(
      svgEl("rect", { x: "-10", y: "-4", width: "20", height: "8", rx: "2", fill: "none", stroke, "stroke-width": "1.6" }),
      svgEl("circle", { cx: "-5", cy: "0", r: "1.2", fill: stroke }),
      svgEl("circle", { cx: "0", cy: "0", r: "1.2", fill: stroke }),
      svgEl("circle", { cx: "5", cy: "0", r: "1.2", fill: stroke }),
    );
  } else if (k === "phone" || k === "tablet") {
    g.append(
      svgEl("rect", { x: "-5.5", y: "-9.5", width: "11", height: "19", rx: "2", fill: "none", stroke, "stroke-width": "1.6" }),
      svgEl("line", { x1: "-2", y1: "6.5", x2: "2", y2: "6.5", stroke, "stroke-width": "1.3", "stroke-linecap": "round" }),
    );
  } else if (k === "laptop" || k === "desktop" || k === "server" || k === "mini" || k === "nas") {
    g.append(
      svgEl("rect", { x: "-9", y: "-7", width: "18", height: "11", rx: "1.8", fill: "none", stroke, "stroke-width": "1.6" }),
      svgEl("line", { x1: "-11", y1: "6.5", x2: "11", y2: "6.5", stroke, "stroke-width": "1.6", "stroke-linecap": "round" }),
    );
  } else {
    g.append(
      svgEl("text", {
        x: "0",
        y: "4.5",
        "text-anchor": "middle",
        "font-size": "12",
        "font-weight": "700",
        fill: stroke,
        text: mono,
      }),
    );
  }
  return g;
}

// Mount an SVG <image> with bounded single-pass fallback chain (zero infinite retries, zero broken icons).
function appendSvgImageWithFallback(container, candidates, {
  attrs = {},
  onExhaust = null,
} = {}) {
  const queue = [];
  for (const c of candidates) {
    if (!c || !c.href) continue;
    if (failedSvgImageUrls.has(c.href)) continue;
    if (!queue.some((q) => q.href === c.href)) queue.push(c);
  }

  let settled = false;
  const finishWithFallback = (oldNode) => {
    if (settled) return;
    settled = true;
    const replacement = onExhaust ? onExhaust() : null;
    if (oldNode && oldNode.parentNode) {
      if (replacement) oldNode.parentNode.replaceChild(replacement, oldNode);
      else oldNode.parentNode.removeChild(oldNode);
    } else if (replacement) {
      container.append(replacement);
    }
  };

  if (queue.length === 0) {
    finishWithFallback(null);
    return;
  }

  let idx = 0;
  const tryCurrent = (prevNode) => {
    while (idx < queue.length && failedSvgImageUrls.has(queue[idx].href)) {
      idx += 1;
    }
    if (idx >= queue.length) {
      finishWithFallback(prevNode);
      return;
    }
    const cand = queue[idx++];
    const imgAttrs = {
      ...attrs,
      ...cand.attrs,
      href: cand.href,
      "aria-hidden": "true",
      preserveAspectRatio: "xMidYMid meet",
    };
    const imgNode = svgEl("image", imgAttrs);
    let errored = false;
    imgNode.addEventListener("error", () => {
      if (errored || settled) return;
      errored = true;
      recordFailedSvgUrl(cand.href);
      tryCurrent(imgNode);
    }, { once: true });

    if (prevNode && prevNode.parentNode) {
      prevNode.parentNode.replaceChild(imgNode, prevNode);
    } else {
      container.append(imgNode);
    }
  };

  tryCurrent(null);
}

export const CONCEPT_ELEVATIONS = Object.freeze({
  consoleTopY: 0.34,
  deskTopY: 0.42,
  wallShelfTopY: 0.85,
  entryShelfTopY: 0.24,
  waterY: -0.34,
  groundShadowY: -0.334,
});

export const CONCEPT_ZONES = Object.freeze({
  remote: { key: "remote", label: "远端", x: -8.0, z: -0.2, w: 3.6, d: 5.4, h: 0.36, y: 0 },
  living: { key: "living", label: "网络中心", x: -2.4, z: -1.4, w: 5.0, d: 4.1, h: 0.38, y: 0 },
  entry: { key: "entry", label: "边缘接入", x: -2.4, z: 2.15, w: 5.0, d: 2.6, h: 0.38, y: 0 },
  study: { key: "study", label: "主机区", x: 2.9, z: -1.0, w: 5.2, d: 4.9, h: 0.38, y: 0 },
  unassigned: { key: "unassigned", label: "终端群", x: 2.9, z: 2.5, w: 5.2, d: 1.9, h: 0.38, y: 0 },
});

// Concept cluster display labels used strictly in demo mode (stored zone keys & live room names stay untouched)
export const CONCEPT_DEMO_ZONE_LABELS = Object.freeze({
  remote: "远端",
  living: "网络中心",
  entry: "边缘接入",
  study: "主机区",
  unassigned: "终端群",
});

// Flow icon keys paired with semantic zones (unified across WebGL projected labels & 2D SVG fallback)
export const CONCEPT_ZONE_ICON_MAP = Object.freeze({
  living: "core-hub",
  study: "proxy-route",
  entry: "wireless-path",
  remote: "remote-site",
  unassigned: "client-cluster",
});

// Strictly evidence-backed icon helper for target beacons (zero fabricated state!)
export function getTargetIconKey(target) {
  if (!target) return null;
  if (target.state === "failed") return "alert";
  if (target.state === "ok") return "healthy-link";
  const lbl = String(target.label || "").toLowerCase();
  if (lbl.includes("dns")) return "dns-lookup";
  return null;
}

// Deterministic lightweight PRNG so every landform, stone, and foliage cluster is 100% repeatable
function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// Shared subtle matte micro-grain texture cache (lightweight procedural 256px canvas, zero external files)
let cachedMicroBumpTex = null;
function getMicroBumpTexture() {
  if (cachedMicroBumpTex) return cachedMicroBumpTex;
  if (typeof document === "undefined") return null;
  const size = 256;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  const img = ctx.createImageData(size, size);
  const d = img.data;
  const rand = mulberry32(1337);
  for (let i = 0; i < size * size; i++) {
    const v = 122 + Math.round((rand() - 0.5) * 16);
    const o = i * 4;
    d[o] = v;
    d[o + 1] = v;
    d[o + 2] = v;
    d[o + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);

  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(3, 3);
  tex.needsUpdate = true;
  cachedMicroBumpTex = tex;
  return tex;
}

// Safe geometry merger: normalizes index status and vertex attributes so mergeGeometries never fails.
function safeMergeGeometries(geoms, { keepUv = false } = {}) {
  const valid = [];
  for (const g of geoms) {
    if (!g || !g.attributes?.position) continue;
    const ng = g.index ? g.toNonIndexed() : g.clone();
    if (!ng.attributes.normal) ng.computeVertexNormals();
    if (keepUv) {
      if (!ng.attributes.uv) {
        const count = ng.attributes.position.count;
        ng.setAttribute("uv", new THREE.BufferAttribute(new Float32Array(count * 2), 2));
      }
      for (const attr of Object.keys(ng.attributes)) {
        if (attr !== "position" && attr !== "normal" && attr !== "uv") ng.deleteAttribute(attr);
      }
    } else {
      for (const attr of Object.keys(ng.attributes)) {
        if (attr !== "position" && attr !== "normal") ng.deleteAttribute(attr);
      }
    }
    valid.push(ng);
    g.dispose();
  }
  if (valid.length === 0) return null;
  if (valid.length === 1) return valid[0];
  const merged = mergeGeometries(valid, false);
  for (const vg of valid) vg.dispose();
  return merged;
}

// Create a clean rounded-rectangle 2D Shape centered at (0, 0).
function roundedRectShape(w, d, radius) {
  const r = Math.min(radius, w * 0.48, d * 0.48);
  const hw = w / 2;
  const hd = d / 2;
  const s = new THREE.Shape();
  s.moveTo(-hw + r, -hd);
  s.lineTo(hw - r, -hd);
  s.quadraticCurveTo(hw, -hd, hw, -hd + r);
  s.lineTo(hw, hd - r);
  s.quadraticCurveTo(hw, hd, hw - r, hd);
  s.lineTo(-hw + r, hd);
  s.quadraticCurveTo(-hw, hd, -hw, hd - r);
  s.lineTo(-hw, -hd + r);
  s.quadraticCurveTo(-hw, -hd, -hw + r, -hd);
  return s;
}

// Build a smooth closed organic THREE.Shape from world [x, z] control points.
// Negates z to y so rotating the extruded geometry -PI/2 around X preserves exact world (x, z)!
function organicWorldShape(ptsXZ, samples = 56, scale = 1.0, centerX = 0, centerZ = 0) {
  const v2 = ptsXZ.map(([x, z]) => new THREE.Vector2(
    centerX + (x - centerX) * scale,
    -(centerZ + (z - centerZ) * scale),
  ));
  const curve = new THREE.SplineCurve([...v2, v2[0]]);
  curve.closed = true;
  const sampled = curve.getPoints(samples);
  sampled.pop();
  const shape = new THREE.Shape();
  shape.moveTo(sampled[0].x, sampled[0].y);
  for (let i = 1; i < sampled.length; i++) shape.lineTo(sampled[i].x, sampled[i].y);
  shape.closePath();
  return shape;
}

// Extrude a world-space organic landmass stratum with top strictly at y = topY.
function createOrganicStratumGeometry(ptsXZ, topY, totalHeight, {
  samples = 56,
  scale = 1.0,
  centerX = 0,
  centerZ = 0,
  bevelSize = 0.14,
  bevelThickness = 0.045,
  bevelSegments = 2,
} = {}) {
  const coreDepth = Math.max(0.015, totalHeight - bevelThickness * 2);
  const shape = organicWorldShape(ptsXZ, samples, scale, centerX, centerZ);
  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: coreDepth,
    bevelEnabled: bevelSize > 0 && bevelThickness > 0,
    bevelSegments,
    steps: 1,
    bevelSize,
    bevelThickness,
    curveSegments: 4,
  });
  geo.rotateX(-Math.PI / 2);
  geo.computeBoundingBox();
  const shiftY = topY - geo.boundingBox.max.y;
  geo.translate(0, shiftY, 0);
  geo.computeVertexNormals();
  return geo;
}

// Create a horizontally-oriented beveled slab whose TOP face lies strictly at y = topY.
function createBeveledSlabGeometry(w, d, totalHeight, {
  radius = 0.22,
  bevelSize = 0.032,
  bevelThickness = 0.024,
  bevelSegments = 2,
  curveSegments = 6,
  x = 0,
  y = 0,
  z = 0,
} = {}) {
  const innerW = Math.max(0.08, w - bevelSize * 2);
  const innerD = Math.max(0.08, d - bevelSize * 2);
  const coreDepth = Math.max(0.01, totalHeight - bevelThickness * 2);
  const shape = roundedRectShape(innerW, innerD, Math.max(0.02, radius - bevelSize));
  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: coreDepth,
    bevelEnabled: true,
    bevelSegments,
    steps: 1,
    bevelSize,
    bevelThickness,
    curveSegments,
  });
  geo.rotateX(-Math.PI / 2);
  geo.computeBoundingBox();
  const shiftY = y - geo.boundingBox.max.y;
  geo.translate(x, shiftY, z);
  geo.computeVertexNormals();
  return geo;
}

// Create a hollow rounded-rect bevel ring (for subtle architectural surface frames / shadow seams)
function createRoundedFrameGeometry(outerW, outerD, strokeW, height, radius = 0.2, curveSegments = 6, x = 0, y = 0, z = 0) {
  const outer = roundedRectShape(outerW, outerD, radius);
  const innerW = Math.max(0.05, outerW - strokeW * 2);
  const innerD = Math.max(0.05, outerD - strokeW * 2);
  const innerR = Math.max(0.02, radius - strokeW);
  const hole = roundedRectShape(innerW, innerD, innerR);
  outer.holes.push(hole);
  const geo = new THREE.ExtrudeGeometry(outer, {
    depth: height,
    bevelEnabled: false,
    curveSegments,
  });
  geo.rotateX(-Math.PI / 2);
  geo.computeBoundingBox();
  geo.translate(x, y - geo.boundingBox.min.y, z);
  geo.computeVertexNormals();
  return geo;
}

// Create a subtle organic flattened moss/grass mound placed strictly outside device slots
function createGrassMoundGeometry(rx, ry, rz, x, baseY, z, seed = 1) {
  const rand = mulberry32(seed);
  const geo = new THREE.SphereGeometry(1, 14, 7, 0, Math.PI * 2, 0, Math.PI * 0.56);
  const pos = geo.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    let px = pos.getX(i);
    let py = pos.getY(i);
    let pz = pos.getZ(i);
    const angle = Math.atan2(pz, px);
    const warp = 1 + 0.08 * Math.sin(angle * 3 + seed) + 0.05 * Math.cos(angle * 2 - seed * 0.7) + (rand() - 0.5) * 0.025;
    px *= rx * warp;
    pz *= rz * warp;
    py = Math.max(0, py) * ry * (1 + 0.08 * Math.sin(px * 1.3 + pz * 1.1));
    pos.setXYZ(i, px + x, py + baseY, pz + z);
  }
  geo.computeVertexNormals();
  return geo;
}

// Low-poly stylized coastal boulder (shared prototype for InstancedMesh)
function createBoulderPrototype(seed = 42) {
  const rand = mulberry32(seed);
  const geo = new THREE.IcosahedronGeometry(1, 1);
  const pos = geo.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i);
    const y = pos.getY(i);
    const z = pos.getZ(i);
    // Deterministic displacement keyed to normalized direction so shared vertices stay watertight
    const h = Math.sin(x * 3.7 + y * 2.3) * 0.12 + Math.cos(z * 4.1 - x * 1.9) * 0.10 + (rand() - 0.5) * 0.01;
    const flatY = y < 0 ? y * 0.42 : y * 0.68;
    const s = 0.92 + h;
    pos.setXYZ(i, x * s * 1.16, flatY * s, z * s * 0.94);
  }
  const nonIdx = geo.toNonIndexed();
  geo.dispose();
  nonIdx.computeBoundingBox();
  nonIdx.translate(0, -nonIdx.boundingBox.min.y * 0.72, 0);
  nonIdx.computeVertexNormals();
  return nonIdx;
}

// Refined minimalist architectural conifer tier (softly fluted cone for calm scale-model silhouette)
function createFoliageTierGeometry() {
  const geo = new THREE.ConeGeometry(1, 1, 7, 1);
  const pos = geo.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i);
    const y = pos.getY(i);
    const z = pos.getZ(i);
    if (y < 0.0) {
      const ang = Math.atan2(z, x);
      const flute = 1 + 0.09 * Math.sin(ang * 7);
      pos.setXYZ(i, x * flute, y, z * flute);
    }
  }
  geo.translate(0, 0.5, 0);
  const flat = geo.toNonIndexed();
  geo.dispose();
  flat.computeVertexNormals();
  return flat;
}

// Shared island contour definitions in world [x, z] (preserve exact strait between remote x<=-5.9 and main x>=-5.4!)
const MAIN_ISLAND_CONTOUR = [
  [-5.65, -2.55], [-5.25, -3.72], [-3.75, -3.96], [-1.30, -3.92],
  [0.10, -4.16],  [1.45, -3.90],  [3.95, -3.95],  [5.72, -3.65],
  [6.18, -2.68],  [5.94, -1.68],  [5.74, -0.50],  [5.76, 1.05],
  [5.84, 2.35],   [5.64, 3.55],   [4.45, 3.82],   [2.10, 3.74],
  [-0.25, 3.82],  [-3.15, 3.80],  [-5.10, 3.52],  [-5.52, 2.48],
  [-5.26, 0.90],  [-5.24, -0.85],
];

const REMOTE_ISLAND_CONTOUR = [
  [-10.12, -2.05], [-9.65, -3.28], [-8.05, -3.52], [-6.58, -3.12],
  [-6.02, -2.05],  [-5.96, -0.25], [-6.00, 1.65],  [-6.48, 2.74],
  [-8.05, 2.94],   [-9.55, 2.66],  [-10.18, 1.62], [-10.06, -0.20],
];

// Curated distant horizon islets across all 360° azimuths (low, calm, softly framed away from top HUD badges!)
const DISTANT_ISLANDS = [
  { x: -16.2, z: -10.8, sx: 4.1, sz: 2.3, h: 0.68, rot: 0.34, trees: 2, rocks: 3, seed: 101 },
  { x: -3.2,  z: -16.8, sx: 4.8, sz: 2.2, h: 0.56, rot: -0.14, trees: 2, rocks: 2, seed: 202 },
  { x: 12.8,  z: -11.4, sx: 3.9, sz: 2.2, h: 0.64, rot: 0.52, trees: 2, rocks: 2, seed: 303 },
  { x: 17.6,  z: 4.8,   sx: 2.9, sz: 2.1, h: 0.42, rot: -0.45, trees: 1, rocks: 2, seed: 404 },
  { x: 12.4,  z: 14.2,  sx: 3.4, sz: 2.0, h: 0.38, rot: 0.22, trees: 1, rocks: 2, seed: 505 },
  { x: -15.4, z: 10.6,  sx: 3.6, sz: 2.1, h: 0.50, rot: -0.28, trees: 2, rocks: 2, seed: 606 },
];

// Subtle flattened coastal moss shelves (strictly outside every device slot, DNS marker, & overflow grid!)
const MOUND_SPECS = [
  // Main NW headland
  { rx: 0.80, ry: 0.095, rz: 0.90, x: -5.32, y: -0.028, z: -2.65, seed: 11 },
  // Main N ridge (between living & study, behind z=-3.45)
  { rx: 0.88, ry: 0.088, rz: 0.42, x: 0.08,  y: -0.028, z: -3.82, seed: 17 },
  // Main NE coastal shelf (north of DNS beacons at x=6.35, z=±0.575)
  { rx: 0.70, ry: 0.085, rz: 0.74, x: 5.74,  y: -0.028, z: -2.92, seed: 23 },
  // Main SW pebble nook (low windswept turf, paired with stones so never reads as an egg)
  { rx: 0.44, ry: 0.052, rz: 0.54, x: -5.24, y: -0.028, z: 2.60, seed: 29 },
  // Remote N cove tip
  { rx: 0.94, ry: 0.088, rz: 0.44, x: -8.12, y: -0.028, z: -3.14, seed: 37 },
  // Remote SW tip (low subtle patch anchored by shore rocks)
  { rx: 0.42, ry: 0.048, rz: 0.48, x: -9.76, y: -0.028, z: 1.88, seed: 41 },
];

// Safe sparse grouped trees on outer headlands (height <= 0.78m, zero occlusion on devices/labels/overflow!)
const NEAR_TREE_SPECS = [
  // Main NW headland cluster (3 trees)
  { x: -5.42, y: 0.05, z: -2.85, h: 0.68, r: 0.24, tone: 0, tiers: 3 },
  { x: -5.24, y: 0.04, z: -2.42, h: 0.50, r: 0.19, tone: 2, tiers: 2 },
  { x: -5.56, y: 0.02, z: -2.18, h: 0.42, r: 0.16, tone: 1, tiers: 2 },
  // Main N gap cluster (2 low trees tucked between living & study behind AP shelf)
  { x: 0.06,  y: 0.05, z: -3.86, h: 0.54, r: 0.20, tone: 1, tiers: 3 },
  { x: 0.42,  y: 0.03, z: -3.76, h: 0.39, r: 0.15, tone: 2, tiers: 2 },
  // Main NE rock shelf cluster (2 trees, far north of DNS 53 / 1053)
  { x: 5.82,  y: 0.05, z: -3.02, h: 0.62, r: 0.22, tone: 0, tiers: 3 },
  { x: 5.62,  y: 0.03, z: -2.62, h: 0.42, r: 0.16, tone: 2, tiers: 2 },
  // Remote N cove cluster (2 trees)
  { x: -8.38, y: 0.05, z: -3.18, h: 0.58, r: 0.21, tone: 0, tiers: 3 },
  { x: -7.90, y: 0.04, z: -3.12, h: 0.41, r: 0.15, tone: 2, tiers: 2 },
];

// Safe coastal boulders & pebbles hugging rock shelves and headlands
const NEAR_BOULDER_SPECS = [
  // Main NW headland shore
  { x: -5.72, y: -0.22, z: -3.05, sx: 0.34, sy: 0.22, sz: 0.28, ry: 0.6, tone: 0 },
  { x: -5.66, y: -0.14, z: -1.86, sx: 0.22, sy: 0.15, sz: 0.18, ry: 1.8, tone: 1 },
  { x: -5.06, y: -0.02, z: -3.35, sx: 0.20, sy: 0.12, sz: 0.16, ry: 2.3, tone: 1 },
  // Main N ridge
  { x: -0.38, y: -0.04, z: -3.86, sx: 0.24, sy: 0.14, sz: 0.19, ry: 0.9, tone: 0 },
  { x: 0.58,  y: -0.16, z: -3.96, sx: 0.19, sy: 0.13, sz: 0.17, ry: 2.1, tone: 2 },
  // Main NE coastal rocks
  { x: 6.18,  y: -0.24, z: -2.42, sx: 0.36, sy: 0.21, sz: 0.26, ry: 0.4, tone: 0 },
  { x: 5.95,  y: -0.16, z: -3.48, sx: 0.24, sy: 0.15, sz: 0.22, ry: 1.5, tone: 1 },
  { x: 5.88,  y: -0.28, z: -1.62, sx: 0.20, sy: 0.14, sz: 0.18, ry: 2.8, tone: 2 },
  // Main SW nook (low coastal rock pair grounding the turf patch)
  { x: -5.42, y: -0.22, z: 2.75,  sx: 0.30, sy: 0.16, sz: 0.24, ry: 0.7, tone: 0 },
  { x: -5.16, y: -0.05, z: 2.78,  sx: 0.22, sy: 0.13, sz: 0.17, ry: 2.4, tone: 1 },
  { x: -5.34, y: -0.04, z: 2.38,  sx: 0.16, sy: 0.10, sz: 0.14, ry: 1.5, tone: 2 },
  { x: -5.36, y: -0.28, z: 1.85,  sx: 0.18, sy: 0.11, sz: 0.15, ry: 1.1, tone: 2 },
  // Main front coastline subtle tide pebbles (very low, zero blocking of south edge/labels!)
  { x: -0.92, y: -0.28, z: 3.92,  sx: 0.26, sy: 0.10, sz: 0.16, ry: 0.3, tone: 1 },
  { x: -0.58, y: -0.30, z: 3.96,  sx: 0.17, sy: 0.08, sz: 0.13, ry: 1.4, tone: 0 },
  { x: 4.92,  y: -0.28, z: 3.84,  sx: 0.24, sy: 0.10, sz: 0.17, ry: 2.1, tone: 1 },
  // Main SE subtle tidal stone (kept clear of 31-dev overflow z>=4.35!)
  { x: 5.82,  y: -0.28, z: 3.18,  sx: 0.24, sy: 0.14, sz: 0.20, ry: 0.8, tone: 0 },
  // Remote island coastal stones
  { x: -9.85, y: -0.24, z: -2.65, sx: 0.32, sy: 0.19, sz: 0.24, ry: 0.5, tone: 0 },
  { x: -7.12, y: -0.18, z: -3.22, sx: 0.22, sy: 0.14, sz: 0.18, ry: 1.9, tone: 1 },
  { x: -9.98, y: -0.22, z: 2.02,  sx: 0.28, sy: 0.17, sz: 0.22, ry: 1.2, tone: 0 },
  { x: -9.68, y: -0.05, z: 2.04,  sx: 0.21, sy: 0.12, sz: 0.17, ry: 2.6, tone: 2 },
  { x: -9.78, y: -0.04, z: 1.66,  sx: 0.14, sy: 0.09, sz: 0.12, ry: 0.6, tone: 1 },
  { x: -6.22, y: -0.29, z: 2.42,  sx: 0.20, sy: 0.12, sz: 0.18, ry: 0.3, tone: 1 },
  // Subtle natural tidal rocks in the water strait between Remote & Main (zero fake link!)
  { x: -5.66, y: -0.32, z: 0.35,  sx: 0.20, sy: 0.11, sz: 0.15, ry: 0.9, tone: 2 },
  { x: -5.74, y: -0.32, z: -0.78, sx: 0.15, sy: 0.09, sz: 0.12, ry: 2.0, tone: 0 },
];

// Restrained coastal palettes tuned separately for Light ("Morning Coastal Mist") and Dark ("Quiet Dusk Archipelago")
function getPalette(dark) {
  if (dark) {
    return {
      // Atmosphere & calm fjord water
      bgTop: 0x0b1320,
      bgMid: 0x162436,
      bgBot: 0x0d1827,
      fogColor: 0x162436,
      waterDeep: 0x0e1a2a,
      waterShallow: 0x1f3849,
      waterGlint: 0x6282a2,
      shoreFoam: 0x456178,
      shoreFoamOpacity: 0.28,
      // Landform strata
      shoreShelf: 0x1b2531,
      rockMid: 0x263443,
      plateauCap: 0x24313f,
      mossHill: 0x273c35,
      distantRock: 0x1e2b3b,
      distantCap: 0x243632,
      boulderTones: [0x2f3e4f, 0x263342, 0x3a4a5c],
      barkColor: 0x3f3c3a,
      foliageTones: [0x274038, 0x1e342d, 0x334d42],
      // Architectural zone terraces (cleanly quieter basalt-slate so hardware models pop!)
      zoneLiving: 0x283446,
      zoneStudy: 0x243042,
      zoneEntry: 0x222d3d,
      zoneUnassigned: 0x1e2836,
      zoneRemote: 0x233145,
      // Elevated precision pedestals
      terraceTop: 0x334157,
      terraceSide: 0x182230,
      accentDeck: 0x36465d,
      metalTrim: 0x6f839e,
      metalDark: 0x34445b,
      seamGroove: 0x111a28,
      subtleBorder: 0x5b708b,
      collarPrimary: 0xa4b6ce,
      collarPrimaryInner: 0x263345,
      collarSecondary: 0x8094af,
      overflowTop: 0x2b384b,
      overflowBase: 0x1a2432,
      shadowOpacity: 0.38,
    };
  }
  return {
    // Morning coastal mist & calm harbor water (richer depth separation, still calm & low-saturation)
    bgTop: 0xc2d2e1,
    bgMid: 0xdfe8ec,
    bgBot: 0xb7ccd6,
    fogColor: 0xdfe8ec,
    waterDeep: 0x9eb8c7,
    waterShallow: 0xb4d1cf,
    waterGlint: 0xf4f8fa,
    shoreFoam: 0xf0f6f5,
    shoreFoamOpacity: 0.44,
    // Landform strata (weathered coastal limestone + warm sandstone shore + muted sage moss)
    shoreShelf: 0xa8a396,
    rockMid: 0x849099,
    plateauCap: 0xbac2be,
    mossHill: 0x82967c,
    distantRock: 0xa7b4bd,
    distantCap: 0x9faf9d,
    boulderTones: [0x7c878e, 0x91999b, 0x707b82],
    barkColor: 0x756a5f,
    foliageTones: [0x5e7863, 0x4f6858, 0x718870],
    // Architectural honed mineral terraces (subtle value separation, bright hardware pops!)
    zoneLiving: 0xdde3e8,
    zoneStudy: 0xd6dde4,
    zoneEntry: 0xdae0e6,
    zoneUnassigned: 0xd2d9e0,
    zoneRemote: 0xd5dfe5,
    // Elevated precision pedestals
    terraceTop: 0xedf0f2,
    terraceSide: 0x8e99a6,
    accentDeck: 0xe6ebee,
    metalTrim: 0x8795a5,
    metalDark: 0x62707f,
    seamGroove: 0x97a3b0,
    subtleBorder: 0x778696,
    collarPrimary: 0x576779,
    collarPrimaryInner: 0xc2cdd8,
    collarSecondary: 0x748496,
    overflowTop: 0xd0d7de,
    overflowBase: 0x838f99,
    shadowOpacity: 0.22,
  };
}

// Create a soft coastal vertical mist backdrop dome (no external HDRI, zero noisy photos)
export function createStudioBackdrop(dark) {
  const pal = getPalette(dark);
  const mat = new THREE.ShaderMaterial({
    side: THREE.BackSide,
    depthWrite: false,
    fog: false,
    uniforms: {
      uTop: { value: new THREE.Color(pal.bgTop) },
      uMid: { value: new THREE.Color(pal.bgMid) },
      uBot: { value: new THREE.Color(pal.bgBot) },
    },
    vertexShader: `
      varying vec3 vWorldPos;
      void main() {
        vec4 wp = modelMatrix * vec4(position, 1.0);
        vWorldPos = wp.xyz;
        gl_Position = projectionMatrix * viewMatrix * wp;
      }
    `,
    fragmentShader: `
      uniform vec3 uTop;
      uniform vec3 uMid;
      uniform vec3 uBot;
      varying vec3 vWorldPos;
      void main() {
        vec3 n = normalize(vWorldPos);
        float h = clamp(n.y * 0.5 + 0.5, 0.0, 1.0);
        vec3 col = h < 0.50
          ? mix(uBot, uMid, smoothstep(0.24, 0.50, h))
          : mix(uMid, uTop, smoothstep(0.50, 0.88, h));
        gl_FragColor = vec4(col, 1.0);
        #include <colorspace_fragment>
      }
    `,
  });
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(72, 24, 16), mat);
  mesh.name = "concept-studio-backdrop";
  mesh.frustumCulled = false;
  mesh.renderOrder = -12;
  return mesh;
}

// Calm watercolor-slate water surface with soft shoreline halos, subtle sheen, and seamless horizon fog fade
function createWaterMesh(dark) {
  const pal = getPalette(dark);
  const mat = new THREE.ShaderMaterial({
    transparent: false,
    depthWrite: true,
    uniforms: {
      uDeep: { value: new THREE.Color(pal.waterDeep) },
      uShallow: { value: new THREE.Color(pal.waterShallow) },
      uGlint: { value: new THREE.Color(pal.waterGlint) },
      uFoam: { value: new THREE.Color(pal.shoreFoam) },
      uFoamOpacity: { value: pal.shoreFoamOpacity },
      uFogColor: { value: new THREE.Color(pal.fogColor) },
      uSunDir: { value: new THREE.Vector3(10, 15, 11).normalize() },
      uShowRemote: { value: 1.0 },
    },
    vertexShader: `
      varying vec3 vWorldPos;
      void main() {
        vec4 wp = modelMatrix * vec4(position, 1.0);
        vWorldPos = wp.xyz;
        gl_Position = projectionMatrix * viewMatrix * wp;
      }
    `,
    fragmentShader: `
      uniform vec3 uDeep;
      uniform vec3 uShallow;
      uniform vec3 uGlint;
      uniform vec3 uFoam;
      uniform float uFoamOpacity;
      uniform vec3 uFogColor;
      uniform vec3 uSunDir;
      uniform float uShowRemote;
      varying vec3 vWorldPos;

      float sdEllipse(vec2 p, vec2 c, vec2 r) {
        vec2 q = (p - c) / r;
        return (length(q) - 1.0) * min(r.x, r.y);
      }

      void main() {
        vec2 p = vWorldPos.xz;
        // Soft coastal shoal distance around Main & (optional) Remote islands
        float dMain = sdEllipse(p, vec2(0.25, -0.08), vec2(5.95, 4.15));
        float dRemote = sdEllipse(p, vec2(-8.05, -0.22), vec2(2.35, 3.35));
        float dShore = uShowRemote > 0.5 ? min(dMain, dRemote) : dMain;

        // Very gentle distant shoal brighten
        float shoal = 1.0 - smoothstep(-0.2, 4.2, dShore);
        float nearRing = 1.0 - smoothstep(0.0, 1.15, max(0.0, dShore));

        // Ultra-subtle ripple bands hugging shoreline & calm horizontal water striations
        float waveA = sin(p.x * 0.42 + p.y * 0.65) * 0.5 + 0.5;
        float waveB = sin(p.x * 0.95 - p.y * 0.52 + 1.4) * 0.5 + 0.5;
        float band = mix(waveA, waveB, 0.45);
        float shoreRipple = smoothstep(0.65, 1.0, sin(dShore * 5.2) * 0.5 + 0.5)
          * (1.0 - smoothstep(0.0, 1.45, max(0.0, dShore)))
          * smoothstep(-0.15, 0.12, dShore);

        vec3 col = mix(uDeep, uShallow, shoal * 0.72 + nearRing * 0.18);
        col = mix(col, uGlint, band * 0.035);

        // Restrained directional sky-glint sheen (broad satin reflection, zero harsh sparkle)
        vec3 viewDir = normalize(cameraPosition - vWorldPos);
        vec3 halfVec = normalize(uSunDir + viewDir);
        float spec = pow(max(halfVec.y, 0.0), 34.0);
        col = mix(col, uGlint, spec * 0.10);

        // Delicate quiet shoreline mist-foam ripple
        col = mix(col, uFoam, shoreRipple * uFoamOpacity);

        // Seamless radial horizon mist fade so water dissolves cleanly into sky dome at 360°
        float r = length(p);
        float horizonFade = smoothstep(18.0, 56.0, r);
        col = mix(col, uFogColor, horizonFade);

        gl_FragColor = vec4(col, 1.0);
        #include <colorspace_fragment>
      }
    `,
  });
  const mesh = new THREE.Mesh(new THREE.CircleGeometry(70, 64), mat);
  mesh.rotation.x = -Math.PI / 2;
  mesh.position.y = CONCEPT_ELEVATIONS.waterY;
  mesh.name = "concept-water-surface";
  mesh.receiveShadow = false;
  mesh.castShadow = false;
  mesh.renderOrder = -2;
  return mesh;
}

// Apply cohesive light/dark lighting, fog, sky dome & water tuning for the archipelago scene
export function applyConceptTheme(scene, lights, dark) {
  if (!scene) return;
  const pal = getPalette(dark);
  scene.background = new THREE.Color(pal.bgMid);
  // Start fog just behind the foreground cluster (camera≈23–28m) so distant islets soften dreamily
  if (scene.fog && scene.fog.isFog) {
    scene.fog.color.setHex(pal.fogColor);
    scene.fog.near = 28;
    scene.fog.far = 58;
  } else {
    scene.fog = new THREE.Fog(pal.fogColor, 28, 58);
  }
  scene.environmentIntensity = dark ? 0.94 : 0.80;

  if (lights?.hemiLight) {
    lights.hemiLight.color.setHex(dark ? 0xc2d4ec : 0xf0f6fc);
    lights.hemiLight.groundColor.setHex(dark ? 0x162230 : 0x8b9ca6);
    lights.hemiLight.intensity = dark ? 0.68 : 0.78;
  }
  if (lights?.keyLight) {
    lights.keyLight.color.setHex(dark ? 0xe7effa : 0xfff6e8);
    lights.keyLight.intensity = dark ? 1.66 : 1.78;
    lights.keyLight.shadow.radius = 3.2;
    // Keep shadow frustum generous enough for outer headlands and 31-device stepping stones
    lights.keyLight.shadow.camera.left = -13;
    lights.keyLight.shadow.camera.right = 12;
    lights.keyLight.shadow.camera.top = 10;
    lights.keyLight.shadow.camera.bottom = -11;
    lights.keyLight.shadow.camera.updateProjectionMatrix();
  }
  if (lights?.rimLight) {
    lights.rimLight.color.setHex(dark ? 0x8db0d6 : 0xcde0f2);
    lights.rimLight.intensity = dark ? 0.94 : 0.66;
  }
  if (lights?.fillLight) {
    lights.fillLight.color.setHex(dark ? 0xcadbee : 0xf1f6fb);
    lights.fillLight.intensity = dark ? 0.48 : 0.58;
  }

  const existingDome = scene.getObjectByName("concept-studio-backdrop");
  if (existingDome?.material?.uniforms) {
    existingDome.material.uniforms.uTop.value.setHex(pal.bgTop);
    existingDome.material.uniforms.uMid.value.setHex(pal.bgMid);
    existingDome.material.uniforms.uBot.value.setHex(pal.bgBot);
  }
  const existingWater = scene.getObjectByName("concept-water-surface");
  if (existingWater?.material?.uniforms) {
    existingWater.material.uniforms.uDeep.value.setHex(pal.waterDeep);
    existingWater.material.uniforms.uShallow.value.setHex(pal.waterShallow);
    existingWater.material.uniforms.uGlint.value.setHex(pal.waterGlint);
    existingWater.material.uniforms.uFoam.value.setHex(pal.shoreFoam);
    existingWater.material.uniforms.uFoamOpacity.value = pal.shoreFoamOpacity;
    existingWater.material.uniforms.uFogColor.value.setHex(pal.fogColor);
  }
}

// Dispose geometries/materials in a group cleanly (handles InstancedMesh, skips shared cached bump texture)
export function disposeConceptGroup(group) {
  if (!group) return;
  const geoms = new Set();
  const mats = new Set();
  group.traverse((obj) => {
    if (obj.geometry) geoms.add(obj.geometry);
    if (obj.material) {
      if (Array.isArray(obj.material)) obj.material.forEach((m) => mats.add(m));
      else mats.add(obj.material);
    }
  });
  while (group.children.length > 0) group.remove(group.children[0]);
  for (const g of geoms) g.dispose();
  for (const m of mats) m.dispose();
}

// Grounded coastal slate stepping-stone pad for overflow devices (31+ devices sit cleanly in calm water!)
export function createOverflowPadMesh(dark) {
  const pal = getPalette(dark);
  const group = new THREE.Group();
  group.name = "overflow-pad";

  const topGeo = createBeveledSlabGeometry(1.06, 1.06, 0.11, {
    radius: 0.24,
    bevelSize: 0.032,
    bevelThickness: 0.022,
    bevelSegments: 2,
    curveSegments: 5,
    y: 0.0,
  });
  const topMat = new THREE.MeshStandardMaterial({
    color: pal.overflowTop,
    roughness: 0.72,
    metalness: 0.08,
  });
  const topMesh = new THREE.Mesh(topGeo, topMat);
  topMesh.receiveShadow = true;
  topMesh.castShadow = true;

  // Tapered rock plinth anchoring the stepping pad down into calm water (y = -0.36)
  const baseGeo = createBeveledSlabGeometry(0.94, 0.94, 0.28, {
    radius: 0.26,
    bevelSize: 0.035,
    bevelThickness: 0.025,
    bevelSegments: 1,
    curveSegments: 4,
    y: -0.095,
  });
  const baseMat = new THREE.MeshStandardMaterial({
    color: pal.overflowBase,
    roughness: 0.88,
    metalness: 0.04,
  });
  const baseMesh = new THREE.Mesh(baseGeo, baseMat);
  baseMesh.receiveShadow = true;
  baseMesh.castShadow = false;

  group.add(topMesh, baseMesh);
  return group;
}

// Resolve which world positions should display subtle neutral anchor collars.
// Strictly honors trusted roles (confirmed/manual main_router or proxy_node) —
// or demo's router/mint in demo mode only. Never fabricates business identity from slot position.
function resolveAnchorCollars({ devices, posMap, overviewMode, getExplicitPrimaryRoles }) {
  const primaries = [];
  const secondaries = [];
  if (!Array.isArray(devices) || !posMap) return { primaries, secondaries };

  for (const dev of devices) {
    const pos = posMap.get(dev.id);
    if (!pos) continue;
    let isPrimary = false;
    let isSecondary = false;

    if (typeof getExplicitPrimaryRoles === "function") {
      const explicit = getExplicitPrimaryRoles(dev);
      const confirmed = explicit?.confirmed || [];
      if (confirmed.some((r) => r.role === "main_router")) isPrimary = true;
      else if (confirmed.some((r) => r.role === "proxy_node")) isSecondary = true;
    }

    if (!isPrimary && !isSecondary && overviewMode === "demo") {
      if (dev.id === "router") isPrimary = true;
      else if (dev.id === "mint") isSecondary = true;
    }

    if (isPrimary) primaries.push({ id: dev.id, x: pos.x, y: pos.y, z: pos.z });
    else if (isSecondary) secondaries.push({ id: dev.id, x: pos.x, y: pos.y, z: pos.z });
  }
  return { primaries, secondaries };
}

// Build / rebuild the neutral role anchor collars inside a dedicated sub-group (merged for low draw calls)
export function updateConceptAnchors(archGroup, {
  dark = false,
  devices = [],
  posMap = null,
  overviewMode = "live",
  getExplicitPrimaryRoles = null,
} = {}) {
  if (!archGroup) return;
  let collarGroup = archGroup.getObjectByName("concept-anchor-collars");
  if (collarGroup) {
    disposeConceptGroup(collarGroup);
  } else {
    collarGroup = new THREE.Group();
    collarGroup.name = "concept-anchor-collars";
    archGroup.add(collarGroup);
  }

  const pal = getPalette(dark);
  const { primaries, secondaries } = resolveAnchorCollars({
    devices,
    posMap,
    overviewMode,
    getExplicitPrimaryRoles,
  });

  const primaryMetalGeoms = [];
  const primaryInlayGeoms = [];
  const secondaryMetalGeoms = [];

  for (const p of primaries) {
    const outer = new THREE.RingGeometry(0.55, 0.63, 48);
    outer.rotateX(-Math.PI / 2);
    outer.translate(p.x, p.y + 0.004, p.z);
    primaryMetalGeoms.push(outer);

    const lip = new THREE.TorusGeometry(0.63, 0.011, 8, 48);
    lip.rotateX(Math.PI / 2);
    lip.translate(p.x, p.y + 0.008, p.z);
    primaryMetalGeoms.push(lip);

    const groove = new THREE.RingGeometry(0.50, 0.55, 48);
    groove.rotateX(-Math.PI / 2);
    groove.translate(p.x, p.y + 0.003, p.z);
    primaryInlayGeoms.push(groove);
  }

  for (const s of secondaries) {
    secondaryMetalGeoms.push(createRoundedFrameGeometry(1.12, 0.96, 0.036, 0.012, 0.16, 6, s.x, s.y + 0.001, s.z));
  }

  const pMetalMerged = safeMergeGeometries(primaryMetalGeoms);
  if (pMetalMerged) {
    const m = new THREE.Mesh(pMetalMerged, new THREE.MeshStandardMaterial({
      color: pal.collarPrimary,
      roughness: 0.34,
      metalness: 0.62,
    }));
    m.receiveShadow = true;
    collarGroup.add(m);
  }
  const pInlayMerged = safeMergeGeometries(primaryInlayGeoms);
  if (pInlayMerged) {
    const m = new THREE.Mesh(pInlayMerged, new THREE.MeshStandardMaterial({
      color: pal.collarPrimaryInner,
      roughness: 0.76,
      metalness: 0.10,
    }));
    m.receiveShadow = true;
    collarGroup.add(m);
  }
  const sMetalMerged = safeMergeGeometries(secondaryMetalGeoms);
  if (sMetalMerged) {
    const m = new THREE.Mesh(sMetalMerged, new THREE.MeshStandardMaterial({
      color: pal.collarSecondary,
      roughness: 0.40,
      metalness: 0.52,
    }));
    m.receiveShadow = true;
    collarGroup.add(m);
  }
}

// Helper: generate irregular circular rock polygon in world XZ for distant horizon islets
function distantIslandPoints(spec) {
  const rand = mulberry32(spec.seed);
  const pts = [];
  const count = 10;
  for (let i = 0; i < count; i++) {
    const ang = (i / count) * Math.PI * 2;
    const rad = 0.80 + rand() * 0.38;
    const lx = Math.cos(ang) * spec.sx * rad;
    const lz = Math.sin(ang) * spec.sz * rad;
    const cr = Math.cos(spec.rot);
    const sr = Math.sin(spec.rot);
    pts.push([
      spec.x + lx * cr - lz * sr,
      spec.z + lx * sr + lz * cr,
    ]);
  }
  return pts;
}

// Build the full miniature network archipelago concept scene inside archGroup.
export function buildConceptScene(archGroup, {
  dark = false,
  zones = CONCEPT_ZONES,
  devices = [],
  posMap = null,
  overviewMode = "live",
  getExplicitPrimaryRoles = null,
  scene = null,
  showRemote = true,
  derivedLayout = false,
  overflowBounds = null,
} = {}) {
  if (!archGroup) return null;
  disposeConceptGroup(archGroup);

  const pal = getPalette(dark);
  const bumpMap = getMicroBumpTexture();

  // Ensure sky mist dome exists and matches theme
  if (scene) {
    const prevDome = scene.getObjectByName("concept-studio-backdrop");
    if (!prevDome) {
      scene.add(createStudioBackdrop(dark));
    } else if (prevDome.material?.uniforms) {
      prevDome.material.uniforms.uTop.value.setHex(pal.bgTop);
      prevDome.material.uniforms.uMid.value.setHex(pal.bgMid);
      prevDome.material.uniforms.uBot.value.setHex(pal.bgBot);
    }
    if (scene.fog && scene.fog.isFog) {
      scene.fog.color.setHex(pal.fogColor);
      scene.fog.near = 28;
      scene.fog.far = 58;
    } else {
      scene.fog = new THREE.Fog(pal.fogColor, 28, 58);
    }
  }

  const makeMat = (color, roughness = 0.78, metalness = 0.04, useBump = true, bumpScale = 0.004) => new THREE.MeshStandardMaterial({
    color,
    roughness,
    metalness,
    bumpMap: useBump && bumpMap ? bumpMap : null,
    bumpScale: useBump && bumpMap ? bumpScale : 0,
  });

  // === 1. Calm horizon water surface & soft contact shadow receiver ===
  const waterMesh = createWaterMesh(dark);
  if (waterMesh.material?.uniforms?.uShowRemote) {
    waterMesh.material.uniforms.uShowRemote.value = showRemote ? 1.0 : 0.0;
  }
  archGroup.add(waterMesh);

  const groundShadow = new THREE.Mesh(
    new THREE.PlaneGeometry(46, 36),
    new THREE.ShadowMaterial({ opacity: pal.shadowOpacity }),
  );
  groundShadow.rotation.x = -Math.PI / 2;
  groundShadow.position.set(-1.2, CONCEPT_ELEVATIONS.groundShadowY, 0.8);
  groundShadow.receiveShadow = true;
  groundShadow.name = "concept-ground-shadow";
  groundShadow.renderOrder = -1;
  archGroup.add(groundShadow);

  // Buckets for static geometry merging (drastically lowers draw calls!)
  const shoreGeoms = [];
  const rockMidGeoms = [];
  const plateauGeoms = [];
  const mossGeoms = [];
  const distantRockGeoms = [];
  const distantCapGeoms = [];

  const terraceTopGeoms = [];
  const accentDeckGeoms = [];
  const terraceSideGeoms = [];
  const metalTrimGeoms = [];
  const metalDarkGeoms = [];
  const seamGrooveGeoms = [];

  const zoneBuckets = {
    living: [],
    study: [],
    entry: [],
    unassigned: [],
    remote: [],
  };

  // === 2. Sculpted Multi-Strata Main Archipelago Island ===
  // 2a) Wet shoreline sandstone/pebble shelf hugging calm water
  shoreGeoms.push(createOrganicStratumGeometry(MAIN_ISLAND_CONTOUR, -0.22, 0.16, {
    samples: 64, scale: 1.045, centerX: 0.25, centerZ: -0.05, bevelSize: 0.22, bevelThickness: 0.05, bevelSegments: 2,
  }));
  // 2b) Low weathered coastal rock stratum
  rockMidGeoms.push(createOrganicStratumGeometry(MAIN_ISLAND_CONTOUR, -0.105, 0.15, {
    samples: 60, scale: 1.005, centerX: 0.25, centerZ: -0.05, bevelSize: 0.14, bevelThickness: 0.036, bevelSegments: 2,
  }));
  // 2c) Upper mineral plateau cap right beneath the 4 precision architectural zone decks
  plateauGeoms.push(createOrganicStratumGeometry(MAIN_ISLAND_CONTOUR, -0.024, 0.10, {
    samples: 56, scale: 0.968, centerX: 0.25, centerZ: -0.05, bevelSize: 0.08, bevelThickness: 0.022, bevelSegments: 1,
  }));

  // === 3. Sculpted Multi-Strata Remote Satellite Island (shown only when occupied or in demo mode) ===
  if (showRemote) {
    shoreGeoms.push(createOrganicStratumGeometry(REMOTE_ISLAND_CONTOUR, -0.22, 0.16, {
      samples: 44, scale: 1.055, centerX: -8.05, centerZ: -0.22, bevelSize: 0.19, bevelThickness: 0.05, bevelSegments: 2,
    }));
    rockMidGeoms.push(createOrganicStratumGeometry(REMOTE_ISLAND_CONTOUR, -0.105, 0.15, {
      samples: 42, scale: 1.01, centerX: -8.05, centerZ: -0.22, bevelSize: 0.12, bevelThickness: 0.034, bevelSegments: 2,
    }));
    plateauGeoms.push(createOrganicStratumGeometry(REMOTE_ISLAND_CONTOUR, -0.024, 0.10, {
      samples: 40, scale: 0.962, centerX: -8.05, centerZ: -0.22, bevelSize: 0.07, bevelThickness: 0.022, bevelSegments: 1,
    }));
  }

  // === 4. Distant Isolated Horizon Islands (360° layered archipelago silhouettes) ===
  const distantTreeSpecs = [];
  const distantBoulderSpecs = [];
  for (const isl of DISTANT_ISLANDS) {
    const pts = distantIslandPoints(isl);
    distantRockGeoms.push(createOrganicStratumGeometry(pts, -0.10, 0.28, {
      samples: 26, scale: 1.06, centerX: isl.x, centerZ: isl.z, bevelSize: 0.22, bevelThickness: 0.07, bevelSegments: 1,
    }));
    distantRockGeoms.push(createOrganicStratumGeometry(pts, isl.h * 0.62, isl.h * 0.62 + 0.18, {
      samples: 24, scale: 0.78, centerX: isl.x, centerZ: isl.z, bevelSize: 0.16, bevelThickness: 0.06, bevelSegments: 1,
    }));
    distantCapGeoms.push(createOrganicStratumGeometry(pts, isl.h, 0.22, {
      samples: 22, scale: 0.56, centerX: isl.x, centerZ: isl.z, bevelSize: 0.10, bevelThickness: 0.045, bevelSegments: 1,
    }));

    const rand = mulberry32(isl.seed + 77);
    for (let t = 0; t < isl.trees; t++) {
      const ang = rand() * Math.PI * 2;
      const dist = 0.16 + rand() * 0.24;
      distantTreeSpecs.push({
        x: isl.x + Math.cos(ang) * isl.sx * dist,
        y: isl.h - 0.02,
        z: isl.z + Math.sin(ang) * isl.sz * dist,
        h: 0.72 + rand() * 0.52,
        r: 0.28 + rand() * 0.16,
        tone: t % 3,
        tiers: 2,
      });
    }
    for (let b = 0; b < isl.rocks; b++) {
      const ang = rand() * Math.PI * 2;
      const dist = 0.62 + rand() * 0.26;
      distantBoulderSpecs.push({
        x: isl.x + Math.cos(ang) * isl.sx * dist,
        y: -0.20,
        z: isl.z + Math.sin(ang) * isl.sz * dist,
        sx: 0.42 + rand() * 0.36,
        sy: 0.24 + rand() * 0.20,
        sz: 0.36 + rand() * 0.28,
        ry: rand() * Math.PI,
        tone: b % 3,
      });
    }
  }

  // === 5. Gentle Coastal Moss/Grass Mounds (merged) ===
  for (const m of MOUND_SPECS) {
    if (!showRemote && m.x < -5.9) continue;
    mossGeoms.push(createGrassMoundGeometry(m.rx, m.ry, m.rz, m.x, m.y, m.z, m.seed));
  }

  // === 6. Precision Architectural Zone Terraces (exact top y = 0.0, exact zone footprints!) ===
  const localTrayMeta = {
    living: { h: 0.09, inset: 0.16, r: 0.30 },
    study: { h: 0.09, inset: 0.16, r: 0.30 },
    entry: { h: 0.075, inset: 0.18, r: 0.28 },
    unassigned: { h: 0.065, inset: 0.18, r: 0.24 },
  };
  for (const z of Object.values(zones)) {
    if (z.key === "remote") continue;
    const m = localTrayMeta[z.key] || { h: 0.08, inset: 0.16, r: 0.26 };
    (zoneBuckets[z.key] || zoneBuckets.unassigned).push(
      createBeveledSlabGeometry(z.w - m.inset, z.d - m.inset, m.h, {
        radius: m.r, bevelSize: 0.032, bevelThickness: 0.022, bevelSegments: 2, curveSegments: 6,
        x: z.x, y: 0.0, z: z.z,
      }),
    );
    // Subtle dark recessed shadow reveal collar beneath each zone terrace
    seamGrooveGeoms.push(createBeveledSlabGeometry(z.w - m.inset + 0.03, z.d - m.inset + 0.03, 0.022, {
      radius: m.r + 0.01, bevelSize: 0.01, bevelThickness: 0.005, bevelSegments: 1, curveSegments: 5,
      x: z.x, y: -m.h + 0.014, z: z.z,
    }));
  }

  // Remote zone precision mineral terrace (top y = 0.0)
  const rm = zones.remote;
  if (showRemote) {
    zoneBuckets.remote.push(createBeveledSlabGeometry(rm.w - 0.14, rm.d - 0.14, 0.095, {
      radius: 0.38, bevelSize: 0.038, bevelThickness: 0.024, bevelSegments: 2, curveSegments: 7,
      x: rm.x, y: 0.0, z: rm.z,
    }));
    seamGrooveGeoms.push(createBeveledSlabGeometry(rm.w - 0.10, rm.d - 0.10, 0.022, {
      radius: 0.40, bevelSize: 0.01, bevelThickness: 0.005, bevelSegments: 1, curveSegments: 6,
      x: rm.x, y: -0.082, z: rm.z,
    }));
  }

  // Quiet monochrome architectural inset frames (NOT status lines!)
  const lv = zones.living;
  seamGrooveGeoms.push(createRoundedFrameGeometry(lv.w - 0.58, lv.d - 0.58, 0.015, 0.003, 0.20, 6, lv.x, 0.001, lv.z));
  const st = zones.study;
  seamGrooveGeoms.push(createRoundedFrameGeometry(st.w - 0.58, st.d - 0.58, 0.015, 0.003, 0.20, 6, st.x, 0.001, st.z));
  const en = zones.entry;
  seamGrooveGeoms.push(createRoundedFrameGeometry(en.w - 0.60, en.d - 0.60, 0.014, 0.003, 0.18, 6, en.x, 0.001, en.z));
  if (showRemote) {
    seamGrooveGeoms.push(createRoundedFrameGeometry(rm.w - 0.58, rm.d - 0.58, 0.015, 0.003, 0.26, 7, rm.x, 0.001, rm.z));
  }

  // Unassigned docking dimple rings (only for legacy fixed slots) + remote circular docking pads
  if (!derivedLayout) {
    for (const sx of [1.15, 2.30, 3.45, 4.60]) {
      const r = new THREE.RingGeometry(0.28, 0.305, 32);
      r.rotateX(-Math.PI / 2);
      r.translate(sx, 0.003, 2.45);
      seamGrooveGeoms.push(r);
    }
  }
  if (showRemote) {
    for (const rz of [-1.75, 0.05, 1.85]) {
      const r = new THREE.RingGeometry(0.46, 0.50, 40);
      r.rotateX(-Math.PI / 2);
      r.translate(rm.x, 0.003, rz);
      metalDarkGeoms.push(r);
    }
  }

  // === 7. Elevated Node Terraces (exact legacy support heights, ZERO walls/furniture!) ===
  // 7a) Living Main Core Cluster — exact top y = CONSOLE_TOP_Y (0.34)
  const consoleY = CONCEPT_ELEVATIONS.consoleTopY;
  terraceSideGeoms.push(createBeveledSlabGeometry(2.38, 0.68, 0.14, {
    radius: 0.16, bevelSize: 0.02, bevelThickness: 0.014, bevelSegments: 1, curveSegments: 5,
    x: -2.36, y: consoleY - 0.055, z: -2.05,
  }));
  metalTrimGeoms.push(createBeveledSlabGeometry(2.26, 0.56, 0.026, {
    radius: 0.12, bevelSize: 0.01, bevelThickness: 0.006, bevelSegments: 1, curveSegments: 4,
    x: -2.36, y: consoleY - 0.155, z: -2.05,
  }));

  // Left circular hero pedestal centered at console-left (-3.45, -2.05), exact top y = 0.34
  const heroPadPts = [
    new THREE.Vector2(0.0, -0.106),
    new THREE.Vector2(0.69, -0.106),
    new THREE.Vector2(0.76, -0.072),
    new THREE.Vector2(0.76, -0.020),
    new THREE.Vector2(0.73, 0.0),
    new THREE.Vector2(0.0, 0.0),
  ];
  const heroPadGeo = new THREE.LatheGeometry(heroPadPts, 48);
  heroPadGeo.translate(-3.45, consoleY, -2.05);
  accentDeckGeoms.push(heroPadGeo);

  const heroTrimGeo = new THREE.CylinderGeometry(0.705, 0.695, 0.036, 48);
  heroTrimGeo.translate(-3.45, consoleY - 0.122, -2.05);
  metalTrimGeoms.push(heroTrimGeo);

  const heroCoreGeo = new THREE.CylinderGeometry(0.56, 0.60, consoleY - 0.138, 40);
  heroCoreGeo.translate(-3.45, (consoleY - 0.138) / 2, -2.05);
  terraceSideGeoms.push(heroCoreGeo);

  // Right companion pad at console-right (-1.30, -2.05), exact top y = 0.34
  accentDeckGeoms.push(createBeveledSlabGeometry(1.24, 0.96, 0.11, {
    radius: 0.22, bevelSize: 0.028, bevelThickness: 0.02, bevelSegments: 2, curveSegments: 6,
    x: -1.30, y: consoleY, z: -2.05,
  }));
  metalTrimGeoms.push(createBeveledSlabGeometry(1.10, 0.82, 0.034, {
    radius: 0.18, bevelSize: 0.012, bevelThickness: 0.008, bevelSegments: 1, curveSegments: 5,
    x: -1.30, y: consoleY - 0.108, z: -2.05,
  }));
  terraceSideGeoms.push(createBeveledSlabGeometry(0.92, 0.64, consoleY - 0.138, {
    radius: 0.14, bevelSize: 0.014, bevelThickness: 0.01, bevelSegments: 1, curveSegments: 5,
    x: -1.30, y: consoleY - 0.138, z: -2.05,
  }));
  seamGrooveGeoms.push(createRoundedFrameGeometry(0.96, 0.68, 0.012, 0.002, 0.14, 6, -1.30, consoleY + 0.001, -2.05));

  // 7b) Cantilevered AP Micro-Shelf Riser — exact top y = wallShelfTopY (0.85) at (-2.35, -2.95)
  const shelfY = CONCEPT_ELEVATIONS.wallShelfTopY;
  terraceTopGeoms.push(createBeveledSlabGeometry(1.06, 0.64, 0.06, {
    radius: 0.18, bevelSize: 0.018, bevelThickness: 0.012, bevelSegments: 2, curveSegments: 6,
    x: -2.35, y: shelfY, z: -2.95,
  }));
  metalTrimGeoms.push(createBeveledSlabGeometry(0.92, 0.50, 0.024, {
    radius: 0.14, bevelSize: 0.01, bevelThickness: 0.006, bevelSegments: 1, curveSegments: 5,
    x: -2.35, y: shelfY - 0.058, z: -2.95,
  }));
  metalDarkGeoms.push(createBeveledSlabGeometry(0.28, 0.09, shelfY - 0.04, {
    radius: 0.035, bevelSize: 0.012, bevelThickness: 0.008, bevelSegments: 1, curveSegments: 4,
    x: -2.35, y: shelfY - 0.04, z: -3.25,
  }));
  metalTrimGeoms.push(createBeveledSlabGeometry(0.46, 0.24, 0.028, {
    radius: 0.06, bevelSize: 0.008, bevelThickness: 0.006, bevelSegments: 1, curveSegments: 4,
    x: -2.35, y: 0.028, z: -3.25,
  }));

  // 7c) Study Elevated Compute / Proxy Terrace — exact top y = DESK_TOP_Y (0.42)
  const deskY = CONCEPT_ELEVATIONS.deskTopY;
  terraceTopGeoms.push(createBeveledSlabGeometry(4.18, 2.24, 0.12, {
    radius: 0.24, bevelSize: 0.032, bevelThickness: 0.022, bevelSegments: 2, curveSegments: 6,
    x: 2.96, y: deskY, z: -1.08,
  }));
  metalTrimGeoms.push(createBeveledSlabGeometry(4.02, 2.08, 0.038, {
    radius: 0.20, bevelSize: 0.014, bevelThickness: 0.008, bevelSegments: 1, curveSegments: 6,
    x: 2.96, y: deskY - 0.116, z: -1.08,
  }));
  terraceSideGeoms.push(createBeveledSlabGeometry(3.64, 1.72, 0.16, {
    radius: 0.18, bevelSize: 0.02, bevelThickness: 0.014, bevelSegments: 1, curveSegments: 5,
    x: 2.96, y: deskY - 0.152, z: -1.08,
  }));
  for (const [px, pz] of [[1.34, -1.80], [4.58, -1.80], [1.34, -0.36], [4.58, -0.36]]) {
    const pier = new THREE.CylinderGeometry(0.065, 0.082, 0.18, 14);
    pier.translate(px, 0.09, pz);
    metalDarkGeoms.push(pier);
  }
  seamGrooveGeoms.push(createRoundedFrameGeometry(3.86, 1.92, 0.014, 0.002, 0.16, 6, 2.96, deskY + 0.001, -1.08));

  // 7d) Entry Compact Auxiliary Plinth — exact top y = entryShelfTopY (0.24) at (-2.90, 2.05)
  const entryY = CONCEPT_ELEVATIONS.entryShelfTopY;
  terraceTopGeoms.push(createBeveledSlabGeometry(1.18, 0.84, 0.10, {
    radius: 0.18, bevelSize: 0.022, bevelThickness: 0.016, bevelSegments: 2, curveSegments: 6,
    x: -2.90, y: entryY, z: 2.05,
  }));
  metalTrimGeoms.push(createBeveledSlabGeometry(1.06, 0.72, 0.026, {
    radius: 0.14, bevelSize: 0.012, bevelThickness: 0.006, bevelSegments: 1, curveSegments: 5,
    x: -2.90, y: entryY - 0.096, z: 2.05,
  }));
  terraceSideGeoms.push(createBeveledSlabGeometry(0.92, 0.58, 0.13, {
    radius: 0.12, bevelSize: 0.014, bevelThickness: 0.01, bevelSegments: 1, curveSegments: 4,
    x: -2.90, y: entryY - 0.118, z: 2.05,
  }));

  // === 8. Emit merged static meshes (only ~12 draw calls for the entire archipelago!) ===
  const addMerged = (geoms, mat, { name, cast = false, receive = true } = {}) => {
    const merged = safeMergeGeometries(geoms);
    if (!merged) return null;
    const mesh = new THREE.Mesh(merged, mat);
    if (name) mesh.name = name;
    mesh.castShadow = cast;
    mesh.receiveShadow = receive;
    archGroup.add(mesh);
    return mesh;
  };

  addMerged(shoreGeoms, makeMat(pal.shoreShelf, 0.90, 0.02, false), { name: "island-shore-shelf", cast: false, receive: true });
  addMerged(rockMidGeoms, makeMat(pal.rockMid, 0.86, 0.04, true, 0.006), { name: "island-rock-mid", cast: true, receive: true });
  addMerged(plateauGeoms, makeMat(pal.plateauCap, 0.82, 0.04, true, 0.004), { name: "island-plateau-cap", cast: false, receive: true });
  addMerged(mossGeoms, makeMat(pal.mossHill, 0.92, 0.0, false), { name: "island-moss-mounds", cast: true, receive: true });
  addMerged(distantRockGeoms, makeMat(pal.distantRock, 0.90, 0.02, false), { name: "distant-island-rock", cast: false, receive: false });
  addMerged(distantCapGeoms, makeMat(pal.distantCap, 0.94, 0.0, false), { name: "distant-island-cap", cast: false, receive: false });

  addMerged(zoneBuckets.living, makeMat(pal.zoneLiving, 0.66, 0.08, true, 0.003), { name: "zone-living", cast: true, receive: true });
  addMerged(zoneBuckets.study, makeMat(pal.zoneStudy, 0.68, 0.09, true, 0.003), { name: "zone-study", cast: true, receive: true });
  addMerged(zoneBuckets.entry, makeMat(pal.zoneEntry, 0.70, 0.07, true, 0.003), { name: "zone-entry", cast: true, receive: true });
  addMerged(zoneBuckets.unassigned, makeMat(pal.zoneUnassigned, 0.74, 0.06, true, 0.003), { name: "zone-unassigned", cast: true, receive: true });
  addMerged(zoneBuckets.remote, makeMat(pal.zoneRemote, 0.66, 0.10, true, 0.003), { name: "zone-remote", cast: true, receive: true });

  addMerged(terraceTopGeoms, makeMat(pal.terraceTop, 0.56, 0.12, true, 0.003), { name: "terrace-tops", cast: true, receive: true });
  addMerged(accentDeckGeoms, makeMat(pal.accentDeck, 0.52, 0.14, true, 0.003), { name: "accent-decks", cast: true, receive: true });
  addMerged(terraceSideGeoms, makeMat(pal.terraceSide, 0.70, 0.20, false), { name: "terrace-sides", cast: true, receive: true });
  addMerged(metalTrimGeoms, makeMat(pal.metalTrim, 0.36, 0.60, false), { name: "metal-trims", cast: false, receive: true });
  addMerged(metalDarkGeoms, makeMat(pal.metalDark, 0.46, 0.48, false), { name: "metal-dark", cast: true, receive: true });
  addMerged(seamGrooveGeoms, makeMat(pal.seamGroove, 0.88, 0.08, false), { name: "seam-grooves", cast: false, receive: true });

  // Subtle dashed monochrome perimeter around unassigned staging zone (same semantics, never connects!)
  const u = zones.unassigned;
  const uW = derivedLayout ? u.w - 0.28 : u.w - 0.44;
  const uD = derivedLayout ? u.d - 0.24 : u.d - 0.42;
  const uRect = roundedRectShape(uW, uD, 0.18);
  const uPts = uRect.getSpacedPoints(76).map((p) => new THREE.Vector3(u.x + p.x, 0.008, u.z + p.y));
  const uBorder = new THREE.LineLoop(
    new THREE.BufferGeometry().setFromPoints(uPts),
    new THREE.LineDashedMaterial({
      color: pal.subtleBorder,
      dashSize: 0.20,
      gapSize: 0.14,
      transparent: true,
      opacity: dark ? 0.62 : 0.72,
    }),
  );
  uBorder.computeLineDistances();
  archGroup.add(uBorder);

  // Optional subtle dashed perimeter framing the independent unlocated overflow stepping-stone cluster
  if (overflowBounds && overflowBounds.maxX > overflowBounds.minX && overflowBounds.maxZ > overflowBounds.minZ) {
    const ovW = overflowBounds.maxX - overflowBounds.minX;
    const ovD = overflowBounds.maxZ - overflowBounds.minZ;
    const ovCx = (overflowBounds.minX + overflowBounds.maxX) / 2;
    const ovCz = (overflowBounds.minZ + overflowBounds.maxZ) / 2;
    const ovRect = roundedRectShape(ovW, ovD, 0.28);
    const ovPts = ovRect.getSpacedPoints(96).map((p) => new THREE.Vector3(ovCx + p.x, -0.02, ovCz + p.y));
    const ovBorder = new THREE.LineLoop(
      new THREE.BufferGeometry().setFromPoints(ovPts),
      new THREE.LineDashedMaterial({
        color: pal.subtleBorder,
        dashSize: 0.24,
        gapSize: 0.18,
        transparent: true,
        opacity: dark ? 0.46 : 0.56,
      }),
    );
    ovBorder.computeLineDistances();
    archGroup.add(ovBorder);
  }

  // === 9. Instanced Coastal Boulders (1 draw call for near + distant!) ===
  const nearBoulders = showRemote
    ? NEAR_BOULDER_SPECS
    : NEAR_BOULDER_SPECS.filter((b) => b.x > -5.58);
  const allBoulders = [...nearBoulders, ...distantBoulderSpecs];
  const boulderGeo = createBoulderPrototype(42);
  const boulderMat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    roughness: 0.88,
    metalness: 0.03,
    flatShading: true,
  });
  const boulderInst = new THREE.InstancedMesh(boulderGeo, boulderMat, allBoulders.length);
  boulderInst.name = "instanced-boulders";
  boulderInst.castShadow = false;
  boulderInst.receiveShadow = true;
  const dummy = new THREE.Object3D();
  const tmpColor = new THREE.Color();
  allBoulders.forEach((b, i) => {
    dummy.position.set(b.x, b.y, b.z);
    dummy.rotation.set(0, b.ry, 0);
    dummy.scale.set(b.sx, b.sy, b.sz);
    dummy.updateMatrix();
    boulderInst.setMatrixAt(i, dummy.matrix);
    tmpColor.setHex(pal.boulderTones[b.tone % pal.boulderTones.length]);
    boulderInst.setColorAt(i, tmpColor);
  });
  boulderInst.instanceMatrix.needsUpdate = true;
  if (boulderInst.instanceColor) boulderInst.instanceColor.needsUpdate = true;
  archGroup.add(boulderInst);

  // === 10. Instanced Minimalist Coastal Conifers (2 draw calls: trunks + layered canopies!) ===
  const nearTrees = showRemote
    ? NEAR_TREE_SPECS
    : NEAR_TREE_SPECS.filter((t) => t.x > -5.9);
  const allTrees = [...nearTrees, ...distantTreeSpecs];
  const trunkGeo = new THREE.CylinderGeometry(0.022, 0.038, 1, 6);
  trunkGeo.translate(0, 0.5, 0);
  const trunkMat = new THREE.MeshStandardMaterial({
    color: pal.barkColor,
    roughness: 0.92,
    metalness: 0.0,
  });
  const trunkInst = new THREE.InstancedMesh(trunkGeo, trunkMat, allTrees.length);
  trunkInst.name = "instanced-tree-trunks";
  trunkInst.castShadow = true;
  trunkInst.receiveShadow = true;

  let tierCount = 0;
  for (const t of allTrees) tierCount += (t.tiers || 2);
  const tierGeo = createFoliageTierGeometry();
  const tierMat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    roughness: 0.90,
    metalness: 0.0,
    flatShading: true,
  });
  const tierInst = new THREE.InstancedMesh(tierGeo, tierMat, tierCount);
  tierInst.name = "instanced-tree-canopies";
  tierInst.castShadow = true;
  tierInst.receiveShadow = true;

  let tierIdx = 0;
  allTrees.forEach((t, i) => {
    const trunkH = t.h * 0.34;
    const trunkR = Math.max(0.85, t.r * 4.4);
    dummy.position.set(t.x, t.y, t.z);
    dummy.rotation.set(0, i * 0.9, 0);
    dummy.scale.set(trunkR, trunkH, trunkR);
    dummy.updateMatrix();
    trunkInst.setMatrixAt(i, dummy.matrix);

    const nTiers = t.tiers || 2;
    const canopySpan = t.h - trunkH * 0.52;
    for (let k = 0; k < nTiers; k++) {
      const frac = nTiers === 1 ? 0 : k / (nTiers - 1);
      const yBase = t.y + trunkH * 0.52 + frac * canopySpan * 0.54;
      const tierH = canopySpan * (0.64 - frac * 0.16);
      const tierR = t.r * (1.0 - frac * 0.36);
      dummy.position.set(t.x, yBase, t.z);
      dummy.rotation.set(0, i * 1.3 + k * 0.85, 0);
      dummy.scale.set(tierR, tierH, tierR);
      dummy.updateMatrix();
      tierInst.setMatrixAt(tierIdx, dummy.matrix);
      tmpColor.setHex(pal.foliageTones[(t.tone + k) % pal.foliageTones.length]);
      tierInst.setColorAt(tierIdx, tmpColor);
      tierIdx += 1;
    }
  });
  trunkInst.instanceMatrix.needsUpdate = true;
  tierInst.instanceMatrix.needsUpdate = true;
  if (tierInst.instanceColor) tierInst.instanceColor.needsUpdate = true;
  archGroup.add(trunkInst, tierInst);

  // === 11. Trusted Role Anchor Collars (dynamic, monochrome metallic, zero fabricated roles) ===
  updateConceptAnchors(archGroup, {
    dark,
    devices,
    posMap,
    overviewMode,
    getExplicitPrimaryRoles,
  });

  // Compute lightweight triangle & draw-object summary for performance verification
  let totalTris = 0;
  let meshCount = 0;
  let instancedCount = 0;
  archGroup.traverse((obj) => {
    if (obj.isMesh && obj.geometry) {
      meshCount += 1;
      const idx = obj.geometry.index;
      const posAttr = obj.geometry.attributes?.position;
      const baseTris = idx ? idx.count / 3 : posAttr ? posAttr.count / 3 : 0;
      if (obj.isInstancedMesh) {
        instancedCount += 1;
        totalTris += baseTris * obj.count;
      } else {
        totalTris += baseTris;
      }
    }
  });

  return {
    meshCount,
    instancedCount,
    triangleCount: Math.round(totalTris),
    dispose: () => disposeConceptGroup(archGroup),
  };
}

// Convert world [x, z] closed polygon to smooth SVG cubic/quadratic path string via midpoint smoothing
function smoothSvgClosedPath(ptsXZ, map2D, scale = 1.0, cx = 0, cz = 0) {
  const pts = ptsXZ.map(([x, z]) => map2D(cx + (x - cx) * scale, cz + (z - cz) * scale));
  const n = pts.length;
  const startMx = (pts[n - 1].sx + pts[0].sx) / 2;
  const startMy = (pts[n - 1].sy + pts[0].sy) / 2;
  let d = `M ${startMx.toFixed(1)} ${startMy.toFixed(1)}`;
  for (let i = 0; i < n; i++) {
    const p = pts[i];
    const nxt = pts[(i + 1) % n];
    const mx = (p.sx + nxt.sx) / 2;
    const my = (p.sy + nxt.sy) / 2;
    d += ` Q ${p.sx.toFixed(1)} ${p.sy.toFixed(1)} ${mx.toFixed(1)} ${my.toFixed(1)}`;
  }
  return `${d} Z`;
}

// === Flat 2D Abstract Archipelago Concept SVG Fallback (honest 2D schematic, NO fake 3D extrusion!) ===
// Same semantic zones, island shorelines, calm water wash, sparse headland tree markers,
// elevated terrace footprints, trusted role collars, and interactive links/paths.
export function buildConceptFallbackSvg({
  overview,
  posMap,
  zones = CONCEPT_ZONES,
  layer = "key",
  theme = "light",
  selectedDeviceId = null,
  selectedPathId = null,
  selectedNetworkPath = null,
  filterActive = false,
  highlightedDeviceIds = new Set(),
  presenceFilter = "all",
  roomFilter = "all",
  callbacks = {},
  helpers = {},
  showRemote = true,
  overflowBounds = null,
}) {
  const {
    getVisibleLinksAndPaths,
    getVisibleNetworkPaths,
    computeTargetAnchors,
    buildPathAnchorSegments,
    edgeCssColor,
    resolveZoneDisplayLabel,
    isDeviceVisuallyActive,
    deviceAnomalyCount,
    deviceRoleInfo,
    getExplicitPrimaryRoles,
    discoveryPresenceMeta,
    isOverviewStale,
    getModelPngPath,
  } = helpers;

  const devices = overview?.devices || [];
  if (devices.length === 0) {
    return el("div", { class: "topo-empty-inline", text: "暂无空间设备数据" });
  }

  const dark = theme === "dark";
  const SCALE = 58;
  const OFFSET_X = 640;
  const OFFSET_Y = 250;
  const map2D = (x, z) => ({
    sx: x * SCALE + OFFSET_X,
    sy: z * SCALE + OFFSET_Y,
  });

  // Compute dynamic viewBox wrapping only visible islands + overflow devices cleanly
  let minX = showRemote ? -10.8 : -6.2, maxX = 6.8, minY = -4.95, maxY = 4.25;
  for (const z of Object.values(zones)) {
    if (!showRemote && z.key === "remote") continue;
    minX = Math.min(minX, z.x - z.w / 2 - 0.75);
    maxX = Math.max(maxX, z.x + z.w / 2 + 0.75);
    minY = Math.min(minY, z.z - z.d / 2 - 0.75);
    maxY = Math.max(maxY, z.z + z.d / 2 + 0.75);
  }
  if (overflowBounds && overflowBounds.maxX > overflowBounds.minX) {
    minX = Math.min(minX, overflowBounds.minX - 0.65);
    maxX = Math.max(maxX, overflowBounds.maxX + 0.65);
    minY = Math.min(minY, overflowBounds.minZ - 0.65);
    maxY = Math.max(maxY, overflowBounds.maxZ + 0.85);
  }
  for (const pos of posMap.values()) {
    minX = Math.min(minX, pos.x - 1.1);
    maxX = Math.max(maxX, pos.x + 1.15);
    minY = Math.min(minY, pos.z - 0.9);
    maxY = Math.max(maxY, pos.z + 1.25);
  }
  const vbX = Math.round(minX * SCALE + OFFSET_X);
  const vbY = Math.round(minY * SCALE + OFFSET_Y);
  const vbW = Math.max(showRemote ? 1020 : 760, Math.round((maxX - minX) * SCALE));
  const vbH = Math.max(460, Math.round((maxY - minY) * SCALE));

  const svg = svgEl("svg", {
    class: "spatial-fallback-svg",
    viewBox: `${vbX} ${vbY} ${vbW} ${vbH}`,
    role: "img",
    "aria-label": "微缩网络群岛平面概念图（无 WebGL 回退视图）",
  });

  const pal = dark
    ? {
      water: "#111d2c",
      shoal: "#182b3b",
      shore: "#1e2937",
      shoreStroke: "#2b3b4d",
      plateau: "#222e3d",
      isletFill: "#1a2837",
      isletStroke: "#263749",
      moss: "#283c36",
      foliage: ["#2c473e", "#223932"],
      rock: "#354456",
      zoneFill: {
        remote: "#202d3f",
        living: "#263345",
        study: "#233042",
        entry: "#202b3b",
        unassigned: "#1c2634",
      },
      zoneStroke: "#384b63",
      terraceFill: "#2f3e53",
      terraceStroke: "#516580",
      collarPrimary: "#9fb2ca",
      collarSecondary: "#71859e",
      labelText: "#9cb0c6",
      pillBg: "rgba(18,26,39,0.92)",
      pillBorder: "#33445e",
      pillText: "#e2e8f0",
      overflowPad: "#222f40",
      overflowStroke: "#3d516b",
    }
    : {
      water: "#c4d6de",
      shoal: "#cfe2e0",
      shore: "#c2beb3",
      shoreStroke: "#a8aeb2",
      plateau: "#cfd4d1",
      isletFill: "#b8c7c8",
      isletStroke: "#a6b6bc",
      moss: "#9eb096",
      foliage: ["#69826e", "#5b7464"],
      rock: "#8b969c",
      zoneFill: {
        remote: "#dce4e8",
        living: "#e7ecef",
        study: "#e0e6eb",
        entry: "#e3e8ec",
        unassigned: "#d9e0e5",
      },
      zoneStroke: "#b6c2c9",
      terraceFill: "#f4f6f7",
      terraceStroke: "#9ca8b4",
      collarPrimary: "#5e6e80",
      collarSecondary: "#7d8d9e",
      labelText: "#536576",
      pillBg: "rgba(255,255,255,0.94)",
      pillBorder: "#cbd5e1",
      pillText: "#0f172a",
      overflowPad: "#dde3e7",
      overflowStroke: "#9eaab4",
    };

  // Calm water wash background extending far outside viewBox so zero letterbox bars appear
  svg.append(svgEl("rect", {
    x: String(vbX - 2400),
    y: String(vbY - 2400),
    width: String(vbW + 4800),
    height: String(vbH + 4800),
    fill: pal.water,
  }));
  svg.style.background = pal.water;

  // Soft distant silhouette islets near outer corners (strictly decorative background, zero links!)
  const svgIslets = showRemote
    ? [
      { x: -10.2, z: -4.2, rx: 46, ry: 22 },
      { x: 6.7, z: -4.0, rx: 52, ry: 20 },
      { x: -10.4, z: 3.9, rx: 38, ry: 18 },
    ]
    : [
      { x: -5.6, z: -4.2, rx: 42, ry: 18 },
      { x: 6.5, z: -4.0, rx: 48, ry: 18 },
    ];
  for (const it of svgIslets) {
    const p = map2D(it.x, it.z);
    svg.append(svgEl("ellipse", {
      cx: p.sx.toFixed(1),
      cy: p.sy.toFixed(1),
      rx: String(it.rx),
      ry: String(it.ry),
      fill: pal.isletFill,
      stroke: pal.isletStroke,
      "stroke-width": "1",
      opacity: "0.72",
    }));
  }

  // Organic multi-layer island contours (shallow shoal -> wet shore -> mineral plateau)
  svg.append(
    svgEl("path", { d: smoothSvgClosedPath(MAIN_ISLAND_CONTOUR, map2D, 1.09, 0.25, -0.05), fill: pal.shoal, opacity: "0.75" }),
    svgEl("path", { d: smoothSvgClosedPath(MAIN_ISLAND_CONTOUR, map2D, 1.035, 0.25, -0.05), fill: pal.shore, stroke: pal.shoreStroke, "stroke-width": "1.2" }),
    svgEl("path", { d: smoothSvgClosedPath(MAIN_ISLAND_CONTOUR, map2D, 0.98, 0.25, -0.05), fill: pal.plateau }),
  );
  if (showRemote) {
    svg.append(
      svgEl("path", { d: smoothSvgClosedPath(REMOTE_ISLAND_CONTOUR, map2D, 1.11, -8.05, -0.22), fill: pal.shoal, opacity: "0.75" }),
      svgEl("path", { d: smoothSvgClosedPath(REMOTE_ISLAND_CONTOUR, map2D, 1.045, -8.05, -0.22), fill: pal.shore, stroke: pal.shoreStroke, "stroke-width": "1.2" }),
      svgEl("path", { d: smoothSvgClosedPath(REMOTE_ISLAND_CONTOUR, map2D, 0.98, -8.05, -0.22), fill: pal.plateau }),
    );
  }

  // Subtle flat moss mounds & grouped coastal canopy dots (exact same safe headland positions as 3D!)
  for (const m of MOUND_SPECS) {
    if (!showRemote && m.x < -5.9) continue;
    const p = map2D(m.x, m.z);
    svg.append(svgEl("ellipse", {
      cx: p.sx.toFixed(1),
      cy: p.sy.toFixed(1),
      rx: (m.rx * SCALE).toFixed(1),
      ry: (m.rz * SCALE).toFixed(1),
      fill: pal.moss,
      opacity: "0.65",
    }));
  }

  // Draw rounded zone concept cards inside the sculpted islands
  const zoneLabelQueue = [];
  for (const z of [zones.remote, zones.living, zones.study, zones.entry, zones.unassigned]) {
    if (!showRemote && z.key === "remote") continue;
    const tl = map2D(z.x - z.w / 2 + 0.08, z.z - z.d / 2 + 0.08);
    const rw = (z.w - 0.16) * SCALE;
    const rh = (z.d - 0.16) * SCALE;
    svg.append(svgEl("rect", {
      x: tl.sx.toFixed(1),
      y: tl.sy.toFixed(1),
      width: rw.toFixed(1),
      height: rh.toFixed(1),
      rx: "14",
      fill: pal.zoneFill[z.key] || pal.zoneFill.unassigned,
      stroke: pal.zoneStroke,
      "stroke-width": z.key === "unassigned" ? "1.3" : "1",
      "stroke-dasharray": z.key === "unassigned" ? "6 4" : null,
    }));

    const hasDevs = devices.some((d) => {
      const p = posMap.get(d.id);
      return (p?.displayZone || p?.zone) === z.key;
    });
    if (!hasDevs && overview?.mode === "live") continue;
    const lp = z.key === "remote"
      ? map2D(z.x - z.w / 2 + 0.14, z.z + z.d / 2 + 0.34)
      : z.key === "living"
        ? map2D(z.x - z.w / 2 + 0.24, z.z + z.d / 2 - 0.22)
        : z.key === "study"
          ? map2D(z.x - z.w / 2 + 0.24, z.z - z.d / 2 + 0.34)
          : z.key === "unassigned"
            ? map2D(z.x - z.w / 2 + 0.22, z.z + z.d / 2 - 0.14)
            : map2D(z.x - z.w / 2 + 0.24, z.z - z.d / 2 + 0.30);
    zoneLabelQueue.push({
      key: z.key,
      label: resolveZoneDisplayLabel ? resolveZoneDisplayLabel(z.key) : (z.label || z.key),
      iconKey: CONCEPT_ZONE_ICON_MAP[z.key] || null,
      sx: lp.sx,
      sy: lp.sy,
      anchor: "start",
    });
  }

  // Optional dashed perimeter around overflow stepping-stone unlocated cluster
  if (overflowBounds && overflowBounds.maxX > overflowBounds.minX && overflowBounds.maxZ > overflowBounds.minZ) {
    const tl = map2D(overflowBounds.minX, overflowBounds.minZ);
    svg.append(svgEl("rect", {
      x: tl.sx.toFixed(1),
      y: tl.sy.toFixed(1),
      width: ((overflowBounds.maxX - overflowBounds.minX) * SCALE).toFixed(1),
      height: ((overflowBounds.maxZ - overflowBounds.minZ) * SCALE).toFixed(1),
      rx: "16",
      fill: "none",
      stroke: pal.zoneStroke,
      "stroke-width": "1.2",
      "stroke-dasharray": "7 5",
      opacity: "0.75",
    }));
  }

  // Flat headland tree & boulder accents (placed outside device zones & labels, zero fake links!)
  for (const b of NEAR_BOULDER_SPECS) {
    if (!showRemote && b.x < -5.58) continue;
    const p = map2D(b.x, b.z);
    svg.append(svgEl("ellipse", {
      cx: p.sx.toFixed(1),
      cy: p.sy.toFixed(1),
      rx: Math.max(3, b.sx * SCALE * 0.48).toFixed(1),
      ry: Math.max(2.5, b.sz * SCALE * 0.48).toFixed(1),
      fill: pal.rock,
      opacity: "0.72",
    }));
  }
  for (let i = 0; i < NEAR_TREE_SPECS.length; i++) {
    const t = NEAR_TREE_SPECS[i];
    if (!showRemote && t.x < -5.9) continue;
    const p = map2D(t.x, t.z);
    svg.append(svgEl("circle", {
      cx: p.sx.toFixed(1),
      cy: p.sy.toFixed(1),
      r: Math.max(4.5, t.r * SCALE * 0.58).toFixed(1),
      fill: pal.foliage[i % pal.foliage.length],
      opacity: "0.86",
    }));
  }

  // Flat elevated sub-platform footprints (same world coordinates as 3D decks, NO fake perspective!)
  const addFlatDeck = (cx, cz, w, d, rx = 10) => {
    const tl = map2D(cx - w / 2, cz - d / 2);
    svg.append(svgEl("rect", {
      x: tl.sx.toFixed(1),
      y: tl.sy.toFixed(1),
      width: (w * SCALE).toFixed(1),
      height: (d * SCALE).toFixed(1),
      rx: String(rx),
      fill: pal.terraceFill,
      stroke: pal.terraceStroke,
      "stroke-width": "1",
    }));
  };
  addFlatDeck(-2.36, -2.05, 2.38, 0.68, 8);
  const heroSvgCenter = map2D(-3.45, -2.05);
  svg.append(svgEl("circle", {
    cx: heroSvgCenter.sx.toFixed(1),
    cy: heroSvgCenter.sy.toFixed(1),
    r: (0.74 * SCALE).toFixed(1),
    fill: pal.terraceFill,
    stroke: pal.terraceStroke,
    "stroke-width": "1.1",
  }));
  addFlatDeck(-1.30, -2.05, 1.24, 0.96, 10);
  addFlatDeck(-2.35, -2.95, 1.06, 0.64, 8);
  addFlatDeck(2.96, -1.08, 4.18, 2.24, 12);
  addFlatDeck(-2.90, 2.05, 1.18, 0.84, 8);

  // Subtle neutral docking rings for remote nodes (non-status!)
  if (showRemote) {
    for (const rz of [-1.75, 0.05, 1.85]) {
      const cp = map2D(-8.0, rz);
      svg.append(svgEl("circle", {
        cx: cp.sx.toFixed(1),
        cy: cp.sy.toFixed(1),
        r: "26",
        fill: "none",
        stroke: pal.zoneStroke,
        "stroke-width": "1",
        opacity: "0.7",
      }));
    }
  }

  // Neutral trusted role anchor collars
  const { primaries, secondaries } = resolveAnchorCollars({
    devices,
    posMap,
    overviewMode: overview?.mode || "live",
    getExplicitPrimaryRoles,
  });
  for (const p of primaries) {
    const cp = map2D(p.x, p.z);
    svg.append(svgEl("circle", {
      cx: cp.sx.toFixed(1),
      cy: cp.sy.toFixed(1),
      r: "33",
      fill: "none",
      stroke: pal.collarPrimary,
      "stroke-width": "2",
      opacity: "0.8",
    }));
  }
  for (const s of secondaries) {
    const cp = map2D(s.x, s.z);
    svg.append(svgEl("rect", {
      x: (cp.sx - 30).toFixed(1),
      y: (cp.sy - 26).toFixed(1),
      width: "60",
      height: "52",
      rx: "10",
      fill: "none",
      stroke: pal.collarSecondary,
      "stroke-width": "1.6",
      opacity: "0.8",
    }));
  }

  // === Real network links & paths ===
  const { showLinks, links, paths } = getVisibleLinksAndPaths(overview, layer);
  if (showLinks) {
    const seenPair = new Map();
    for (const l of links) {
      const pa = posMap.get(l.from);
      const pb = posMap.get(l.to);
      if (!pa || !pb) continue;
      const a = map2D(pa.x, pa.z);
      const b = map2D(pb.x, pb.z);
      const pairKey = [l.from, l.to].sort().join("|");
      const slot = seenPair.get(pairKey) || 0;
      seenPair.set(pairKey, slot + 1);
      const style = computeLinkVisualStyle(l);
      const archLift = style.kind === "overlay" ? 42 : style.kind === "proxy" ? 32 : style.kind === "route" ? 24 : (pa.zone !== pb.zone ? 22 : 12);
      const mx = (a.sx + b.sx) / 2;
      const my = (a.sy + b.sy) / 2 - archLift - slot * 16;
      svg.append(svgEl("path", {
        d: `M ${a.sx.toFixed(1)} ${a.sy.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${b.sx.toFixed(1)} ${b.sy.toFixed(1)}`,
        fill: "none",
        stroke: style.cssColor,
        "stroke-width": style.isKeyLink ? "2.4" : "1.5",
        "stroke-dasharray": style.dashed ? (style.isRelay ? "6 4" : "4 3") : null,
        opacity: style.isKeyLink ? "0.92" : "0.72",
      }));
      if (style.isKeyLink && style.labelText) {
        const lx = 0.25 * a.sx + 0.5 * mx + 0.25 * b.sx;
        const ly = 0.25 * a.sy + 0.5 * my + 0.25 * b.sy;
        const pillW = Math.max(42, Math.min(130, style.labelText.length * 6.8 + 12));
        svg.append(
          svgEl("rect", {
            x: (lx - pillW / 2).toFixed(1),
            y: (ly - 8).toFixed(1),
            width: pillW.toFixed(1),
            height: "16",
            rx: "8",
            fill: pal.terraceFill,
            stroke: style.cssColor,
            "stroke-width": "1.1",
            opacity: "0.96",
          }),
          svgEl("text", {
            x: lx.toFixed(1),
            y: (ly + 3).toFixed(1),
            "text-anchor": "middle",
            "font-size": "9",
            "font-weight": "700",
            fill: style.cssColor,
            text: style.labelText,
          }),
        );
      }
    }
  }

  // External target beacons
  const devAddrs = new Set(devices.flatMap((d) => d.addresses || []));
  const { list: extList, map: targetAnchors } = computeTargetAnchors(paths, devAddrs);
  for (const t of extList) {
    const tp = map2D(t.x, t.z);
    const tColor = t.state === "failed" ? "#dc2626" : t.state === "stale" ? "#d97706" : t.state === "ok" ? "#059669" : "#64748b";
    const tIcon = getTargetIconKey(t);
    svg.append(
      svgEl("circle", { cx: tp.sx.toFixed(1), cy: tp.sy.toFixed(1), r: "12", fill: pal.terraceFill, stroke: tColor, "stroke-width": "2" }),
    );
    const resolvedTargetIcon = tIcon ? resolveUnifiedFlowIcon(tIcon) : null;
    if (resolvedTargetIcon) {
      const targetAttrs = { x: (tp.sx - 7).toFixed(1), y: (tp.sy - 7).toFixed(1), width: "14", height: "14" };
      if (resolvedTargetIcon.mask) targetAttrs.class = "svg-flow-mono-icon";
      appendSvgImageWithFallback(
        svg,
        [{
          href: resolvedTargetIcon.src,
          attrs: targetAttrs,
        }],
        { onExhaust: () => createTargetSvgFallback(t, tColor, tp) },
      );
    } else {
      svg.append(createTargetSvgFallback(t, tColor, tp));
    }
    svg.append(
      svgEl("text", { x: tp.sx.toFixed(1), y: (tp.sy + 23).toFixed(1), "text-anchor": "middle", "font-size": "9.5", "font-weight": "600", fill: tColor, text: t.label }),
    );
  }

  for (const p of paths) {
    const segs = buildPathAnchorSegments(p, posMap, targetAnchors);
    const isSel = p.id === selectedPathId;
    for (const seg of segs) {
      const a = map2D(seg.fromPos.x, seg.fromPos.z);
      const b = map2D(seg.toPos.x, seg.toPos.z);
      const mx = (a.sx + b.sx) / 2;
      const my = (a.sy + b.sy) / 2 - 20;
      const color = edgeCssColor(seg.evidence, seg.state);
      svg.append(svgEl("path", {
        d: `M ${a.sx.toFixed(1)} ${a.sy.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${b.sx.toFixed(1)} ${b.sy.toFixed(1)}`,
        fill: "none",
        stroke: color,
        "stroke-width": String(isSel ? 3.2 : seg.state === "failed" ? 2.6 : 1.9),
        "stroke-dasharray": seg.evidence === "configured" || seg.evidence === "manual" || seg.state === "stale" ? "5 4" : null,
        cursor: "pointer",
        onClick: () => callbacks.onSelectPath && callbacks.onSelectPath(p.id),
      }));
    }
  }

  // Layer-filtered + actively traced routing/proxy relation paths
  const svgNetPaths = [];
  const seenSvgNp = new Set();
  for (const np of getVisibleNetworkPaths(overview, layer)) {
    if (!np || !Array.isArray(np.hops)) continue;
    if (selectedNetworkPath && (selectedNetworkPath.id === np.id || (np.relationId && selectedNetworkPath.relationId === np.relationId))) continue;
    const key = np.id || np.relationId;
    if (key && seenSvgNp.has(key)) continue;
    if (key) seenSvgNp.add(key);
    svgNetPaths.push({ np, isActive: false });
  }
  if (selectedNetworkPath && Array.isArray(selectedNetworkPath.hops)) {
    svgNetPaths.push({ np: selectedNetworkPath, isActive: true });
  }
  let svgExtIdx = 0;
  for (const { np, isActive } of svgNetPaths) {
    const npEdges = Array.isArray(np.edges) ? np.edges : [];
    const hopPts = [];
    for (let i = 0; i < np.hops.length; i++) {
      const hop = np.hops[i];
      if (hop?.deviceId && posMap.has(hop.deviceId)) {
        const pp = posMap.get(hop.deviceId);
        hopPts.push(map2D(pp.x, pp.z));
      } else if (isActive) {
        const prev = hopPts[hopPts.length - 1] || map2D(0, 0);
        const pt = { sx: prev.sx + 74, sy: prev.sy + svgExtIdx * 28 };
        svgExtIdx += 1;
        const color = hop?.state === "failed" || hop?.state === "conflict" ? "#dc2626" : hop?.state === "stale" ? "#d97706" : hop?.state === "ok" ? "#059669" : "#64748b";
        svg.append(
          svgEl("circle", { cx: pt.sx.toFixed(1), cy: pt.sy.toFixed(1), r: "8", fill: pal.terraceFill, stroke: color, "stroke-width": "2" }),
          svgEl("text", { x: pt.sx.toFixed(1), y: (pt.sy + 19).toFixed(1), "text-anchor": "middle", "font-size": "9.5", "font-weight": "600", fill: color, text: hop?.label || "目标" }),
        );
        hopPts.push(pt);
      }
    }
    for (let i = 0; i < hopPts.length - 1; i++) {
      const a = hopPts[i];
      const b = hopPts[i + 1];
      const edge = npEdges.find((e) => e.from === i && e.to === i + 1) || { style: "dotted", label: "" };
      const hopTo = np.hops[i + 1];
      const color = hopTo?.state === "failed" || hopTo?.state === "conflict" ? "#dc2626" : hopTo?.state === "stale" || np.mode === "dns_only" ? "#d97706" : edge.style === "solid" ? "#059669" : edge.style === "dashed" ? "#2563eb" : "#64748b";
      const mx = (a.sx + b.sx) / 2;
      const my = (a.sy + b.sy) / 2 - (isActive ? 24 : 16);
      svg.append(svgEl("path", {
        d: `M ${a.sx.toFixed(1)} ${a.sy.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${b.sx.toFixed(1)} ${b.sy.toFixed(1)}`,
        fill: "none",
        stroke: color,
        "stroke-width": isActive ? "3.2" : "2.1",
        opacity: isActive ? "0.96" : "0.8",
        "stroke-dasharray": edge.style === "solid" ? null : edge.style === "dashed" ? "6 4" : "2 4",
        cursor: "pointer",
        "data-nr-path-id": String(np.id || np.relationId || ""),
        "data-segment-index": String(i),
        onClick: () => callbacks.onSelectNetworkPath && callbacks.onSelectNetworkPath(np, { segmentIndex: i }),
      }));
    }
  }

  // Devices + dedicated label pill layer
  const staleAll = isOverviewStale(overview);
  const anyFilter = presenceFilter !== "all" || roomFilter !== "all" || filterActive;
  const svgLabelLayer = svgEl("g", { class: "svg-labels-layer" });

  for (const dev of devices) {
    const pos = posMap.get(dev.id) || { x: 0, y: 0, z: 0 };
    const pt = map2D(pos.x, pos.z);
    const anom = deviceAnomalyCount(dev);
    const role = deviceRoleInfo(dev);
    const explicitRoles = getExplicitPrimaryRoles(dev);
    const badgeRole = explicitRoles.confirmed.find((r) => r.role === "main_router" || r.role === "proxy_node")
      || explicitRoles.confirmed[0]
      || null;
    const hasPendingRole = explicitRoles.pending.length > 0 && !badgeRole;
    const stMeta = discoveryPresenceMeta(dev, staleAll);
    const isPending = Boolean(dev.discovery?.tracked && dev.discovery.confirmation === "pending");
    const matches = isDeviceVisuallyActive ? isDeviceVisuallyActive(dev) : true;
    const isSel = dev.id === selectedDeviceId || (filterActive && highlightedDeviceIds.has(dev.id));
    const rawPng = getModelPngPath(dev);
    const explicitPhotoKey = typeof dev?.photo === "string" ? dev.photo.trim() : "";
    const png = rawPng && (explicitPhotoKey || !GENERIC_MODEL_PNGS.has(rawPng)) ? rawPng : null;
    const roleStroke = badgeRole?.role === "proxy_node" ? "#7c3aed" : badgeRole?.role === "main_router" ? "#2563eb" : null;
    const stroke = isSel ? "#2563eb" : anom > 0 ? "#dc2626" : roleStroke || (isPending || staleAll || stMeta.tone === "warn" ? "#d97706" : stMeta.tone === "ok" ? "#059669" : stMeta.tone === "err" ? "#dc2626" : (dark ? "#475569" : "#94a3b8"));
    const displayName = resolveDeviceDisplayName(dev);
    const shortName = displayName.length > 12 ? `${displayName.slice(0, 11)}…` : displayName;

    const g = svgEl("g", {
      transform: `translate(${pt.sx.toFixed(1)}, ${pt.sy.toFixed(1)})`,
      role: "button",
      tabindex: "0",
      cursor: "pointer",
      "data-device-id": dev.id,
      opacity: !matches && anyFilter ? "0.2" : "1",
      "aria-label": `${displayName}（${role.label}，${stMeta.label}${isPending ? "，待确认" : ""}）`,
      onClick: () => callbacks.onSelectDevice && callbacks.onSelectDevice(dev.id),
    });
    g.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (callbacks.onSelectDevice) callbacks.onSelectDevice(dev.id);
      }
    });

    if (pos.isOverflow) {
      g.append(svgEl("rect", {
        x: "-26",
        y: "-22",
        width: "52",
        height: "44",
        rx: "12",
        fill: pal.overflowPad,
        stroke: pal.overflowStroke,
        "stroke-width": "1.1",
      }));
    }
    g.append(svgEl("circle", {
      cx: "0",
      cy: "0",
      r: "19",
      fill: isSel ? "#dbeafe" : pal.terraceFill,
      stroke,
      "stroke-width": isSel ? "2.4" : "1.5",
      "stroke-dasharray": role.key === "unknown" || isPending ? "3 2" : null,
    }));
    const flowKey = resolveFlowIconKey(dev);
    const devCandidates = [];
    if (png) {
      devCandidates.push({
        href: png,
        attrs: { x: "-14", y: "-14", width: "28", height: "28" },
      });
    }
    const resolvedDevIcon = resolveUnifiedFlowIcon(flowKey);
    if (resolvedDevIcon) {
      const devIconAttrs = { x: "-13", y: "-13", width: "26", height: "26", "data-flow-icon": resolvedDevIcon.key };
      if (resolvedDevIcon.mask) devIconAttrs.class = "svg-flow-mono-icon";
      devCandidates.push({
        href: resolvedDevIcon.src,
        attrs: devIconAttrs,
      });
    }
    appendSvgImageWithFallback(g, devCandidates, {
      onExhaust: () => createDeviceSvgFallback(dev, role, stroke),
    });
    svg.append(g);

    const roleTagTxt = badgeRole && !displayName.includes(badgeRole.label)
      ? ` [${badgeRole.role === "proxy_node" ? "旁路由/代理" : badgeRole.label}]`
      : hasPendingRole
        ? " [职责待核]"
        : "";
    const shortSvgName = devices.length > 16 && dev.name.length > 10 ? `${dev.name.slice(0, 9)}…` : shortName;
    const labelText = `${anom > 0 ? "▲ " : isPending ? "◆ " : ""}${shortSvgName}${roleTagTxt}${isPending && devices.length <= 16 ? " ·待确认" : ""}`;
    let estW = 14;
    for (const ch of labelText) estW += ch.charCodeAt(0) > 127 ? 9.8 : 5.8;
    const pillW = Math.max(44, Math.min(200, Math.ceil(estW)));
    const preferAbove = Boolean(pos.labelSide === "top");
    let ly = preferAbove ? pt.sy - 26 : pt.sy + 26;
    const placedSvgRects = (svgLabelLayer._placedRects || (svgLabelLayer._placedRects = []));
    const hitsSvg = (cx, cy, pw) => placedSvgRects.some((r) => !(cx + pw / 2 + 2 <= r.l || cx - pw / 2 - 2 >= r.r || cy + 8 <= r.t || cy - 10 >= r.b));
    let lx = Math.max(vbX + pillW / 2 + 8, Math.min(vbX + vbW - pillW / 2 - 8, pt.sx));
    if (hitsSvg(lx, ly, pillW)) {
      const altY = preferAbove ? pt.sy + 26 : pt.sy - 26;
      if (!hitsSvg(lx, altY, pillW)) ly = altY;
      else {
        for (const dy of [16, -16, 32, -32]) {
          if (!hitsSvg(lx, ly + dy, pillW)) { ly += dy; break; }
        }
      }
    }
    placedSvgRects.push({ l: lx - pillW / 2, r: lx + pillW / 2, t: ly - 9, b: ly + 6 });

    const lg = svgEl("g", {
      transform: `translate(${lx.toFixed(1)}, ${ly.toFixed(1)})`,
      opacity: !matches && anyFilter ? "0.24" : "1",
      cursor: "pointer",
      onClick: () => callbacks.onSelectDevice && callbacks.onSelectDevice(dev.id),
    });
    lg.append(
      svgEl("rect", {
        x: String(-pillW / 2),
        y: "-9",
        width: String(pillW),
        height: "15",
        rx: "7.5",
        fill: isSel ? "#2563eb" : isPending ? (dark ? "#3b2c12" : "#fffbeb") : pal.pillBg,
        stroke: isSel ? "#2563eb" : anom > 0 ? "#dc2626" : isPending ? "#d97706" : pal.pillBorder,
        "stroke-width": "0.9",
      }),
      svgEl("text", {
        x: "0",
        y: "1.5",
        "text-anchor": "middle",
        "font-size": "9.5",
        "font-weight": isSel ? "700" : "600",
        fill: isSel ? "#ffffff" : anom > 0 ? "#dc2626" : isPending ? (dark ? "#fbbf24" : "#b45309") : pal.pillText,
        text: labelText,
      }),
    );
    svgLabelLayer.append(lg);
  }
  svg.append(svgLabelLayer);

  // Subtle flat zone labels with unified Flow concept icons pinned in open negative-space corners
  for (const zl of zoneLabelQueue) {
    const isMiddle = zl.anchor === "middle";
    const zg = svgEl("g", { transform: `translate(${zl.sx.toFixed(1)}, ${zl.sy.toFixed(1)})` });
    const iconOffset = isMiddle ? -30 : 0;
    const textOffset = isMiddle ? -12 : 18;
    const zText = svgEl("text", {
      x: String(zl.iconKey ? textOffset : 0),
      y: "0",
      "text-anchor": "start",
      "font-size": "11",
      "font-weight": "700",
      fill: pal.labelText,
      text: zl.label,
    });
    const resolvedZoneIcon = zl.iconKey ? resolveUnifiedFlowIcon(zl.iconKey) : null;
    if (resolvedZoneIcon) {
      const zoneAttrs = { x: String(iconOffset), y: "-11", width: "14", height: "14", opacity: "0.9" };
      if (resolvedZoneIcon.mask) zoneAttrs.class = "svg-flow-mono-icon";
      appendSvgImageWithFallback(
        zg,
        [{
          href: resolvedZoneIcon.src,
          attrs: zoneAttrs,
        }],
        {
          onExhaust: () => {
            zText.setAttribute("x", "0");
            zText.setAttribute("text-anchor", isMiddle ? "middle" : "start");
            zText.setAttribute("data-svg-img-fallback", "zone");
            return null;
          },
        },
      );
    } else {
      zText.setAttribute("x", "0");
      zText.setAttribute("text-anchor", isMiddle ? "middle" : "start");
    }
    zg.append(zText);
    svg.append(zg);
  }

  return svg;
}
