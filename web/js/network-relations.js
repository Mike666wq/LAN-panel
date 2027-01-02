/**
 * 主路由、旁路由/代理节点与设备转发/代理关系独立前端组件。
 *
 * 边界说明：
 * - 零外部导入、零直接网络请求（fetch/XHR/WebSocket）、零 localStorage/sessionStorage/Cookie 写入。
 * - 所有数据与写操作均通过 props/update() 与回调函数与宿主接线。
 * - 所有动态文本统一使用 textContent / createElement，杜绝 XSS。
 * - 严格区分：设备身份 vs 网络职责、已配置 vs 已观测 vs 未测、仅 DNS vs 代理流量、AP 接入 vs 流量出口。
 * - 仅在已观测、新鲜、已确认且无冲突时渲染实线（solid）；上游未确认或未核实时仅渲染虚线/点线。
 */

export const NETWORK_ROLES = Object.freeze([
  "main_router",
  "proxy_node",
  "switch",
  "ap",
  "dns_server",
  "overlay_node",
  "endpoint",
]);

export const NETWORK_ROLE_LABELS = Object.freeze({
  main_router: "主路由",
  proxy_node: "代理节点 / 旁路由",
  switch: "交换机",
  ap: "无线接入点 (AP)",
  dns_server: "DNS 节点",
  overlay_node: "组网节点",
  endpoint: "普通终端",
});

export const NETWORK_MODES = Object.freeze([
  "lan_direct",
  "router_direct",
  "gateway_mint",
  "explicit_proxy",
  "pac_rule",
  "device_tunnel",
  "dns_only",
  "unverified",
]);

export const NETWORK_MODE_LABELS = Object.freeze({
  lan_direct: "局域网直连",
  router_direct: "主路由直出",
  gateway_mint: "默认网关指向旁路由",
  explicit_proxy: "显式 HTTP/SOCKS",
  pac_rule: "PAC / 按规则",
  device_tunnel: "设备内隧道 / 组网",
  dns_only: "仅 DNS 经旁路由",
  unverified: "未核实",
});

export const TARGET_CATEGORIES = Object.freeze([
  "default",
  "lan",
  "internet",
  "domestic",
  "overseas",
  "dns",
  "overlay",
  "app",
  "other",
]);

export const TARGET_CATEGORY_LABELS = Object.freeze({
  default: "默认 / 未细分",
  lan: "局域网",
  internet: "互联网通用",
  domestic: "国内直连类别",
  overseas: "代理目标类别",
  dns: "DNS 解析",
  overlay: "组网 / 远程",
  app: "指定应用",
  other: "其他",
});

export const CONFIGURED_STATES = Object.freeze(["configured", "not_configured", "unknown"]);
export const OBSERVED_STATES = Object.freeze(["observed", "untested", "failed", "unknown"]);
export const EVIDENCE_STATES = Object.freeze(["observed", "configured", "manual", "unknown"]);
export const CONFIRMATION_STATES = Object.freeze(["confirmed", "manual", "pending", "unknown"]);

const PROXY_TRAFFIC_MODES = new Set(["gateway_mint", "explicit_proxy", "pac_rule", "device_tunnel"]);
const EXPLICIT_OR_PAC_MODES = new Set(["explicit_proxy", "pac_rule"]);
const DIRECT_MODES = new Set(["lan_direct", "router_direct"]);

const STATUS_LABELS = Object.freeze({
  observed: "已观测",
  configured: "已配置",
  manual: "手工登记",
  untested: "未测",
  failed: "失败",
  stale: "已过期",
  conflict: "存在冲突",
  unknown: "未知",
  ok: "正常",
});

const BUCKET_META = Object.freeze([
  { key: "gateway", label: "旁路由 / mint 网关", desc: "默认网关指向旁路由节点（不保证所有应用均走代理）", tone: "accent" },
  { key: "explicit_or_pac", label: "显式代理 / PAC", desc: "按应用 HTTP/SOCKS 或 PAC 规则转发", tone: "accent" },
  { key: "device_tunnel", label: "设备内隧道 / 组网", desc: "本机 VPN/TUN 或 EasyTier 隧道", tone: "ok" },
  { key: "direct", label: "直连（局域网 / 主路由）", desc: "同网段直连或主路由直出", tone: "muted" },
  { key: "dns_only", label: "仅 DNS（未证实走代理）", desc: "仅记录了 DNS 经旁路由，不含任何代理流量记录", tone: "warn" },
  { key: "no_trusted", label: "无可信记录", desc: "无有效关系记录，或仅有未核实/待核对/悬空记录", tone: "muted" },
]);

const BUCKET_KEY_SET = new Set(BUCKET_META.map((b) => b.key));
const TRAFFIC_BUCKET_ORDER = Object.freeze(["gateway", "explicit_or_pac", "device_tunnel", "direct"]);
const RECORDED_BUCKET_ORDER = Object.freeze(["gateway", "explicit_or_pac", "device_tunnel", "direct", "dns_only"]);
const BUCKET_MODES = Object.freeze({
  gateway: new Set(["gateway_mint"]),
  explicit_or_pac: new Set(["explicit_proxy", "pac_rule"]),
  device_tunnel: new Set(["device_tunnel"]),
  direct: new Set(["lan_direct", "router_direct"]),
  dns_only: new Set(["dns_only"]),
});

let overviewInstanceSeq = 0;

/**
 * 纯函数：精确区分单条关系的展示状态（已观测 / 仅配置 / 手工登记 / 仅 DNS / 冲突 / 过期 / 失败 / 未核实）。
 * 绝不凭原始 observedState 字段或设备名/链路跳过 path.isTrustedObserved 校验。
 */
export function describeRelationEvidenceState(rel, path = null, hasConflict = false) {
  const mode = rel?.mode || "unverified";
  const pathConf = Boolean(
    hasConflict
    || rel?.danglingReason
    || path?.status === "conflict"
    || (Array.isArray(path?.flags) && path.flags.includes("conflict")),
  );
  if (pathConf) {
    return { status: "conflict", tone: "err", suffix: "冲突待核实", dashed: false, isObserved: false, isConfiguredOnly: false, isIssue: true };
  }
  if (rel?.stale || path?.stale || path?.status === "stale") {
    return { status: "stale", tone: "warn", suffix: "已过期", dashed: true, isObserved: false, isConfiguredOnly: false, isIssue: true };
  }
  const effObs = path ? (path.observedState || "unknown") : (rel?.effectiveObservedState || rel?.observedState || "unknown");
  if (effObs === "failed" || path?.status === "failed") {
    return { status: "failed", tone: "err", suffix: "观测失败", dashed: false, isObserved: false, isConfiguredOnly: false, isIssue: true };
  }
  if (mode === "unverified") {
    return { status: "unknown", tone: "muted", suffix: "未核实", dashed: true, isObserved: false, isConfiguredOnly: false, isIssue: false };
  }
  if (path?.isTrustedObserved === true) {
    if (mode === "dns_only") {
      return { status: "observed_dns", tone: "warn", suffix: "已观测 DNS", dashed: false, isObserved: true, isConfiguredOnly: false, isIssue: false };
    }
    if (PROXY_TRAFFIC_MODES.has(mode) && !path.provesProxyTraffic) {
      return { status: "observed_partial", tone: "warn", suffix: "本段已观测 · 上游未确认", dashed: false, isObserved: true, isConfiguredOnly: false, isIssue: false };
    }
    return { status: "observed", tone: "ok", suffix: "已观测", dashed: false, isObserved: true, isConfiguredOnly: false, isIssue: false };
  }
  if (path?.freshness === "anomaly" || (Array.isArray(path?.flags) && path.flags.includes("time_anomaly"))) {
    return { status: "unknown", tone: "warn", suffix: "时间异常 · 待核实", dashed: true, isObserved: false, isConfiguredOnly: false, isIssue: true };
  }
  if (rel?.configuredState === "configured") {
    if (path?.downgradeReason) {
      return { status: "configured_downgraded", tone: "warn", suffix: "仅配置 · 观测未采信", dashed: true, isObserved: false, isConfiguredOnly: true, isIssue: false };
    }
    if (effObs === "untested") {
      return { status: "configured", tone: "accent", suffix: "已配置 · 未测", dashed: true, isObserved: false, isConfiguredOnly: true, isIssue: false };
    }
    return { status: "configured", tone: "accent", suffix: "已配置 · 未实测", dashed: true, isObserved: false, isConfiguredOnly: true, isIssue: false };
  }
  if (rel?.evidence === "manual") {
    return { status: "manual", tone: "accent", suffix: "手工登记 · 未测", dashed: true, isObserved: false, isConfiguredOnly: true, isIssue: false };
  }
  if (rel?.configuredState === "not_configured") {
    return { status: "not_configured", tone: "muted", suffix: "未配置", dashed: true, isObserved: false, isConfiguredOnly: false, isIssue: false };
  }
  return { status: "unknown", tone: "muted", suffix: "未核实", dashed: true, isObserved: false, isConfiguredOnly: false, isIssue: false };
}

function computeBucketBreakdowns(devices, networkPaths = [], links = [], summary = null, { purpose = null, now = null } = {}) {
  const devList = Array.isArray(devices) ? devices.filter((d) => d && d.id) : [];
  const devById = new Map(devList.map((d) => [d.id, d]));
  const effSummary = summary && (summary.purposeFilter || null) === (purpose || null)
    ? summary
    : buildNetworkSummary(devList, networkPaths, { purpose, now });
  const pathByRel = new Map();
  for (const p of Array.isArray(networkPaths) ? networkPaths : []) {
    if (p?.relationId) pathByRel.set(p.relationId, p);
  }

  const resolvedByDev = new Map();
  const relStats = {
    total: 0,
    observedTraffic: 0,
    observedPartial: 0,
    observedDns: 0,
    configured: 0,
    conflict: 0,
    stale: 0,
    failed: 0,
    unverified: 0,
  };

  for (const d of devList) {
    const rels = (Array.isArray(d.networkRelations) ? d.networkRelations : [])
      .filter((r) => r && (!purpose || r.purpose === purpose));
    const devConflictIds = detectRelationConflictIds(rels, { device: d, devicesById: devById });
    const entries = rels.map((r) => {
      const hasConf = Boolean(r.danglingReason || devConflictIds.has(r.id));
      const p = pathByRel.get(r.id) || reconstructRelationPath(r, devById, links, { now, hasConflict: hasConf });
      const pathConf = hasConf || p?.status === "conflict" || (p?.flags || []).includes("conflict");
      const evState = describeRelationEvidenceState(r, p, pathConf);
      const strictlyHealthy = isRelationStrictlyHealthy(r, p, pathConf);
      relStats.total += 1;
      if (evState.status === "conflict") relStats.conflict += 1;
      else if (evState.status === "stale") relStats.stale += 1;
      else if (evState.status === "failed") relStats.failed += 1;
      else if (evState.status === "observed") relStats.observedTraffic += 1;
      else if (evState.status === "observed_partial") relStats.observedPartial += 1;
      else if (evState.status === "observed_dns") relStats.observedDns += 1;
      else if (evState.isConfiguredOnly) relStats.configured += 1;
      else relStats.unverified += 1;
      return { rel: r, path: p, pathConf, evState, strictlyHealthy };
    });
    resolvedByDev.set(d.id, entries);
  }

  const byBucket = {};
  for (const meta of BUCKET_META) {
    const ids = effSummary.buckets?.[meta.key] || [];
    const info = {
      count: ids.length,
      fullObserved: 0,
      partialObserved: 0,
      configuredOnly: 0,
      issue: 0,
      unverified: 0,
      hasConfiguredOnly: false,
      hasIssue: false,
      noRelation: 0,
      withUnverifiedRelation: 0,
    };
    if (meta.key === "no_trusted") {
      for (const did of ids) {
        const entries = resolvedByDev.get(did) || [];
        if (entries.length === 0) info.noRelation += 1;
        else info.withUnverifiedRelation += 1;
      }
    } else {
      const modeSet = BUCKET_MODES[meta.key];
      for (const did of ids) {
        const entries = (resolvedByDev.get(did) || []).filter((e) => modeSet.has(e.rel.mode || "unverified"));
        const devHasFull = meta.key === "dns_only"
          ? entries.some((e) => e.evState.status === "observed_dns")
          : entries.some((e) => e.strictlyHealthy);
        const devHasPartial = meta.key === "dns_only"
          ? false
          : entries.some((e) => !e.strictlyHealthy && e.evState.isObserved);
        const devHasIssue = entries.some((e) => e.evState.isIssue);
        const devHasCfg = entries.some((e) => e.evState.isConfiguredOnly);
        if (devHasIssue) info.hasIssue = true;
        if (devHasCfg) info.hasConfiguredOnly = true;
        if (devHasFull) info.fullObserved += 1;
        else if (devHasPartial) info.partialObserved += 1;
        else if (devHasIssue) info.issue += 1;
        else if (devHasCfg) info.configuredOnly += 1;
        else info.unverified += 1;
      }
    }
    byBucket[meta.key] = info;
  }

  return { summary: effSummary, byBucket, relStats, resolvedByDev };
}

/**
 * 纯函数：为概览面板选择可读的默认分类桶。
 * 优先级：
 * 1. 流量分类中含严格已观测正常路径的首个非空分类（gateway -> explicit_or_pac -> device_tunnel -> direct）
 * 2. 流量分类中含任意可信已观测路径（如本段已观测/上游未确认）的首个非空分类
 * 3. 流量分类中任意非空分类（含已配置/手工/异常记录）
 * 4. 仅 DNS 分类（若非空）
 * 5. 无可信记录（全部有记录类别为空时引导查看 no_trusted）
 * 绝不凭设备名、gateway/dns 字段或接入链路推测分类。
 */
function pickDefaultBucketFromBreakdown(effSummary, byBucket) {
  for (const key of TRAFFIC_BUCKET_ORDER) {
    if ((effSummary.buckets?.[key]?.length || 0) > 0 && byBucket[key].fullObserved > 0) return key;
  }
  for (const key of TRAFFIC_BUCKET_ORDER) {
    if ((effSummary.buckets?.[key]?.length || 0) > 0 && byBucket[key].partialObserved > 0) return key;
  }
  for (const key of TRAFFIC_BUCKET_ORDER) {
    if ((effSummary.buckets?.[key]?.length || 0) > 0) return key;
  }
  if ((effSummary.buckets?.dns_only?.length || 0) > 0) return "dns_only";
  return "no_trusted";
}

export function chooseDefaultNetworkBucket(summary, devices = [], networkPaths = [], { purpose = null, links = [], now = null } = {}) {
  const { summary: effSummary, byBucket } = computeBucketBreakdowns(devices, networkPaths, links, summary, { purpose, now });
  return pickDefaultBucketFromBreakdown(effSummary, byBucket);
}

function chooseFallbackBucket(summary, excludeKey, byBucket = null) {
  const candidates = RECORDED_BUCKET_ORDER.filter((k) => k !== excludeKey && (summary.buckets?.[k]?.length || 0) > 0);
  if (candidates.length > 0) {
    if (byBucket) {
      const obsFull = candidates.find((k) => k !== "dns_only" && (byBucket[k]?.fullObserved || 0) > 0);
      if (obsFull) return obsFull;
      const obsPart = candidates.find((k) => k !== "dns_only" && (byBucket[k]?.partialObserved || 0) > 0);
      if (obsPart) return obsPart;
    }
    return candidates[0];
  }
  if (excludeKey !== "no_trusted" && (summary.buckets?.no_trusted?.length || 0) > 0) {
    return "no_trusted";
  }
  return null;
}

