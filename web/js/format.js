export const GROUP_ORDER = [
  "网络设备",
  "服务主机",
  "个人终端",
  "智能设备",
  "远程节点",
];

export const SCENARIO_LABELS = {
  dns: "DNS 异常",
  normal: "一切正常",
  remote: "远程异常",
  stale: "采集过期",
};

export const DEVICE_STATE_META = {
  online: { label: "在线", tone: "ok" },
  offline: { label: "离线", tone: "err" },
  sleeping: { label: "休眠", tone: "warn" },
  unknown: { label: "未知", tone: "muted" },
};

export const INVENTORY_META = {
  complete: { label: "已完整采集", tone: "ok" },
  partial: { label: "部分采集", tone: "warn" },
  uncollected: { label: "未采集", tone: "muted" },
  stale: { label: "数据过期", tone: "warn" },
};

export const OS_CONFIDENCE_META = {
  confirmed: { label: "已确认", tone: "ok" },
  manual: { label: "手动确认", tone: "accent" },
  pending: { label: "待确认", tone: "warn" },
  unknown: { label: "未知", tone: "muted" },
};

export const SERVICE_STATE_META = {
  running: { label: "运行中", tone: "ok" },
  stopped: { label: "已停止", tone: "err" },
  completed: { label: "已完成", tone: "ok" },
  registered: { label: "已登记", tone: "muted" },
  unknown: { label: "未知", tone: "muted" },
};

export const CHECK_STATE_META = {
  ok: { label: "正常", tone: "ok" },
  failed: { label: "失败", tone: "err" },
  untested: { label: "未测试", tone: "muted" },
  stale: { label: "已过期", tone: "warn" },
  unknown: { label: "未知", tone: "muted" },
};

export const EVIDENCE_META = {
  observed: { label: "已观测", dash: "", color: "#059669" },
  probed: { label: "已探测", dash: "", color: "#2563eb" },
  configured: { label: "已配置", dash: "6 4", color: "#64748b" },
  manual: { label: "手工登记", dash: "3 3", color: "#7c3aed" },
  unknown: { label: "未知", dash: "2 4", color: "#94a3b8" },
};

export const TOPO_VIEW_LABELS = {
  route: "路由与出口",
  proxy: "代理",
  dns: "DNS",
  overlay: "远程组网",
};

export function deviceStateInfo(state) {
  return DEVICE_STATE_META[state] || DEVICE_STATE_META.unknown;
}

export function inventoryInfo(inv) {
  return INVENTORY_META[inv] || { label: "未采集", tone: "muted" };
}

export function osConfidenceInfo(conf) {
  return OS_CONFIDENCE_META[conf] || OS_CONFIDENCE_META.unknown;
}

export function serviceStateInfo(state) {
  return SERVICE_STATE_META[state] || SERVICE_STATE_META.unknown;
}

export function checkStateInfo(state) {
  return CHECK_STATE_META[state] || CHECK_STATE_META.unknown;
}

export function evidenceInfo(ev) {
  return EVIDENCE_META[ev] || EVIDENCE_META.unknown;
}

