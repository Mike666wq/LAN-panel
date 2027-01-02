// Verified catalog of the 19 local Blender models (GLB + PNG), OS icon options,
// zone/room definitions, and form presets. Never infers model or firmware from vendor alone.

export const MODEL_CATALOG = Object.freeze([
  { key: "xiaomi-be3600", label: "Xiaomi BE3600", category: "路由器", group: "网络设备", groups: ["网络设备"], kinds: ["路由器", "主路由", "旁路由/网关", "无线接入点"], png: "assets/models/xiaomi-be3600.png" },
  { key: "nighthawk-ac1900", label: "NETGEAR Nighthawk AC1900", category: "路由器", group: "网络设备", groups: ["网络设备"], kinds: ["路由器", "主路由", "旁路由/网关", "无线接入点"], png: "assets/models/nighthawk-ac1900.png" },
  { key: "gs105", label: "NETGEAR GS105", category: "交换机", group: "网络设备", groups: ["网络设备"], kinds: ["交换机"], png: "assets/models/gs105.png" },
  { key: "unifi-ac", label: "Ubiquiti UniFi AC", category: "无线接入点", group: "网络设备", groups: ["网络设备"], kinds: ["无线接入点", "无线 AP"], png: "assets/models/unifi-ac.png" },
  { key: "server", label: "通用网关/服务器示意", category: "服务器/网关", group: "服务主机", groups: ["服务主机", "远程节点"], kinds: ["服务器", "旁路由/网关", "远端主机", "主机"], png: "assets/models/server.png", generic: true },
  { key: "relay", label: "通用中转节点示意", category: "中转节点", group: "远程节点", groups: ["远程节点"], kinds: ["中转节点", "远程终端"], png: "assets/models/relay.png", generic: true },
  { key: "mac-mini-m4", label: "Mac mini M4", category: "迷你主机", group: "服务主机", groups: ["服务主机", "个人终端", "远程节点"], kinds: ["迷你主机", "桌面主机", "台式机", "服务器", "远端主机", "主机"], png: "assets/models/mac-mini-m4.png" },
  { key: "mac-mini-2018", label: "Mac mini 2018", category: "迷你主机", group: "服务主机", groups: ["服务主机"], kinds: ["迷你主机", "桌面主机", "服务器", "主机"], png: "assets/models/mac-mini-2018.png" },
  { key: "focus-g", label: "Fractal Design Focus G", category: "台式机", group: "服务主机", groups: ["服务主机", "个人终端"], kinds: ["台式机", "桌面主机", "服务器", "主机"], png: "assets/models/focus-g.png" },
  { key: "macbook-m1", label: "MacBook M1", category: "笔记本", group: "个人终端", groups: ["个人终端", "远程节点"], kinds: ["笔记本", "远程终端", "远端主机"], png: "assets/models/macbook-m1.png" },
  { key: "thinkpad-t460", label: "Lenovo ThinkPad T460", category: "笔记本", group: "个人终端", groups: ["个人终端"], kinds: ["笔记本"], png: "assets/models/thinkpad-t460.png" },
  { key: "asus-tianxuan-5-pro", label: "华硕天选 5 Pro", category: "笔记本", group: "个人终端", groups: ["个人终端"], kinds: ["笔记本"], png: "assets/models/asus-tianxuan-5-pro.png" },
  { key: "asus-vivobook-2in1", label: "华硕无畏二合一", category: "平板", group: "个人终端", groups: ["服务主机", "个人终端"], kinds: ["平板", "笔记本"], png: "assets/models/asus-vivobook-2in1.png" },
  { key: "qnap-ts-251", label: "QNAP TS-251+", category: "NAS 存储", group: "服务主机", groups: ["服务主机"], kinds: ["NAS 存储", "服务器", "主机"], png: "assets/models/qnap-ts-251.png" },
  { key: "iphone-15-pro", label: "iPhone 15 Pro", category: "手机", group: "个人终端", groups: ["个人终端", "智能设备", "远程节点"], kinds: ["手机", "远程终端"], png: "assets/models/iphone-15-pro.png" },
  { key: "galaxy-s24-ultra", label: "Galaxy S24 Ultra", category: "手机", group: "个人终端", groups: ["个人终端", "智能设备", "远程节点"], kinds: ["手机", "远程终端"], png: "assets/models/galaxy-s24-ultra.png" },
  { key: "homepod-mini", label: "HomePod mini", category: "智能音箱", group: "智能设备", groups: ["智能设备"], kinds: ["智能音箱", "智能设备"], png: "assets/models/homepod-mini.png" },
  { key: "tapo-c100", label: "TP-Link Tapo C100", category: "摄像头", group: "智能设备", groups: ["智能设备"], kinds: ["摄像头", "智能设备"], png: "assets/models/tapo-c100.png" },
  { key: "unknown", label: "未知型号 · 通用示意", category: "通用示意", group: "智能设备", groups: ["智能设备"], kinds: ["通用示意", "其他设备", "电视/盒子", "打印机", "智能设备"], png: "assets/models/unknown.png", generic: true },
]);

