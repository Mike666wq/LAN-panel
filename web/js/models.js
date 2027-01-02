import * as THREE from "../vendor/three/three.module.js";
import { GLTFLoader } from "../vendor/three/loaders/GLTFLoader.js";
import { getPhotoKeys } from "./assets.js";

// Strict whitelist of model keys matching lan/demo.py photo keys, model-only原创 keys, + role fallbacks.
// Never guess a specific brand/model when photo is null! Never construct URLs from unwhitelisted strings.
const PHOTO_MODEL_KEYS = new Set(getPhotoKeys());
const MODEL_ONLY_KEYS = new Set([
  "xiaomi-be3600",
  "asus-tianxuan-5-pro",
  "asus-vivobook-2in1",
  "macbook-m1",
]);
const ROLE_MODEL_KEYS = new Set([
  "server",
  "relay",
  "unknown",
  "router",
  "switch",
  "ap",
  "mini",
  "desktop",
  "laptop",
  "nas",
  "phone",
  "tablet",
  "speaker",
  "camera",
]);

// Desired visual target height/footprint (in diorama meters) per model key / category.
// Phones, Mac mini & compact network gear are moderately enlarged so hardware features read clearly in miniature view.
const TARGET_VISUAL_SIZE = Object.freeze({
  "focus-g": { maxDim: 1.18, kind: "desktop", rotY: 0.72, inspectPreset: "threeQuarter", inspectDir: [-0.74, 0.36, 0.64] },
  "desktop": { maxDim: 1.15, kind: "desktop", rotY: -0.45, inspectPreset: "threeQuarter" },
  "qnap-ts-251": { maxDim: 1.02, kind: "nas", rotY: 0.48, inspectPreset: "threeQuarter" },
  "synology-ds223j": { maxDim: 1.02, kind: "nas", rotY: 0.48, inspectPreset: "threeQuarter" },
  "nas": { maxDim: 1.02, kind: "nas", rotY: 0.48, inspectPreset: "threeQuarter" },
  "server": { maxDim: 1.08, kind: "server", rotY: -0.32, inspectPreset: "threeQuarter" },
  "relay": { maxDim: 0.88, kind: "relay", rotY: 0.34, inspectPreset: "threeQuarter" },
  "nighthawk-ac1900": { maxDim: 1.12, kind: "router", rotY: 0.42, inspectPreset: "threeQuarter" },
  // Upright silver-white 4-antenna router: slight front yaw keeps all 4 antennas,
  // right-side Wi-Fi 7 antenna emboss, and front cyan LED bar clearly visible in main scene.
  "xiaomi-be3600": { maxDim: 1.18, kind: "router", rotY: 0.12, baseMat: true, inspectPreset: "front" },
  "archer-be800": { maxDim: 1.08, kind: "router", rotY: 0.42, inspectPreset: "threeQuarter" },
  "router": { maxDim: 1.08, kind: "router", rotY: 0.42, inspectPreset: "threeQuarter" },
  "eero-6": { maxDim: 0.68, kind: "ap", rotY: 0.35, inspectPreset: "threeQuarter" },
  "unifi-ac": { maxDim: 0.78, kind: "ap", rotY: 0.25, inspectPreset: "top" },
  "ap": { maxDim: 0.78, kind: "ap", rotY: 0.25, inspectPreset: "top" },
  "gs105": { maxDim: 0.84, kind: "switch", rotY: 0.38, inspectPreset: "front" },
  "switch": { maxDim: 0.84, kind: "switch", rotY: 0.38, inspectPreset: "front" },
  "mac-mini-m4": { maxDim: 1.08, kind: "mini", rotY: 0.32, inspectPreset: "threeQuarter" },
  "mac-mini-2018": { maxDim: 1.08, kind: "mini", rotY: 0.44, inspectPreset: "threeQuarter" },
  "mini": { maxDim: 1.06, kind: "mini", rotY: 0.44, inspectPreset: "threeQuarter" },
  "thinkpad-t460": { maxDim: 1.12, kind: "laptop", rotY: 0.34, inspectPreset: "threeQuarter" },
  "asus-tianxuan-5-pro": { maxDim: 1.16, kind: "laptop", rotY: -0.20, inspectPreset: "threeQuarter", inspectDir: [0.5, 0.42, 0.76] },
  "asus-vivobook-2in1": { maxDim: 1.04, kind: "tablet-2in1", rotY: 0.24, inspectPreset: "threeQuarter", inspectDir: [0.58, 0.36, 0.73] },
  "macbook-m1": { maxDim: 1.14, kind: "laptop", rotY: 0.22, inspectPreset: "threeQuarter" },
  "macbook-pro-16": { maxDim: 1.12, kind: "laptop", rotY: 0.34, inspectPreset: "threeQuarter" },
  "laptop": { maxDim: 1.1, kind: "laptop", rotY: 0.34, inspectPreset: "threeQuarter" },
  // Phones face the hero camera (+Z front glass screen) and lean slightly backward (-0.34 rad)
  // on a minimalist dock stand so wallpaper & titanium bezel read clearly from the elevated camera.
  "iphone-15-pro": { maxDim: 1.06, kind: "phone", rotY: 0.24, dioramaTiltX: -0.34, phoneStand: true, inspectPreset: "front" },
  "galaxy-s24-ultra": { maxDim: 1.10, kind: "phone", rotY: 0.26, dioramaTiltX: -0.34, phoneStand: true, inspectPreset: "front" },
  "phone": { maxDim: 1.06, kind: "phone", rotY: 0.24, dioramaTiltX: -0.34, phoneStand: true, inspectPreset: "front" },
  "ipad-pro-11": { maxDim: 0.88, kind: "tablet", rotY: Math.PI - 0.5, inspectPreset: "back" },
  "tablet": { maxDim: 0.88, kind: "tablet", rotY: Math.PI - 0.5, inspectPreset: "back" },
  "homepod-mini": { maxDim: 0.62, kind: "speaker", rotY: 0.3, inspectPreset: "threeQuarter" },
  "speaker": { maxDim: 0.62, kind: "speaker", rotY: 0.3, inspectPreset: "threeQuarter" },
  "tapo-c100": { maxDim: 0.7, kind: "camera", rotY: 0.35, inspectPreset: "front" },
  "camera": { maxDim: 0.7, kind: "camera", rotY: 0.35, inspectPreset: "front" },
  "unknown": { maxDim: 0.7, kind: "unknown", rotY: 0.32, inspectPreset: "threeQuarter" },
});