function formatBucketStatusPill(bucketKey, info, { allRecordedEmpty = false, totalDevices = 0 } = {}) {
  if (!info || info.count <= 0) return null;
  if (bucketKey === "no_trusted") {
    if (allRecordedEmpty && totalDevices > 0) {
      return { text: "待登记 / 核实", tone: "muted", dashed: true };
    }
    if (info.withUnverifiedRelation > 0 && info.noRelation === 0) {
      return { text: "仅未核实 / 待核对", tone: "warn", dashed: true };
    }
    return null;
  }
  const obs = info.fullObserved + info.partialObserved;
  if (bucketKey === "dns_only") {
    if (obs > 0 && info.configuredOnly === 0 && info.issue === 0) {
      return { text: `已观测 DNS ${obs} 台`, tone: "warn", dashed: false };
    }
    if (obs === 0 && info.configuredOnly > 0 && info.issue === 0) {
      return { text: `仅配置 DNS ${info.configuredOnly} 台`, tone: "accent", dashed: true };
    }
    if (obs === 0 && info.issue > 0) {
      return { text: `DNS 异常 ${info.issue} 台`, tone: "warn", dashed: true };
    }
    const parts = [];
    if (obs > 0) parts.push(`实测 ${obs}`);
    if (info.configuredOnly > 0) parts.push(`配置 ${info.configuredOnly}`);
    if (info.issue > 0) parts.push(`异常 ${info.issue}`);
    return parts.length ? { text: parts.join(" · "), tone: "warn", dashed: obs === 0 } : null;
  }
  if (obs > 0 && info.configuredOnly === 0 && info.issue === 0 && !info.hasConfiguredOnly && !info.hasIssue) {
    return { text: `已观测 ${obs} 台`, tone: "ok", dashed: false };
  }
  if (obs > 0) {
    const parts = [];
    if (info.fullObserved > 0) parts.push(`已观测 ${info.fullObserved}`);
    else parts.push(`本段已观测 ${info.partialObserved}`);
    if (info.configuredOnly > 0) parts.push(`仅配置 ${info.configuredOnly}`);
    else if (info.hasConfiguredOnly) parts.push("另含配置");
    if (info.issue > 0 || info.hasIssue) parts.push("含异常");
    const tone = info.issue > 0 || info.hasIssue ? "warn" : info.fullObserved > 0 ? "ok" : "warn";
    return { text: parts.join(" · "), tone, dashed: false };
  }
  if (info.issue > 0) {
    const parts = [`异常/过期 ${info.issue}`];
    if (info.configuredOnly > 0) parts.push(`仅配置 ${info.configuredOnly}`);
    return { text: parts.join(" · "), tone: "warn", dashed: true };
  }
  if (info.configuredOnly > 0) {
    return { text: `仅配置 ${info.configuredOnly} 台`, tone: "accent", dashed: true };
  }
  return { text: `待核实 ${info.count} 台`, tone: "muted", dashed: true };
}

const SVG_NS = "http://www.w3.org/2000/svg";

function h(tag, attrs = null, children = []) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = String(v);
      else if (k === "value" && (tag === "input" || tag === "select" || tag === "textarea")) node.value = String(v);
      else if (k === "checked" && tag === "input") node.checked = Boolean(v);
      else if (k === "selected" && tag === "option") node.selected = Boolean(v);
      else if (k === "disabled" && v) node.disabled = true;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
      else if (v === true) node.setAttribute(k, "");
      else node.setAttribute(k, String(v));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const FLOW_ICON_BASE = "assets/icons/flow/";
