import { el, clear, svgEl } from "./dom.js";
import { getLocalPhoto, getLocalOsIcon, getCandidateOsIcon } from "./assets.js";
import { getModelPngPath } from "./models.js";
import { resolveModelFlowUiKey, resolveUnifiedFlowIcon, createFlowUiIconEl, isDisabledFlowIconKey } from "./flow-ui-icons.js";
import {
  GROUP_ORDER,
  deviceRoleInfo,
  discoveryPresenceMeta,
  deviceAnomalyCount,
  deviceHasStale,
  getDeviceLastObservedAt,
  selfLivenessInfo,
  formatOsDisplayName,
  resolveDeviceDisplayName,
  isDeviceTrulyOnline,
  servicePriorityScore,
  serviceSummaryBadge,
  formatCompactTime,
} from "./format.js";

export const INVENTORY_FILTER_CHIPS = Object.freeze([
  { key: "all", label: "全部" },
  { key: "online", label: "在线" },
  { key: "core-gateway", label: "核心网关" },
  { key: "os-pending", label: "系统待确认" },
  { key: "pending-claim", label: "待认领" },
  { key: "remote", label: "远端节点" },
]);

const CORE_GATEWAY_ROLES = new Set(["main_router", "proxy_node", "dns_server", "switch", "ap"]);

export function matchesInventoryFilterChip(device, chipKey, overview = null) {
  if (!device || typeof device !== "object") return false;
  if (!chipKey || chipKey === "all") return true;
  if (chipKey === "online") {
    return isDeviceTrulyOnline(device, overview);
  }
  if (chipKey === "core-gateway") {
    const roles = Array.isArray(device.networkRoles) ? device.networkRoles : [];
    const hasCoreRole = roles.some(
      (r) => r && CORE_GATEWAY_ROLES.has(r.role) && (r.confirmation === "confirmed" || r.confirmation === "manual" || !r.confirmation),
    );
    if (hasCoreRole) return true;
    if (device.group === "核心网络" || device.group === "网络设备") return true;
    const kind = String(device.kind || "");
    return /路由|网关|旁路由|交换|ap/i.test(kind);
  }
  if (chipKey === "os-pending") {
    const conf = device.os?.confidence || "unknown";
    return conf === "pending" || conf === "unknown";
  }
  if (chipKey === "pending-claim") {
    return Boolean(device.discovery?.tracked && device.discovery.confirmation === "pending");
  }
  if (chipKey === "remote") {
    if (device.isProjected || device.easytierPeer) return true;
    if (device.group === "远程节点") return true;
    const roles = Array.isArray(device.networkRoles) ? device.networkRoles : [];
    return roles.some((r) => r && r.role === "overlay_node");
  }
  return true;
}

export function createRoleGlyph(device, size = 12) {
  const role = deviceRoleInfo(device);
  const svg = svgEl("svg", {
    viewBox: "0 0 16 16",
    width: String(size),
    height: String(size),
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.6",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    class: `role-glyph is-${role.key}`,
    "aria-hidden": "true",
  });
  if (role.key === "network") {
    // Diamond node for routers/switches/APs
    svg.append(
      svgEl("polygon", { points: "8,1.8 14.2,8 8,14.2 1.8,8" }),
      svgEl("circle", { cx: "8", cy: "8", r: "1.6", fill: "currentColor", stroke: "none" }),
    );
  } else if (role.key === "host") {
    // Stacked server bars
    svg.append(
      svgEl("rect", { x: "2.2", y: "2.5", width: "11.6", height: "4.5", rx: "1" }),
      svgEl("rect", { x: "2.2", y: "9", width: "11.6", height: "4.5", rx: "1" }),
      svgEl("line", { x1: "5", y1: "4.75", x2: "5.01", y2: "4.75" }),
      svgEl("line", { x1: "5", y1: "11.25", x2: "5.01", y2: "11.25" }),
    );
  } else if (role.key === "remote") {
    // Globe / dashed ring for remote nodes
    svg.append(
      svgEl("circle", { cx: "8", cy: "8", r: "5.6" }),
      svgEl("ellipse", { cx: "8", cy: "8", rx: "2.6", ry: "5.6" }),
      svgEl("line", { x1: "2.6", y1: "8", x2: "13.4", y2: "8" }),
    );
  } else if (role.key === "unknown") {
    // Dashed hollow neutral circle for unknown/pending terminals
    svg.append(
      svgEl("circle", { cx: "8", cy: "8", r: "5.6", "stroke-dasharray": "2.6 2.2" }),
      svgEl("circle", { cx: "8", cy: "8", r: "1.3", fill: "currentColor", stroke: "none" }),
    );
  } else if (role.key === "terminal") {
    // Crisp rectangular device frame
    svg.append(
      svgEl("rect", { x: "2.5", y: "3", width: "11", height: "8", rx: "1.2" }),
      svgEl("line", { x1: "5.5", y1: "13.2", x2: "10.5", y2: "13.2" }),
    );
  } else {
    // Hexagon for smart/IoT devices
    svg.append(svgEl("polygon", { points: "8,1.8 13.4,4.9 13.4,11.1 8,14.2 2.6,11.1 2.6,4.9" }));
  }
  return svg;
}