export function resolveModelKey(device) {
  if (!device) return "unknown";
  if (
    typeof device.photo === "string" &&
    (PHOTO_MODEL_KEYS.has(device.photo) || MODEL_ONLY_KEYS.has(device.photo) || device.photo === "server" || device.photo === "relay" || device.photo === "unknown")
  ) {
    return device.photo;
  }
  const kind = String(device.kind || "").toLowerCase();
  const observed = String(device.discovery?.observedHostname || "").toLowerCase();
  const name = String(device.name || "").toLowerCase();
  const model = String(device.model || "").toLowerCase();
  const hwModel = String(device.hardwareModel || device.os?.hardwareModel || "").toLowerCase();
  const id = String(device.id || "").toLowerCase();
  const hay = [kind, model, hwModel, observed, name, id].filter(Boolean).join(" ");

  // Explicit infrastructure / relay matching first
  if (kind.includes("中转") || hay.includes("relay")) return "relay";
  if (kind.includes("服务器") || kind.includes("网关")) return "server";
  if (kind.includes("路由") || hay.includes("be3600") || hay.includes("小米路由") || hay.includes("xiaoqiang")) {
    if (hay.includes("be3600") || hay.includes("小米路由") || hay.includes("xiaomi")) return "xiaomi-be3600";
    return "router";
  }
  if (kind.includes("交换机")) return "switch";
  if (kind.includes("接入点") || kind.includes("ap")) return "ap";
  if (kind.includes("nas") || kind.includes("存储")) return "nas";

  // Smart hardware / hostname matching against available GLB models
  if (hay.includes("macmini8,1") || (hay.includes("mac mini") && hay.includes("2018"))) return "mac-mini-2018";
  if (
    hay.includes("mac mini")
    || hay.includes("macmini")
    || hay.includes("mac18,5")
    || hay.includes("mac16,10")
    || hay.includes("mac16,11")
    || hay.includes("bbben的mac mini")
    || kind.includes("迷你主机")
  ) {
    return "mac-mini-m4";
  }
  if (hay.includes("iphone")) return "iphone-15-pro";
  if (hay.includes("k70") || hay.includes("redmi") || hay.includes("android") || hay.includes("galaxy")) {
    return "galaxy-s24-ultra";
  }
  if (kind.includes("手机") || hay.includes("phone")) return "phone";
  if (kind.includes("平板") || hay.includes("ipad")) return "tablet";
  if (hay.includes("天选") || hay.includes("tianxuan")) return "asus-tianxuan-5-pro";
  const isMacBook = (
    hay.includes("macbook")
    || hay.includes("macbookair")
    || hay.includes("macbookpro")
    || hay.includes("macbook air")
    || hay.includes("macbook pro")
    || hay.includes("macbook m1")
    || ((hay.includes("mac") || hay.includes("apple")) && hay.includes("m1"))
  );
  if (isMacBook) return "macbook-m1";
  if (hay.includes("笔记本") || hay.includes("laptop") || hay.includes("thinkpad")) {
    if (hay.includes("thinkpad")) return "thinkpad-t460";
    return "laptop";
  }
  if (kind.includes("台式机")) return "desktop";
  if (kind.includes("音箱") || hay.includes("homepod")) return "speaker";
  if (kind.includes("摄像头") || hay.includes("tapo")) return "camera";
  return "unknown";
}

