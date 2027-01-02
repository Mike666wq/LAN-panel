// Unified single-source-of-truth registry for the 45 Flow UI & device/network icons.
// Project brand (brand-mark / brand-favicon) uses the full-color cropped RJ45 Ethernet jack PNG
// (no CSS mask, versioned query string for cache busting). The remaining 43 monochrome geometric
// symbols live alongside under assets/icons/flow-ui/<key>.png and are tinted via CSP-safe CSS
// mask-image (style-src 'self', zero inline styles) without affecting semantic status colors.
// Never builds URLs from untrusted server strings, and never guesses device identity or status
// from device names.

const FLOW_UI_BASE = "assets/icons/flow-ui/";
const LEGACY_FLOW_BASE = "assets/icons/flow/";
const FLOW_UI_UPDATED_AT = "2027-01-02";
const FLOW_UI_REGISTRY_NOTE = "全部 45 项图标已启用（统一存放于 assets/icons/flow-ui/）；项目标识（头标与 64×64 favicon）采用全彩 RJ45 Ethernet 接口原图，其余 43 项单色几何符号通过 CSS mask 按深浅主题着色。";

export const UNIFIED_FLOW_25_KEYS = Object.freeze([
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
  "core-hub",
  "proxy-route",
  "dns-lookup",
  "mesh-vpn",
  "remote-site",
  "client-cluster",
  "wireless-path",
  "healthy-link",
  "alert",
]);

// Runtime safety guard: never fall back to previously rejected old preview icons on disk.
export const DISABLED_REJECTED_FLOW_KEYS = Object.freeze(new Set([
  "access-point",
  "camera",
  "cloud",
  "desktop",
  "dns",
  "ethernet",
  "gateway",
  "laptop",
  "nas",
  "phone",
  "relay",
  "router",
  "speaker",
  "switch",
  "tablet",
]));

export function isDisabledFlowIconKey(key) {
  return typeof key === "string" && DISABLED_REJECTED_FLOW_KEYS.has(key);
}