export function stateMarkerClass(tone, kind = "state") {
  if (kind === "fault" || tone === "err") return "state-mark is-err";
  if (kind === "stale" || tone === "warn") return "state-mark is-warn";
  if (tone === "ok") return "state-mark is-ok";
  return "state-mark is-muted";
}

function fallbackDeviceIcon(kind) {
  const k = (kind || "").toLowerCase();
  const icon = svgEl("svg", {
    viewBox: "0 0 24 24",
    width: "26",
    height: "26",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.6",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  });
  if (k.includes("路由") || k.includes("网关") || k.includes("ap") || k.includes("接入")) {
    icon.append(
      svgEl("rect", { x: "3", y: "12", width: "18", height: "7", rx: "2" }),
      svgEl("path", { d: "M7 12V7M17 12V7M7 15.5h.01M11 15.5h.01" }),
    );
  } else if (k.includes("手机") || k.includes("平板")) {
    icon.append(
      svgEl("rect", { x: "7", y: "2", width: "10", height: "20", rx: "2" }),
      svgEl("line", { x1: "12", y1: "18", x2: "12.01", y2: "18" }),
    );
  } else if (k.includes("nas") || k.includes("存储")) {
    icon.append(
      svgEl("rect", { x: "4", y: "3", width: "16", height: "18", rx: "2" }),
      svgEl("line", { x1: "4", y1: "12", x2: "20", y2: "12" }),
      svgEl("circle", { cx: "8", cy: "7.5", r: "1" }),
      svgEl("circle", { cx: "8", cy: "16.5", r: "1" }),
    );
  } else {
    icon.append(
      svgEl("rect", { x: "3", y: "4", width: "18", height: "12", rx: "2" }),
      svgEl("path", { d: "M8 20h8M12 16v4" }),
    );
  }
  return icon;
}

const FLOW_ICON_KEYS = Object.freeze(new Set([
  "router",
  "gateway",
  "switch",
  "access-point",
  "desktop",
  "laptop",
  "phone",
  "tablet",
  "nas",
  "relay",
  "camera",
  "speaker",
  "cloud",
  "ethernet",
  "dns",
  "unknown",
]));

const EXPLICIT_PHOTO_KEY_TO_FLOW = Object.freeze({
  "xiaomi-be3600": "router",
  "nighthawk-ac1900": "router",
  "archer-be800": "router",
  "gs105": "switch",
  "unifi-ac": "access-point",
  "eero-6": "access-point",
  "mac-mini-m4": "desktop",
  "mac-mini-2018": "desktop",
  "focus-g": "desktop",
  "thinkpad-t460": "laptop",
  "asus-tianxuan-5-pro": "laptop",
  "asus-vivobook-2in1": "tablet",
  "macbook-m1": "laptop",
  "macbook-pro-16": "laptop",
  "qnap-ts-251": "nas",
  "synology-ds223j": "nas",
  "iphone-15-pro": "phone",
  "galaxy-s24-ultra": "phone",
  "ipad-pro-11": "tablet",
  "homepod-mini": "speaker",
  "tapo-c100": "camera",
  "relay": "relay",
});

function confirmedRoleSet(device) {
  const out = new Set();
  const roles = Array.isArray(device?.networkRoles) ? device.networkRoles : [];
  for (const r of roles) {
    if (r && r.role && (r.confirmation === "confirmed" || r.confirmation === "manual")) {
      out.add(r.role);
    }
  }
  return out;
}

// Strict explicit-field resolver: inspects ONLY photo key, kind, model, and confirmed/manual networkRoles.
// Never guesses device role or proxy status from device name, aliases, or id.
export function resolveFlowIconKey(device) {
  if (!device || typeof device !== "object") return "unknown";

  const photoKey = typeof device.photo === "string" ? device.photo.trim() : "";
  if (photoKey && Object.prototype.hasOwnProperty.call(EXPLICIT_PHOTO_KEY_TO_FLOW, photoKey)) {
    return EXPLICIT_PHOTO_KEY_TO_FLOW[photoKey];
  }

  const roles = confirmedRoleSet(device);
  const kind = typeof device.kind === "string" ? device.kind.trim().toLowerCase() : "";

  if (kind) {
    if (kind.includes("旁路由") || kind.includes("网关") || kind.includes("gateway")) return "gateway";
    if (kind.includes("主路由") || kind.includes("路由") || kind.includes("router")) return "router";
    if (kind.includes("交换") || kind.includes("switch")) return "switch";
    if (kind.includes("接入点") || kind.includes("无线ap") || kind === "ap" || /\bap\b/.test(kind) || kind.includes("access-point") || kind.includes("access point")) return "access-point";
    if (kind.includes("nas") || kind.includes("存储")) return "nas";
    if (kind.includes("中转") || kind.includes("relay")) return "relay";
    if (kind.includes("笔记本") || kind.includes("laptop")) return "laptop";
    if (kind.includes("平板") || kind.includes("tablet")) return "tablet";
    if (kind.includes("手机") || kind.includes("phone")) return "phone";
    if (kind.includes("摄像头") || kind.includes("camera")) return "camera";
    if (kind.includes("音箱") || kind.includes("speaker")) return "speaker";
    if (kind.includes("dns")) return "dns";
    if (kind.includes("云") || kind.includes("cloud")) return "cloud";
    if (kind.includes("有线") || kind.includes("以太网") || kind.includes("ethernet")) return "ethernet";
    if (kind.includes("台式") || kind.includes("迷你主机") || kind.includes("工作站") || kind.includes("desktop")) return "desktop";
    if (kind.includes("服务器") || kind.includes("server")) {
      if (roles.has("proxy_node")) return "gateway";
      if (roles.has("main_router")) return "router";
      if (roles.has("dns_server")) return "dns";
      if (roles.has("overlay_node")) return "cloud";
      return "desktop";
    }
  }

  const model = typeof device.model === "string" ? device.model.trim().toLowerCase() : "";
  if (model) {
    if (model.includes("gs105")) return "switch";
    if (model.includes("unifi") || model.includes("eero")) return "access-point";
    if (model.includes("be3600") || model.includes("nighthawk") || model.includes("archer")) return "router";
    if (model.includes("qnap") || model.includes("synology") || model.includes("ds223")) return "nas";
    if (model.includes("thinkpad") || model.includes("macbook")) return "laptop";
    if (model.includes("ipad")) return "tablet";
    if (model.includes("iphone") || model.includes("galaxy s")) return "phone";
    if (model.includes("homepod")) return "speaker";
    if (model.includes("tapo")) return "camera";
    if (model.includes("focus g") || model.includes("mac mini")) return "desktop";
  }

  if (roles.has("proxy_node")) return "gateway";
  if (roles.has("main_router")) return "router";
  if (roles.has("switch")) return "switch";
  if (roles.has("ap")) return "access-point";
  if (roles.has("dns_server")) return "dns";
  if (roles.has("overlay_node")) return "cloud";

  if (photoKey === "server") return "desktop";
  return "unknown";
}

export function getFlowIconPath(iconKey) {
  const key = typeof iconKey === "string" && FLOW_ICON_KEYS.has(iconKey) ? iconKey : "unknown";
  const unified = resolveUnifiedFlowIcon(key);
  return unified && unified.src ? unified.src : null;
}

function connectionBadgeToneClass(connText) {
  const s = String(connText || "").trim().toLowerCase();
  if (!s) return "";
  if (s.includes("easytier") || s.includes("p2p") || s.includes("组网") || s.includes("relay") || s.includes("中转")) return " is-overlay";
  if (s.includes("有线") || s.includes("ethernet") || s.includes("lan")) return " is-wired";
  if (s.includes("wi-fi") || s.includes("wifi") || s.includes("无线") || s.includes("5ghz") || s.includes("2.4ghz")) return " is-wifi";
  return "";
}

function buildFallbackContent(device, labelText, { useFlowIcon = true, size = "sm" } = {}) {
  const box = el("div", { class: "photo-fallback" });
  const caption = el("span", { text: labelText });
  if (useFlowIcon) {
    const iconKey = resolveFlowIconKey(device);
    const modelUiKey = resolveModelFlowUiKey(device);
    const targetKey = modelUiKey || iconKey;
    const sizeCls = `flow-icon-card${size === "lg" ? " is-lg" : ""}`;
    if (targetKey) {
      const uiEl = createFlowUiIconEl(targetKey, {
        sizeClass: sizeCls,
        allowLegacyFallback: false,
        fallbackFlowKey: null,
        onExhausted: (failedEl) => {
          if (failedEl.parentNode === box) {
            box.replaceChild(fallbackDeviceIcon(device.kind), failedEl);
          }
        },
      });
      if (uiEl) {
        if (uiEl.tagName === "IMG") {
          uiEl.loading = size === "lg" ? "eager" : "lazy";
        }
        box.append(uiEl, caption);
        return box;
      }
    }
    const iconPath = !isDisabledFlowIconKey(iconKey) ? getFlowIconPath(iconKey) : null;
    if (!iconPath) {
      box.append(fallbackDeviceIcon(device.kind), caption);
      return box;
    }
    const img = el("img", {
      class: `flow-icon ${sizeCls}`,
      src: iconPath,
      alt: "",
      "aria-hidden": "true",
      loading: size === "lg" ? "eager" : "lazy",
      decoding: "async",
      dataset: { flowIcon: iconKey },
    });
    img.addEventListener("error", () => {
      if (img.parentNode === box) {
        box.replaceChild(fallbackDeviceIcon(device.kind), img);
      }
    });
    box.append(img, caption);
  } else {
    box.append(fallbackDeviceIcon(device.kind), caption);
  }
  return box;
}

const GENERIC_MODEL_PNGS = new Set([
  "assets/models/server.png",
  "assets/models/relay.png",
  "assets/models/unknown.png",
]);

export function buildPhotoBox(device, size = "sm", extraClass = "card-photo-wrap") {
  // Prefer local Blender model render PNG from shared models.js manifest state;
  // fall back to offline Commons photo only when strictly whitelisted (never Nighthawk for xiaomi-be3600).
  // When no explicit physical model/photo image exists (including generic server/relay/unknown placeholders
  // when device.photo is unset), fall back to local Flow PNG icon (with SVG fallback on load error).
  const rawModelPng = getModelPngPath(device);
  const explicitPhotoKey = typeof device?.photo === "string" ? device.photo.trim() : "";
  const modelPng =
    rawModelPng && (explicitPhotoKey || !GENERIC_MODEL_PNGS.has(rawModelPng))
      ? rawModelPng
      : null;
  const photo = modelPng ? null : getLocalPhoto(device.photo, size);
  const imgSrc = modelPng || (photo ? photo.src : null);
  const imgAlt = modelPng
    ? `${device.name} 3D 模型渲染图`
    : device.model
      ? `${device.name}（${device.model}）`
      : `${device.name} 外观图`;

  const wrap = el("div", { class: modelPng ? `${extraClass} is-model-render` : extraClass });
  if (imgSrc) {
    const img = el("img", {
      class: size === "lg" ? "drawer-photo" : "card-photo",
      src: imgSrc,
      alt: imgAlt,
      loading: size === "lg" ? "eager" : "lazy",
      decoding: "async",
    });
    img.addEventListener("error", () => {
      clear(wrap);
      wrap.append(buildFallbackContent(device, "图片缺失", { useFlowIcon: false, size }));
    });
    wrap.append(img);
  } else {
    wrap.append(buildFallbackContent(device, device.kind || "待补素材", { useFlowIcon: true, size }));
  }
  return wrap;
}

export function buildOsLine(device, { showPendingDetail = false } = {}) {
  const os = device.os || {};
  const conf = os.confidence || "unknown";
  const pendingCandidate = conf === "pending" && typeof os.candidate === "string" && os.candidate.trim()
    ? os.candidate.trim()
    : "";
  const row = el("div", { class: "os-row" });

  const iconMeta = pendingCandidate
    ? (getCandidateOsIcon(pendingCandidate) || getLocalOsIcon(os.id, conf))
    : getLocalOsIcon(os.id, conf);
  const img = el("img", {
    class: `os-icon${iconMeta.mono ? " is-mono" : ""}`,
    src: iconMeta.src,
    alt: "",
    "aria-hidden": "true",
    decoding: "async",
  });
  row.append(img);

  if (conf === "confirmed" || conf === "manual") {
    row.append(el("span", { class: "os-text", text: formatOsDisplayName(os) }));
    if (conf === "manual") {
      row.append(el("span", { class: "badge is-accent", text: "手动" }));
    }
    if (os.stale) {
      row.append(el("span", { class: "badge is-warn", text: "已过期" }));
    }
  } else if (pendingCandidate) {
    row.append(el("span", { class: "os-text", text: pendingCandidate }));
  } else if (conf === "pending") {
    row.append(el("span", { class: "os-text is-pending", text: "系统待确认" }));
  } else {
    row.append(el("span", { class: "os-text is-unknown", text: "系统未知" }));
  }
  return row;
}

function buildCardServiceSummary(device, matchedServiceIds, onOpenService) {
  const box = el("div", { class: "card-services" });
  const services = Array.isArray(device.services) ? device.services : [];
  const collected = typeof device.servicesCollected === "boolean"
    ? device.servicesCollected
    : device.inventory === "complete";

  if (!collected && services.length === 0) {
    box.append(
      el("div", { class: "card-svc-head" }, [
        el("span", { text: "服务未采集" }),
        el("span", { class: "badge", text: "无采集数据" }),
      ]),
    );
    return box;
  }

  const anomalyCount = deviceAnomalyCount(device);
  const head = el("div", { class: "card-svc-head" }, [
    el("span", { text: collected && services.length === 0 ? "已采集（0 项）" : `服务共 ${services.length} 项` }),
    el("div", { class: "card-svc-counts" }, [
      anomalyCount > 0
        ? el("span", { class: "badge is-err" }, [
            el("i", { class: "state-mark is-err is-fault", "aria-hidden": "true" }),
            el("span", { text: `异常 ${anomalyCount}` }),
          ])
        : null,
      device.inventory === "stale" ? el("span", { class: "badge is-warn", text: "清单过期" }) : null,
      device.inventory === "partial" ? el("span", { class: "badge is-warn", text: "部分采集" }) : null,
    ]),
  ]);
  box.append(head);

  if (services.length === 0) {
    box.append(el("div", { class: "meta-row", text: collected ? "已采集成功，当前清单为空（0 项）" : "暂无服务记录" }));
    return box;
  }

  const matchSet = new Set(matchedServiceIds || []);
  // Sort: abnormal first, search-matched second, stale third, pinned fourth — strictly max 3 shown!
  const indexed = services.map((s, idx) => ({
    s,
    idx,
    score: servicePriorityScore(s, matchSet.has(s.id)),
  }));
  indexed.sort((a, b) => (a.score !== b.score ? a.score - b.score : a.idx - b.idx));
  const shown = indexed.slice(0, 3).map((x) => x.s);

  const list = el("div", { class: "card-svc-list" });
  for (const svc of shown) {
    const summary = serviceSummaryBadge(svc);
    const isMatch = matchSet.has(svc.id);
    const rowCls = [
      "svc-mini-row",
      summary.tone === "err" ? "is-err" : summary.tone === "warn" ? "is-warn" : "",
      isMatch ? "is-match" : "",
    ]
      .filter(Boolean)
      .join(" ");

    const dotCls = `dot ${summary.tone === "err" ? "is-err" : summary.tone === "warn" ? "is-warn" : summary.tone === "ok" ? "is-ok" : "is-muted"}`;
    const stateCls = `svc-mini-state ${summary.tone === "err" ? "is-err" : summary.tone === "warn" ? "is-warn" : summary.tone === "ok" ? "is-ok" : ""}`;

    list.append(
      el(
        "button",
        {
          type: "button",
          class: rowCls,
          dataset: { serviceId: svc.id },
          "aria-label": `${device.name} · ${svc.name}（${summary.text}），点击直达服务详情`,
          onClick: () => onOpenService && onOpenService(device.id, svc.id),
        },
        [
          el("span", { class: "svc-mini-name" }, [
            el("i", { class: dotCls, "aria-hidden": "true" }),
            el("span", { text: svc.name }),
            isMatch ? el("span", { class: "badge is-accent", text: "命中" }) : null,
          ]),
          el("span", { class: stateCls, text: `${summary.text} ›` }),
        ],
      ),
    );
  }
  box.append(list);

  const hiddenCount = services.length - shown.length;
  if (hiddenCount > 0) {
    box.append(
      el("div", { class: "meta-row card-svc-more" }, [
        el("span", { text: `还有 ${hiddenCount} 项` }),
      ]),
    );
  }
  return box;
}

export function renderDeviceWall(container, {
  devices,
  matchMap,
  selectedDeviceId,
  resolveZoneLabel = null,
  onSelectDevice,
  onSelectService,
  onResetFilters,
  isFiltered,
  hasData,
  emptyReason,
  staleAll = false,
}) {
  clear(container);

  if (!hasData) {
    container.append(
      el("div", { class: "state-panel" }, [
        el("h3", { text: emptyReason || "暂无设备记录" }),
        el("p", { text: "当前服务端未返回任何设备。接入真实清单后将在此显示设备列表。" }),
      ]),
    );
    return;
  }

  if (devices.length === 0) {
    container.append(
      el("div", { class: "state-panel" }, [
        el("h3", { text: "没有符合条件的设备" }),
        el("p", { text: isFiltered ? "请尝试清空搜索词或调整筛选条件。" : "当前列表为空。" }),
        isFiltered && typeof onResetFilters === "function"
          ? el("button", { type: "button", class: "btn-primary is-sm", text: "重置筛选", onClick: () => onResetFilters() })
          : null,
      ]),
    );
    return;
  }

  // Group devices preserving stable order; each device appears exactly once
  const seen = new Set();
  const grouped = new Map();
  for (const g of GROUP_ORDER) grouped.set(g, []);

  for (const dev of devices) {
    if (seen.has(dev.id)) continue;
    seen.add(dev.id);
    const g = grouped.has(dev.group) ? dev.group : "智能设备";
    grouped.get(g).push(dev);
  }

  for (const [groupName, items] of grouped.entries()) {
    if (items.length === 0) continue;

    const section = el("div", { class: "wall-group" });
    section.append(
      el("div", { class: "wall-group-head" }, [
        el("h3", { class: "wall-group-title", text: groupName }),
        el("span", { class: "wall-group-count", text: `${items.length} 台` }),
      ]),
    );

    const grid = el("div", { class: "device-grid" });
    for (const dev of items) {
      const st = discoveryPresenceMeta(dev, staleAll);
      const selfLiveMeta = selfLivenessInfo(dev.selfLiveness, dev);
      const anom = deviceAnomalyCount(dev);
      const stale = deviceHasStale(dev);
      const isSelected = dev.id === selectedDeviceId;

      const cardCls = [
        "device-card",
        isSelected ? "is-selected" : "",
        anom > 0 ? "has-error" : stale ? "is-stale-card" : "",
      ]
        .filter(Boolean)
        .join(" ");

      const statusBadgeTone = st.tone === "ok" ? "is-ok" : st.tone === "err" ? "is-err" : st.tone === "warn" ? "is-warn" : "";
      const primaryAddr = (dev.addresses && dev.addresses[0]) || null;

      const metaChildren = [];
      if (Array.isArray(dev.aliases) && dev.aliases.length > 0) metaChildren.push(el("span", { text: `别名 ${dev.aliases.join(" / ")}` }));
      if (primaryAddr) metaChildren.push(el("span", { class: "mono", text: primaryAddr }));
      const connText = typeof dev.connection === "string" ? dev.connection.trim() : "";
      if (connText) {
        metaChildren.push(el("span", {
          class: `badge conn-badge${connectionBadgeToneClass(connText)}`,
          text: connText,
          title: `接入方式：${connText}`,
        }));
      }
      const customZoneLabel = typeof resolveZoneLabel === "function" ? resolveZoneLabel(dev) : null;
      if (customZoneLabel) metaChildren.push(el("span", { text: customZoneLabel }));
      else if (dev.room) metaChildren.push(el("span", { text: dev.room }));
      else if (dev.placement?.zone) metaChildren.push(el("span", { text: dev.placement.zone }));
      else metaChildren.push(el("span", { text: "未分配区" }));
      if (Array.isArray(dev.conflicts) && dev.conflicts.length > 0) metaChildren.push(el("span", { class: "badge is-warn", text: `待核实冲突 ${dev.conflicts.length}` }));
      const lastObs = getDeviceLastObservedAt(dev);
      if ((st.tone !== "ok" || dev.stale) && lastObs) {
        metaChildren.push(el("span", { text: `最后出现 ${formatCompactTime(lastObs)}` }));
      } else if (st.tone !== "ok" && !lastObs) {
        metaChildren.push(el("span", { text: "最后出现 未知" }));
      }

      const roleInfo = deviceRoleInfo(dev);
      const card = el(
        "article",
        {
          class: cardCls,
          dataset: { deviceId: dev.id },
        },
        [
          el(
            "button",
            {
              type: "button",
              class: "card-main-btn",
              "aria-pressed": isSelected ? "true" : "false",
              "aria-label": `查看 ${dev.name}（${roleInfo.label}，${st.label}）设备详情与全部服务`,
              onClick: () => onSelectDevice(dev.id),
            },
            [
              el("div", { class: "card-main" }, [
                buildPhotoBox(dev, "sm", "card-photo-wrap"),
                el("div", { class: "card-info" }, [
                  el("div", { class: "card-title-row" }, [
                    el("div", { class: "card-name-wrap" }, [
                      el("h4", { class: "card-name", title: dev.name }, [
                        createRoleGlyph(dev, 12),
                        el("span", { text: resolveDeviceDisplayName(dev) }),
                      ]),
                      dev.model
                        ? el("div", { class: "card-model", text: dev.model, title: dev.model })
                        : dev.kind
                          ? el("div", { class: "card-model", text: dev.kind })
                          : null,
                    ]),
                    el("div", { class: "event-links" }, [
                      el("span", { class: `badge ${statusBadgeTone}` }, [
                        el("i", { class: `state-mark is-${st.tone === "err" ? "err is-offline" : st.tone === "warn" ? "warn is-stale" : st.tone === "ok" ? "ok is-online" : "muted is-unknown"}`, "aria-hidden": "true" }),
                        el("span", { text: st.label }),
                      ]),
                      selfLiveMeta?.badgeLabel
                        ? el("span", {
                            class: `badge ${selfLiveMeta.tone === "ok" ? "is-ok" : selfLiveMeta.tone === "warn" ? "is-warn" : ""}`,
                            text: selfLiveMeta.badgeLabel,
                            title: dev.selfLiveness?.message || selfLiveMeta.quickLabel,
                          })
                        : null,
                      dev.stale && st.label !== "已过期" && st.label !== "观测过期"
                        ? el("span", { class: "badge is-warn", text: "已过期" })
                        : null,
                    ]),
                  ]),
                  buildOsLine(dev),
                  metaChildren.length > 0 ? el("div", { class: "meta-row" }, metaChildren) : null,
                ]),
              ]),
            ],
          ),
          buildCardServiceSummary(dev, matchMap?.get(dev.id) || [], onSelectService),
          dev.services.length > 3
            ? el("button", {
                type: "button",
                class: "card-view-all-btn",
                text: `查看全部 ${dev.services.length} 项服务 →`,
                onClick: () => onSelectDevice(dev.id),
              })
            : null,
        ],
      );

      grid.append(card);
    }
    section.append(grid);
    container.append(section);
  }
}