export function getVisualSpec(modelKey) {
  return TARGET_VISUAL_SIZE[modelKey] || TARGET_VISUAL_SIZE.unknown;
}

export function isValidModelKey(key) {
  return typeof key === "string" && (PHOTO_MODEL_KEYS.has(key) || MODEL_ONLY_KEYS.has(key) || ROLE_MODEL_KEYS.has(key));
}

// Track optional Blender model manifest (web/assets/models/manifest.json)
// so we never spam 404 requests while modeling is still in progress.
let manifestPromise = null;
let readyGlbSet = new Set();
let readyPngSet = new Set();
let modelManifestLoaded = false;

export async function loadModelManifest({ force = false } = {}) {
  if (manifestPromise && !force) return manifestPromise;
  manifestPromise = (async () => {
    try {
      const r = await fetch("assets/models/manifest.json", {
        method: "GET",
        cache: "no-store",
        credentials: "same-origin",
      });
      if (!r.ok) {
        modelManifestLoaded = false;
        readyGlbSet = new Set();
        readyPngSet = new Set();
        return { loaded: false, glbs: [], pngs: [] };
      }
      const json = await r.json();
      const glbs = Array.isArray(json?.glbs)
        ? json.glbs.filter(isValidModelKey)
        : Array.isArray(json?.models)
          ? json.models.filter(isValidModelKey)
          : [];
      const pngs = Array.isArray(json?.pngs)
        ? json.pngs.filter(isValidModelKey)
        : Array.isArray(json?.models)
          ? json.models.filter(isValidModelKey)
          : [];
      readyGlbSet = new Set(glbs);
      readyPngSet = new Set(pngs);
      modelManifestLoaded = true;
      return { loaded: true, glbs, pngs };
    } catch {
      modelManifestLoaded = false;
      readyGlbSet = new Set();
      readyPngSet = new Set();
      return { loaded: false, glbs: [], pngs: [] };
    }
  })();
  return manifestPromise;
}

export function getModelStatus() {
  return {
    manifestLoaded: modelManifestLoaded,
    glbCount: readyGlbSet.size,
    pngCount: readyPngSet.size,
  };
}

export function getModelPngPath(device) {
  const key = resolveModelKey(device);
  if (readyPngSet.has(key)) return `assets/models/${key}.png`;
  return null;
}

export function hasModelGlb(modelKey) {
  return readyGlbSet.has(modelKey);
}

const glbCache = new Map();
let sharedLoader = null;

function getLoader() {
  if (!sharedLoader) {
    // All current Blender models use standard glTF PBR + KHR_materials_clearcoat (zero meshopt/Draco).
    sharedLoader = new GLTFLoader();
  }
  return sharedLoader;
}

