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
  remote: { key: "remote", label: "远端", x: -6.2, z: 0.2, w: 3.4, d: 4.6, h: 0.36, y: 0 },
  living: { key: "living", label: "网络中心", x: -1.2, z: -1.9, w: 3.4, d: 2.6, h: 0.38, y: 0 },
  entry: { key: "entry", label: "边缘接入", x: 0.7, z: 1.4, w: 6.8, d: 2.6, h: 0.38, y: 0 },
  study: { key: "study", label: "主机区", x: 2.6, z: -1.9, w: 3.4, d: 2.6, h: 0.38, y: 0 },
  unassigned: { key: "unassigned", label: "终端群", x: 5.6, z: 0.2, w: 2.2, d: 3.0, h: 0.38, y: 0 },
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

// Shared stepped architectural stage contour definitions in world [x, z]
const MAIN_ISLAND_CONTOUR = [
  [-3.38, -2.95], [-2.85, -3.62], [-1.20, -3.68], [0.70, -3.64],
  [2.60, -3.68],  [4.35, -3.60],  [4.95, -2.85],  [5.20, -1.85],
  [6.65, -1.68],  [7.15, -1.05],  [7.20, 0.20],   [7.15, 1.45],
  [6.65, 2.08],   [4.70, 2.22],   [4.38, 2.96],   [3.65, 3.16],
  [0.70, 3.18],   [-2.25, 3.16],  [-3.08, 2.86],  [-3.26, 1.95],
  [-3.20, 0.20],  [-3.40, -1.25],
];

const MAIN_ISLAND_NO_UNASSIGNED_CONTOUR = [
  [-3.38, -2.95], [-2.85, -3.62], [-1.20, -3.68], [0.70, -3.64],
  [2.60, -3.68],  [4.35, -3.60],  [4.88, -2.80],  [4.92, -1.20],
  [4.78, 0.45],   [4.68, 2.15],   [4.38, 2.96],   [3.65, 3.16],
  [0.70, 3.18],   [-2.25, 3.16],  [-3.08, 2.86],  [-3.26, 1.95],
  [-3.20, 0.20],  [-3.40, -1.25],
];

const REMOTE_ISLAND_CONTOUR = [
  [-8.28, -1.55], [-7.85, -2.42], [-6.20, -2.56], [-4.58, -2.36],
  [-4.12, -1.50], [-4.06, 0.20],  [-4.14, 1.95],  [-4.62, 2.80],
  [-6.20, 2.94],  [-7.80, 2.76],  [-8.30, 1.90],  [-8.32, 0.20],
];

