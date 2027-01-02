import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import {
  FLOW_UI_ICON_SPECS,
  getLegacyFlowIconUrl,
  resolveUnifiedFlowIcon,
  getFlowUiIconPath,
} from "../web/js/flow-ui-icons.js";
import {
  getLocalOsIcon,
  resolveCandidateOsIconId,
  getCandidateOsIcon,
} from "../web/js/assets.js";

const ROOT = path.resolve(import.meta.dirname, "..");
const WEB_DIR = path.join(ROOT, "web");
const FLOW_UI_DIR = path.join(WEB_DIR, "assets/icons/flow-ui");

function walkFiles(dir, exts) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "vendor" || entry.name === "assets") continue;
      out.push(...walkFiles(full, exts));
    } else if (exts.some((ext) => entry.name.endsWith(ext))) {
      out.push(full);
    }
  }
  return out;
}

test("v2.4: zero remaining references to assets/icons/flow/ across web source", () => {
  const files = walkFiles(WEB_DIR, [".js", ".css", ".html"]);
  const offenders = [];
  for (const file of files) {
    const src = fs.readFileSync(file, "utf8");
    if (src.includes("assets/icons/flow/")) {
      offenders.push(path.relative(ROOT, file));
    }
  }
  assert.deepEqual(offenders, [], `Found forbidden assets/icons/flow/ refs in: ${offenders.join(", ")}`);
});