export async function loadNormalizedGlb(modelKey) {
  if (!readyGlbSet.has(modelKey)) return null;
  if (glbCache.has(modelKey)) {
    const cached = glbCache.get(modelKey);
    return cached ? cached.clone(true) : null;
  }
  const url = `assets/models/${modelKey}.glb`;
  const loader = getLoader();
  try {
    const gltf = await loader.loadAsync(url);
    const root = gltf.scene || (gltf.scenes && gltf.scenes[0]);
    if (!root) return null;

    // Normalize per spec: +Y up, +Z front, bottom-center origin, uniform visual scale via Box3
    const wrapper = new THREE.Group();
    wrapper.name = `model-${modelKey}`;
    root.traverse((obj) => {
      if (obj.isMesh) {
        obj.castShadow = true;
        obj.receiveShadow = true;
        if (modelKey === "mac-mini-m4" && obj.material && "envMapIntensity" in obj.material) {
          obj.material.envMapIntensity = 1.25;
        }
      }
    });
    const box = new THREE.Box3().setFromObject(root);
    const size = new THREE.Vector3();
    const center = new THREE.Vector3();
    box.getSize(size);
    box.getCenter(center);
    const maxDim = Math.max(size.x, size.y, size.z, 0.001);
    const spec = getVisualSpec(modelKey);
    const scale = spec.maxDim / maxDim;

    root.scale.setScalar(scale);
    root.position.set(-center.x * scale, -box.min.y * scale, -center.z * scale);
    wrapper.add(root);

    glbCache.set(modelKey, wrapper);
    return wrapper.clone(true);
  } catch {
    glbCache.set(modelKey, null);
    return null;
  }
}

// Refined matte industrial-design architectural silhouettes used while Blender GLBs are pending.
// Clean monochromatic aluminum/graphite/ceramic palette — zero neon or cartoon styling.
function stdMat(color, metalness = 0.12, roughness = 0.58) {
  return new THREE.MeshStandardMaterial({ color, metalness, roughness });
}

function addBox(parent, w, h, d, mat, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
  m.position.set(x, y + h / 2, z);
  m.castShadow = true;
  m.receiveShadow = true;
  parent.add(m);
  return m;
}