export const GROUP_ROLE_PILLS = Object.freeze([
  { value: "网络设备", label: "网络设备" },
  { value: "服务主机", label: "服务主机" },
  { value: "个人终端", label: "个人终端" },
  { value: "智能设备", label: "智能设备" },
  { value: "远程节点", label: "远程节点（组网）" },
]);

export const GROUP_KIND_SUGGESTIONS = Object.freeze({
  "网络设备": Object.freeze(["路由器", "交换机", "无线 AP", "旁路由/网关"]),
  "服务主机": Object.freeze(["服务器", "迷你主机", "NAS 存储", "台式机"]),
  "个人终端": Object.freeze(["手机", "笔记本", "桌面主机", "平板"]),
  "智能设备": Object.freeze(["智能音箱", "摄像头", "手机", "电视/盒子", "其他设备"]),
  "远程节点": Object.freeze(["中转节点", "手机", "远端主机", "笔记本", "服务器"]),
});

const KIND_SYNONYM_GROUPS = Object.freeze([
  ["路由器", "主路由", "router"],
  ["旁路由/网关", "旁路由", "网关", "gateway"],
  ["交换机", "switch"],
  ["无线接入点", "无线 ap", "无线ap", "ap"],
  ["手机", "phone", "移动终端", "smartphone"],
  ["笔记本", "laptop"],
  ["桌面主机", "台式机", "迷你主机", "desktop", "mini"],
  ["平板", "二合一", "tablet", "ipad"],
  ["nas 存储", "nas", "存储"],
  ["服务器", "服务器/网关", "主机", "server", "远端主机"],
  ["中转节点", "relay", "中转"],
  ["智能音箱", "音箱", "speaker"],
  ["摄像头", "监控", "camera"],
  ["通用示意", "其他设备", "未知", "电视/盒子", "打印机"],
]);

function expandKindTokens(rawKind) {
  const norm = String(rawKind || "").trim().toLowerCase();
  if (!norm) return [];
  const tokens = new Set([norm]);
  for (const group of KIND_SYNONYM_GROUPS) {
    if (group.some((item) => item === norm || (norm.length >= 2 && (item.includes(norm) || norm.includes(item))))) {
      for (const item of group) tokens.add(item);
    }
  }
  return Array.from(tokens);
}

function modelMatchesKind(model, tokens) {
  if (!tokens.length) return false;
  const haystacks = [
    String(model.category || "").toLowerCase(),
    ...(Array.isArray(model.kinds) ? model.kinds.map((k) => String(k).toLowerCase()) : []),
  ];
  return tokens.some((tok) => haystacks.some((h) => h === tok || h.includes(tok) || (h.length >= 2 && tok.includes(h))));
}

function modelMatchesExactKind(model, rawKind) {
  const norm = String(rawKind || "").trim().toLowerCase();
  if (!norm) return false;
  const haystacks = [
    String(model.category || "").toLowerCase(),
    ...(Array.isArray(model.kinds) ? model.kinds.map((k) => String(k).toLowerCase()) : []),
  ];
  return haystacks.some((h) => h === norm);
}

function modelMatchesGroup(model, group) {
  const g = String(group || "").trim();
  if (!g) return false;
  if (model.group === g) return true;
  return Array.isArray(model.groups) && model.groups.includes(g);
}

export function filterModelsByCategory(group = "", kind = "") {
  const normGroup = String(group || "").trim();
  const normKind = String(kind || "").trim();
  const kindTokens = expandKindTokens(normKind);

  const scored = MODEL_CATALOG.map((model, idx) => {
    const exactKind = modelMatchesExactKind(model, normKind);
    const kindHit = kindTokens.length > 0 && modelMatchesKind(model, kindTokens);
    const groupHit = modelMatchesGroup(model, normGroup);
    const primaryGroupHit = Boolean(normGroup && model.group === normGroup);
    const score =
      (exactKind && primaryGroupHit ? 100 : 0) +
      (exactKind ? 60 : 0) +
      (kindHit ? 40 : 0) +
      (primaryGroupHit ? 15 : 0) +
      (groupHit ? 10 : 0);
    return { model, idx, exactKind, kindHit, groupHit, primaryGroupHit, score };
  });

  const hasAnyKindHit = kindTokens.length > 0 && scored.some((item) => item.kindHit);
  const hasAnyGroupHit = Boolean(normGroup) && scored.some((item) => item.groupHit);

  if (!hasAnyKindHit && !hasAnyGroupHit) {
    return { recommended: [...MODEL_CATALOG], others: [] };
  }

  const isRecommended = (item) => (hasAnyKindHit ? item.kindHit : item.groupHit);
  const recommendedItems = scored.filter(isRecommended);
  const otherItems = scored.filter((item) => !isRecommended(item));

  recommendedItems.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    // Prefer concrete non-generic hardware when scores tie, except for relay/server where generic is primary
    if (normGroup === "远程节点" && !normKind) {
      if (a.model.key === "relay") return -1;
      if (b.model.key === "relay") return 1;
    }
    return a.idx - b.idx;
  });

  // For phones, surface Galaxy S24 Ultra right alongside iPhone 15 Pro first
  if (hasAnyKindHit && kindTokens.includes("手机")) {
    const phoneOrder = new Map([["galaxy-s24-ultra", 0], ["iphone-15-pro", 1]]);
    recommendedItems.sort((a, b) => {
      const pa = phoneOrder.has(a.model.key) ? phoneOrder.get(a.model.key) : 99;
      const pb = phoneOrder.has(b.model.key) ? phoneOrder.get(b.model.key) : 99;
      if (pa !== pb) return pa - pb;
      return b.score - a.score || a.idx - b.idx;
    });
  }

  return {
    recommended: recommendedItems.map((item) => item.model),
    others: otherItems.map((item) => item.model),
  };
}