test("v2.4: all flow-ui registry keys and CSS mask URLs resolve to real tracked files", () => {
  const diskPngs = new Set(fs.readdirSync(FLOW_UI_DIR).filter((f) => f.endsWith(".png")));
  const keys = Object.keys(FLOW_UI_ICON_SPECS);
  assert.equal(keys.length, 45, "expected 45 unified flow-ui icon specs");

  for (const key of keys) {
    assert.ok(diskPngs.has(`${key}.png`), `missing PNG file on disk for ${key}`);
    const p = getFlowUiIconPath(key);
    assert.ok(p && p.startsWith(`assets/icons/flow-ui/${key}.png`), `bad path for ${key}: ${p}`);
    const unified = resolveUnifiedFlowIcon(key);
    assert.equal(unified?.source, "flow-ui", `${key} should resolve from flow-ui`);
    assert.ok(unified?.src.startsWith("assets/icons/flow-ui/"));
    assert.equal(getLegacyFlowIconUrl(key), null, `getLegacyFlowIconUrl(${key}) must return null`);
  }

  const flowCss = fs.readFileSync(path.join(WEB_DIR, "flow-icons.css"), "utf8");
  const urlMatches = [...flowCss.matchAll(/url\("([^"]+)"\)/g)].map((m) => m[1]);
  assert.ok(urlMatches.length >= 43, `expected at least 43 mask URLs, got ${urlMatches.length}`);
  for (const url of urlMatches) {
    assert.ok(url.startsWith("assets/icons/flow-ui/"), `unexpected CSS icon URL: ${url}`);
    const fileName = path.basename(url.split("?")[0]);
    assert.ok(diskPngs.has(fileName), `CSS references missing PNG: ${url}`);
  }
});

test("v2.4: candidate OS icon resolver maps common pending candidates cleanly", () => {
  assert.equal(resolveCandidateOsIconId("macOS"), "macos");
  assert.equal(resolveCandidateOsIconId("macOS 15.2 (候选)"), "macos");
  assert.equal(resolveCandidateOsIconId("Windows"), "windows-11");
  assert.equal(resolveCandidateOsIconId("Windows 11 Pro"), "windows-11");
  assert.equal(resolveCandidateOsIconId("Android"), "android");
  assert.equal(resolveCandidateOsIconId("Android 14"), "android");
  assert.equal(resolveCandidateOsIconId("iOS"), "ios");
  assert.equal(resolveCandidateOsIconId("iPadOS 18"), "ios");
  assert.equal(resolveCandidateOsIconId("Linux"), "linux");
  assert.equal(resolveCandidateOsIconId("Ubuntu Linux"), "linux");
  assert.equal(resolveCandidateOsIconId(""), null);
  assert.equal(resolveCandidateOsIconId("Unknown OS"), null);
  assert.equal(resolveCandidateOsIconId(null), null);

  const mac = getCandidateOsIcon("macOS");
  assert.equal(mac?.id, "macos");
  assert.equal(mac?.src, "assets/icons/macos.svg");
  assert.equal(mac?.candidate, true);
  assert.equal(mac?.neutral, false);

  const win = getCandidateOsIcon("Windows");
  assert.equal(win?.id, "windows-11");
  assert.equal(win?.src, "assets/icons/windows-11.svg");
  assert.equal(win?.mono, false);

  // Existing confirmed/pending contract for getLocalOsIcon stays intact
  assert.equal(getLocalOsIcon("macos", "pending").id, "monitor");
  assert.equal(getLocalOsIcon("macos", "confirmed").id, "macos");
});

test("v2.4: spatial candidate icons, empty unassigned zone hiding, and connection badges wired", () => {
  const spatialSrc = fs.readFileSync(path.join(WEB_DIR, "js/spatial.js"), "utf8");
  assert.ok(spatialSrc.includes("getCandidateOsIcon"), "spatial.js should import and use getCandidateOsIcon");
  assert.ok(!spatialSrc.includes("is-candidate"), "spatial.js should not apply faded .is-candidate class for candidate OS icons");
  assert.ok(spatialSrc.includes("showUnassigned"), "spatial.js should pass showUnassigned to scene & SVG fallback");

  const sceneSrc = fs.readFileSync(path.join(WEB_DIR, "js/spatial-scene.js"), "utf8");
  assert.ok(sceneSrc.includes("showUnassigned = true"), "spatial-scene.js should accept showUnassigned flag");
  assert.ok(sceneSrc.includes('z.key === "unassigned" && !showUnassigned'), "spatial-scene.js should skip empty unassigned terrace");
  assert.ok(sceneSrc.includes("if (showUnassigned)"), "spatial-scene.js should skip empty unassigned dashed border");

  const detailSrc = fs.readFileSync(path.join(WEB_DIR, "js/detail.js"), "utf8");
  assert.ok(detailSrc.includes("conn-badge"), "detail.js drawer header should render .conn-badge");

  const wallSrc = fs.readFileSync(path.join(WEB_DIR, "js/wall.js"), "utf8");
  assert.ok(wallSrc.includes("conn-badge"), "wall.js device cards should render .conn-badge");

  const stylesSrc = fs.readFileSync(path.join(WEB_DIR, "styles.css"), "utf8");
  assert.ok(stylesSrc.includes(".spatial-label-os-icon.is-candidate"), "styles.css should style .is-candidate");
  assert.ok(stylesSrc.includes("opacity: 0.78"), "styles.css should set candidate OS icon opacity to 0.78");
  assert.ok(stylesSrc.includes(".conn-badge"), "styles.css should define .conn-badge");
  assert.ok(stylesSrc.includes(".btn-ghost"), "styles.css should define .btn-ghost");
  assert.ok(stylesSrc.includes(".spatial-layer-btn"), "styles.css should define .spatial-layer-btn");
});

test("v2.4: CSP hygiene — zero innerHTML/outerHTML/insertAdjacentHTML and zero inline styles", () => {
  const html = fs.readFileSync(path.join(WEB_DIR, "index.html"), "utf8");
  assert.ok(!/\sstyle\s*=/i.test(html), "web/index.html must not contain inline style attributes");

  const jsDir = path.join(WEB_DIR, "js");
  for (const name of fs.readdirSync(jsDir).filter((f) => f.endsWith(".js"))) {
    const src = fs.readFileSync(path.join(jsDir, name), "utf8");
    assert.ok(!/\.innerHTML\s*=/.test(src), `${name} must not assign innerHTML`);
    assert.ok(!/\.outerHTML\s*=/.test(src), `${name} must not assign outerHTML`);
    assert.ok(!/insertAdjacentHTML\s*\(/.test(src), `${name} must not call insertAdjacentHTML`);
  }
});