export function buildProxyModel(modelKey, { dark = false } = {}) {
  const g = new THREE.Group();
  g.name = `proxy-${modelKey}`;
  g.userData.isProxy = true;

  const alu = stdMat(dark ? 0xcfd6df : 0xd5dbe3, 0.72, 0.34);
  const spaceGray = stdMat(dark ? 0x677282 : 0x566171, 0.55, 0.42);
  const graphite = stdMat(dark ? 0x434d5c : 0x2f3846, 0.22, 0.55);
  const ceramic = stdMat(dark ? 0xd9dfe8 : 0xf2f4f7, 0.05, 0.48);
  const accentBlue = stdMat(0x52739a, 0.25, 0.5);
  const screenMat = stdMat(dark ? 0x1e2d40 : 0x293b52, 0.35, 0.22);
  const pendingMat = new THREE.MeshStandardMaterial({
    color: dark ? 0x9aa6b5 : 0xb2bcc9,
    metalness: 0.05,
    roughness: 0.75,
    transparent: true,
    opacity: 0.86,
  });

  const spec = getVisualSpec(modelKey);
  const kind = spec.kind;

  if (kind === "mini") {
    const is2018 = modelKey === "mac-mini-2018";
    const body = is2018 ? spaceGray : alu;
    const w = is2018 ? 0.66 : 0.52;
    const h = is2018 ? 0.14 : 0.2;
    addBox(g, w, h, w, body, 0, 0.015, 0);
    addBox(g, w * 0.86, 0.015, w * 0.86, graphite, 0, 0, 0);
    // tiny front status dot
    addBox(g, 0.03, 0.018, 0.012, ceramic, w * 0.32, h * 0.45, w / 2 + 0.002);
  } else if (kind === "router") {
    if (modelKey === "xiaomi-be3600") {
      // Neutral upright silver-white 4-antenna router proxy while GLB is pending (never Nighthawk black)
      addBox(g, 0.78, 0.38, 0.22, ceramic, 0, 0.015, 0);
      addBox(g, 0.74, 0.015, 0.2, graphite, 0, 0, 0);
      for (const ax of [-0.31, -0.105, 0.105, 0.31]) {
        addBox(g, 0.088, 0.36, 0.022, ceramic, ax, 0.38, -0.09);
      }
      // Subtle lower-center cyan LED bar
      addBox(g, 0.055, 0.012, 0.012, stdMat(0x0ea5e9, 0.0, 0.35), 0, 0.12, 0.112);
    } else {
      addBox(g, 0.78, 0.14, 0.56, graphite, 0, 0.01, 0);
      // angled antennas
      for (const ax of [-0.26, 0, 0.26]) {
        const ant = new THREE.Mesh(new THREE.CylinderGeometry(0.018, 0.022, 0.42, 10), graphite);
        ant.position.set(ax, 0.31, -0.22);
        ant.rotation.x = -0.18;
        ant.castShadow = true;
        g.add(ant);
      }
      // front recessed indicator bar
      addBox(g, 0.46, 0.018, 0.016, alu, 0, 0.07, 0.285);
    }
  } else if (kind === "switch") {
    addBox(g, 0.64, 0.11, 0.36, accentBlue, 0, 0.005, 0);
    for (let i = 0; i < 5; i++) {
      addBox(g, 0.065, 0.05, 0.016, graphite, -0.2 + i * 0.1, 0.03, 0.183);
    }
  } else if (kind === "ap") {
    const disc = new THREE.Mesh(new THREE.CylinderGeometry(0.29, 0.33, 0.09, 28), ceramic);
    disc.position.y = 0.045;
    disc.castShadow = true;
    disc.receiveShadow = true;
    g.add(disc);
    const ring = new THREE.Mesh(new THREE.TorusGeometry(0.11, 0.012, 8, 28), alu);
    ring.rotation.x = Math.PI / 2;
    ring.position.y = 0.092;
    g.add(ring);
  } else if (kind === "server") {
    // Sleek compact edge gateway chassis (mint)
    addBox(g, 0.62, 0.5, 0.72, spaceGray, 0, 0.015, 0);
    addBox(g, 0.56, 0.42, 0.03, graphite, 0, 0.055, 0.355);
    for (let i = 0; i < 3; i++) {
      addBox(g, 0.44, 0.018, 0.012, alu, 0, 0.16 + i * 0.09, 0.374);
    }
    addBox(g, 0.06, 0.018, 0.015, ceramic, -0.18, 0.1, 0.375);
  } else if (kind === "relay") {
    // Compact cloud/relay pillar silhouette scaled harmoniously next to mini PC & phone
    const col = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.21, 0.5, 20), spaceGray);
    col.position.y = 0.25;
    col.castShadow = true;
    col.receiveShadow = true;
    g.add(col);
    const cap = new THREE.Mesh(new THREE.CylinderGeometry(0.185, 0.185, 0.038, 20), alu);
    cap.position.y = 0.5;
    cap.castShadow = true;
    g.add(cap);
    const band = new THREE.Mesh(new THREE.CylinderGeometry(0.184, 0.184, 0.03, 20), ceramic);
    band.position.y = 0.39;
    g.add(band);
  } else if (kind === "desktop") {
    // ATX tower
    const caseColor = modelKey === "focus-g" ? stdMat(0x4b74a8, 0.28, 0.48) : spaceGray;
    addBox(g, 0.42, 0.92, 0.74, caseColor, 0, 0.015, 0);
    addBox(g, 0.36, 0.82, 0.025, graphite, 0, 0.06, 0.37);
    // side subtle glass bezel
    addBox(g, 0.02, 0.64, 0.52, screenMat, 0.21, 0.16, -0.02);
  } else if (kind === "nas") {
    // Dual-bay NAS
    addBox(g, 0.44, 0.68, 0.62, graphite, 0, 0.01, 0);
    addBox(g, 0.15, 0.5, 0.024, spaceGray, -0.095, 0.09, 0.312);
    addBox(g, 0.15, 0.5, 0.024, spaceGray, 0.095, 0.09, 0.312);
  } else if (kind === "laptop") {
    const isTianxuan = modelKey === "asus-tianxuan-5-pro";
    addBox(g, 0.86, isTianxuan ? 0.052 : 0.042, 0.58, graphite, 0, 0, 0.08);
    if (isTianxuan) {
      // Subtle cyan WASD accent hint on gaming proxy deck
      addBox(g, 0.08, 0.008, 0.06, stdMat(0x22d3c5, 0.0, 0.35), -0.22, 0.052, 0.02);
    }
    const lid = new THREE.Group();
    lid.position.set(0, isTianxuan ? 0.05 : 0.04, -0.2);
    lid.rotation.x = -0.32;
    const lidMat = (modelKey === "macbook-m1" || modelKey === "macbook-pro-16") ? alu : isTianxuan ? spaceGray : graphite;
    addBox(lid, 0.86, 0.54, 0.032, lidMat, 0, 0, 0);
    if (isTianxuan) {
      // Protruding top camera bump
      addBox(lid, 0.22, 0.022, 0.032, graphite, 0, 0.54, 0);
    }
    addBox(lid, 0.78, 0.46, 0.008, isTianxuan ? stdMat(0x18a99e, 0.15, 0.28) : screenMat, 0, 0.04, 0.018);
    g.add(lid);
  } else if (kind === "tablet-2in1") {
    // Ultra-thin detachable 2-in-1 tablet + slim folio keyboard + rear kickstand schematic proxy
    addBox(g, 0.82, 0.018, 0.58, graphite, 0, 0, 0.06);
    addBox(g, 0.82, 0.028, 0.038, spaceGray, 0, 0.018, -0.21);
    const tab = new THREE.Group();
    tab.position.set(0, 0.042, -0.21);
    tab.rotation.x = -0.28;
    addBox(tab, 0.82, 0.5, 0.022, spaceGray, 0, 0, 0);
    addBox(tab, 0.78, 0.44, 0.008, stdMat(0x3b8f6b, 0.12, 0.26), 0, 0.03, 0.013);
    g.add(tab);
    const kick = new THREE.Mesh(new THREE.BoxGeometry(0.8, 0.28, 0.014), spaceGray);
    kick.position.set(0, 0.12, -0.34);
    kick.rotation.x = 0.58;
    kick.castShadow = true;
    g.add(kick);
  } else if (kind === "phone") {
    // Upright smartphone proxy (~69 deg) matching normalized GLB scale & rear-facing camera stance
    addBox(g, 0.38, 0.026, 0.3, graphite, 0, 0, 0.04);
    const body = new THREE.Group();
    body.position.set(0, 0.03, 0);
    body.rotation.x = 0.36;
    addBox(body, 0.38, 0.78, 0.048, modelKey === "galaxy-s24-ultra" ? spaceGray : alu, 0, 0, 0);
    addBox(body, 0.34, 0.72, 0.01, screenMat, 0, 0.03, 0.025);
    // Subtle rear camera lenses on -Z face (exposed toward diorama camera after rotY ~ PI)
    for (let i = 0; i < 3; i++) {
      const lens = new THREE.Mesh(new THREE.CylinderGeometry(0.038, 0.04, 0.018, 16), graphite);
      lens.rotation.x = Math.PI / 2;
      lens.position.set(0.095, 0.62 - i * 0.095, -0.028);
      body.add(lens);
    }
    g.add(body);
  } else if (kind === "speaker") {
    const ball = new THREE.Mesh(new THREE.SphereGeometry(0.22, 24, 20), graphite);
    ball.scale.set(1, 0.88, 1);
    ball.position.y = 0.19;
    ball.castShadow = true;
    ball.receiveShadow = true;
    g.add(ball);
    const top = new THREE.Mesh(new THREE.CylinderGeometry(0.11, 0.11, 0.012, 20), screenMat);
    top.position.y = 0.382;
    g.add(top);
  } else if (kind === "camera") {
    const base = new THREE.Mesh(new THREE.CylinderGeometry(0.16, 0.19, 0.05, 20), ceramic);
    base.position.y = 0.025;
    base.castShadow = true;
    g.add(base);
    const stem = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.045, 0.18, 12), ceramic);
    stem.position.set(0, 0.13, -0.02);
    g.add(stem);
    const head = new THREE.Mesh(new THREE.SphereGeometry(0.145, 20, 16), ceramic);
    head.scale.set(0.92, 1.05, 0.82);
    head.position.set(0, 0.3, 0.01);
    head.castShadow = true;
    g.add(head);
    const lens = new THREE.Mesh(new THREE.CylinderGeometry(0.068, 0.068, 0.04, 18), graphite);
    lens.rotation.x = Math.PI / 2;
    lens.position.set(0, 0.3, 0.12);
    g.add(lens);
  } else {
    // Unknown device: clean rounded matte pedestal cube with subtle question bar
    addBox(g, 0.44, 0.36, 0.44, pendingMat, 0, 0.01, 0);
    const edges = new THREE.LineSegments(
      new THREE.EdgesGeometry(new THREE.BoxGeometry(0.46, 0.38, 0.46)),
      new THREE.LineBasicMaterial({ color: 0x64748b, transparent: true, opacity: 0.5 }),
    );
    edges.position.y = 0.19;
    g.add(edges);
  }

  return g;
}