export const FLOW_UI_ICON_SPECS = Object.freeze({
  // Project entry & branding (2, full-color RJ45 Ethernet jack, no CSS mask)
  "brand-mark": {
    key: "brand-mark",
    category: "brand",
    label: "项目品牌徽标（全彩 RJ45 接口）",
    fallbackLabel: "内联六面体 SVG",
    fallbackFlow: null,
    mask: false,
    version: "0e4f9dc4f1de",
  },
  "brand-favicon": {
    key: "brand-favicon",
    category: "brand",
    label: "浏览器 Favicon（全彩 64×64 RJ45）",
    fallbackLabel: "内联拓扑 SVG",
    fallbackFlow: null,
    mask: false,
    version: "bf0969eadf7c",
    sizes: "64x64",
  },

  // Primary navigation tabs (3)
  "nav-spatial": { key: "nav-spatial", category: "nav", label: "空间视图", fallbackLabel: "纯文字标签", fallbackFlow: null, mask: true },
  "nav-list": { key: "nav-list", category: "nav", label: "设备清单", fallbackLabel: "纯文字标签", fallbackFlow: null, mask: true },
  "nav-events": { key: "nav-events", category: "nav", label: "最近变化", fallbackLabel: "纯文字标签", fallbackFlow: null, mask: true },

  // Header & toolbar actions (7)
  "action-refresh": { key: "action-refresh", category: "action", label: "刷新", fallbackLabel: "内联刷新 SVG", fallbackFlow: null, mask: true },
  "action-assets": { key: "action-assets", category: "action", label: "素材与许可", fallbackLabel: "内联图片 SVG", fallbackFlow: null, mask: true },
  "action-theme-light": { key: "action-theme-light", category: "action", label: "浅色主题（太阳）", fallbackLabel: "内联太阳 SVG", fallbackFlow: null, mask: true },
  "action-theme-dark": { key: "action-theme-dark", category: "action", label: "深色主题（月亮）", fallbackLabel: "内联月亮 SVG", fallbackFlow: null, mask: true },
  "action-search": { key: "action-search", category: "action", label: "搜索", fallbackLabel: "内联放大镜 SVG", fallbackFlow: null, mask: true },
  "action-filter": { key: "action-filter", category: "action", label: "筛选", fallbackLabel: "纯文字按钮", fallbackFlow: null, mask: true },
  "action-reset": { key: "action-reset", category: "action", label: "复位视角", fallbackLabel: "纯文字按钮", fallbackFlow: null, mask: true },

  // Network & host services (6, strictly matched from structured service fields)
  "service-ssh": { key: "service-ssh", category: "service", label: "SSH 服务", fallbackLabel: "无图标", fallbackFlow: null, mask: true },
  "service-docker": { key: "service-docker", category: "service", label: "Docker / 容器服务", fallbackLabel: "无图标", fallbackFlow: null, mask: true },
  "service-pac": { key: "service-pac", category: "service", label: "PAC 代理自动配置", fallbackLabel: "无图标", fallbackFlow: null, mask: true },
  "service-mihomo": { key: "service-mihomo", category: "service", label: "Mihomo 代理核心", fallbackLabel: "无图标", fallbackFlow: null, mask: true },
  "service-easytier": { key: "service-easytier", category: "service", label: "EasyTier 组网", fallbackLabel: "无图标", fallbackFlow: null, mask: true },
  "service-dns": { key: "service-dns", category: "service", label: "DNS 解析服务", fallbackLabel: "无图标", fallbackFlow: null, mask: true },

  // Specific hardware model keys (2, strictly matched by device.photo model key)
  "asus-vivobook-2in1": { key: "asus-vivobook-2in1", category: "model", label: "华硕无畏二合一 (asus-vivobook-2in1)", fallbackLabel: "内联单色 SVG", fallbackFlow: "tablet", mask: true },
  "asus-tianxuan-5-pro": { key: "asus-tianxuan-5-pro", category: "model", label: "华硕天选 5 Pro (asus-tianxuan-5-pro)", fallbackLabel: "内联单色 SVG", fallbackFlow: "laptop", mask: true },

  // Core device, network, scenario & status keys (25)
  "router": { key: "router", category: "flow", label: "主路由 / 路由器", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "gateway": { key: "gateway", category: "flow", label: "旁路由 / 网关", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "switch": { key: "switch", category: "flow", label: "交换机", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "access-point": { key: "access-point", category: "flow", label: "无线接入点 (AP)", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "desktop": { key: "desktop", category: "flow", label: "台式机 / 迷你主机", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "laptop": { key: "laptop", category: "flow", label: "笔记本", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "phone": { key: "phone", category: "flow", label: "手机", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "tablet": { key: "tablet", category: "flow", label: "平板", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "nas": { key: "nas", category: "flow", label: "NAS 存储", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "relay": { key: "relay", category: "flow", label: "中转节点", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "camera": { key: "camera", category: "flow", label: "摄像头", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "speaker": { key: "speaker", category: "flow", label: "智能音箱", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "cloud": { key: "cloud", category: "flow", label: "云端 / 外部网络", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "ethernet": { key: "ethernet", category: "flow", label: "有线直连 / 以太网", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "dns": { key: "dns", category: "flow", label: "DNS 节点", fallbackLabel: "内联单色 SVG", fallbackFlow: null, mask: true },
  "unknown": { key: "unknown", category: "flow", label: "未知 / 待核实", fallbackLabel: "内联单色 SVG", fallbackFlow: "unknown", mask: true },
  "core-hub": { key: "core-hub", category: "flow", label: "核心网络区", fallbackLabel: "内联单色 SVG", fallbackFlow: "core-hub", mask: true },
  "proxy-route": { key: "proxy-route", category: "flow", label: "代理路由", fallbackLabel: "内联单色 SVG", fallbackFlow: "proxy-route", mask: true },
  "dns-lookup": { key: "dns-lookup", category: "flow", label: "DNS 查询路径", fallbackLabel: "内联单色 SVG", fallbackFlow: "dns-lookup", mask: true },
  "mesh-vpn": { key: "mesh-vpn", category: "flow", label: "组网 / VPN 隧道", fallbackLabel: "内联单色 SVG", fallbackFlow: "mesh-vpn", mask: true },
  "remote-site": { key: "remote-site", category: "flow", label: "远端站点", fallbackLabel: "内联单色 SVG", fallbackFlow: "remote-site", mask: true },
  "client-cluster": { key: "client-cluster", category: "flow", label: "终端群", fallbackLabel: "内联单色 SVG", fallbackFlow: "client-cluster", mask: true },
  "wireless-path": { key: "wireless-path", category: "flow", label: "无线接入路径", fallbackLabel: "内联单色 SVG", fallbackFlow: "wireless-path", mask: true },
  "healthy-link": { key: "healthy-link", category: "flow", label: "已观测正常链路", fallbackLabel: "内联单色 SVG", fallbackFlow: "healthy-link", mask: true },
  "alert": { key: "alert", category: "flow", label: "冲突 / 失败 / 过期", fallbackLabel: "内联单色 SVG", fallbackFlow: "alert", mask: true },
});

const FLOW_UI_READY_KEYS = Object.freeze(Object.keys(FLOW_UI_ICON_SPECS));

const FLOW_UI_CATEGORY_LABELS = Object.freeze({
  brand: "品牌与入口",
  nav: "主导航",
  action: "常用操作",
  service: "网络与宿主服务",
  model: "专属机型键",
  flow: "设备与网络基础键（25）",
});

const MODEL_KEY_TO_FLOW_UI = Object.freeze({
  "asus-vivobook-2in1": "asus-vivobook-2in1",
  "asus-tianxuan-5-pro": "asus-tianxuan-5-pro",
});

const LEGACY_FLOW_KEYS = Object.freeze(new Set(UNIFIED_FLOW_25_KEYS));
const readySet = new Set(FLOW_UI_READY_KEYS);
const failedRuntimeSet = new Set();
let originalFavicon = null;

export function isValidFlowUiIconKey(key) {
  return typeof key === "string" && Object.prototype.hasOwnProperty.call(FLOW_UI_ICON_SPECS, key);
}

export function getFlowUiIconSpec(key) {
  return isValidFlowUiIconKey(key) ? FLOW_UI_ICON_SPECS[key] : null;
}

export function getFlowUiCategoryLabel(category) {
  return Object.prototype.hasOwnProperty.call(FLOW_UI_CATEGORY_LABELS, category)
    ? FLOW_UI_CATEGORY_LABELS[category]
    : category;
}

export async function loadFlowUiManifest({ force = false } = {}) {
  if (force) failedRuntimeSet.clear();
  return { loaded: true, ready: [...readySet] };
}

export function getFlowUiIconStatus(key) {
  if (!isValidFlowUiIconKey(key)) return "missing";
  if (failedRuntimeSet.has(key)) return "error";
  return readySet.has(key) ? "ready" : "missing";
}

export function getFlowUiIconPath(key) {
  if (!isValidFlowUiIconKey(key) || failedRuntimeSet.has(key) || !readySet.has(key)) return null;
  const spec = FLOW_UI_ICON_SPECS[key];
  const ver = spec?.version ? `?v=${spec.version}` : "";
  return `${FLOW_UI_BASE}${key}.png${ver}`;
}

export function getFlowUiFallbackFlowKey(key) {
  const spec = getFlowUiIconSpec(key);
  if (!spec || !spec.fallbackFlow) return null;
  if (DISABLED_REJECTED_FLOW_KEYS.has(spec.fallbackFlow)) return null;
  return LEGACY_FLOW_KEYS.has(spec.fallbackFlow) ? spec.fallbackFlow : null;
}

export function getLegacyFlowIconUrl(flowKey) {
  if (typeof flowKey !== "string" || !LEGACY_FLOW_KEYS.has(flowKey)) return null;
  if (DISABLED_REJECTED_FLOW_KEYS.has(flowKey)) return null;
  return `${LEGACY_FLOW_BASE}${flowKey}.png`;
}

export function resolveUnifiedFlowIcon(key) {
  if (!isValidFlowUiIconKey(key)) return null;
  const spec = FLOW_UI_ICON_SPECS[key];
  const uiPath = getFlowUiIconPath(key);
  if (uiPath) {
    return {
      key,
      src: uiPath,
      status: getFlowUiIconStatus(key),
      mask: Boolean(spec.mask),
      source: "flow-ui",
    };
  }
  const legacyKey = LEGACY_FLOW_KEYS.has(key) ? key : getFlowUiFallbackFlowKey(key);
  const legacyUrl = getLegacyFlowIconUrl(legacyKey);
  if (legacyUrl) {
    return { key: legacyKey, src: legacyUrl, status: "legacy", mask: false, source: "flow-legacy" };
  }
  return null;
}

// Strict model-key resolver: inspects ONLY explicit device.photo model key.
export function resolveModelFlowUiKey(device) {
  if (!device || typeof device !== "object") return null;
  const photoKey = typeof device.photo === "string" ? device.photo.trim() : "";
  if (photoKey && Object.prototype.hasOwnProperty.call(MODEL_KEY_TO_FLOW_UI, photoKey)) {
    return MODEL_KEY_TO_FLOW_UI[photoKey];
  }
  return null;
}

// Strict service-category resolver: inspects explicit service fields only (never device name/status).
export function resolveServiceFlowUiKey(service) {
  if (!service || typeof service !== "object") return null;
  const id = typeof service.id === "string" ? service.id.trim().toLowerCase() : "";
  const managed = typeof service.managedBy === "string" ? service.managedBy.trim().toLowerCase() : "";
  const source = typeof service.source === "string" ? service.source.trim().toLowerCase() : "";
  const env = typeof service.environment === "string" ? service.environment.trim() : "";
  const name = typeof service.name === "string" ? service.name.trim().toLowerCase() : "";
  const endpoint = typeof service.endpoint === "string" ? service.endpoint.trim().toLowerCase() : "";

  if (id === "ssh" || id === "openssh" || id === "sshd" || name === "ssh" || name === "openssh") return "service-ssh";
  if (id === "docker" || name === "docker" || managed === "linux-ssh-docker" || source === "linux-ssh-docker" || env === "容器") return "service-docker";
  if (id === "pac" || name === "pac" || endpoint.endsWith("/proxy.pac")) return "service-pac";
  if (id === "mihomo" || name === "mihomo" || name === "clash" || id === "clash") return "service-mihomo";
  if (id === "easytier" || name === "easytier" || name.startsWith("easytier ")) return "service-easytier";
  if (
    id === "dns-core" || id === "dns-entry" || id === "dns" || id === "dnsmasq"
    || name === "dns" || name === "dnsmasq" || name === "mihomo dns" || name.startsWith("dns 入口")
  ) {
    return "service-dns";
  }
  return null;
}

function makeImg(src, className, attrs = {}) {
  const img = document.createElement("img");
  img.className = className;
  img.src = src;
  img.alt = "";
  img.setAttribute("aria-hidden", "true");
  img.decoding = "async";
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined && v !== false) img.setAttribute(k, String(v));
  }
  return img;
}

function makeMaskSpan(key, uiPath, status, sizeClass, onExhausted) {
  const span = document.createElement("span");
  span.className = `flow-icon flow-ui-icon flow-ui-mask-mark flow-ui-mask-${key} ${sizeClass}`;
  span.setAttribute("aria-hidden", "true");
  span.dataset.flowUiIcon = key;
  span.dataset.flowUiStatus = status;
  const probe = new Image();
  probe.addEventListener("error", () => {
    failedRuntimeSet.add(key);
    if (typeof onExhausted === "function") onExhausted(span);
    else if (span.parentNode) span.parentNode.removeChild(span);
  });
  probe.src = uiPath;
  return span;
}

export function createFlowUiIconEl(key, {
  sizeClass = "flow-ui-icon-sm",
  allowLegacyFallback = true,
  fallbackFlowKey = undefined,
  onExhausted = null,
} = {}) {
  if (!isValidFlowUiIconKey(key)) return null;
  const spec = FLOW_UI_ICON_SPECS[key];
  const resolvedFallback = fallbackFlowKey === undefined ? spec.fallbackFlow : fallbackFlowKey;
  const legacyUrl = allowLegacyFallback ? getLegacyFlowIconUrl(resolvedFallback) : null;
  const status = getFlowUiIconStatus(key);
  const uiPath = getFlowUiIconPath(key);

  if (uiPath) {
    if (spec.mask) {
      return makeMaskSpan(key, uiPath, status, sizeClass, (failedEl) => {
        if (legacyUrl && failedEl.parentNode) {
          const fb = makeImg(legacyUrl, `flow-icon ${sizeClass}`, {
            "data-flow-icon": resolvedFallback,
            "data-flow-ui-status": "fallback-flow",
          });
          fb.addEventListener("error", () => {
            if (typeof onExhausted === "function") onExhausted(fb);
            else if (fb.parentNode) fb.parentNode.removeChild(fb);
          });
          failedEl.parentNode.replaceChild(fb, failedEl);
          return;
        }
        if (typeof onExhausted === "function") onExhausted(failedEl);
        else if (failedEl.parentNode) failedEl.parentNode.removeChild(failedEl);
      });
    }
    const img = makeImg(uiPath, `flow-icon flow-ui-icon ${sizeClass}`, {
      "data-flow-ui-icon": key,
      "data-flow-ui-status": status,
    });
    img.addEventListener("error", () => {
      failedRuntimeSet.add(key);
      if (legacyUrl && img.getAttribute("data-fallback-applied") !== "1") {
        img.setAttribute("data-fallback-applied", "1");
        img.removeAttribute("data-flow-ui-icon");
        img.setAttribute("data-flow-ui-status", "fallback-flow");
        img.setAttribute("data-flow-icon", resolvedFallback);
        img.classList.remove("flow-ui-icon");
        img.src = legacyUrl;
        return;
      }
      if (typeof onExhausted === "function") onExhausted(img);
      else if (img.parentNode) img.parentNode.removeChild(img);
    });
    return img;
  }

  if (legacyUrl) {
    const img = makeImg(legacyUrl, `flow-icon ${sizeClass}`, {
      "data-flow-icon": resolvedFallback,
      "data-flow-ui-status": "fallback-flow",
    });
    img.addEventListener("error", () => {
      if (typeof onExhausted === "function") onExhausted(img);
      else if (img.parentNode) img.parentNode.removeChild(img);
    });
    return img;
  }

  return null;
}

function syncFavicon() {
  const link = document.querySelector('link[rel="icon"]');
  if (!(link instanceof HTMLLinkElement)) return;
  if (!originalFavicon) {
    originalFavicon = {
      href: link.getAttribute("href") || "",
      type: link.getAttribute("type") || "image/png",
      sizes: link.getAttribute("sizes") || "",
    };
  }
  const path = getFlowUiIconPath("brand-favicon");
  if (path) {
    const sizes = FLOW_UI_ICON_SPECS["brand-favicon"]?.sizes || "";
    link.setAttribute("type", "image/png");
    if (sizes) link.setAttribute("sizes", sizes);
    else link.removeAttribute("sizes");
    link.setAttribute("href", path);
    link.dataset.flowUiStatus = getFlowUiIconStatus("brand-favicon");
  } else if (originalFavicon.href) {
    link.setAttribute("type", originalFavicon.type);
    if (originalFavicon.sizes) link.setAttribute("sizes", originalFavicon.sizes);
    else link.removeAttribute("sizes");
    link.setAttribute("href", originalFavicon.href);
    link.dataset.flowUiStatus = "fallback-svg";
  }
}

function syncStaticSlot(slotEl, key) {
  const existing = slotEl.querySelector(".flow-ui-slot-img");
  const uiPath = getFlowUiIconPath(key);
  if (!uiPath) {
    if (existing) existing.remove();
    slotEl.classList.remove("has-flow-ui-icon", "has-flow-ui-mask");
    slotEl.dataset.flowUiStatus = "fallback";
    return;
  }
  const spec = getFlowUiIconSpec(key);
  const status = getFlowUiIconStatus(key);
  const sizeClass = slotEl.dataset.flowUiSize ? `flow-ui-icon-${slotEl.dataset.flowUiSize}` : "flow-ui-icon-btn";

  if (spec?.mask) {
    if (existing && existing.classList.contains("flow-ui-mask-mark") && existing.dataset.flowUiIcon === key) {
      slotEl.classList.add("has-flow-ui-icon", "has-flow-ui-mask");
      slotEl.dataset.flowUiStatus = status;
      return;
    }
    if (existing) existing.remove();
    const maskNode = document.createElement("span");
    maskNode.className = `flow-icon flow-ui-icon flow-ui-slot-img flow-ui-mask-mark flow-ui-mask-${key} ${sizeClass}`;
    maskNode.setAttribute("aria-hidden", "true");
    maskNode.dataset.flowUiIcon = key;
    maskNode.dataset.flowUiStatus = status;
    const probe = new Image();
    probe.addEventListener("load", () => {
      if (failedRuntimeSet.has(key)) return;
      const old = slotEl.querySelector(".flow-ui-slot-img");
      if (old) old.remove();
      slotEl.insertBefore(maskNode, slotEl.firstChild);
      slotEl.classList.add("has-flow-ui-icon", "has-flow-ui-mask");
      slotEl.dataset.flowUiStatus = status;
    });
    probe.addEventListener("error", () => {
      failedRuntimeSet.add(key);
      maskNode.remove();
      slotEl.classList.remove("has-flow-ui-icon", "has-flow-ui-mask");
      slotEl.dataset.flowUiStatus = "fallback";
    });
    probe.src = uiPath;
    return;
  }

  if (existing && existing.tagName === "IMG" && existing.getAttribute("src") === uiPath) {
    slotEl.classList.add("has-flow-ui-icon");
    slotEl.classList.remove("has-flow-ui-mask");
    slotEl.dataset.flowUiStatus = status;
    return;
  }
  if (existing) existing.remove();
  const img = makeImg(uiPath, `flow-icon flow-ui-icon flow-ui-slot-img ${sizeClass}`, {
    "data-flow-ui-icon": key,
    "data-flow-ui-status": status,
  });
  img.addEventListener("error", () => {
    failedRuntimeSet.add(key);
    img.remove();
    slotEl.classList.remove("has-flow-ui-icon", "has-flow-ui-mask");
    slotEl.dataset.flowUiStatus = "fallback";
  });
  slotEl.insertBefore(img, slotEl.firstChild);
  slotEl.classList.add("has-flow-ui-icon");
  slotEl.classList.remove("has-flow-ui-mask");
  slotEl.dataset.flowUiStatus = status;
}

export function hydrateStaticFlowUiIcons(root = document, { theme = "light" } = {}) {
  const scope = root && typeof root.querySelectorAll === "function" ? root : document;
  for (const slot of scope.querySelectorAll("[data-flow-ui-slot]")) {
    if (!(slot instanceof HTMLElement)) continue;
    const key = slot.dataset.flowUiSlot || "";
    if (!isValidFlowUiIconKey(key)) continue;
    syncStaticSlot(slot, key);
  }
  setThemeFlowUiIcon(theme);
  syncFavicon();
}

export function setThemeFlowUiIcon(theme) {
  const btn = document.getElementById("theme-btn");
  if (!btn) return;
  syncStaticSlot(btn, theme === "dark" ? "action-theme-dark" : "action-theme-light");
}

export function resolveFlowUiIconForDevice(device) {
  const key = resolveModelFlowUiKey(device);
  if (!key) return null;
  const spec = getFlowUiIconSpec(key);
  const path = getFlowUiIconPath(key);
  if (!path) return null;
  return {
    key,
    src: path,
    status: getFlowUiIconStatus(key),
    mask: Boolean(spec?.mask),
    fallbackFlow: getFlowUiFallbackFlowKey(key),
  };
}

export function installFlowUiIconResolver() {
  if (typeof window === "undefined") return;
  window.LAN_FLOW_UI_ICON_RESOLVER = (device) => resolveFlowUiIconForDevice(device);
  window.LAN_FLOW_ICON_UNIFIED_RESOLVER = (key) => resolveUnifiedFlowIcon(key);
}

export function getFlowUiCatalogSummary() {
  const items = Object.values(FLOW_UI_ICON_SPECS).map((spec) => ({
    ...spec,
    status: getFlowUiIconStatus(spec.key),
    src: getFlowUiIconPath(spec.key),
  }));
  const readyCount = items.filter((x) => x.status === "ready").length;
  const missingCount = items.filter((x) => x.status !== "ready").length;
  return {
    manifestLoaded: true,
    updatedAt: FLOW_UI_UPDATED_AT,
    note: FLOW_UI_REGISTRY_NOTE,
    total: items.length,
    readyCount,
    missingCount,
    items,
  };
}