// Refined Architectural Minimalist Network Stage palette tuned separately for Light & Dark modes.
// Cool-slate matte terrace surfaces let white (xiaomi-be3600) and silver (mac-mini-m4) hardware pop cleanly.
function getPalette(dark) {
  if (dark) {
    return {
      // Studio atmosphere & matte architectural floor
      bgTop: 0x0a101d,
      bgMid: 0x101829,
      bgBot: 0x0c1322,
      fogColor: 0x101829,
      floorBase: 0x0e1625,
      floorGrid: 0x2a3c58,
      floorGridOpacity: 0.22,
      floorHighlight: 0x1a2a44,
      // Sculpted architectural plinth strata (stepped graphite/slate)
      plinthBase: 0x0d1522,
      plinthMid: 0x131d2f,
      plinthCap: 0x1b273c,
      // Crisp matte cool-slate zone terraces (#182235 family)
      zoneLiving: 0x1b273c,
      zoneStudy: 0x182235,
      zoneEntry: 0x172133,
      zoneUnassigned: 0x141d2d,
      zoneRemote: 0x192539,
      // Elevated precision pedestals & brushed metallic chamfer trim
      terraceTop: 0x283750,
      terraceSide: 0x111a28,
      accentDeck: 0x2c3d59,
      metalTrim: 0x8299b8,
      metalDark: 0x3b4d68,
      seamGroove: 0x0b1220,
      subtleBorder: 0x5b7291,
      collarPrimary: 0xa8bcd6,
      collarPrimaryInner: 0x1c283b,
      collarSecondary: 0x7e94b2,
      overflowTop: 0x233148,
      overflowBase: 0x121b2b,
      shadowOpacity: 0.44,
    };
  }
  return {
    // Clean architectural studio backdrop (matches modern right-side command panel)
    bgTop: 0xeaf0f6,
    bgMid: 0xe2e8f0,
    bgBot: 0xd0d9e6,
    fogColor: 0xe2e8f0,
    floorBase: 0xd8e0eb,
    floorGrid: 0x94a3b8,
    floorGridOpacity: 0.20,
    floorHighlight: 0xedf2f7,
    // Sculpted architectural plinth strata (deeper slate rim anchors white/silver hardware)
    plinthBase: 0x94a3b8,
    plinthMid: 0xb1becf,
    plinthCap: 0xcbd5e1,
    // Crisp matte cool-slate zone terraces (#dfe6f0 family)
    zoneLiving: 0xdfe6f0,
    zoneStudy: 0xd8e0ec,
    zoneEntry: 0xdbe3ee,
    zoneUnassigned: 0xd3dce8,
    zoneRemote: 0xdbe4ef,
    // Elevated precision pedestals (slightly deeper cool-slate so white router & silver Mac mini pop!)
    terraceTop: 0xcad3e0,
    terraceSide: 0x728297,
    accentDeck: 0xc7d1df,
    metalTrim: 0x78899f,
    metalDark: 0x4c5b6e,
    seamGroove: 0x94a3b8,
    subtleBorder: 0x64748b,
    collarPrimary: 0x475569,
    collarPrimaryInner: 0x9eb0c6,
    collarSecondary: 0x64748b,
    overflowTop: 0xcfd8e4,
    overflowBase: 0x7b8b9e,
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

// Seamless architectural matte studio floor with restrained precision micro-grid fade
function createStudioFloorMesh(dark) {
  const pal = getPalette(dark);
  const mat = new THREE.ShaderMaterial({
    transparent: false,
    depthWrite: true,
    uniforms: {
      uBase: { value: new THREE.Color(pal.floorBase) },
      uHighlight: { value: new THREE.Color(pal.floorHighlight) },
      uGrid: { value: new THREE.Color(pal.floorGrid) },
      uGridOpacity: { value: pal.floorGridOpacity },
      uFogColor: { value: new THREE.Color(pal.fogColor) },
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
      uniform vec3 uBase;
      uniform vec3 uHighlight;
      uniform vec3 uGrid;
      uniform float uGridOpacity;
      uniform vec3 uFogColor;
      uniform float uShowRemote;
      varying vec3 vWorldPos;

      float gridLine(vec2 coord, float spacing, float width) {
        vec2 g = abs(fract(coord / spacing - 0.5) - 0.5) / max(fwidth(coord / spacing), vec2(0.001));
        float line = min(g.x, g.y);
        return 1.0 - smoothstep(0.0, width, line);
      }

      void main() {
        vec2 p = vWorldPos.xz;
        vec2 stageCenter = uShowRemote > 0.5 ? vec2(-0.6, -0.25) : vec2(1.4, -0.25);
        float dCenter = length((p - stageCenter) * vec2(0.84, 1.08));

        // Soft overhead studio spotlight pool
        float pool = 1.0 - smoothstep(2.0, 16.5, dCenter);
        vec3 col = mix(uBase, uHighlight, pool * 0.42);

        // Subtle architectural drafting grid (fades smoothly outward)
        float fineGrid = gridLine(p, 1.0, 1.05);
        float majorGrid = gridLine(p, 4.0, 1.25);
        float gridFade = 1.0 - smoothstep(9.0, 25.0, dCenter);
        float gMix = clamp(fineGrid * 0.45 + majorGrid * 0.85, 0.0, 1.0) * gridFade * uGridOpacity;
        col = mix(col, uGrid, gMix);

        // Seamless radial fade into studio backdrop dome
        float r = length(p);
        float horizonFade = smoothstep(18.0, 50.0, r);
        col = mix(col, uFogColor, horizonFade);

        gl_FragColor = vec4(col, 1.0);
        #include <colorspace_fragment>
      }
    `,
  });
  const mesh = new THREE.Mesh(new THREE.CircleGeometry(70, 64), mat);
  mesh.rotation.x = -Math.PI / 2;
  mesh.position.y = CONCEPT_ELEVATIONS.waterY;
  mesh.name = "concept-studio-floor";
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
  scene.environmentIntensity = dark ? 1.38 : 1.15;

  if (lights?.hemiLight) {
    lights.hemiLight.color.setHex(dark ? 0xcadcf5 : 0xf4f8fd);
    lights.hemiLight.groundColor.setHex(dark ? 0x162230 : 0x8b9ca6);
    lights.hemiLight.intensity = dark ? 0.78 : 0.82;
  }
  if (lights?.keyLight) {
    lights.keyLight.color.setHex(dark ? 0xf2f7ff : 0xfff8ed);
    lights.keyLight.intensity = dark ? 2.08 : 2.05;
    lights.keyLight.shadow.bias = -0.0004;
    lights.keyLight.shadow.normalBias = 0.02;
    lights.keyLight.shadow.radius = 2.4;
    // Keep shadow frustum generous enough for outer headlands and 31-device stepping stones
    lights.keyLight.shadow.camera.left = -13;
    lights.keyLight.shadow.camera.right = 12;
    lights.keyLight.shadow.camera.top = 10;
    lights.keyLight.shadow.camera.bottom = -11;
    lights.keyLight.shadow.camera.updateProjectionMatrix();
  }
  if (lights?.rimLight) {
    lights.rimLight.color.setHex(dark ? 0x7fd4ff : 0xbde3fc);
    lights.rimLight.intensity = dark ? 1.55 : 1.02;
  }
  if (lights?.fillLight) {
    lights.fillLight.color.setHex(dark ? 0xf4e3cf : 0xfff2e2);
    lights.fillLight.intensity = dark ? 0.64 : 0.70;
  }

  const existingDome = scene.getObjectByName("concept-studio-backdrop");
  if (existingDome?.material?.uniforms) {
    existingDome.material.uniforms.uTop.value.setHex(pal.bgTop);
    existingDome.material.uniforms.uMid.value.setHex(pal.bgMid);
    existingDome.material.uniforms.uBot.value.setHex(pal.bgBot);
  }
  const existingFloor = scene.getObjectByName("concept-studio-floor");
  if (existingFloor?.material?.uniforms) {
    existingFloor.material.uniforms.uBase.value.setHex(pal.floorBase);
    existingFloor.material.uniforms.uHighlight.value.setHex(pal.floorHighlight);
    existingFloor.material.uniforms.uGrid.value.setHex(pal.floorGrid);
    existingFloor.material.uniforms.uGridOpacity.value = pal.floorGridOpacity;
    existingFloor.material.uniforms.uFogColor.value.setHex(pal.fogColor);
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
  const topMat = new THREE.MeshPhysicalMaterial({
    color: pal.overflowTop,
    roughness: 0.44,
    metalness: 0.10,
    clearcoat: 0.22,
    clearcoatRoughness: 0.34,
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
  const peers = [];
  if (!Array.isArray(devices) || !posMap) return { primaries, secondaries, peers };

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

    const entry = { id: dev.id, x: pos.x, y: pos.y, z: pos.z };
    if (isPrimary) primaries.push(entry);
    else if (isSecondary) secondaries.push(entry);
    else peers.push(entry);
  }
  return { primaries, secondaries, peers };
}

// Build / rebuild sleek anchor rings ONLY underneath actual visible devices (zero empty placeholders).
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
  const { primaries, secondaries, peers } = resolveAnchorCollars({
    devices,
    posMap,
    overviewMode,
    getExplicitPrimaryRoles,
  });

  const primaryMetalGeoms = [];
  const primaryInlayGeoms = [];
  const secondaryMetalGeoms = [];
  const glowRingGeoms = [];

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

  for (const d of peers) {
    const r = new THREE.RingGeometry(0.41, 0.445, 40);
    r.rotateX(-Math.PI / 2);
    r.translate(d.x, d.y + 0.004, d.z);
    glowRingGeoms.push(r);
  }

  const pMetalMerged = safeMergeGeometries(primaryMetalGeoms);
  if (pMetalMerged) {
    const m = new THREE.Mesh(pMetalMerged, new THREE.MeshPhysicalMaterial({
      color: pal.collarPrimary,
      roughness: 0.26,
      metalness: 0.72,
      clearcoat: 0.14,
      clearcoatRoughness: 0.30,
    }));
    m.receiveShadow = true;
    collarGroup.add(m);
  }
  const pInlayMerged = safeMergeGeometries(primaryInlayGeoms);
  if (pInlayMerged) {
    const m = new THREE.Mesh(pInlayMerged, new THREE.MeshStandardMaterial({
      color: pal.collarPrimaryInner,
      emissive: dark ? 0x38bdf8 : 0x0284c7,
      emissiveIntensity: dark ? 0.36 : 0.18,
      roughness: 0.55,
      metalness: 0.12,
    }));
    m.receiveShadow = true;
    collarGroup.add(m);
  }
  const sMetalMerged = safeMergeGeometries(secondaryMetalGeoms);
  if (sMetalMerged) {
    const m = new THREE.Mesh(sMetalMerged, new THREE.MeshPhysicalMaterial({
      color: pal.collarSecondary,
      emissive: dark ? 0x60a5fa : 0x2563eb,
      emissiveIntensity: dark ? 0.28 : 0.12,
      roughness: 0.26,
      metalness: 0.72,
      clearcoat: 0.14,
      clearcoatRoughness: 0.30,
    }));
    m.receiveShadow = true;
    collarGroup.add(m);
  }
  const glowMerged = safeMergeGeometries(glowRingGeoms);
  if (glowMerged) {
    const m = new THREE.Mesh(glowMerged, new THREE.MeshBasicMaterial({
      color: dark ? 0x60a5fa : 0x3b82f6,
      transparent: true,
      opacity: dark ? 0.34 : 0.24,
      side: THREE.DoubleSide,
      depthWrite: false,
    }));
    collarGroup.add(m);
  }
}

// Build the full architectural minimalist network stage inside archGroup.
export function buildConceptScene(archGroup, {
  dark = false,
  zones = CONCEPT_ZONES,
  devices = [],
  posMap = null,
  overviewMode = "live",
  getExplicitPrimaryRoles = null,
  scene = null,
  showRemote = true,
  showUnassigned = true,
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

  const makePhysicalDeckMat = (color, {
    roughness = 0.44,
    metalness = 0.08,
    clearcoat = 0.22,
    clearcoatRoughness = 0.34,
    useBump = true,
    bumpScale = 0.0022,
    envMapIntensity = dark ? 1.30 : 1.08,
  } = {}) => new THREE.MeshPhysicalMaterial({
    color,
    roughness,
    metalness,
    clearcoat,
    clearcoatRoughness,
    bumpMap: useBump && bumpMap ? bumpMap : null,
    bumpScale: useBump && bumpMap ? bumpScale : 0,
    envMapIntensity,
  });

  // === 1. Seamless studio floor & soft contact shadow receiver ===
  const floorMesh = createStudioFloorMesh(dark);
  if (floorMesh.material?.uniforms?.uShowRemote) {
    floorMesh.material.uniforms.uShowRemote.value = showRemote ? 1.0 : 0.0;
  }
  archGroup.add(floorMesh);

  const groundShadow = new THREE.Mesh(
    new THREE.PlaneGeometry(46, 36),
    new THREE.ShadowMaterial({ opacity: pal.shadowOpacity }),
  );
  groundShadow.rotation.x = -Math.PI / 2;
  groundShadow.position.set(0.0, CONCEPT_ELEVATIONS.groundShadowY, 0.0);
  groundShadow.receiveShadow = true;
  groundShadow.name = "concept-ground-shadow";
  groundShadow.renderOrder = -1;
  archGroup.add(groundShadow);

  // Buckets for static architectural geometry merging
  const plinthBaseGeoms = [];
  const plinthMidGeoms = [];
  const plinthCapGeoms = [];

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

  // === 2. Sculpted Multi-Tier Architectural Main Stage Plinth ===
  const mainContour = showUnassigned ? MAIN_ISLAND_CONTOUR : MAIN_ISLAND_NO_UNASSIGNED_CONTOUR;
  const mainCenterX = showUnassigned ? 1.90 : 0.78;
  plinthBaseGeoms.push(createOrganicStratumGeometry(mainContour, -0.22, 0.14, {
    samples: 64, scale: 1.032, centerX: mainCenterX, centerZ: -0.25, bevelSize: 0.14, bevelThickness: 0.036, bevelSegments: 2,
  }));
  plinthMidGeoms.push(createOrganicStratumGeometry(mainContour, -0.105, 0.13, {
    samples: 60, scale: 1.002, centerX: mainCenterX, centerZ: -0.25, bevelSize: 0.10, bevelThickness: 0.028, bevelSegments: 2,
  }));
  plinthCapGeoms.push(createOrganicStratumGeometry(mainContour, -0.024, 0.095, {
    samples: 56, scale: 0.972, centerX: mainCenterX, centerZ: -0.25, bevelSize: 0.06, bevelThickness: 0.018, bevelSegments: 1,
  }));

  // === 3. Remote Satellite Architectural Deck (shown only when occupied or in demo mode) ===
  if (showRemote) {
    plinthBaseGeoms.push(createOrganicStratumGeometry(REMOTE_ISLAND_CONTOUR, -0.22, 0.14, {
      samples: 44, scale: 1.042, centerX: -6.20, centerZ: 0.20, bevelSize: 0.13, bevelThickness: 0.034, bevelSegments: 2,
    }));
    plinthMidGeoms.push(createOrganicStratumGeometry(REMOTE_ISLAND_CONTOUR, -0.105, 0.13, {
      samples: 42, scale: 1.006, centerX: -6.20, centerZ: 0.20, bevelSize: 0.09, bevelThickness: 0.026, bevelSegments: 2,
    }));
    plinthCapGeoms.push(createOrganicStratumGeometry(REMOTE_ISLAND_CONTOUR, -0.024, 0.095, {
      samples: 40, scale: 0.968, centerX: -6.20, centerZ: 0.20, bevelSize: 0.06, bevelThickness: 0.018, bevelSegments: 1,
    }));
  }

  // === 4. Precision Architectural Zone Terraces (exact top y = 0.0, exact zone footprints!) ===
  const localTrayMeta = {
    living: { h: 0.09, inset: 0.16, r: 0.30 },
    study: { h: 0.09, inset: 0.16, r: 0.30 },
    entry: { h: 0.075, inset: 0.18, r: 0.28 },
    unassigned: { h: 0.065, inset: 0.18, r: 0.24 },
  };
  for (const z of Object.values(zones)) {
    if (z.key === "remote") continue;
    if (z.key === "unassigned" && !showUnassigned) continue;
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

  // Dynamic anchor rings are emitted strictly underneath visible devices by updateConceptAnchors().
  // Zero static empty placeholder rings on any deck.

  // === 7. Elevated Node Terraces (centered cleanly under core router & gateway — zero giant empty slabs) ===
  // 7a) Living Primary Router Hero Pedestal — exact top y = CONSOLE_TOP_Y (0.34) at (-1.2, -1.9)
  const consoleY = CONCEPT_ELEVATIONS.consoleTopY;
  const heroPadPts = [
    new THREE.Vector2(0.0, -0.106),
    new THREE.Vector2(0.74, -0.106),
    new THREE.Vector2(0.82, -0.072),
    new THREE.Vector2(0.82, -0.020),
    new THREE.Vector2(0.79, 0.0),
    new THREE.Vector2(0.0, 0.0),
  ];
  const heroPadGeo = new THREE.LatheGeometry(heroPadPts, 48);
  heroPadGeo.translate(lv.x, consoleY, lv.z);
  accentDeckGeoms.push(heroPadGeo);

  const heroTrimGeo = new THREE.CylinderGeometry(0.755, 0.745, 0.036, 48);
  heroTrimGeo.translate(lv.x, consoleY - 0.122, lv.z);
  metalTrimGeoms.push(heroTrimGeo);

  const heroCoreGeo = new THREE.CylinderGeometry(0.60, 0.64, consoleY - 0.138, 40);
  heroCoreGeo.translate(lv.x, (consoleY - 0.138) / 2, lv.z);
  terraceSideGeoms.push(heroCoreGeo);

  // 7b) Cantilevered AP Micro-Shelf Riser — only when an AP occupies wall-shelf (y > 0.7)
  const hasWallShelfDev = posMap
    ? Array.from(posMap.values()).some((p) => (p?.y || 0) > 0.7 || p?.slot === "wall-shelf" || p?.slot === "derived-ap")
    : false;
  if (hasWallShelfDev) {
    const shelfY = CONCEPT_ELEVATIONS.wallShelfTopY;
    terraceTopGeoms.push(createBeveledSlabGeometry(1.06, 0.64, 0.06, {
      radius: 0.18, bevelSize: 0.018, bevelThickness: 0.012, bevelSegments: 2, curveSegments: 6,
      x: -2.3, y: shelfY, z: -2.8,
    }));
    metalTrimGeoms.push(createBeveledSlabGeometry(0.92, 0.50, 0.024, {
      radius: 0.14, bevelSize: 0.01, bevelThickness: 0.006, bevelSegments: 1, curveSegments: 5,
      x: -2.3, y: shelfY - 0.058, z: -2.8,
    }));
    metalDarkGeoms.push(createBeveledSlabGeometry(0.28, 0.09, shelfY - 0.04, {
      radius: 0.035, bevelSize: 0.012, bevelThickness: 0.008, bevelSegments: 1, curveSegments: 4,
      x: -2.3, y: shelfY - 0.04, z: -3.08,
    }));
    metalTrimGeoms.push(createBeveledSlabGeometry(0.46, 0.24, 0.028, {
      radius: 0.06, bevelSize: 0.008, bevelThickness: 0.006, bevelSegments: 1, curveSegments: 4,
      x: -2.3, y: 0.028, z: -3.08,
    }));
  }

  // 7c) Study Elevated Gateway Terrace — exact top y = DESK_TOP_Y (0.42), centered right at (2.6, -1.9)
  const deskY = CONCEPT_ELEVATIONS.deskTopY;
  terraceTopGeoms.push(createBeveledSlabGeometry(2.76, 1.56, 0.12, {
    radius: 0.24, bevelSize: 0.032, bevelThickness: 0.022, bevelSegments: 2, curveSegments: 6,
    x: st.x, y: deskY, z: st.z,
  }));
  metalTrimGeoms.push(createBeveledSlabGeometry(2.60, 1.40, 0.038, {
    radius: 0.20, bevelSize: 0.014, bevelThickness: 0.008, bevelSegments: 1, curveSegments: 6,
    x: st.x, y: deskY - 0.116, z: st.z,
  }));
  terraceSideGeoms.push(createBeveledSlabGeometry(2.26, 1.12, 0.16, {
    radius: 0.18, bevelSize: 0.02, bevelThickness: 0.014, bevelSegments: 1, curveSegments: 5,
    x: st.x, y: deskY - 0.152, z: st.z,
  }));
  for (const [px, pz] of [[st.x - 1.02, st.z - 0.44], [st.x + 1.02, st.z - 0.44], [st.x - 1.02, st.z + 0.44], [st.x + 1.02, st.z + 0.44]]) {
    const pier = new THREE.CylinderGeometry(0.065, 0.082, 0.18, 14);
    pier.translate(px, 0.09, pz);
    metalDarkGeoms.push(pier);
  }
  seamGrooveGeoms.push(createRoundedFrameGeometry(2.44, 1.24, 0.014, 0.002, 0.16, 6, st.x, deskY + 0.001, st.z));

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

  addMerged(plinthBaseGeoms, makeMat(pal.plinthBase, 0.68, 0.18, false), { name: "stage-plinth-base", cast: false, receive: true });
  addMerged(plinthMidGeoms, makePhysicalDeckMat(pal.plinthMid, { roughness: 0.48, metalness: 0.16, clearcoat: 0.18, clearcoatRoughness: 0.38 }), { name: "stage-plinth-mid", cast: true, receive: true });
  addMerged(plinthCapGeoms, makePhysicalDeckMat(pal.plinthCap, { roughness: 0.44, metalness: 0.14, clearcoat: 0.22, clearcoatRoughness: 0.34 }), { name: "stage-plinth-cap", cast: false, receive: true });

  addMerged(zoneBuckets.living, makePhysicalDeckMat(pal.zoneLiving, { roughness: 0.44, metalness: 0.09, clearcoat: 0.22, clearcoatRoughness: 0.34 }), { name: "zone-living", cast: true, receive: true });
  addMerged(zoneBuckets.study, makePhysicalDeckMat(pal.zoneStudy, { roughness: 0.44, metalness: 0.10, clearcoat: 0.22, clearcoatRoughness: 0.34 }), { name: "zone-study", cast: true, receive: true });
  addMerged(zoneBuckets.entry, makePhysicalDeckMat(pal.zoneEntry, { roughness: 0.44, metalness: 0.08, clearcoat: 0.22, clearcoatRoughness: 0.34 }), { name: "zone-entry", cast: true, receive: true });
  addMerged(zoneBuckets.unassigned, makePhysicalDeckMat(pal.zoneUnassigned, { roughness: 0.46, metalness: 0.07, clearcoat: 0.20, clearcoatRoughness: 0.36 }), { name: "zone-unassigned", cast: true, receive: true });
  addMerged(zoneBuckets.remote, makePhysicalDeckMat(pal.zoneRemote, { roughness: 0.44, metalness: 0.11, clearcoat: 0.22, clearcoatRoughness: 0.34 }), { name: "zone-remote", cast: true, receive: true });

  addMerged(terraceTopGeoms, makePhysicalDeckMat(pal.terraceTop, { roughness: 0.42, metalness: 0.14, clearcoat: 0.24, clearcoatRoughness: 0.30 }), { name: "terrace-tops", cast: true, receive: true });
  addMerged(accentDeckGeoms, makePhysicalDeckMat(pal.accentDeck, { roughness: 0.40, metalness: 0.16, clearcoat: 0.26, clearcoatRoughness: 0.28 }), { name: "accent-decks", cast: true, receive: true });
  addMerged(terraceSideGeoms, makeMat(pal.terraceSide, 0.58, 0.26, false), { name: "terrace-sides", cast: true, receive: true });
  addMerged(metalTrimGeoms, makePhysicalDeckMat(pal.metalTrim, { roughness: 0.26, metalness: 0.72, clearcoat: 0.12, clearcoatRoughness: 0.32, useBump: false, envMapIntensity: dark ? 1.48 : 1.22 }), { name: "metal-trims", cast: false, receive: true });
  addMerged(metalDarkGeoms, makePhysicalDeckMat(pal.metalDark, { roughness: 0.32, metalness: 0.68, clearcoat: 0.10, clearcoatRoughness: 0.34, useBump: false, envMapIntensity: dark ? 1.32 : 1.10 }), { name: "metal-dark", cast: true, receive: true });
  addMerged(seamGrooveGeoms, makeMat(pal.seamGroove, 0.88, 0.08, false), { name: "seam-grooves", cast: false, receive: true });

  // Subtle dashed monochrome perimeter around unassigned staging zone (hidden when empty in live mode)
  if (showUnassigned) {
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
  }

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

  // Clean architectural stage: zero decorative cone trees, boulders, or floating iceberg islets.

  // === 9. Trusted Role Anchor Collars (dynamic, monochrome metallic, zero fabricated roles) ===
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
  showUnassigned = true,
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
  let minX = showRemote ? -8.8 : -3.9, maxX = showUnassigned ? 7.7 : 5.2, minY = -4.2, maxY = 3.7;
  for (const z of Object.values(zones)) {
    if (!showRemote && z.key === "remote") continue;
    if (!showUnassigned && z.key === "unassigned") continue;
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
      water: "#0e1625",
      shoal: "#131d2f",
      shore: "#111a2a",
      shoreStroke: "#24344d",
      plateau: "#141f31",
      zoneFill: {
        remote: "#192539",
        living: "#1b273c",
        study: "#182235",
        entry: "#172133",
        unassigned: "#141d2d",
      },
      zoneStroke: "#32445e",
      terraceFill: "#25334a",
      terraceStroke: "#536785",
      collarPrimary: "#9bb0cc",
      collarSecondary: "#71859e",
      labelText: "#94a3b8",
      pillBg: "rgba(15,23,42,0.92)",
      pillBorder: "#33445e",
      pillText: "#e2e8f0",
      overflowPad: "#1d293d",
      overflowStroke: "#3d516b",
    }
    : {
      water: "#e2e8f0",
      shoal: "#d5deea",
      shore: "#b8c4d4",
      shoreStroke: "#94a3b8",
      plateau: "#cbd5e1",
      zoneFill: {
        remote: "#dbe4ef",
        living: "#dfe6f0",
        study: "#d8e0ec",
        entry: "#dbe3ee",
        unassigned: "#d3dce8",
      },
      zoneStroke: "#94a3b8",
      terraceFill: "#cad3e0",
      terraceStroke: "#78899f",
      collarPrimary: "#475569",
      collarSecondary: "#64748b",
      labelText: "#475569",
      pillBg: "rgba(255,255,255,0.94)",
      pillBorder: "#cbd5e1",
      pillText: "#0f172a",
      overflowPad: "#cfd8e4",
      overflowStroke: "#7b8b9e",
    };

  // Studio backdrop extending far outside viewBox so zero letterbox bars appear
  svg.append(svgEl("rect", {
    x: String(vbX - 2400),
    y: String(vbY - 2400),
    width: String(vbW + 4800),
    height: String(vbH + 4800),
    fill: pal.water,
  }));
  svg.style.background = pal.water;

  // Clean stepped architectural stage plinth contours (no cartoon islands/trees/moss)
  const svgMainContour = showUnassigned ? MAIN_ISLAND_CONTOUR : MAIN_ISLAND_NO_UNASSIGNED_CONTOUR;
  const svgMainCenterX = showUnassigned ? 1.90 : 0.78;
  svg.append(
    svgEl("path", { d: smoothSvgClosedPath(svgMainContour, map2D, 1.035, svgMainCenterX, -0.25), fill: pal.shore, stroke: pal.shoreStroke, "stroke-width": "1.2" }),
    svgEl("path", { d: smoothSvgClosedPath(svgMainContour, map2D, 0.985, svgMainCenterX, -0.25), fill: pal.plateau }),
  );
  if (showRemote) {
    svg.append(
      svgEl("path", { d: smoothSvgClosedPath(REMOTE_ISLAND_CONTOUR, map2D, 1.045, -6.20, 0.20), fill: pal.shore, stroke: pal.shoreStroke, "stroke-width": "1.2" }),
      svgEl("path", { d: smoothSvgClosedPath(REMOTE_ISLAND_CONTOUR, map2D, 0.985, -6.20, 0.20), fill: pal.plateau }),
    );
  }

  // Draw rounded zone concept cards inside the sculpted islands
  const zoneLabelQueue = [];
  for (const z of [zones.remote, zones.living, zones.study, zones.entry, zones.unassigned]) {
    if (!showRemote && z.key === "remote") continue;
    if (!showUnassigned && z.key === "unassigned") continue;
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
    // Subtle zone captions pinned cleanly to the front-left corner of each terrace pad
    const lp = map2D(z.x - z.w / 2 + 0.24, z.z + z.d / 2 - 0.18);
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

  // Clean architectural stage: zero trees or boulders in 2D schematic fallback.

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
  const heroSvgCenter = map2D(zones.living.x, zones.living.z);
  svg.append(svgEl("circle", {
    cx: heroSvgCenter.sx.toFixed(1),
    cy: heroSvgCenter.sy.toFixed(1),
    r: (0.79 * SCALE).toFixed(1),
    fill: pal.terraceFill,
    stroke: pal.terraceStroke,
    "stroke-width": "1.1",
  }));
  addFlatDeck(zones.study.x, zones.study.z, 2.76, 1.56, 12);

  // Neutral trusted role anchor collars & subtle rings strictly under visible devices (zero empty rings)
  const { primaries, secondaries, peers } = resolveAnchorCollars({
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
  for (const d of peers) {
    const cp = map2D(d.x, d.z);
    svg.append(svgEl("circle", {
      cx: cp.sx.toFixed(1),
      cy: cp.sy.toFixed(1),
      r: "24",
      fill: "none",
      stroke: dark ? "#60a5fa" : "#3b82f6",
      "stroke-width": "1.2",
      opacity: dark ? "0.45" : "0.35",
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
      const baseStyle = computeLinkVisualStyle(l);
      const isAccess = baseStyle.kind === "access";
      const style = isAccess
        ? { ...baseStyle, colorHex: 0x64748b, cssColor: "#64748b", isKeyLink: false }
        : baseStyle;
      const archLift = style.kind === "overlay" ? 48 : style.kind === "proxy" ? 36 : style.kind === "route" ? 24 : (pa.zone !== pb.zone ? 16 : 10);
      const mx = (a.sx + b.sx) / 2;
      const my = (a.sy + b.sy) / 2 - archLift - slot * 16;
      svg.append(svgEl("path", {
        d: `M ${a.sx.toFixed(1)} ${a.sy.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${b.sx.toFixed(1)} ${b.sy.toFixed(1)}`,
        fill: "none",
        stroke: style.cssColor,
        "stroke-width": style.isKeyLink ? "2.4" : "1.4",
        "stroke-dasharray": style.dashed ? (style.isRelay ? "6 4" : "4 3") : null,
        opacity: style.isKeyLink ? "0.92" : "0.52",
      }));
      const endpointSel = Boolean(selectedDeviceId && (l.from === selectedDeviceId || l.to === selectedDeviceId));
      const showPill = style.isKeyLink
        && style.labelText
        && (style.kind === "overlay" || style.kind === "route" || layer === "proxy" || (style.kind === "proxy" && endpointSel));
      if (showPill) {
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