export const MODEL_CATALOG_MAP = Object.freeze(
  Object.fromEntries(MODEL_CATALOG.map((m) => [m.key, m])),
);

export const MODEL_KEYS_SET = new Set(MODEL_CATALOG.map((m) => m.key));

export const DEVICE_KINDS = Object.freeze([
  "主路由",
  "旁路由/网关",
  "交换机",
  "无线接入点",
  "服务器",
  "迷你主机",
  "台式机",
  "笔记本",
  "NAS 存储",
  "手机",
  "平板",
  "智能音箱",
  "摄像头",
  "电视/盒子",
  "打印机",
  "智能设备",
  "中转节点",
  "其他设备",
]);

export const ZONE_DEFS = Object.freeze([
  { key: "living", label: "客厅", defaultRoom: "客厅" },
  { key: "study", label: "书房", defaultRoom: "书房" },
  { key: "entry", label: "玄关", defaultRoom: "玄关" },
  { key: "remote", label: "独立远程区域", defaultRoom: "远程" },
  { key: "unassigned", label: "未分配区", defaultRoom: "" },
]);

export const ZONE_LABEL_MAP = Object.freeze(
  Object.fromEntries(ZONE_DEFS.map((z) => [z.key, z.label])),
);

export const OS_OPTIONS = Object.freeze([
  { id: "", label: "未指定 / 未知" },
  { id: "debian", label: "Debian" },
  { id: "ubuntu", label: "Ubuntu" },
  { id: "linux", label: "Linux" },
  { id: "linuxmint", label: "Linux Mint" },
  { id: "fedora", label: "Fedora" },
  { id: "archlinux", label: "Arch Linux" },
  { id: "alpinelinux", label: "Alpine Linux" },
  { id: "macos", label: "macOS" },
  { id: "windows-11", label: "Windows 11" },
  { id: "windows-10", label: "Windows 10" },
  { id: "server", label: "Windows Server / 其他服务器系统" },
  { id: "android", label: "Android" },
  { id: "ios", label: "iOS / iPadOS" },
  { id: "openwrt", label: "OpenWrt" },
  { id: "proxmox", label: "Proxmox VE" },
  { id: "truenas", label: "TrueNAS" },
  { id: "unraid", label: "Unraid" },
  { id: "openmediavault", label: "OpenMediaVault" },
  { id: "hard-drive", label: "NAS / 存储固件（DSM / QTS / QuTS 等）" },
  { id: "monitor", label: "通用终端 / 未知系统图标" },
]);

export const SERVICE_ENV_OPTIONS = Object.freeze([
  "宿主",
  "虚拟机",
  "容器",
]);

export const SERVICE_TYPE_OPTIONS = Object.freeze([
  "应用",
  "容器",
  "系统服务",
  "网络功能",
  "手工登记",
]);

export const SERVICE_STATE_OPTIONS = Object.freeze([
  { value: "running", label: "运行中" },
  { value: "stopped", label: "已停止" },
  { value: "completed", label: "已完成" },
  { value: "registered", label: "已登记" },
  { value: "unknown", label: "未知" },
]);

export const CONNECTION_OPTIONS = Object.freeze([
  "有线",
  "Wi-Fi",
  "有线与 Wi-Fi",
  "EasyTier 组网",
  "外部网络",
  "未知",
]);

export function resolveZoneKey(device) {
  const explicitZone = String(device?.placement?.zone || "").trim();
  if (explicitZone && Object.prototype.hasOwnProperty.call(ZONE_LABEL_MAP, explicitZone)) {
    return explicitZone;
  }
  if (device?.group === "远程节点") return "remote";
  const r = String(device?.room || "").trim();
  const candidates = [r, explicitZone].filter(Boolean);
  for (const text of candidates) {
    if (text.includes("客厅")) return "living";
    if (text.includes("书房") || text.includes("机房") || text.includes("弱电") || text.includes("机柜") || text.includes("桌面")) return "study";
    if (text.includes("玄关") || text.includes("门口") || text.includes("走廊")) return "entry";
    if (text.includes("远程") || text.includes("云端") || text.includes("外部") || text.includes("异地")) return "remote";
  }
  return "unassigned";
}