const FLOW_ICON_KEYS = new Set([
  // 第一批：设备与基础节点图标（16 枚）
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
  // 第二批：网络场景、路径与可靠状态图标（9 枚）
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

const ROLE_FLOW_ICON = Object.freeze({
  main_router: "router",
  proxy_node: "gateway",
  switch: "switch",
  ap: "access-point",
  dns_server: "dns",
  overlay_node: "mesh-vpn",
  endpoint: "desktop",
});

const BUCKET_FLOW_ICON = Object.freeze({
  gateway: "gateway",
  explicit_or_pac: "proxy-route",
  device_tunnel: "mesh-vpn",
  direct: "ethernet",
  dns_only: "dns-lookup",
  no_trusted: "unknown",
});

const PHOTO_KEY_FLOW_ICON = Object.freeze({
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
  for (const r of Array.isArray(device?.networkRoles) ? device.networkRoles : []) {
    if (r && r.role && (r.confirmation === "confirmed" || r.confirmation === "manual")) {
      out.add(r.role);
    }
  }
  return out;
}

// 严格基于显式 photo / kind / model / 已确认或手工 networkRoles 选择图标，绝不用设备名称或 ID 猜测职责或代理状态。
function resolveDeviceFlowIconKey(device) {
  if (!device || typeof device !== "object") return "unknown";
  const photoKey = typeof device.photo === "string" ? device.photo.trim() : "";
  if (photoKey && Object.prototype.hasOwnProperty.call(PHOTO_KEY_FLOW_ICON, photoKey)) {
    return PHOTO_KEY_FLOW_ICON[photoKey];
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

function resolveRelationFlowIconKey(rel) {
  if (!rel || typeof rel !== "object") return "unknown";
  switch (rel.mode) {
    case "gateway_mint":
      return "gateway";
    case "explicit_proxy":
    case "pac_rule":
      return "proxy-route";
    case "device_tunnel":
      return "mesh-vpn";
    case "router_direct":
      return "router";
    case "lan_direct":
      return "ethernet";
    case "dns_only":
      return "dns-lookup";
    case "unverified":
    default:
      return "unknown";
  }
}

// 严格健康态判定：未观测、已配置、仅 DNS、过期、冲突、未确认上游、或部分可证代理绝不返回 true。
function isRelationStrictlyHealthy(rel, path, hasConflict = false) {
  if (!rel || !path || hasConflict) return false;
  if (rel.danglingReason || rel.stale || path.stale) return false;
  if (rel.mode === "dns_only" || rel.mode === "unverified") return false;
  if (["conflict", "failed", "stale", "untested", "unknown"].includes(path.status)) return false;
  const flags = Array.isArray(path.flags) ? path.flags : [];
  if (
    flags.includes("conflict")
    || flags.includes("stale")
    || flags.includes("untested")
    || flags.includes("upstream_unconfirmed")
    || flags.includes("time_anomaly")
    || flags.includes("evidence_downgraded")
    || flags.includes("dangling_target")
  ) {
    return false;
  }
  if (path.isTrustedObserved === false) return false;
  const effObs = rel.effectiveObservedState || rel.observedState || "unknown";
  if (effObs !== "observed") return false;
  if (PROXY_TRAFFIC_MODES.has(rel.mode)) {
    return Boolean(path.provesProxyTraffic);
  }
  return Boolean(path.isTrustedObserved || path.status === "observed");
}

function isRelationAlert(rel, path, hasConflict = false) {
  if (!rel) return false;
  if (hasConflict || rel.danglingReason) return true;
  if (rel.stale || path?.stale) return true;
  const effObs = rel.effectiveObservedState || rel.observedState || "unknown";
  if (effObs === "failed") return true;
  if (path && ["conflict", "failed", "stale"].includes(path.status)) return true;
  const flags = Array.isArray(path?.flags) ? path.flags : [];
  return flags.includes("conflict") || flags.includes("stale") || flags.includes("dangling_target");
}

function resolveHopFlowIconKey(hop, path, devicesById) {
  if (!hop) return null;
  const dev = hop.deviceId && devicesById ? resolveDeviceFromMap(devicesById, hop.deviceId) : null;
  if (hop.kind === "access_point") {
    if (Array.isArray(hop.candidates) && hop.candidates.length > 0) return "unknown";
    if (typeof hop.detail === "string" && hop.detail.includes("待核实") && !hop.deviceId) return "unknown";
    if (typeof hop.detail === "string" && hop.detail.includes("缺失") && !hop.deviceId) return "alert";
    if (dev) {
      const roles = confirmedRoleSet(dev);
      const kind = String(dev.kind || "").toLowerCase();
      if (roles.has("switch") || kind.includes("交换") || kind.includes("switch")) return "switch";
    } else if (typeof hop.detail === "string" && hop.detail.includes("交换机")) {
      return "switch";
    }
    return "wireless-path";
  }
  if (hop.kind === "dns_resolver") return hop.deviceId ? "dns" : "dns-lookup";
  if (hop.kind === "proxy_entry") return "proxy-route";
  if (hop.kind === "tunnel_peer") return "mesh-vpn";
  if (hop.kind === "gateway") {
    if (path?.mode === "router_direct") return "router";
    if (dev) {
      const roles = confirmedRoleSet(dev);
      const kind = String(dev.kind || "").toLowerCase();
      if (roles.has("main_router") && !roles.has("proxy_node") && !kind.includes("旁路由")) return "router";
    }
    return "gateway";
  }
  if (hop.kind === "upstream") {
    if (dev) return resolveDeviceFlowIconKey(dev);
    if (!hop.deviceId && (hop.state === "conflict" || hop.state === "failed")) return "alert";
    if (!hop.deviceId) return "remote-site";
    return null;
  }
  if (hop.kind === "unknown_next_hop") {
    return hop.state === "conflict" || hop.state === "failed" ? "alert" : "unknown";
  }
  if (hop.kind === "destination") {
    if (path?.mode === "lan_direct") return "ethernet";
    if (path?.mode === "dns_only") return "dns-lookup";
    if (path?.mode === "device_tunnel" || path?.targetCategory === "overlay") return "remote-site";
    return "cloud";
  }
  if (dev) return resolveDeviceFlowIconKey(dev);
  return null;
}

// 已停用的旧版立体预览图标（资产文件保留在磁盘，未删除）。
// 在新版二维单色几何图标到位前，统一渲染内联单色高对比几何 SVG，杜绝显示被否定的旧图。
const DISABLED_FLOW_ICON_KEYS = new Set([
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
]);

function nrSvg(tag, attrs = null) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== null && v !== undefined && v !== false) node.setAttribute(k, String(v));
    }
  }
  return node;
}

function createMonoFallbackSvg(iconKey, sizeClass = "flow-icon-sm") {
  const svg = nrSvg("svg", {
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.9",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    class: `flow-icon nr-mono-glyph ${sizeClass}`,
    "aria-hidden": "true",
    "data-flow-fallback": iconKey,
  });
  switch (iconKey) {
    case "router":
      svg.append(
        nrSvg("rect", { x: "3", y: "13", width: "18", height: "6", rx: "1.5" }),
        nrSvg("path", { d: "M7 13V6M12 13V8M17 13V6M7 16h.01M11 16h.01" }),
      );
      break;
    case "gateway":
      svg.append(
        nrSvg("rect", { x: "4", y: "5", width: "16", height: "14", rx: "2" }),
        nrSvg("path", { d: "M8 10h8M8 14h4M15 14h1" }),
      );
      break;
    case "switch":
      svg.append(
        nrSvg("rect", { x: "2.5", y: "8", width: "19", height: "8", rx: "1.5" }),
        nrSvg("path", { d: "M6 12h.01M10 12h.01M14 12h.01M18 12h.01" }),
      );
      break;
    case "access-point":
      svg.append(
        nrSvg("circle", { cx: "12", cy: "14", r: "2.2" }),
        nrSvg("path", { d: "M7.5 10.5a6.5 6.5 0 0 1 9 0M4.5 7.5a10.5 10.5 0 0 1 15 0" }),
      );
      break;
    case "dns":
      svg.append(
        nrSvg("circle", { cx: "12", cy: "12", r: "8.5" }),
        nrSvg("ellipse", { cx: "12", cy: "12", rx: "3.8", ry: "8.5" }),
        nrSvg("line", { x1: "3.8", y1: "12", x2: "20.2", y2: "12" }),
      );
      break;
    case "ethernet":
      svg.append(
        nrSvg("rect", { x: "5", y: "6", width: "14", height: "11", rx: "2" }),
        nrSvg("path", { d: "M9 6v4M12 6v4M15 6v4M10 17v3h4v-3" }),
      );
      break;
    case "cloud":
      svg.append(
        nrSvg("path", { d: "M6.5 18h11a4 4 0 0 0 .5-7.97A5.5 5.5 0 0 0 7.4 8.6 3.8 3.8 0 0 0 6.5 18z" }),
      );
      break;
    case "relay":
      svg.append(
        nrSvg("circle", { cx: "12", cy: "12", r: "3" }),
        nrSvg("path", { d: "M4 12h5M15 12h5M12 4v5M12 15v5" }),
      );
      break;
    case "laptop":
      svg.append(
        nrSvg("rect", { x: "4", y: "5", width: "16", height: "11", rx: "1.5" }),
        nrSvg("line", { x1: "2", y1: "19", x2: "22", y2: "19" }),
      );
      break;
    case "tablet":
      svg.append(
        nrSvg("rect", { x: "4", y: "5", width: "16", height: "14", rx: "2" }),
        nrSvg("line", { x1: "12", y1: "16", x2: "12.01", y2: "16" }),
      );
      break;
    case "phone":
      svg.append(
        nrSvg("rect", { x: "7", y: "2.5", width: "10", height: "19", rx: "2" }),
        nrSvg("line", { x1: "12", y1: "18", x2: "12.01", y2: "18" }),
      );
      break;
    case "nas":
      svg.append(
        nrSvg("rect", { x: "4", y: "3", width: "16", height: "18", rx: "2" }),
        nrSvg("line", { x1: "4", y1: "12", x2: "20", y2: "12" }),
        nrSvg("circle", { cx: "8", cy: "7.5", r: "1", fill: "currentColor", stroke: "none" }),
        nrSvg("circle", { cx: "8", cy: "16.5", r: "1", fill: "currentColor", stroke: "none" }),
      );
      break;
    case "camera":
      svg.append(
        nrSvg("rect", { x: "3", y: "7", width: "13", height: "10", rx: "2" }),
        nrSvg("polygon", { points: "16,10 21,7.5 21,16.5 16,14" }),
      );
      break;
    case "speaker":
      svg.append(
        nrSvg("rect", { x: "6", y: "3", width: "12", height: "18", rx: "3" }),
        nrSvg("circle", { cx: "12", cy: "13.5", r: "3" }),
        nrSvg("line", { x1: "12", y1: "7", x2: "12.01", y2: "7" }),
      );
      break;
    case "desktop":
    default:
      svg.append(
        nrSvg("rect", { x: "3", y: "4", width: "18", height: "12", rx: "1.8" }),
        nrSvg("path", { d: "M8 20h8M12 16v4" }),
      );
      break;
  }
  return svg;
}

function createFlowIconImg(iconKey, sizeClass = "flow-icon-sm") {
  const key = typeof iconKey === "string" && FLOW_ICON_KEYS.has(iconKey) ? iconKey : "unknown";
  // Check unified redesigned icon registry first (zero-import boundary preserved via optional hook)
  const unifiedResolver = typeof window !== "undefined" ? window.LAN_FLOW_ICON_UNIFIED_RESOLVER : null;
  if (typeof unifiedResolver === "function") {
    try {
      const resolved = unifiedResolver(key);
      if (resolved && resolved.source === "flow-ui" && resolved.mask && typeof resolved.src === "string" && SAFE_FLOW_UI_PATH_RE.test(resolved.src)) {
        const span = h("span", {
          class: `flow-icon flow-ui-icon flow-ui-mask-mark flow-ui-mask-${key} ${sizeClass}`,
          "aria-hidden": "true",
          "data-flow-ui-icon": key,
          "data-flow-ui-status": resolved.status || "ready",
        });
        const probe = new Image();
        probe.addEventListener("error", () => {
          if (span.parentNode) {
            span.parentNode.replaceChild(createMonoFallbackSvg(key, sizeClass), span);
          }
        });
        probe.src = resolved.src;
        return span;
      }
    } catch {
      // fall through
    }
  }
  if (DISABLED_FLOW_ICON_KEYS.has(key)) {
    return createMonoFallbackSvg(key, sizeClass);
  }
  const img = h("img", {
    class: `flow-icon ${sizeClass}`,
    src: `${FLOW_ICON_BASE}${key}.png`,
    alt: "",
    "aria-hidden": "true",
    decoding: "async",
    "data-flow-icon": key,
  });
  img.addEventListener("error", () => {
    if (img.parentNode) img.parentNode.removeChild(img);
  });
  return img;
}

const SAFE_FLOW_UI_PATH_RE = /^assets\/icons\/flow-ui\/[a-z0-9-]+\.png$/;

// Optional independent Flow UI icon hook registered by host (zero-import boundary preserved).
// Supports CSS-masked 2D monochrome symbols and falls back cleanly to inline SVG on missing/error.
function createDeviceFlowIconImg(device, sizeClass = "flow-icon-device") {
  const fallbackKey = resolveDeviceFlowIconKey(device);
  const resolver = typeof window !== "undefined" ? window.LAN_FLOW_UI_ICON_RESOLVER : null;
  if (typeof resolver === "function") {
    try {
      const resolved = resolver(device);
      if (resolved && typeof resolved.src === "string" && SAFE_FLOW_UI_PATH_RE.test(resolved.src)) {
        const uiKey = typeof resolved.key === "string" && /^[a-z0-9-]+$/.test(resolved.key) ? resolved.key : "";
        if (resolved.mask && uiKey) {
          const span = h("span", {
            class: `flow-icon flow-ui-icon flow-ui-mask-mark flow-ui-mask-${uiKey} ${sizeClass}`,
            "aria-hidden": "true",
            "data-flow-ui-icon": uiKey,
            "data-flow-ui-status": typeof resolved.status === "string" ? resolved.status : "ready",
          });
          const probe = new Image();
          probe.addEventListener("error", () => {
            if (span.parentNode) {
              span.parentNode.replaceChild(createFlowIconImg(fallbackKey, sizeClass), span);
            }
          });
          probe.src = resolved.src;
          return span;
        }
        const img = h("img", {
          class: `flow-icon flow-ui-icon ${sizeClass}`,
          src: resolved.src,
          alt: "",
          "aria-hidden": "true",
          decoding: "async",
          "data-flow-ui-icon": uiKey,
          "data-flow-ui-status": typeof resolved.status === "string" ? resolved.status : "ready",
        });
        img.addEventListener("error", () => {
          if (img.parentNode) {
            img.parentNode.replaceChild(createFlowIconImg(fallbackKey, sizeClass), img);
          }
        });
        return img;
      }
    } catch {
      // fall through to monochrome SVG or legacy icon
    }
  }
  return createFlowIconImg(fallbackKey, sizeClass);
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

function statusTone(status) {
  if (status === "observed" || status === "ok") return "ok";
  if (status === "failed" || status === "conflict") return "err";
  if (status === "stale" || status === "untested") return "warn";
  if (status === "configured") return "accent";
  return "muted";
}

function formatShortTime(iso) {
  if (!iso || typeof iso !== "string") return "未记录时间";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

function relationMatchesConflict(rel, conflicts) {
  if (!Array.isArray(conflicts) || conflicts.length === 0) return false;
  return conflicts.some(
    (c) => c?.relationId === rel.id || (Array.isArray(c?.relationIds) && c.relationIds.includes(rel.id)),
  );
}

const ADDR_SPLIT_RE = /[\s,;，；]+/;
const DEFAULT_GATEWAY_CONFLICT_CATEGORIES = new Set(["default", "internet"]);
const DEFAULT_DNS_CONFLICT_CATEGORIES = new Set(["default", "dns", "internet"]);

function parseCanonicalIpv4(str) {
  const parts = str.split(".");
  if (parts.length !== 4) return null;
  const nums = [];
  for (const p of parts) {
    if (!/^\d{1,3}$/.test(p)) return null;
    if (p.length > 1 && p.startsWith("0")) return null;
    const n = Number(p);
    if (n < 0 || n > 255) return null;
    nums.push(n);
  }
  return nums.join(".");
}

function parseCanonicalIpv6(str) {
  const lower = str.toLowerCase();
  if (!lower.includes(":")) return null;
  const doubleColonParts = lower.split("::");
  if (doubleColonParts.length > 2) return null;

  const parseSide = (side) => {
    if (!side) return [];
    const tokens = side.split(":");
    const groups = [];
    for (let i = 0; i < tokens.length; i++) {
      const t = tokens[i];
      if (i === tokens.length - 1 && t.includes(".")) {
        const v4 = parseCanonicalIpv4(t);
        if (!v4) return null;
        const octs = v4.split(".").map(Number);
        groups.push((octs[0] << 8) | octs[1], (octs[2] << 8) | octs[3]);
      } else {
        if (!/^[0-9a-f]{1,4}$/.test(t)) return null;
        groups.push(parseInt(t, 16));
      }
    }
    return groups;
  };

  let groups;
  if (doubleColonParts.length === 2) {
    const left = parseSide(doubleColonParts[0]);
    const right = parseSide(doubleColonParts[1]);
    if (!left || !right) return null;
    const missing = 8 - (left.length + right.length);
    if (missing < 1) return null;
    groups = [...left, ...new Array(missing).fill(0), ...right];
  } else {
    groups = parseSide(doubleColonParts[0]);
    if (!groups || groups.length !== 8) return null;
  }

  // IPv4-mapped IPv6 (::ffff:a.b.c.d) -> canonical IPv4 to match Python ipaddress
  if (
    groups[0] === 0 && groups[1] === 0 && groups[2] === 0
    && groups[3] === 0 && groups[4] === 0 && groups[5] === 0xffff
  ) {
    return `${(groups[6] >> 8) & 0xff}.${groups[6] & 0xff}.${(groups[7] >> 8) & 0xff}.${groups[7] & 0xff}`;
  }

  // RFC 5952 longest zero run compression (length >= 2)
  let bestStart = -1;
  let bestLen = 0;
  let curStart = -1;
  let curLen = 0;
  for (let i = 0; i < 8; i++) {
    if (groups[i] === 0) {
      if (curStart === -1) curStart = i;
      curLen += 1;
      if (curLen > bestLen) {
        bestStart = curStart;
        bestLen = curLen;
      }
    } else {
      curStart = -1;
      curLen = 0;
    }
  }
  const hex = groups.map((g) => g.toString(16));
  if (bestLen < 2) return hex.join(":");
  const leftStr = hex.slice(0, bestStart).join(":");
  const rightStr = hex.slice(bestStart + bestLen).join(":");
  return `${leftStr}::${rightStr}`;
}

function parseCanonicalIp(rawToken) {
  if (typeof rawToken !== "string") return null;
  let tok = rawToken.trim();
  if (!tok) return null;
  if (tok.startsWith("[")) {
    const endIdx = tok.indexOf("]");
    if (endIdx > 1) tok = tok.slice(1, endIdx);
  }
  const slashIdx = tok.indexOf("/");
  if (slashIdx !== -1) tok = tok.slice(0, slashIdx);
  const pctIdx = tok.indexOf("%");
  if (pctIdx !== -1) tok = tok.slice(0, pctIdx);
  const firstColon = tok.indexOf(":");
  if (firstColon !== -1 && firstColon === tok.lastIndexOf(":")) {
    const hostPart = tok.slice(0, firstColon);
    const portPart = tok.slice(firstColon + 1);
    if (/^\d+$/.test(portPart)) tok = hostPart;
  }
  return parseCanonicalIpv4(tok) || parseCanonicalIpv6(tok);
}

function extractCanonicalIps(value) {
  const out = new Set();
  if (value === null || value === undefined) return out;
  if (Array.isArray(value)) {
    for (const item of value) {
      for (const ip of extractCanonicalIps(item)) out.add(ip);
    }
    return out;
  }
  if (typeof value !== "string") return out;
  for (const part of value.trim().split(ADDR_SPLIT_RE)) {
    const ip = parseCanonicalIp(part);
    if (ip) out.add(ip);
  }
  return out;
}

function collectDeviceCanonicalIps(dev) {
  const rawAddrs = [];
  const seen = new Set();
  if (!dev || typeof dev !== "object") return { ips: new Set(), rawAddrs };
  for (const a of Array.isArray(dev.addresses) ? dev.addresses : []) {
    if (typeof a === "string" && a.trim() && !seen.has(a.trim())) {
      seen.add(a.trim());
      rawAddrs.push(a.trim());
    }
  }
  for (const rec of Array.isArray(dev.addressRecords) ? dev.addressRecords : []) {
    const a = rec?.address;
    if (typeof a === "string" && a.trim() && !seen.has(a.trim())) {
      seen.add(a.trim());
      rawAddrs.push(a.trim());
    }
  }
  return { ips: extractCanonicalIps(rawAddrs), rawAddrs };
}

function setsIntersect(a, b) {
  for (const x of a) {
    if (b.has(x)) return true;
  }
  return false;
}

function resolveDeviceFromMap(devicesById, id) {
  if (!id || !devicesById) return null;
  if (devicesById instanceof Map) return devicesById.get(id) || null;
  if (typeof devicesById === "object") return devicesById[id] || null;
  return null;
}

/**
 * 纯函数：与后端 detect_device_relation_conflicts 对齐，检测单台设备上的全部关系冲突：
 * 1. 同用途 + 同目标类别存在多条不同模式/协议/下一跳/上游的记录（relation_mode_conflict）
 * 2. 悬空引用（dangling_relation_target）
 * 3. 设备默认网关字段与默认出口关系下一跳节点地址不一致（gateway_field_mismatch）
 * 4. 设备 DNS 字段与默认仅 DNS 关系下一跳节点地址不一致（dns_field_mismatch）
 */
export function detectDeviceRelationConflicts(device, relations, devicesById = null) {
  const list = Array.isArray(relations) ? relations.filter(Boolean) : [];
  const conflicts = [];
  const deviceId = device?.id || list[0]?.deviceId || "";

  // 1. 同用途 + 同目标类别冲突
  const bySlot = new Map();
  for (const rel of list) {
    const key = `${String(rel.purpose || "").trim().toLowerCase()}\u0000${rel.targetCategory || "default"}`;
    if (!bySlot.has(key)) bySlot.set(key, []);
    bySlot.get(key).push(rel);
  }
  for (const group of bySlot.values()) {
    if (group.length < 2) continue;
    const signatures = new Set(
      group.map((r) => JSON.stringify([
        r.mode || null,
        r.proxyProtocol || null,
        r.nextHopDeviceId || null,
        r.nextHopAddress || null,
        r.upstreamDeviceId || null,
      ])),
    );
    if (signatures.size > 1) {
      const category = group[0].targetCategory || "default";
      const modeSummary = group
        .map((r) => `${NETWORK_MODE_LABELS[r.mode] || r.mode || ""}${r.proxyProtocol ? `[${r.proxyProtocol}]` : ""}→${r.nextHopDeviceId || r.nextHopAddress || "未指定"}`)
        .join(" vs ");
      conflicts.push({
        type: "relation_mode_conflict",
        deviceId,
        purpose: group[0].purpose,
        targetCategory: category,
        relationIds: group.map((r) => r.id).filter(Boolean),
        message: `用途「${group[0].purpose}」（同一目标类别 ${category}）存在多条不一致记录（${modeSummary}），未自动覆盖，请核实`,
      });
    }
  }

  // 2. 悬空引用
  for (const rel of list) {
    if (rel.danglingReason) {
      conflicts.push({
        type: "dangling_relation_target",
        deviceId,
        relationId: rel.id,
        reason: rel.danglingReason,
        message: `关系「${rel.purpose}」关联的设备已变更或删除（${rel.danglingReason}），请重新核对`,
      });
    }
  }

  // 3. 与设备默认网关 / DNS 字段的显式不一致提示
  if (device && devicesById) {
    const devGateway = String(device.gateway || "").trim();
    const devGatewayIps = extractCanonicalIps(devGateway);
    if (devGatewayIps.size > 0) {
      for (const rel of list) {
        const cat = rel.targetCategory || "default";
        if (
          (rel.mode === "gateway_mint" || rel.mode === "router_direct")
          && rel.nextHopDeviceId
          && DEFAULT_GATEWAY_CONFLICT_CATEGORIES.has(cat)
        ) {
          const nhDev = resolveDeviceFromMap(devicesById, rel.nextHopDeviceId);
          const { ips: nhIps, rawAddrs: nhRaw } = collectDeviceCanonicalIps(nhDev);
          if (nhDev && nhIps.size > 0 && !setsIntersect(devGatewayIps, nhIps)) {
            conflicts.push({
              type: "gateway_field_mismatch",
              deviceId,
              relationId: rel.id,
              deviceGateway: devGateway,
              nextHopDeviceId: rel.nextHopDeviceId,
              nextHopAddresses: nhRaw,
              message: `设备默认网关字段（${devGateway}）与关系「${rel.purpose}」指向的节点（${nhDev.name || nhDev.id}）地址不一致`,
            });
          }
        }
      }
    }

    const devDns = String(device.dns || "").trim();
    const devDnsIps = extractCanonicalIps(devDns);
    if (devDnsIps.size > 0) {
      for (const rel of list) {
        const cat = rel.targetCategory || "default";
        if (
          rel.mode === "dns_only"
          && rel.nextHopDeviceId
          && DEFAULT_DNS_CONFLICT_CATEGORIES.has(cat)
        ) {
          const nhDev = resolveDeviceFromMap(devicesById, rel.nextHopDeviceId);
          const { ips: nhIps, rawAddrs: nhRaw } = collectDeviceCanonicalIps(nhDev);
          if (nhDev && nhIps.size > 0 && !setsIntersect(devDnsIps, nhIps)) {
            conflicts.push({
              type: "dns_field_mismatch",
              deviceId,
              relationId: rel.id,
              deviceDns: devDns,
              nextHopDeviceId: rel.nextHopDeviceId,
              nextHopAddresses: nhRaw,
              message: `设备 DNS 字段（${devDns}）与仅 DNS 关系「${rel.purpose}」指向的节点（${nhDev.name || nhDev.id}）地址不一致`,
            });
          }
        }
      }
    }
  }

  return conflicts;
}

/**
 * 纯函数：与后端 detect_device_relation_conflicts 对齐，识别单台设备上存在冲突或悬空的关系 ID 集合。
 * 兼容单参数调用 detectRelationConflictIds(relations)，传入 { device, devicesById } 时同步检查默认网关/DNS 字段冲突。
 */
export function detectRelationConflictIds(relations, { device = null, devicesById = null } = {}) {
  const conflicts = detectDeviceRelationConflicts(device, relations, devicesById);
  const ids = new Set();
  for (const c of conflicts) {
    if (c.relationId) ids.add(c.relationId);
    if (Array.isArray(c.relationIds)) {
      for (const rid of c.relationIds) {
        if (rid) ids.add(rid);
      }
    }
  }
  return ids;
}

/**
 * 纯函数：生成概览分类汇总（与后端 build_network_summary 语义对齐）。
 * - 同设备多模式/多路径时，uniqueDevicesWithRelations 严格去重。
 * - 仅 DNS（dns_only）且无任何流量代理记录的设备，绝不归入代理/网关桶。
 * - observed_proxy 桶仅纳入已证实全路径经代理（provesProxyTraffic=true、无冲突、未过期、上游已确认）的设备。
 */
export function buildNetworkSummary(devices, networkPaths = [], { purpose = null, now = null } = {}) {
  const devList = Array.isArray(devices) ? devices.filter((d) => d && d.id) : [];
  const devById = new Map(devList.map((d) => [d.id, d]));
  const allRelations = [];
  for (const d of devList) {
    if (Array.isArray(d.networkRelations)) {
      for (const rel of d.networkRelations) {
        if (rel) allRelations.push({ ...rel, deviceId: rel.deviceId || d.id });
      }
    }
  }
  const purposes = [...new Set(allRelations.map((r) => String(r.purpose || "").trim()).filter(Boolean))].sort();
  const activeRelations = purpose ? allRelations.filter((r) => r.purpose === purpose) : allRelations;
  const byDev = new Map(devList.map((d) => [d.id, []]));
  for (const rel of activeRelations) {
    if (byDev.has(rel.deviceId)) byDev.get(rel.deviceId).push(rel);
  }
  const pathByRel = new Map();
  for (const p of Array.isArray(networkPaths) ? networkPaths : []) {
    if (p?.relationId) pathByRel.set(p.relationId, p);
  }

  const buckets = {
    gateway: [],
    explicit_or_pac: [],
    device_tunnel: [],
    direct: [],
    dns_only: [],
    dns_related: [],
    observed_proxy: [],
    configured_proxy: [],
    unverified: [],
    no_trusted: [],
  };
  const uniqueWithRelations = new Set();
  const conflictIds = new Set();
  const staleIds = new Set();

  for (const d of devList) {
    const rels = byDev.get(d.id) || [];
    if (rels.length > 0) uniqueWithRelations.add(d.id);
    const devConflictIds = detectRelationConflictIds(rels, { device: d, devicesById: devById });

    let hasProxyTraffic = false;
    let hasObservedProxy = false;
    let hasGateway = false;
    let hasExplicitOrPac = false;
    let hasTunnel = false;
    let hasDirect = false;
    let hasDns = false;
    let hasUnverified = false;
    let hasTrusted = false;

    for (const r of rels) {
      const mode = r.mode || "unverified";
      const p = pathByRel.get(r.id);
      const isConflict = Boolean(
        r.danglingReason
        || devConflictIds.has(r.id)
        || p?.status === "conflict"
        || (p?.flags || []).includes("conflict"),
      );
      const resolvedPath = p || reconstructRelationPath(r, devById, [], { now, hasConflict: isConflict });
      const isStale = Boolean(r.stale || resolvedPath?.stale);
      if (isConflict) conflictIds.add(d.id);
      if (isStale) staleIds.add(d.id);

      if (mode === "unverified" || r.confirmation === "pending" || r.confirmation === "unknown" || r.danglingReason) {
        hasUnverified = true;
      }
      if (mode !== "unverified" && !r.danglingReason && (r.confirmation === "confirmed" || r.confirmation === "manual")) {
        hasTrusted = true;
      }
      const provesFullProxy = Boolean(resolvedPath?.provesProxyTraffic) && !isConflict && !isStale;
      if (mode === "gateway_mint") {
        hasGateway = true;
        hasProxyTraffic = true;
        if (provesFullProxy) hasObservedProxy = true;
      } else if (EXPLICIT_OR_PAC_MODES.has(mode)) {
        hasExplicitOrPac = true;
        hasProxyTraffic = true;
        if (provesFullProxy) hasObservedProxy = true;
      } else if (mode === "device_tunnel") {
        hasTunnel = true;
        hasProxyTraffic = true;
        if (provesFullProxy) hasObservedProxy = true;
      } else if (DIRECT_MODES.has(mode)) {
        hasDirect = true;
      } else if (mode === "dns_only") {
        hasDns = true;
      }
    }

    if (hasGateway) buckets.gateway.push(d.id);
    if (hasExplicitOrPac) buckets.explicit_or_pac.push(d.id);
    if (hasTunnel) buckets.device_tunnel.push(d.id);
    if (hasDirect) buckets.direct.push(d.id);
    if (hasDns) buckets.dns_related.push(d.id);
    if (hasDns && !hasProxyTraffic) buckets.dns_only.push(d.id);
    if (hasObservedProxy) buckets.observed_proxy.push(d.id);
    else if (hasProxyTraffic) buckets.configured_proxy.push(d.id);
    if (hasUnverified) buckets.unverified.push(d.id);
    if (!hasTrusted) buckets.no_trusted.push(d.id);
  }

  const confirmedRoles = {};
  const pendingRoles = {};
  for (const role of NETWORK_ROLES) {
    confirmedRoles[role] = [];
    pendingRoles[role] = [];
  }
  for (const d of devList) {
    for (const rr of Array.isArray(d.networkRoles) ? d.networkRoles : []) {
      if (!confirmedRoles[rr?.role]) continue;
      if (rr.confirmation === "confirmed" || rr.confirmation === "manual") {
        confirmedRoles[rr.role].push(d.id);
      } else {
        pendingRoles[rr.role].push(d.id);
      }
    }
  }

  return {
    purposeFilter: purpose || null,
    purposes,
    buckets,
    counts: {
      totalDevices: devList.length,
      totalRelations: activeRelations.length,
      uniqueDevicesWithRelations: uniqueWithRelations.size,
      gatewayCount: buckets.gateway.length,
      explicitOrPacCount: buckets.explicit_or_pac.length,
      deviceTunnelCount: buckets.device_tunnel.length,
      directCount: buckets.direct.length,
      dnsOnlyCount: buckets.dns_only.length,
      observedProxyTrafficCount: buckets.observed_proxy.length,
      configuredOnlyProxyTrafficCount: buckets.configured_proxy.length,
      unverifiedDeviceCount: buckets.unverified.length,
      noTrustedRecordCount: buckets.no_trusted.length,
      conflictDeviceCount: conflictIds.size,
      staleDeviceCount: staleIds.size,
    },
    roles: {
      confirmed: confirmedRoles,
      pending: pendingRoles,
    },
  };
}

const GENERIC_MANUAL_SOURCES = new Set([
  "",
  "手动登记",
  "手工登记",
  "手工录入",
  "手动录入",
  "人工登记",
  "manual",
  "unknown",
  "未知",
  "none",
  "n/a",
]);

const WIRED_RE = /有线|以太网|网线|ethernet|wired|\b(?:eth|enp|eno|ens|lan)\d*/i;
const WIFI_RE = /wi-?fi|无线|2\.4g|5g|6g|\b(?:wlan|wlo|wlp)\d*/i;
const IFACE_RE = /\b(?:eth|enp|eno|ens|en|wlan|wlo|wlp|wg|et|utun|br|bond)\d+[a-z0-9_.-]*\b/gi;

function isTraceableSource(source) {
  if (typeof source !== "string") return false;
  const norm = source.trim().toLowerCase();
  return norm.length >= 2 && !GENERIC_MANUAL_SOURCES.has(norm);
}

function defaultTtlForEvidence(evidence) {
  return evidence === "observed" ? 900 : 86400;
}

function extractMediumAndIfaces(text) {
  const raw = String(text || "");
  const hasWired = WIRED_RE.test(raw);
  const hasWifi = WIFI_RE.test(raw);
  const medium = hasWired && hasWifi ? "dual" : hasWifi ? "wifi" : hasWired ? "wired" : null;
  const ifaces = new Set();
  for (const m of raw.matchAll(IFACE_RE)) ifaces.add(m[0].toLowerCase());
  return { medium, ifaces };
}

function evaluateLinkFreshness(link, refNowMs) {
  const ev = link?.evidence || "unknown";
  const ts = link?.at ? Date.parse(link.at) : Number.NaN;
  if (Number.isNaN(ts)) return { freshness: "unknown", stale: false };
  const ageSec = (refNowMs - ts) / 1000;
  if (ageSec < -300) return { freshness: "anomaly", stale: false };
  if (ageSec > defaultTtlForEvidence(ev)) return { freshness: "stale", stale: true };
  return { freshness: "fresh", stale: false };
}

function peerAccessRole(peer) {
  const roles = Array.isArray(peer?.networkRoles) ? peer.networkRoles : [];
  const confirmed = new Set(roles.filter((r) => r?.confirmation === "confirmed" || r?.confirmation === "manual").map((r) => r.role));
  const allRoles = new Set(roles.map((r) => r?.role));
  const kind = String(peer?.kind || "");
  if (confirmed.has("ap")) return { accessRole: "ap", roleConfirmed: true };
  if (confirmed.has("switch")) return { accessRole: "switch", roleConfirmed: true };
  if (allRoles.has("ap") || kind === "无线接入点" || kind === "AP") return { accessRole: "ap", roleConfirmed: false };
  if (allRoles.has("switch") || kind === "交换机" || kind === "Switch") return { accessRole: "switch", roleConfirmed: false };
  return { accessRole: null, roleConfirmed: false };
}

function compareRank(a, b) {
  for (let i = 0; i < Math.min(a.length, b.length); i++) {
    if (a[i] !== b[i]) return a[i] - b[i];
  }
  return 0;
}

function findAccessPointFromLinks(deviceId, byId, links, refNowMs) {
  if (!Array.isArray(links) || links.length === 0) return null;
  const origin = byId.get(deviceId) || {};
  const originRoles = new Set((origin.networkRoles || []).map((r) => r?.role));
  const originKind = String(origin.kind || "");
  const originIsInfra = originRoles.has("main_router") || originRoles.has("switch") || originRoles.has("ap")
    || originKind === "路由器" || originKind === "交换机" || originKind === "无线接入点" || originKind === "AP";
  const { medium: devMedium, ifaces: devIfaces } = extractMediumAndIfaces(origin.connection);

  const byPeer = new Map();
  for (const link of links) {
    if (!link) continue;
    let peer = null;
    let direction = null;
    if (link.to === deviceId && byId.has(link.from)) {
      peer = byId.get(link.from);
      direction = "upstream";
    } else if (link.from === deviceId && byId.has(link.to)) {
      if (originIsInfra) continue;
      peer = byId.get(link.to);
      direction = "reverse";
    } else {
      continue;
    }

    const { accessRole, roleConfirmed } = peerAccessRole(peer);
    if (!accessRole) continue;

    const linkLabel = String(link.label || "");
    const { medium: rawLinkMedium, ifaces: linkIfaces } = extractMediumAndIfaces(`${linkLabel} ${link.interface || ""}`);
    const linkMedium = rawLinkMedium || (accessRole === "ap" ? "wifi" : "wired");

    let ifaceMatch = false;
    for (const i of devIfaces) {
      if (linkIfaces.has(i)) {
        ifaceMatch = true;
        break;
      }
    }
    let mediumMatch = "neutral";
    if (ifaceMatch || ((devMedium === "wired" || devMedium === "wifi") && linkMedium === devMedium)) {
      mediumMatch = "exact";
    } else if ((devMedium === "wired" || devMedium === "wifi") && (linkMedium === "wired" || linkMedium === "wifi") && linkMedium !== devMedium) {
      mediumMatch = "conflict";
    }

    const ev = link.evidence || "unknown";
    const { freshness, stale: linkStale } = evaluateLinkFreshness(link, refNowMs);
    const isFreshObserved = ev === "observed" && freshness === "fresh";
    const isFreshCfg = (ev === "configured" || ev === "manual") && !linkStale && freshness !== "anomaly";

    const dirRank = direction === "upstream" ? 2 : 1;
    const ifaceRank = ifaceMatch ? 2 : 1;
    const mediumRank = mediumMatch === "exact" ? 2 : mediumMatch === "conflict" ? 0 : 1;
    const freshRank = isFreshObserved ? 3 : isFreshCfg ? 2 : (!linkStale && freshness !== "anomaly" ? 1 : 0);
    const rank = [dirRank, ifaceRank, mediumRank, freshRank, roleConfirmed ? 1 : 0];

    const cand = {
      deviceId: peer.id,
      name: peer.name || peer.id,
      accessRole,
      roleConfirmed,
      evidence: ev,
      freshness,
      stale: linkStale,
      source: link.source || null,
      at: link.at || null,
      label: linkLabel,
      direction,
      medium: linkMedium,
      mediumMatch,
      interfaceMatch: ifaceMatch,
      isTrafficExit: false,
    };
    const prev = byPeer.get(peer.id);
    if (!prev || compareRank(rank, prev.rank) > 0) {
      byPeer.set(peer.id, { rank, cand });
    }
  }

  if (byPeer.size === 0) return null;
  let ranked = [...byPeer.values()];
  if (ranked.some((x) => x.cand.direction === "upstream")) {
    ranked = ranked.filter((x) => x.cand.direction === "upstream");
  }
  let bestCore = ranked[0].rank.slice(0, 4);
  for (const item of ranked) {
    const core = item.rank.slice(0, 4);
    if (compareRank(core, bestCore) > 0) bestCore = core;
  }
  const top = ranked.filter((x) => compareRank(x.rank.slice(0, 4), bestCore) === 0).map((x) => x.cand);
  if (top.length === 1) {
    return { ...top[0], ambiguous: false, candidates: [], ambiguityReason: null };
  }

  const topSorted = [...top].sort((a, b) => a.deviceId.localeCompare(b.deviceId));
  const rolesPresent = new Set(topSorted.map((c) => c.accessRole));
  const reason = rolesPresent.has("ap") && rolesPresent.has("switch")
    ? "同时存在同等可信的有线交换机与无线 AP 接入候选，缺少显式接入点或接口区分"
    : rolesPresent.size === 1 && rolesPresent.has("ap")
      ? "同时存在多个同等可信的无线 AP 候选，缺少显式接入点区分"
      : "同时存在多个同等可信的接入层候选，缺少显式接入点或接口区分";

  return {
    ambiguous: true,
    deviceId: null,
    name: `接入点待核实（${topSorted.length} 个候选）`,
    accessRole: "ambiguous",
    evidence: "unknown",
    freshness: "unknown",
    stale: false,
    source: null,
    at: null,
    label: "",
    direction: topSorted[0].direction,
    mediumMatch: "neutral",
    interfaceMatch: false,
    isTrafficExit: false,
    candidates: topSorted,
    ambiguityReason: reason,
  };
}

function evaluateObservationTrust(relation, refNowMs) {
  const mode = relation.mode || "unverified";
  const evidence = relation.evidence || "unknown";
  const confirmation = relation.confirmation || "unknown";
  const rawObs = relation.effectiveObservedState || relation.observedState || "unknown";
  const dangling = Boolean(relation.danglingReason);
  const ttl = typeof relation.ttlSeconds === "number" && relation.ttlSeconds > 0
    ? relation.ttlSeconds
    : defaultTtlForEvidence(evidence);

  let freshness = relation.freshness || "unknown";
  let stale = Boolean(relation.stale);
  const checkTs = (rawObs === "observed" || rawObs === "failed") && relation.observedAt ? relation.observedAt : relation.at;
  if (checkTs) {
    const parsed = Date.parse(checkTs);
    if (!Number.isNaN(parsed)) {
      const age = (refNowMs - parsed) / 1000;
      if (age < -300) {
        freshness = "anomaly";
        stale = false;
      } else if (age > ttl) {
        freshness = "stale";
        stale = true;
      } else {
        freshness = "fresh";
        stale = stale || false;
      }
    }
  }

  if (rawObs !== "observed") {
    if (stale && rawObs === "failed") {
      return { isTrustedObserved: false, freshness, stale: true, effObs: "unknown", downgradeReason: "stale_observation" };
    }
    return { isTrustedObserved: false, freshness, stale, effObs: rawObs, downgradeReason: stale ? "stale_observation" : null };
  }

  if (mode === "unverified") return { isTrustedObserved: false, freshness, stale, effObs: "unknown", downgradeReason: "unverified_mode" };
  if (dangling) return { isTrustedObserved: false, freshness, stale, effObs: "unknown", downgradeReason: "dangling_target" };
  if (evidence !== "observed") return { isTrustedObserved: false, freshness, stale, effObs: "unknown", downgradeReason: "non_observed_evidence" };
  if (confirmation === "pending" || confirmation === "unknown") return { isTrustedObserved: false, freshness, stale, effObs: "unknown", downgradeReason: "unconfirmed" };
  if (!isTraceableSource(relation.source)) return { isTrustedObserved: false, freshness, stale, effObs: "unknown", downgradeReason: "untraceable_source" };
  if (!relation.observedAt) return { isTrustedObserved: false, freshness, stale, effObs: "unknown", downgradeReason: "missing_observed_at" };
  const obsTs = Date.parse(relation.observedAt);
  if (Number.isNaN(obsTs)) return { isTrustedObserved: false, freshness, stale, effObs: "unknown", downgradeReason: "missing_observed_at" };
  const obsAge = (refNowMs - obsTs) / 1000;
  if (obsAge < -300) return { isTrustedObserved: false, freshness: "anomaly", stale: false, effObs: "unknown", downgradeReason: "future_observation_time" };
  if (obsAge > ttl || stale) return { isTrustedObserved: false, freshness: "stale", stale: true, effObs: "unknown", downgradeReason: "stale_observation" };
  return { isTrustedObserved: true, freshness: "fresh", stale: false, effObs: "observed", downgradeReason: null };
}

/**
 * 纯函数：在前端离线/演示无后端 path 时复原单条关系的证据路径（与后端 lan/network_relations.py 语义对齐）。
 * 后端若已返回 path 对象，优先直接使用后端结果。
 */
export function reconstructRelationPath(relation, devicesById = {}, links = [], { now = null, hasConflict = false } = {}) {
  const byId = devicesById instanceof Map ? devicesById : new Map(Object.entries(devicesById || {}));
  const refNowMs = now instanceof Date ? now.getTime() : (typeof now === "number" ? now : (typeof now === "string" ? Date.parse(now) : Date.now()));
  const origin = byId.get(relation.deviceId) || { id: relation.deviceId, name: relation.deviceId };
  const mode = relation.mode || "unverified";
  const evidence = relation.evidence || "unknown";
  const dangling = Boolean(relation.danglingReason);
  const { isTrustedObserved, freshness, stale, effObs, downgradeReason } = evaluateObservationTrust(relation, refNowMs);

  const flags = [];
  if (mode === "dns_only") flags.push("dns_only");
  if (mode === "unverified") flags.push("unverified");
  if (stale) flags.push("stale");
  if (downgradeReason && !["stale_observation", "unverified_mode", "dangling_target"].includes(downgradeReason)) {
    flags.push("evidence_downgraded", downgradeReason);
  }
  if (freshness === "anomaly") flags.push("time_anomaly");
  if (dangling) flags.push("conflict", "dangling_target");
  if (hasConflict && !flags.includes("conflict")) flags.push("conflict");
  if (effObs === "untested") flags.push("untested");
  if (PROXY_TRAFFIC_MODES.has(mode) && !isTrustedObserved) flags.push("configured_only_traffic");

  const edgeStyle = (ev, st, confirmed) => {
    if (!confirmed || st === "unknown" || st === "untested" || st === "stale" || st === "conflict" || st === "failed") {
      return (st === "unknown" || st === "untested" || st === "conflict") ? "dotted" : "dashed";
    }
    if (ev === "observed") return "solid";
    if (ev === "configured" || ev === "manual") return "dashed";
    return "dotted";
  };

  const hops = [
    {
      kind: "device",
      deviceId: relation.deviceId,
      label: origin.name || relation.deviceId,
      evidence,
      state: dangling || hasConflict ? "conflict" : stale ? "stale" : effObs === "observed" ? "ok" : "unknown",
      isTrafficExit: false,
      confirmed: relation.confirmation === "confirmed" || relation.confirmation === "manual",
    },
  ];
  const edges = [];

  // 可选接入点（优先显式 accessPointDeviceId，其次按方向/接口/介质/时效评估 links 候选，多候选冲突标待核实）
  let apInfo = null;
  let apCandidates = [];
  let apAmbiguityReason = null;
  const explicitApId = relation.accessPointDeviceId;
  if (explicitApId && byId.has(explicitApId)) {
    const dev = byId.get(explicitApId);
    const { accessRole } = peerAccessRole(dev);
    const matchedLink = (Array.isArray(links) ? links : []).find((l) => l && l.from === explicitApId && l.to === relation.deviceId)
      || (Array.isArray(links) ? links : []).find((l) => l && l.from === relation.deviceId && l.to === explicitApId)
      || null;
    let apEv;
    let apStale;
    let apLbl;
    if (matchedLink) {
      const mEv = matchedLink.evidence || "unknown";
      const { stale: mStale } = evaluateLinkFreshness(matchedLink, refNowMs);
      apEv = mEv === "observed" && !mStale ? "observed" : (evidence === "configured" || evidence === "manual" ? evidence : mEv);
      apStale = mEv === "observed" ? mStale : false;
      apLbl = matchedLink.label || "显式指定接入点";
    } else {
      apEv = isTrustedObserved ? "observed" : (evidence === "configured" || evidence === "manual" ? evidence : "unknown");
      apStale = stale;
      apLbl = "显式指定接入点";
    }
    apInfo = {
      ambiguous: false,
      deviceId: dev.id,
      name: dev.name || dev.id,
      accessRole: accessRole || "access_point",
      evidence: apEv,
      stale: apStale,
      label: apLbl,
      direction: "explicit",
      mediumMatch: "exact",
      isTrafficExit: false,
      candidates: [],
      ambiguityReason: null,
    };
  } else if (explicitApId) {
    apInfo = {
      ambiguous: false,
      deviceId: null,
      name: relation.accessPointLabel || `已删除接入点 (${explicitApId})`,
      accessRole: "missing",
      evidence: "unknown",
      stale: false,
      label: "接入点已缺失",
      direction: "explicit",
      mediumMatch: "neutral",
      isTrafficExit: false,
      candidates: [],
      ambiguityReason: null,
    };
  } else {
    apInfo = findAccessPointFromLinks(relation.deviceId, byId, links, refNowMs);
  }

  if (apInfo) {
    flags.push("ap_is_not_exit");
    if (apInfo.ambiguous) {
      flags.push("access_point_ambiguous");
      apCandidates = [...(apInfo.candidates || [])];
      apAmbiguityReason = apInfo.ambiguityReason || null;
      const candNames = apCandidates.map((c) => c.name).join(" / ");
      hops.push({
        kind: "access_point",
        deviceId: null,
        label: apInfo.name,
        detail: `接入层待核实（不等同流量出口） · 候选：${candNames} · ${apAmbiguityReason}`,
        evidence: "unknown",
        state: "unknown",
        isTrafficExit: false,
        confirmed: false,
        candidates: apCandidates,
        ambiguityReason: apAmbiguityReason,
      });
      edges.push({
        from: hops.length - 2,
        to: hops.length - 1,
        style: "dotted",
        evidence: "unknown",
        state: "unknown",
        label: "接入待核实",
        confirmed: false,
      });
    } else {
      const apLinkStale = Boolean(apInfo.stale);
      const apUnconfirmed = apInfo.direction === "reverse" || apInfo.mediumMatch === "conflict";
      if (apLinkStale) flags.push("access_point_stale");
      if (apUnconfirmed) flags.push("access_point_unconfirmed");
      const apIsStale = stale || apLinkStale;
      const apEv = apInfo.evidence;
      let apState;
      let apConfirmed;
      let apEdgeEv;
      let apEdgeStyle;
      let apEdgeLabel;
      if (!apInfo.deviceId || apUnconfirmed) {
        apState = "unknown";
        apConfirmed = false;
        apEdgeEv = "unknown";
        apEdgeStyle = "dotted";
        apEdgeLabel = apUnconfirmed ? "接入待核实" : "接入缺失";
      } else if (apIsStale) {
        apState = "stale";
        apConfirmed = false;
        apEdgeEv = apEv;
        apEdgeStyle = "dashed";
        apEdgeLabel = "接入（已过期）";
      } else if (apEv === "observed") {
        apState = "ok";
        apConfirmed = true;
        apEdgeEv = "observed";
        apEdgeStyle = "solid";
        apEdgeLabel = "接入";
      } else if (apEv === "configured" || apEv === "manual") {
        apState = "configured";
        apConfirmed = true;
        apEdgeEv = apEv;
        apEdgeStyle = "dashed";
        apEdgeLabel = "已配置接入";
      } else {
        apState = "unknown";
        apConfirmed = false;
        apEdgeEv = "unknown";
        apEdgeStyle = "dotted";
        apEdgeLabel = "接入";
      }
      const roleTag = apInfo.accessRole === "switch" ? "交换机接入层" : "接入层";
      const detailTail = (apInfo.label ? ` · ${apInfo.label}` : "") + (apUnconfirmed ? " · 方向或介质待核实" : "");
      hops.push({
        kind: "access_point",
        deviceId: apInfo.deviceId,
        label: apInfo.name,
        detail: `${roleTag}（不等同流量出口）${detailTail}`,
        evidence: apEdgeEv,
        state: apState,
        isTrafficExit: false,
        confirmed: apConfirmed,
      });
      edges.push({
        from: hops.length - 2,
        to: hops.length - 1,
        style: apEdgeStyle,
        evidence: apEdgeEv,
        state: apState,
        label: apEdgeLabel,
        confirmed: apConfirmed,
      });
    }
  }

  // 下一跳
  let hasObservedProxyHop = false;
  if (mode === "unverified") {
    hops.push({ kind: "unknown_next_hop", deviceId: null, label: "下一跳未核实", evidence: "unknown", state: "unknown", isTrafficExit: false, confirmed: false });
    edges.push({ from: hops.length - 2, to: hops.length - 1, style: "dotted", evidence: "unknown", state: "unknown", label: "未核实", confirmed: false });
  } else if (relation.nextHopDeviceId || relation.nextHopAddress || relation.proxyEndpoint || relation.nextHopLabel) {
    const nhDev = relation.nextHopDeviceId ? byId.get(relation.nextHopDeviceId) : null;
    const nhLabel = nhDev ? nhDev.name : relation.nextHopLabel || relation.proxyEndpoint || relation.nextHopAddress;
    const nhTargetMissing = Boolean(relation.nextHopDeviceId && !nhDev);
    const nhConfirmed = !dangling && !hasConflict && !nhTargetMissing && (relation.confirmation === "confirmed" || relation.confirmation === "manual");
    const nhState = dangling || hasConflict || nhTargetMissing ? "conflict" : effObs === "failed" ? "failed" : stale ? "stale" : isTrustedObserved ? "ok" : effObs;
    const edgeEv = isTrustedObserved ? "observed" : (evidence === "configured" || evidence === "manual" ? evidence : "unknown");
    const nhIsObservedProxy = PROXY_TRAFFIC_MODES.has(mode) && isTrustedObserved && !hasConflict && !dangling && !stale && !nhTargetMissing;
    hasObservedProxyHop = nhIsObservedProxy;
    const detail = mode === "dns_only"
      ? "仅 DNS，不代表业务流量走代理"
      : (dangling || hasConflict
        ? `${NETWORK_MODE_LABELS[mode] || mode} · 存在冲突，保留原始观测，生效结论待核实`
        : (mode === "gateway_mint" && !isTrustedObserved
          ? `${NETWORK_MODE_LABELS[mode] || mode} · 仅已配置下一跳，未证实全部流量已代理`
          : (NETWORK_MODE_LABELS[mode] || mode)));
    const hopKind = mode === "dns_only"
      ? "dns_resolver"
      : EXPLICIT_OR_PAC_MODES.has(mode)
        ? "proxy_entry"
        : mode === "device_tunnel"
          ? "tunnel_peer"
          : (mode === "gateway_mint" || mode === "router_direct")
            ? "gateway"
            : "peer";
    hops.push({
      kind: hopKind,
      deviceId: nhDev ? nhDev.id : null,
      label: nhLabel,
      detail,
      evidence: edgeEv,
      state: nhState,
      source: relation.source || null,
      at: relation.observedAt || relation.at || null,
      isTrafficExit: PROXY_TRAFFIC_MODES.has(mode) || mode === "router_direct",
      isProxyTraffic: PROXY_TRAFFIC_MODES.has(mode),
      isObservedProxy: nhIsObservedProxy,
      confirmed: nhConfirmed,
    });
    edges.push({
      from: hops.length - 2,
      to: hops.length - 1,
      style: edgeStyle(edgeEv, nhState, nhConfirmed),
      evidence: edgeEv,
      state: nhState,
      label: mode === "dns_only"
        ? "DNS 查询"
        : (dangling || hasConflict
          ? "冲突待核实"
          : (!isTrustedObserved && (edgeEv === "configured" || edgeEv === "manual")
            ? "已配置下一跳"
            : (NETWORK_MODE_LABELS[mode] || mode))),
      confirmed: nhConfirmed,
    });
  } else if (mode !== "lan_direct") {
    hops.push({ kind: "unknown_next_hop", deviceId: null, label: "下一跳未登记", evidence: "unknown", state: "unknown", isTrafficExit: false, confirmed: false });
    edges.push({ from: hops.length - 2, to: hops.length - 1, style: "dotted", evidence: "unknown", state: "unknown", label: "缺失", confirmed: false });
  }

  // 上游
  let upstreamConfirmed = false;
  if (relation.upstreamDeviceId || relation.upstreamLabel) {
    const upDev = relation.upstreamDeviceId ? byId.get(relation.upstreamDeviceId) : null;
    upstreamConfirmed = Boolean(upDev) && !stale && !dangling && !hasConflict && (relation.confirmation === "confirmed" || relation.confirmation === "manual");
    const upState = !upDev || dangling || hasConflict ? "conflict" : stale ? "stale" : isTrustedObserved ? "ok" : effObs;
    const upEv = upDev ? (isTrustedObserved ? "observed" : (evidence === "configured" || evidence === "manual" ? evidence : "unknown")) : "unknown";
    hops.push({
      kind: "upstream",
      deviceId: upDev ? upDev.id : null,
      label: upDev ? upDev.name : relation.upstreamLabel || `已缺失上游 (${relation.upstreamDeviceId})`,
      detail: upstreamConfirmed ? "上游出口" : "上游待核实",
      evidence: upEv,
      state: upState,
      isTrafficExit: Boolean(upDev),
      confirmed: upstreamConfirmed,
    });
    edges.push({
      from: hops.length - 2,
      to: hops.length - 1,
      style: edgeStyle(upEv, upState, upstreamConfirmed),
      evidence: upEv,
      state: upState,
      label: "上游",
      confirmed: upstreamConfirmed,
    });
  } else if (PROXY_TRAFFIC_MODES.has(mode)) {
    flags.push("upstream_unconfirmed");
  }

  const provesProxySegment = hasObservedProxyHop;
  const provesProxyTraffic = hasObservedProxyHop && upstreamConfirmed && !hasConflict && !dangling && !stale;
  if (provesProxySegment && !provesProxyTraffic && !flags.includes("partial_proxy_proof")) {
    flags.push("partial_proxy_proof");
  }

  // 目的
  const destLabel = relation.destination || (mode === "dns_only" ? "DNS 查询（不代表业务流量）" : mode === "lan_direct" ? "局域网目标" : "未指定目的");
  const destConfirmed = !flags.includes("upstream_unconfirmed") && mode !== "unverified" && isTrustedObserved && !stale && !dangling && !hasConflict;
  const destState = dangling || hasConflict
    ? "conflict"
    : mode === "unverified" || mode === "dns_only" || flags.includes("upstream_unconfirmed")
      ? "unknown"
      : effObs === "failed"
        ? "failed"
        : stale
          ? "stale"
          : destConfirmed
            ? "ok"
            : effObs === "untested"
              ? "untested"
              : "unknown";
  hops.push({
    kind: "destination",
    deviceId: null,
    label: destLabel,
    evidence: destConfirmed ? "observed" : (relation.configuredState === "configured" && mode !== "unverified" ? "configured" : "unknown"),
    state: destState,
    isTrafficExit: false,
    confirmed: destConfirmed,
  });
  edges.push({
    from: hops.length - 2,
    to: hops.length - 1,
    style: dangling || hasConflict || flags.includes("upstream_unconfirmed") || mode === "unverified"
      ? "dotted"
      : mode === "dns_only"
        ? (destState !== "unknown" ? "dashed" : "dotted")
        : edgeStyle(destConfirmed ? "observed" : "unknown", destState, destConfirmed),
    evidence: destConfirmed ? "observed" : "unknown",
    state: destState,
    label: dangling || hasConflict ? "冲突待核实" : flags.includes("upstream_unconfirmed") ? "上游未确认" : mode === "dns_only" ? "仅 DNS" : "目的",
    confirmed: destConfirmed,
  });

  const status = dangling || hasConflict
    ? "conflict"
    : effObs === "failed"
      ? "failed"
      : stale
        ? "stale"
        : freshness === "anomaly" || mode === "unverified"
          ? "unknown"
          : isTrustedObserved
            ? "observed"
            : relation.configuredState === "configured" && effObs === "untested"
              ? "untested"
              : relation.configuredState === "configured"
                ? "configured"
                : evidence === "manual"
                  ? "manual"
                  : "unknown";

  return {
    id: `nrpath-${relation.id}`,
    relationId: relation.id,
    deviceId: relation.deviceId,
    purpose: relation.purpose,
    targetCategory: relation.targetCategory || "default",
    mode,
    modeLabel: NETWORK_MODE_LABELS[mode] || mode,
    status,
    freshness,
    stale,
    downgradeReason,
    configuredState: relation.configuredState || "unknown",
    observedState: effObs,
    isTrustedObserved,
    provesProxySegment,
    provesProxyTraffic,
    configuredForProxy: PROXY_TRAFFIC_MODES.has(mode),
    upstreamConfirmed,
    source: relation.source || null,
    at: relation.at || null,
    observedAt: relation.observedAt || null,
    flags,
    accessPointCandidates: apCandidates,
    accessPointAmbiguityReason: apAmbiguityReason,
    hops,
    edges,
  };
}

export function renderNetworkPathChain(path, { onSelectDevice, highlightSegmentIndex = null, devicesById = null } = {}) {
  return renderPathChain(path, { onSelectDevice, highlightSegmentIndex, devicesById });
}

function renderPathChain(path, { onSelectDevice, highlightSegmentIndex = null, devicesById = null } = {}) {
  const wrap = h("div", { class: "nr-path-chain", role: "group", "aria-label": `路径 ${path.purpose || ""}` });
  const hops = Array.isArray(path.hops) ? path.hops : [];
  const edges = Array.isArray(path.edges) ? path.edges : [];
  const hasSeg = Number.isInteger(highlightSegmentIndex);

  for (let i = 0; i < hops.length; i++) {
    const hop = hops[i];
    const tone = hop.kind === "access_point" ? "ap" : hop.kind === "dns_resolver" ? "warn" : statusTone(hop.state);
    const isSegEnd = hasSeg && (i === highlightSegmentIndex || i === highlightSegmentIndex + 1);
    const hopCls = `nr-hop nr-hop-${tone}${isSegEnd ? " is-segment-endpoint" : ""}`;
    const hopHint = hop.state === "conflict"
      ? "存在冲突，生效结论待核实"
      : hop.isObservedProxy
        ? "本段已观测经代理"
        : "";
    const hopTitle = [hop.detail || hop.label, hopHint].filter(Boolean).join(" · ");
    const hopIconKey = resolveHopFlowIconKey(hop, path, devicesById);
    const hopNeedsAlertBadge = (hop.state === "conflict" || hop.state === "failed") && hopIconKey !== "alert";
    const hopDev = hop.deviceId && devicesById ? resolveDeviceFromMap(devicesById, hop.deviceId) : null;
    const hopIconEl = hopIconKey
      ? (hopDev && hopIconKey === resolveDeviceFlowIconKey(hopDev)
          ? createDeviceFlowIconImg(hopDev, "flow-icon-hop")
          : createFlowIconImg(hopIconKey, "flow-icon-hop"))
      : null;
    const hopContent = [
      hopIconEl,
      h("span", { class: "nr-hop-text" }, [
        h("span", { class: "nr-hop-label", text: hop.label }),
        hop.detail ? h("span", { class: "nr-hop-sub", text: hop.detail }) : null,
      ]),
      hopNeedsAlertBadge
        ? h("span", { class: "nr-status-icon is-alert nr-hop-alert", title: hop.state === "conflict" ? "存在冲突/待核实" : "观测失败" }, [createFlowIconImg("alert", "flow-icon-status")])
        : null,
    ];
    const chip = hop.deviceId && typeof onSelectDevice === "function"
      ? h("button", {
          type: "button",
          class: hopCls,
          title: hopTitle,
          onclick: () => onSelectDevice(hop.deviceId),
        }, hopContent)
      : h("span", { class: hopCls, title: hopTitle }, hopContent);
    wrap.append(chip);

    if (i < hops.length - 1) {
      const edge = edges.find((e) => e.from === i && e.to === i + 1) || { style: "dotted", label: "" };
      const dash = edge.style === "solid" ? null : edge.style === "dashed" ? "6 4" : "2 4";
      const colorClass = edge.style === "solid" ? "is-solid" : edge.style === "dashed" ? "is-dashed" : "is-dotted";
      const isEdgeHi = hasSeg && i === highlightSegmentIndex;
      const svg = document.createElementNS(SVG_NS, "svg");
      svg.setAttribute("class", `nr-edge-svg ${colorClass}`);
      svg.setAttribute("viewBox", "0 0 44 16");
      svg.setAttribute("width", "44");
      svg.setAttribute("height", "16");
      svg.setAttribute("aria-hidden", "true");
      const line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("x1", "1");
      line.setAttribute("y1", "8");
      line.setAttribute("x2", "36");
      line.setAttribute("y2", "8");
      line.setAttribute("stroke", "currentColor");
      line.setAttribute("stroke-width", edge.style === "solid" || isEdgeHi ? "2.4" : "1.8");
      if (dash) line.setAttribute("stroke-dasharray", dash);
      const head = document.createElementNS(SVG_NS, "path");
      head.setAttribute("d", "M 34 3.5 L 42 8 L 34 12.5 z");
      head.setAttribute("fill", "currentColor");
      svg.append(line, head);

      wrap.append(
        h("span", { class: `nr-edge ${colorClass}${isEdgeHi ? " is-highlighted" : ""}`, title: `${edge.label || ""}（${edge.style === "solid" ? "实线：已观测" : edge.style === "dashed" ? "虚线：配置/手工" : "点线：未确认/未核实"}）` }, [
          svg,
          edge.label ? h("span", { class: "nr-edge-label", text: edge.label }) : null,
        ]),
      );
    }
  }
  return wrap;
}

/**
 * 概览组件：展示主路由/代理节点/接入层角色、去重设备分类桶、用途切换、仅 DNS 防误判提示。
 */
export function createNetworkOverviewPanel({
  container,
  onSelectDevice = null,
  onSelectPath = null,
  onChangePurpose = null,
  onEditDeviceRelations = null,
} = {}) {
  const panelId = `nr-ov-${++overviewInstanceSeq}`;
  const tabpanelId = `${panelId}-tabpanel`;
  let state = {
    devices: [],
    links: [],
    networkPaths: [],
    networkSummary: null,
    purpose: null,
    activeBucket: null,
    bucketSelectedByUser: false,
    readOnly: true,
  };

  function captureFocusKey() {
    if (!container) return null;
    const active = document.activeElement;
    if (!active || !container.contains(active)) return null;
    const keyed = active.closest("[data-nr-focus-key]");
    return keyed ? keyed.getAttribute("data-nr-focus-key") : null;
  }

  function restoreFocus(root, focusKey, fallbackKey = null) {
    if (!root || !focusKey) return;
    const find = (key) => {
      if (!key) return null;
      return [...root.querySelectorAll("[data-nr-focus-key]")].find((el) => el.getAttribute("data-nr-focus-key") === key) || null;
    };
    const target = find(focusKey) || find(fallbackKey);
    if (target && typeof target.focus === "function") {
      try {
        target.focus({ preventScroll: true });
      } catch {
        target.focus();
      }
    }
  }

  function selectBucket(key, { explicit = true, focusKey = null } = {}) {
    if (!BUCKET_KEY_SET.has(key)) return;
    state.activeBucket = key;
    state.bucketSelectedByUser = Boolean(explicit);
    render({ restoreFocusKey: focusKey, preserveScroll: false });
  }

  function render({ restoreFocusKey = null, preserveScroll = false } = {}) {
    if (!container) return;
    const prevFocusKey = restoreFocusKey || captureFocusKey();
    const prevScrollTop = preserveScroll ? container.scrollTop : 0;
    clearNode(container);
    const root = h("section", { class: "nr-root nr-overview", "aria-label": "主路由与代理路径概览" });

    const devById = new Map((state.devices || []).map((d) => [d.id, d]));
    const { summary, byBucket, relStats, resolvedByDev } = computeBucketBreakdowns(
      state.devices,
      state.networkPaths,
      state.links,
      state.networkSummary,
      { purpose: state.purpose },
    );
    const allRecordedEmpty = RECORDED_BUCKET_ORDER.every((k) => (summary.buckets?.[k]?.length || 0) === 0);

    // 未由用户显式选择分类时，复用同次 computeBucketBreakdowns 结果挑选可读默认分类（避免重复计算）
    if (!state.bucketSelectedByUser || !BUCKET_KEY_SET.has(state.activeBucket)) {
      state.activeBucket = pickDefaultBucketFromBreakdown(summary, byBucket);
    }

    // 顶栏：去重统计 + 用途切换
    const purposeSelect = h("select", {
      class: "nr-select",
      "aria-label": "按用途筛选",
      "data-nr-focus-key": "purpose-select",
      onchange: (e) => {
        const nextPurpose = e.target.value || null;
        state.purpose = nextPurpose;
        if (typeof onChangePurpose === "function") onChangePurpose(nextPurpose);
        render({ restoreFocusKey: "purpose-select", preserveScroll: false });
      },
    }, [
      h("option", { value: "", text: "全部用途（设备去重）", selected: !state.purpose }),
      ...(summary.purposes || []).map((p) =>
        h("option", { value: p, text: p, selected: state.purpose === p }),
      ),
    ]);

    const hasHeaderIssue = summary.counts.conflictDeviceCount > 0 || summary.counts.staleDeviceCount > 0;
    const issueParts = [];
    if (summary.counts.conflictDeviceCount) issueParts.push(`冲突 ${summary.counts.conflictDeviceCount} 台`);
    if (summary.counts.staleDeviceCount) issueParts.push(`过期 ${summary.counts.staleDeviceCount} 台`);

    // 精确区分已观测 vs 仅配置/手工 vs 无可信记录
    const statePills = [];
    if (summary.counts.totalDevices > 0) {
      if (summary.counts.totalRelations > 0) {
        statePills.push(
          h("span", {
            class: `nr-state-pill ${relStats.observedTraffic > 0 ? "is-ok" : "is-muted"}`,
            text: `已观测路径 ${relStats.observedTraffic} 条`,
          }),
        );
        if (relStats.observedPartial > 0) {
          statePills.push(h("span", { class: "nr-state-pill is-warn", text: `仅本段观测 ${relStats.observedPartial} 条` }));
        }
        if (relStats.observedDns > 0) {
          statePills.push(h("span", { class: "nr-state-pill is-warn", text: `已观测 DNS ${relStats.observedDns} 条` }));
        }
        if (relStats.configured > 0) {
          statePills.push(h("span", { class: "nr-state-pill is-accent is-dashed", text: `仅配置/手工 ${relStats.configured} 条` }));
        }
        if (relStats.failed > 0) {
          statePills.push(h("span", { class: "nr-state-pill is-err", text: `失败 ${relStats.failed} 条` }));
        }
        if (relStats.unverified > 0) {
          statePills.push(h("span", { class: "nr-state-pill is-muted is-dashed", text: `未核实 ${relStats.unverified} 条` }));
        }
      } else {
        statePills.push(h("span", { class: "nr-state-pill is-muted is-dashed", text: "已登记路径 0 条" }));
      }
      if (summary.counts.noTrustedRecordCount > 0) {
        statePills.push(h("span", { class: "nr-state-pill is-muted", text: `无可信记录 ${summary.counts.noTrustedRecordCount} 台` }));
      }
    }

    root.append(
      h("header", { class: "nr-header" }, [
        h("div", { class: "nr-title-block" }, [
          h("h3", { class: "nr-title nr-title-with-icon" }, [
            createFlowIconImg("core-hub", "flow-icon-title"),
            h("span", { text: "路由与代理关系" }),
          ]),
          h("p", {
            class: "nr-subtitle",
            text: summary.counts.totalDevices === 0
              ? "暂无设备记录"
              : `共 ${summary.counts.totalDevices} 台设备 · 已登记关系 ${summary.counts.uniqueDevicesWithRelations} 台（去重） / ${summary.counts.totalRelations} 条路径`,
          }),
          statePills.length > 0 ? h("div", { class: "nr-state-strip", "aria-label": "记录状态汇总" }, statePills) : null,
          hasHeaderIssue
            ? h("div", { class: "nr-header-issue", role: "status" }, [
                createFlowIconImg("alert", "flow-icon-status"),
                h("span", { text: issueParts.join(" · ") }),
              ])
            : null,
        ]),
        h("div", { class: "nr-controls" }, [
          h("label", { class: "nr-control-label", text: "用途", for: `${panelId}-purpose` }),
          (() => {
            purposeSelect.id = `${panelId}-purpose`;
            return purposeSelect;
          })(),
        ]),
      ]),
    );

    // 角色摘要（独立于型号/名称）
    const roleChips = [];
    for (const role of ["main_router", "proxy_node", "switch", "ap", "dns_server", "overlay_node"]) {
      const ids = summary.roles?.confirmed?.[role] || [];
      const pendingIds = summary.roles?.pending?.[role] || [];
      const names = ids.map((id) => devById.get(id)?.name || id);
      roleChips.push(
        h("div", { class: "nr-role-chip" }, [
          createFlowIconImg(ROLE_FLOW_ICON[role] || "unknown", "flow-icon-role"),
          h("span", { class: "nr-role-name", text: NETWORK_ROLE_LABELS[role] || role }),
          ids.length
            ? h("span", { class: "nr-role-devs" }, names.map((nm, idx) =>
                typeof onSelectDevice === "function"
                  ? h("button", {
                      type: "button",
                      class: "nr-link-btn",
                      text: nm,
                      "data-nr-focus-key": `role-dev:${role}:${ids[idx]}`,
                      onclick: () => onSelectDevice(ids[idx]),
                    })
                  : h("span", { text: nm }),
              ))
            : h("span", { class: "nr-muted", text: "未确认登记" }),
          pendingIds.length
            ? h("span", { class: "nr-badge nr-badge-warn", text: `待核实 ${pendingIds.length}` })
            : null,
        ]),
      );
    }
    root.append(h("div", { class: "nr-role-strip" }, roleChips));

    // 分类桶卡片（完整 WAI-ARIA tablist + roving tabindex + 方向键/Home/End 切换）
    const bucketGrid = h("div", {
      class: "nr-bucket-grid",
      role: "tablist",
      "aria-label": "流量方式分类",
      onkeydown: (e) => {
        const idx = BUCKET_META.findIndex((b) => b.key === state.activeBucket);
        if (idx === -1) return;
        let nextIdx = -1;
        if (e.key === "ArrowRight" || e.key === "ArrowDown") nextIdx = (idx + 1) % BUCKET_META.length;
        else if (e.key === "ArrowLeft" || e.key === "ArrowUp") nextIdx = (idx - 1 + BUCKET_META.length) % BUCKET_META.length;
        else if (e.key === "Home") nextIdx = 0;
        else if (e.key === "End") nextIdx = BUCKET_META.length - 1;
        if (nextIdx === -1) return;
        e.preventDefault();
        const nextKey = BUCKET_META[nextIdx].key;
        selectBucket(nextKey, { explicit: true, focusKey: `bucket:${nextKey}` });
      },
    });
    for (const meta of BUCKET_META) {
      const ids = summary.buckets?.[meta.key] || [];
      const active = state.activeBucket === meta.key;
      const pill = formatBucketStatusPill(meta.key, byBucket[meta.key], {
        allRecordedEmpty,
        totalDevices: summary.counts.totalDevices,
      });
      bucketGrid.append(
        h("button", {
          type: "button",
          id: `${panelId}-tab-${meta.key}`,
          role: "tab",
          "aria-selected": active ? "true" : "false",
          "aria-controls": tabpanelId,
          tabindex: active ? "0" : "-1",
          "data-bucket-key": meta.key,
          "data-nr-focus-key": `bucket:${meta.key}`,
          class: `nr-bucket-card nr-tone-${meta.tone}${active ? " is-active" : ""}`,
          onclick: () => selectBucket(meta.key, { explicit: true, focusKey: `bucket:${meta.key}` }),
        }, [
          h("div", { class: "nr-bucket-top" }, [
            h("span", { class: "nr-bucket-label-wrap" }, [
              createFlowIconImg(BUCKET_FLOW_ICON[meta.key] || "unknown", "flow-icon-bucket"),
              h("span", { class: "nr-bucket-label", text: meta.label }),
            ]),
            h("span", { class: "nr-bucket-count", text: String(ids.length) }),
          ]),
          h("div", { class: "nr-bucket-desc", text: meta.desc }),
          pill
            ? h("div", { class: `nr-bucket-status is-${pill.tone}${pill.dashed ? " is-dashed" : ""}`, text: pill.text })
            : null,
        ]),
      );
    }
    root.append(bucketGrid);

    // 线型与状态图案图例（防误读）
    root.append(
      h("div", { class: "nr-legend" }, [
        h("span", { class: "nr-legend-item" }, [h("span", { class: "nr-line-sample is-solid" }), h("span", { text: "实线：已观测且已确认" })]),
        h("span", { class: "nr-legend-item" }, [h("span", { class: "nr-line-sample is-dashed" }), h("span", { text: "虚线：已配置/手工/仅 DNS" })]),
        h("span", { class: "nr-legend-item" }, [h("span", { class: "nr-line-sample is-dotted" }), h("span", { text: "点线：未核实/上游未确认/未知" })]),
        h("span", { class: "nr-legend-item" }, [createFlowIconImg("healthy-link", "flow-icon-legend"), h("span", { text: "已观测正常" })]),
        h("span", { class: "nr-legend-item" }, [createFlowIconImg("alert", "flow-icon-legend"), h("span", { text: "冲突/失败/过期" })]),
      ]),
    );

    // 选中分类的设备列表
    const selectedIds = summary.buckets?.[state.activeBucket] || [];
    const activeBucketMeta = BUCKET_META.find((b) => b.key === state.activeBucket);
    const activeInfo = byBucket[state.activeBucket];
    const activeObsCount = (activeInfo?.fullObserved || 0) + (activeInfo?.partialObserved || 0);
    const activeConfiguredOnly = state.activeBucket !== "no_trusted"
      && selectedIds.length > 0
      && activeObsCount === 0
      && (activeInfo?.issue || 0) === 0
      && (activeInfo?.configuredOnly || 0) > 0;

    // 少量真实资料或全无可信记录时的温和引导说明
    let autoNote = null;
    if (allRecordedEmpty && summary.counts.totalDevices > 0 && state.activeBucket === "no_trusted") {
      autoNote = h("div", { class: "nr-auto-note is-warn", role: "status" }, [
        h("span", {
          text: state.purpose
            ? `当前用途「${state.purpose}」下尚无可信的路由或代理记录，已引导查看「无可信记录」（${selectedIds.length} 台）。`
            : `当前尚无可信的路由或代理路径记录，已引导查看「无可信记录」（${selectedIds.length} 台）。系统不会凭设备名、网关或链路推测代理状态。`,
        }),
      ]);
    } else if (!state.bucketSelectedByUser && activeConfiguredOnly) {
      autoNote = h("div", { class: "nr-auto-note", role: "status" }, [
        h("span", {
          text: state.activeBucket === "dns_only"
            ? "已自动显示当前有记录的分类（仅 DNS）：以下为已配置记录，尚未经过实时观测，也不代表业务流量走代理。"
            : "已自动显示当前有记录的分类；以下路径均为已配置/手工记录，尚未经过实时观测。",
        }),
      ]);
    }

    const listWrap = h("div", {
      class: "nr-device-list",
      id: tabpanelId,
      role: "tabpanel",
      "aria-labelledby": `${panelId}-tab-${state.activeBucket}`,
      tabindex: "-1",
    });

    const noTrustedCount = summary.buckets?.no_trusted?.length || 0;
    const listHeadMeta = [];
    if (activeConfiguredOnly) {
      listHeadMeta.push(h("span", { class: "nr-badge nr-badge-accent nr-badge-dashed", text: "仅配置 · 未实测" }));
    } else if (state.activeBucket === "dns_only" && selectedIds.length > 0) {
      listHeadMeta.push(h("span", { class: "nr-badge nr-badge-warn", text: "仅 DNS ≠ 走代理" }));
    }
    if (state.activeBucket !== "no_trusted" && noTrustedCount > 0) {
      listHeadMeta.push(
        h("button", {
          type: "button",
          class: "nr-link-btn nr-list-head-jump",
          text: `另有 ${noTrustedCount} 台无可信记录 →`,
          "data-nr-focus-key": "jump:no_trusted",
          onclick: () => selectBucket("no_trusted", { explicit: true, focusKey: "bucket:no_trusted" }),
        }),
      );
    }

    listWrap.append(
      h("div", { class: "nr-list-head-row" }, [
        h("div", { class: "nr-list-head" }, [
          createFlowIconImg("client-cluster", "flow-icon-section"),
          h("span", { class: "nr-list-head-title", text: `${activeBucketMeta?.label || "当前分类"}（${selectedIds.length} 台）` }),
        ]),
        listHeadMeta.length > 0 ? h("div", { class: "nr-list-head-meta" }, listHeadMeta) : null,
      ]),
    );
    if (autoNote) listWrap.append(autoNote);

    if (selectedIds.length === 0) {
      const emptyWrap = h("div", { class: "nr-empty" });
      if (summary.counts.totalDevices === 0) {
        emptyWrap.append(h("div", { text: "当前尚未登记任何设备。接入发现或手动添加设备后，可在此查看与维护主路由与代理关系。" }));
      } else if (state.activeBucket === "no_trusted") {
        emptyWrap.append(h("div", { text: state.purpose ? `当前用途「${state.purpose}」下没有无可信记录的设备。` : "当前所有设备均已登记可信的路由或代理关系。" }));
      } else {
        emptyWrap.append(h("div", { text: `当前分类（${activeBucketMeta?.label || ""}）与用途下暂无设备记录。` }));
      }
      const fallbackKey = chooseFallbackBucket(summary, state.activeBucket, byBucket);
      if (fallbackKey) {
        const fbMeta = BUCKET_META.find((b) => b.key === fallbackKey);
        const fbCount = summary.buckets?.[fallbackKey]?.length || 0;
        const fbLabel = fallbackKey === "no_trusted"
          ? `查看无可信记录（${fbCount} 台）`
          : `查看有记录分类：${fbMeta?.label || fallbackKey}（${fbCount} 台）`;
        emptyWrap.append(
          h("div", { class: "nr-empty-actions" }, [
            h("button", {
              type: "button",
              class: "nr-btn nr-btn-xs",
              text: fbLabel,
              "data-nr-focus-key": `jump:${fallbackKey}`,
              onclick: () => selectBucket(fallbackKey, { explicit: true, focusKey: `bucket:${fallbackKey}` }),
            }),
          ]),
        );
      }
      listWrap.append(emptyWrap);
    } else {
      for (const did of selectedIds) {
        const dev = devById.get(did);
        if (!dev) continue;
        const entries = resolvedByDev.get(did) || [];
        let devHasAlert = false;
        let devAllStrictlyHealthy = entries.length > 0;
        const modeBadges = entries.map(({ rel: r, evState, strictlyHealthy }) => {
          if (evState.isIssue) devHasAlert = true;
          if (!strictlyHealthy) devAllStrictlyHealthy = false;
          return h("span", {
            class: `nr-badge nr-badge-${evState.tone}${evState.dashed ? " nr-badge-dashed" : ""}`,
            text: `${r.purpose} · ${NETWORK_MODE_LABELS[r.mode] || r.mode}（${evState.suffix}）`,
          });
        });
        const card = h("article", { class: `nr-device-card${devHasAlert ? " has-alert" : ""}` }, [
          h("div", { class: "nr-device-card-head" }, [
            h("div", { class: "nr-device-ident" }, [
              createDeviceFlowIconImg(dev, "flow-icon-device"),
              typeof onSelectDevice === "function"
                ? h("button", {
                    type: "button",
                    class: "nr-device-name-btn",
                    text: dev.name || did,
                    "data-nr-focus-key": `device:${did}`,
                    onclick: () => onSelectDevice(did),
                  })
                : h("span", { class: "nr-device-name", text: dev.name || did }),
              dev.addresses?.length ? h("span", { class: "nr-mono nr-muted", text: dev.addresses[0] }) : null,
              devHasAlert
                ? h("span", { class: "nr-status-icon is-alert", title: "该设备存在冲突、失败或过期记录" }, [createFlowIconImg("alert", "flow-icon-status")])
                : devAllStrictlyHealthy
                  ? h("span", { class: "nr-status-icon is-ok", title: "当前用途下全部关系已观测且已确认正常" }, [createFlowIconImg("healthy-link", "flow-icon-status")])
                  : null,
            ]),
            h("div", { class: "nr-device-actions" }, [
              typeof onEditDeviceRelations === "function"
                ? h("button", {
                    type: "button",
                    class: "nr-btn nr-btn-ghost",
                    text: state.readOnly ? "查看关系" : "管理关系",
                    "data-nr-focus-key": `edit:${did}`,
                    onclick: () => onEditDeviceRelations(did),
                  })
                : null,
            ]),
          ]),
          modeBadges.length
            ? h("div", { class: "nr-badge-row" }, modeBadges)
            : h("div", {
                class: "nr-muted nr-small",
                text: state.purpose
                  ? `当前用途「${state.purpose}」下无已确认关系`
                  : "尚未登记路由或代理关系（不凭设备名、网关或链路推测）",
              }),
        ]);

        // 仅展示该设备在当前用途下的路径追踪入口
        if (entries.length > 0 && typeof onSelectPath === "function") {
          const pathRow = h("div", { class: "nr-trace-row" }, entries.map(({ rel: r, path: p }) =>
            h("button", {
              type: "button",
              class: "nr-btn nr-btn-xs",
              text: `追路径：${r.purpose}`,
              "data-nr-focus-key": `trace:${r.id}`,
              onclick: () => onSelectPath(p, r, dev),
            }),
          ));
          card.append(pathRow);
        }
        listWrap.append(card);
      }
    }
    root.append(listWrap);
    container.append(root);
    if (preserveScroll && prevScrollTop > 0) {
      container.scrollTop = prevScrollTop;
    }
    if (prevFocusKey) {
      restoreFocus(root, prevFocusKey, `bucket:${state.activeBucket}`);
    }
  }

  return {
    update(next = {}) {
      const hasExplicitBucket = Object.prototype.hasOwnProperty.call(next, "activeBucket");
      state = { ...state, ...next };
      if (hasExplicitBucket) {
        if (next.activeBucket && BUCKET_KEY_SET.has(next.activeBucket)) {
          state.activeBucket = next.activeBucket;
          state.bucketSelectedByUser = true;
        } else if (next.activeBucket === null) {
          state.activeBucket = null;
          state.bucketSelectedByUser = false;
        }
      }
      render({ preserveScroll: true });
    },
    getState() {
      return { ...state };
    },
    destroy() {
      if (container) clearNode(container);
    },
  };
}

/**
 * 单设备网络职责与代理/网关关系面板组件（回调驱动、防竞态）。
 */
export function createDeviceNetworkRelationsPanel({
  container,
  onSaveRoles = null,
  onCreateRelation = null,
  onUpdateRelation = null,
  onDeleteRelation = null,
  onTracePath = null,
  onSelectDevice = null,
  onAuthRequired = null,
} = {}) {
  let state = {
    device: null,
    devices: [],
    links: [],
    paths: [],
    conflicts: [],
    suggestedRoles: [],
    readOnly: true,
    busy: false,
    error: null,
    notice: null,
    editingRelationId: null,
    tracedRelationId: null,
  };
  let requestSeq = 0;

  async function runAction(fn, deviceIdAtStart) {
    if (state.busy || state.readOnly) return;
    const mySeq = ++requestSeq;
    state.busy = true;
    state.error = null;
    state.notice = null;
    render();
    try {
      await fn();
      if (mySeq !== requestSeq || state.device?.id !== deviceIdAtStart) return;
    } catch (err) {
      if (mySeq !== requestSeq || state.device?.id !== deviceIdAtStart) return;
      if (err && err.status === 401 && typeof onAuthRequired === "function") {
        onAuthRequired({ code: err.code || "unauthorized", message: err.message });
      }
      state.error = err?.message || "操作失败";
    } finally {
      if (mySeq === requestSeq && state.device?.id === deviceIdAtStart) {
        state.busy = false;
        render();
      }
    }
  }

  function render() {
    if (!container) return;
    clearNode(container);
    const dev = state.device;
    if (!dev) {
      container.append(h("div", { class: "nr-empty", text: "请选择一台设备查看其网络职责与代理路径。" }));
      return;
    }
    const devById = new Map((state.devices || [dev]).map((d) => [d.id, d]));
    if (!devById.has(dev.id)) devById.set(dev.id, dev);
    const roles = Array.isArray(dev.networkRoles) ? dev.networkRoles : [];
    const roleMap = new Map(roles.map((r) => [r.role, r]));
    const relations = Array.isArray(dev.networkRelations) ? dev.networkRelations : [];
    const otherDevices = (state.devices || []).filter((d) => d && d.id && d.id !== dev.id);

    const root = h("section", { class: "nr-root nr-device-panel", "aria-label": `${dev.name} 的路由与代理关系` });

    if (state.error) {
      root.append(
        h("div", { class: "nr-alert nr-alert-err nr-alert-with-icon", role: "alert" }, [
          createFlowIconImg("alert", "flow-icon-banner"),
          h("span", { text: state.error }),
        ]),
      );
    }
    if (state.notice) {
      root.append(h("div", { class: "nr-alert nr-alert-ok", role: "status", text: state.notice }));
    }

    // 1. 网络职责区（多选，不自动将名字含 mint 当已确认）
    const roleDraft = new Set(roles.map((r) => r.role));
    const roleBox = h("div", { class: "nr-section" }, [
      h("div", { class: "nr-section-head" }, [
        h("h4", { class: "nr-section-title", text: "网络职责（与设备型号/名称独立）" }),
        h("span", { class: "nr-badge nr-badge-muted", text: `revision ${dev.revision ?? 1}` }),
      ]),
    ]);
    const roleGrid = h("div", { class: "nr-role-checkboxes" });
    for (const role of NETWORK_ROLES) {
      const existing = roleMap.get(role);
      const cb = h("input", {
        type: "checkbox",
        checked: roleDraft.has(role),
        disabled: state.readOnly || state.busy,
        onchange: (e) => {
          if (e.target.checked) roleDraft.add(role);
          else roleDraft.delete(role);
        },
      });
      roleGrid.append(
        h("label", { class: "nr-role-option" }, [
          cb,
          createFlowIconImg(ROLE_FLOW_ICON[role] || "unknown", "flow-icon-role"),
          h("span", { text: NETWORK_ROLE_LABELS[role] || role }),
          existing
            ? h("span", {
                class: `nr-badge nr-badge-${existing.confirmation === "confirmed" ? "ok" : existing.confirmation === "manual" ? "accent" : "warn"}`,
                text: existing.confirmation === "confirmed" ? "已确认" : existing.confirmation === "manual" ? "手工" : "待核实",
              })
            : null,
        ]),
      );
    }
    roleBox.append(roleGrid);

    if (Array.isArray(state.suggestedRoles) && state.suggestedRoles.length > 0) {
      roleBox.append(
        h("div", { class: "nr-hint" }, state.suggestedRoles.map((s) =>
          h("div", { text: `提示（未自动确认）：${s.label} — ${s.reason}` }),
        )),
      );
    }

    if (!state.readOnly && typeof onSaveRoles === "function") {
      roleBox.append(
        h("div", { class: "nr-form-actions" }, [
          h("button", {
            type: "button",
            class: "nr-btn nr-btn-primary",
            disabled: state.busy,
            text: state.busy ? "保存中…" : "保存职责",
            onclick: () => runAction(async () => {
              const payload = {
                revision: dev.revision,
                roles: [...roleDraft].map((role) => {
                  const prev = roleMap.get(role);
                  return prev
                    ? { role, confirmation: prev.confirmation, evidence: prev.evidence, source: prev.source, at: prev.at, note: prev.note }
                    : { role, confirmation: "manual", evidence: "manual", source: "手动登记", at: null, note: null };
                }),
              };
              await onSaveRoles(dev.id, payload);
              state.notice = "已保存网络职责";
            }, dev.id),
          }),
        ]),
      );
    }
    root.append(roleBox);

    const effectiveConflicts = Array.isArray(state.conflicts) && state.conflicts.length > 0
      ? state.conflicts
      : detectDeviceRelationConflicts(dev, relations, devById);

    // 2. 冲突提示
    if (effectiveConflicts.length > 0) {
      root.append(
        h("div", { class: "nr-alert nr-alert-warn nr-alert-with-icon" }, [
          createFlowIconImg("alert", "flow-icon-banner"),
          h("div", { class: "nr-alert-body" }, [
            h("strong", { text: `检测到 ${effectiveConflicts.length} 项关系冲突：` }),
            ...effectiveConflicts.map((c) => h("div", { text: `• ${c.message || c.type}` })),
          ]),
        ]),
      );
    }

    // 3. 路由与代理关系列表
    const relSection = h("div", { class: "nr-section" }, [
      h("div", { class: "nr-section-head" }, [
        h("h4", { class: "nr-section-title", text: `转发与代理关系（${relations.length} 条）` }),
        h("span", { class: "nr-muted nr-small", text: "仅 DNS 不会推断为走代理；AP 接入不等同流量出口" }),
      ]),
    ]);

    if (relations.length === 0) {
      relSection.append(h("div", { class: "nr-empty", text: "暂无已登记的路由或代理关系（当前归入“无可信记录”）。" }));
    } else {
      const devConflictIds = detectRelationConflictIds(relations, { device: dev, devicesById: devById });
      for (const rel of relations) {
        const hasConflict = relationMatchesConflict(rel, effectiveConflicts) || Boolean(rel.danglingReason) || devConflictIds.has(rel.id);
        const path = (state.paths || []).find((p) => p.relationId === rel.id)
          || reconstructRelationPath(rel, devById, state.links, { hasConflict });
        const relStale = Boolean(rel.stale || path.stale);
        const evState = describeRelationEvidenceState(rel, path, hasConflict);
        const effObs = path.observedState || rel.effectiveObservedState || rel.observedState || "unknown";
        const relAlert = isRelationAlert(rel, path, hasConflict);
        const relHealthy = isRelationStrictlyHealthy(rel, path, hasConflict);
        const card = h("article", { class: `nr-rel-card${hasConflict ? " is-conflict" : ""}` });
        const head = h("div", { class: "nr-rel-head" }, [
          h("div", { class: "nr-rel-title-row" }, [
            createFlowIconImg(resolveRelationFlowIconKey(rel), "flow-icon-rel"),
            h("strong", { text: rel.purpose }),
            relAlert
              ? h("span", { class: "nr-status-icon is-alert", title: hasConflict ? "存在冲突/待核实" : relStale ? "记录已过期" : "观测失败" }, [createFlowIconImg("alert", "flow-icon-status")])
              : relHealthy
                ? h("span", { class: "nr-status-icon is-ok", title: PROXY_TRAFFIC_MODES.has(rel.mode) ? "已观测且全路径证实经代理" : "已观测且已确认正常" }, [createFlowIconImg("healthy-link", "flow-icon-status")])
                : null,
            h("span", { class: "nr-badge nr-badge-accent", text: NETWORK_MODE_LABELS[rel.mode] || rel.mode }),
            h("span", { class: "nr-badge nr-badge-muted", text: TARGET_CATEGORY_LABELS[rel.targetCategory] || rel.targetCategory }),
            rel.mode === "dns_only" ? h("span", { class: "nr-badge nr-badge-warn", text: "仅 DNS ≠ 走代理" }) : null,
            hasConflict ? h("span", { class: "nr-badge nr-badge-err", text: "冲突/待核实" }) : null,
            !hasConflict && path.provesProxyTraffic ? h("span", { class: "nr-badge nr-badge-ok", text: "已证实经代理" }) : null,
            !hasConflict && path.provesProxySegment && !path.provesProxyTraffic ? h("span", { class: "nr-badge nr-badge-warn", text: "本段经代理 · 全路径部分可证" }) : null,
            !hasConflict && !relStale && evState.isConfiguredOnly ? h("span", { class: `nr-badge nr-badge-${evState.tone} nr-badge-dashed`, text: evState.suffix }) : null,
            !hasConflict && !relStale && !evState.isConfiguredOnly && rel.mode === "unverified" ? h("span", { class: "nr-badge nr-badge-muted nr-badge-dashed", text: "未核实" }) : null,
            relStale ? h("span", { class: "nr-badge nr-badge-warn", text: "已过期" }) : null,
            path.flags?.includes("upstream_unconfirmed") ? h("span", { class: "nr-badge nr-badge-warn", text: "上游未确认" }) : null,
            path.flags?.includes("access_point_ambiguous") ? h("span", { class: "nr-badge nr-badge-warn", text: "接入待核实" }) : null,
          ]),
          h("div", { class: "nr-rel-actions" }, [
            h("button", {
              type: "button",
              class: "nr-btn nr-btn-xs",
              text: state.tracedRelationId === rel.id ? "收起路径" : "追路径",
              onclick: () => {
                state.tracedRelationId = state.tracedRelationId === rel.id ? null : rel.id;
                if (typeof onTracePath === "function") onTracePath(path, rel, dev);
                render();
              },
            }),
            !state.readOnly && typeof onUpdateRelation === "function"
              ? h("button", {
                  type: "button",
                  class: "nr-btn nr-btn-xs",
                  disabled: state.busy,
                  text: "编辑",
                  onclick: () => {
                    state.editingRelationId = state.editingRelationId === rel.id ? null : rel.id;
                    render();
                  },
                })
              : null,
            !state.readOnly && typeof onDeleteRelation === "function"
              ? h("button", {
                  type: "button",
                  class: "nr-btn nr-btn-xs nr-btn-danger",
                  disabled: state.busy,
                  text: "删除",
                  onclick: () => runAction(async () => {
                    await onDeleteRelation(rel.id, dev.revision, dev.id);
                    state.notice = `已删除关系「${rel.purpose}」`;
                  }, dev.id),
                })
              : null,
          ]),
        ]);
        card.append(head);

        // 配置 / 观测 / 来源 / 时间分离展示（冲突时保留原始观测来源与时间，生效结论标待核实）
        const obsText = hasConflict
          ? `观测状态：冲突待核实（原始观测：${STATUS_LABELS[effObs] || effObs}）`
          : `观测状态：${STATUS_LABELS[effObs] || effObs}`;
        card.append(
          h("div", { class: "nr-rel-meta" }, [
            h("span", { text: `配置状态：${rel.configuredState === "configured" ? "已配置" : rel.configuredState === "not_configured" ? "未配置" : "未知"}` }),
            h("span", { text: obsText }),
            h("span", { text: `证据：${STATUS_LABELS[rel.evidence] || rel.evidence}` }),
            h("span", { text: `来源：${rel.source || "未注明"}` }),
            h("span", { text: `时间：${formatShortTime(rel.observedAt || rel.at)}` }),
          ]),
        );
        if (rel.note) {
          card.append(h("div", { class: "nr-muted nr-small", text: `备注：${rel.note}` }));
        }
        if (state.tracedRelationId === rel.id) {
          card.append(renderPathChain(path, { onSelectDevice, devicesById: devById }));
        }
        if (!state.readOnly && state.editingRelationId === rel.id && typeof onUpdateRelation === "function") {
          card.append(renderRelationForm({
            initial: rel,
            otherDevices,
            busy: state.busy,
            submitLabel: "更新关系",
            onCancel: () => {
              state.editingRelationId = null;
              render();
            },
            onSubmit: (formValues) => runAction(async () => {
              await onUpdateRelation(rel.id, { revision: dev.revision, deviceId: dev.id, ...formValues });
              state.editingRelationId = null;
              state.notice = `已更新关系「${formValues.purpose}」`;
            }, dev.id),
          }));
        }
        relSection.append(card);
      }
    }

    // 4. 新增关系表单
    if (!state.readOnly && typeof onCreateRelation === "function") {
      const formWrap = h("details", { class: "nr-add-details" }, [
        h("summary", { class: "nr-add-summary", text: "+ 新增路由 / 代理关系" }),
        renderRelationForm({
          initial: null,
          otherDevices,
          busy: state.busy,
          submitLabel: "新增关系",
          onSubmit: (formValues) => runAction(async () => {
            await onCreateRelation(dev.id, { revision: dev.revision, ...formValues });
            state.notice = `已新增关系「${formValues.purpose}」`;
          }, dev.id),
        }),
      ]);
      relSection.append(formWrap);
    }

    root.append(relSection);
    container.append(root);
  }

  return {
    update(next = {}) {
      const prevId = state.device?.id;
      state = { ...state, ...next };
      if (state.device?.id !== prevId) {
        state.editingRelationId = null;
        state.tracedRelationId = null;
        state.error = null;
        state.notice = null;
      }
      render();
    },
    hasPendingInput() {
      if (state.busy || state.editingRelationId) return true;
      if (!container) return false;
      const addDetails = container.querySelector("details.nr-add-details");
      if (addDetails && addDetails.open) return true;
      const active = document.activeElement;
      if (active && container.contains(active) && ["INPUT", "SELECT", "TEXTAREA"].includes(active.tagName)) {
        return true;
      }
      return false;
    },
    getState() {
      return { ...state };
    },
    destroy() {
      requestSeq += 1;
      if (container) clearNode(container);
    },
  };
}

function renderRelationForm({ initial, otherDevices, busy, submitLabel, onSubmit, onCancel = null }) {
  const purposeInput = h("input", { class: "nr-input", type: "text", required: true, placeholder: "例如：默认外网 / 浏览器 HTTPS / DNS 解析", value: initial?.purpose || "" });
  const catSelect = h("select", { class: "nr-select" },
    TARGET_CATEGORIES.map((c) => h("option", { value: c, text: TARGET_CATEGORY_LABELS[c] || c, selected: (initial?.targetCategory || "default") === c })),
  );
  const modeSelect = h("select", { class: "nr-select" },
    NETWORK_MODES.map((m) => h("option", { value: m, text: NETWORK_MODE_LABELS[m] || m, selected: (initial?.mode || "unverified") === m })),
  );
  const deviceOptions = (selectedId, emptyText) => [
    h("option", { value: "", text: emptyText, selected: !selectedId }),
    ...otherDevices.map((d) => h("option", { value: d.id, text: `${d.name} (${d.id})`, selected: selectedId === d.id })),
  ];
  const nextHopSelect = h("select", { class: "nr-select" }, deviceOptions(initial?.nextHopDeviceId, "未指定下一跳节点"));
  const upstreamSelect = h("select", { class: "nr-select" }, deviceOptions(initial?.upstreamDeviceId, "上游未确认（不画实线）"));
  const proxyEpInput = h("input", { class: "nr-input", type: "text", placeholder: "如代理端口或 PAC URL", value: initial?.proxyEndpoint || "" });
  const destInput = h("input", { class: "nr-input", type: "text", placeholder: "如 www.example.org / 局域网", value: initial?.destination || "" });
  const cfgSelect = h("select", { class: "nr-select" },
    CONFIGURED_STATES.map((s) => h("option", { value: s, text: s === "configured" ? "已配置" : s === "not_configured" ? "未配置" : "未知", selected: (initial?.configuredState || "configured") === s })),
  );
  const obsSelect = h("select", { class: "nr-select" },
    OBSERVED_STATES.map((s) => h("option", { value: s, text: STATUS_LABELS[s] || s, selected: (initial?.observedState || "untested") === s })),
  );
  const evSelect = h("select", { class: "nr-select" },
    EVIDENCE_STATES.map((s) => h("option", { value: s, text: STATUS_LABELS[s] || s, selected: (initial?.evidence || "manual") === s })),
  );
  const sourceInput = h("input", { class: "nr-input", type: "text", placeholder: "证据来源", value: initial?.source || "手动登记" });
  const noteInput = h("input", { class: "nr-input", type: "text", placeholder: "备注（可选）", value: initial?.note || "" });

  const form = h("form", {
    class: "nr-form",
    onsubmit: (e) => {
      e.preventDefault();
      const purpose = purposeInput.value.trim();
      if (!purpose) return;
      onSubmit({
        purpose,
        targetCategory: catSelect.value,
        mode: modeSelect.value,
        nextHopDeviceId: nextHopSelect.value || null,
        upstreamDeviceId: upstreamSelect.value || null,
        proxyEndpoint: proxyEpInput.value.trim() || null,
        destination: destInput.value.trim() || null,
        configuredState: cfgSelect.value,
        observedState: obsSelect.value,
        evidence: evSelect.value,
        confirmation: evSelect.value === "observed" ? "confirmed" : modeSelect.value === "unverified" ? "unknown" : "manual",
        source: sourceInput.value.trim() || "手动登记",
        note: noteInput.value.trim() || null,
      });
    },
  }, [
    h("div", { class: "nr-form-grid" }, [
      h("label", { class: "nr-field" }, [h("span", { text: "用途 *" }), purposeInput]),
      h("label", { class: "nr-field" }, [h("span", { text: "目标类别" }), catSelect]),
      h("label", { class: "nr-field" }, [h("span", { text: "方式 / 模式" }), modeSelect]),
      h("label", { class: "nr-field" }, [h("span", { text: "下一跳设备" }), nextHopSelect]),
      h("label", { class: "nr-field" }, [h("span", { text: "上游出口（主路由/旁路由）" }), upstreamSelect]),
      h("label", { class: "nr-field" }, [h("span", { text: "代理入口 / PAC" }), proxyEpInput]),
      h("label", { class: "nr-field" }, [h("span", { text: "目的" }), destInput]),
      h("label", { class: "nr-field" }, [h("span", { text: "配置状态" }), cfgSelect]),
      h("label", { class: "nr-field" }, [h("span", { text: "观测状态" }), obsSelect]),
      h("label", { class: "nr-field" }, [h("span", { text: "证据类型" }), evSelect]),
      h("label", { class: "nr-field" }, [h("span", { text: "来源" }), sourceInput]),
      h("label", { class: "nr-field" }, [h("span", { text: "备注" }), noteInput]),
    ]),
    h("div", { class: "nr-form-actions" }, [
      h("button", { type: "submit", class: "nr-btn nr-btn-primary", disabled: busy, text: busy ? "提交中…" : submitLabel }),
      onCancel ? h("button", { type: "button", class: "nr-btn nr-btn-ghost", text: "取消", onclick: onCancel }) : null,
    ]),
  ]);
  return form;
}