export function formatTime(iso) {
  if (!iso || typeof iso !== "string") return "未知";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function formatDateTime(iso) {
  if (!iso || typeof iso !== "string") return "未知";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function formatLatency(ms) {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "—";
  return `${Math.round(ms)} ms`;
}

export function isServiceFailed(svc) {
  if (!svc) return false;
  if (svc.state === "stopped") return true;
  return (svc.checks || []).some((c) => c.state === "failed");
}

export function isServiceStale(svc) {
  if (!svc) return false;
  return (svc.checks || []).some((c) => c.state === "stale");
}

export function servicePriorityScore(svc, isMatched = false) {
  // Lower score = higher priority on device card summary (strictly max 3 shown):
  // abnormal first, then search-matched, stale, pinned, running, other.
  if (isServiceFailed(svc)) return 0;
  if (isMatched) return 1;
  if (isServiceStale(svc)) return 2;
  if (svc.pinned) return 3;
  if (svc.state === "unknown") return 4;
  if (svc.state === "running") return 5;
  return 6;
}

export function serviceSummaryBadge(svc) {
  const checks = svc.checks || [];
  const failed = checks.find((c) => c.state === "failed");
  if (failed) {
    return {
      text: `${failed.location || "探测"}异常`,
      tone: "err",
    };
  }
  if (svc.state === "stopped") {
    return { text: "已停止", tone: "err" };
  }
  const stale = checks.find((c) => c.state === "stale");
  if (stale) {
    return { text: "已过期", tone: "warn" };
  }
  if (svc.state === "running") {
    const okCount = checks.filter((c) => c.state === "ok").length;
    return { text: okCount > 0 ? "可用" : "运行中", tone: "ok" };
  }
  if (svc.state === "completed") {
    return { text: "已完成", tone: "ok" };
  }
  if (svc.state === "registered") {
    return { text: "已登记", tone: "muted" };
  }
  return { text: "未知", tone: "muted" };
}

export function deviceAnomalyCount(device) {
  if (!device || !Array.isArray(device.services)) return 0;
  return device.services.filter(isServiceFailed).length;
}

export function deviceHasStale(device) {
  if (!device) return false;
  if (device.inventory === "stale") return true;
  if (Array.isArray(device.services) && device.services.some(isServiceStale)) return true;
  return false;
}

export function displayOrDash(val, fallback = "未知") {
  if (val === null || val === undefined || val === "") return fallback;
  return String(val);
}

export function safeText(val) {
  if (val === null || val === undefined) return "";
  return String(val);
}

export function isOverviewStale(overview) {
  if (!overview) return false;
  if (overview.scenario === "stale") return true;
  const devices = overview.devices || [];
  const paths = overview.paths || [];
  if (devices.length > 0 && devices.every((d) => d.inventory === "stale" || d.inventory === "uncollected" || d.state === "unknown")) {
    if (paths.length === 0 || paths.every((p) => p.state === "stale" || p.state === "unknown")) {
      return true;
    }
  }
  return false;
}

export function getLastObservedAt(overview) {
  if (!overview) return null;
  const candidates = [];
  for (const p of overview.paths || []) {
    if (p.at) candidates.push(p.at);
    for (const h of p.hops || []) {
      if (h.at) candidates.push(h.at);
    }
  }
  for (const d of overview.devices || []) {
    if (d.seenAt) candidates.push(d.seenAt);
    for (const s of d.services || []) {
      if (s.at) candidates.push(s.at);
      for (const c of s.checks || []) {
        if (c.at) candidates.push(c.at);
      }
    }
  }
  let bestIso = null;
  let bestMs = -Infinity;
  for (const iso of candidates) {
    const ms = new Date(iso).getTime();
    if (!Number.isNaN(ms) && ms > bestMs) {
      bestMs = ms;
      bestIso = iso;
    }
  }
  return bestIso || overview.updatedAt || null;
}

export function extractQuerySignature(target) {
  if (typeof target !== "string") return null;
  const idx = target.indexOf("·");
  if (idx === -1) return null;
  const q = target.slice(idx + 1).trim();
  return q || null;
}

export function findSameQueryDnsComparisons(overview, focusPath = null) {
  const dnsPaths = (overview?.paths || []).filter((p) => p.view === "dns");
  if (dnsPaths.length < 2) return [];

  const targetSig = focusPath ? extractQuerySignature(focusPath.target) : null;
  const targetProto = focusPath ? focusPath.protocol : null;

  // Group DNS paths by (protocol, query signature) so we only compare identical queries.
  const groups = new Map();
  for (const p of dnsPaths) {
    const sig = extractQuerySignature(p.target);
    if (!sig) continue;
    const key = `${p.protocol || ""}||${sig}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(p);
  }

  for (const [key, list] of groups.entries()) {
    if (list.length < 2) continue;
    if (targetSig && key !== `${targetProto || ""}||${targetSig}`) continue;
    const hasFailed = list.some((p) => p.state === "failed");
    const hasOk = list.some((p) => p.state === "ok");
    if (hasFailed && hasOk) {
      return [...list].sort((a, b) => (a.state === "failed" ? -1 : b.state === "failed" ? 1 : 0));
    }
  }
  // If focusing a specific DNS path with identical query peers, return even if both ok/stale
  if (targetSig) {
    const list = groups.get(`${targetProto || ""}||${targetSig}`);
    if (list && list.length >= 2) return list;
  }
  return [];
}

export function getOverlayPeers(overview) {
  const paths = overview?.paths || [];
  const devices = overview?.devices || [];
  const devMap = new Map(devices.map((d) => [d.id, d]));
  const peers = [];
  for (const p of paths) {
    if (p.view !== "overlay") continue;
    // Only treat pure tunnel/peer checks as overlay peer status (not web app checks traversing overlay)
    const isTunnel = p.protocol === "EasyTier" || p.id === "p2p" || p.id === "relay";
    if (!isTunnel) continue;
    const fromDev = p.from ? devMap.get(p.from) : null;
    const isRelay = p.name.includes("中转") || (p.hops || []).some((h) => h.label.includes("中转"));
    const check = fromDev && p.serviceId
      ? (devices.flatMap((d) => d.services || []).find((s) => s.id === p.serviceId)?.checks || []).find((c) => c.pathId === p.id)
      : null;
    peers.push({
      path: p,
      deviceName: fromDev ? fromDev.name : (p.from || "未知对端"),
      mode: isRelay ? "中转" : "P2P 直连",
      state: p.state,
      latencyMs: check?.latencyMs ?? null,
    });
  }
  return peers;
}

export function getPathFailureIndex(path) {
  if (!path || !Array.isArray(path.hops)) return -1;
  return path.hops.findIndex((h) => h.state === "failed");
}

export function getPathFailureHop(path) {
  const idx = getPathFailureIndex(path);
  return idx >= 0 ? path.hops[idx] : null;
}

export function isInternetExitPath(path) {
  if (!path) return false;
  if (path.serviceId === "wan") return true;
  return (path.hops || []).some((h) => (h.label || "").includes("互联网"));
}

export function matchServiceSearch(svc, q) {
  if (!q) return false;
  const hay = [
    svc.name,
    svc.type,
    svc.version,
    svc.environment,
    svc.endpoint,
    svc.source,
    ...(svc.checks || []).flatMap((c) => [c.location, c.target, c.protocol, c.detail]),
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return hay.includes(q);
}

export function matchDeviceSearch(device, q) {
  if (!q) return { matched: true, matchedServiceIds: [] };
  const needle = q.trim().toLowerCase();
  if (!needle) return { matched: true, matchedServiceIds: [] };

  const os = device.os || {};
  const deviceHay = [
    device.id,
    device.name,
    device.kind,
    device.group,
    device.model,
    device.room,
    device.connection,
    device.gateway,
    device.dns,
    ...(device.addresses || []),
    os.name,
    os.version,
    os.build,
    os.kernel,
    os.arch,
    os.cpuArch,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();

  const matchedServiceIds = (device.services || [])
    .filter((s) => matchServiceSearch(s, needle))
    .map((s) => s.id);

  return {
    matched: deviceHay.includes(needle) || matchedServiceIds.length > 0,
    matchedServiceIds,
  };
}
