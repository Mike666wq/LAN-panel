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
  stopped: { label: "已停止", tone: "muted" },
  failed: { label: "失败", tone: "err" },
  idle: { label: "空闲", tone: "muted" },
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

export function resolveDeviceDisplayName(device) {
  const rawName = typeof device?.name === "string" ? device.name.trim() : "";
  const hint = typeof device?.discovery?.observedHostname === "string"
    ? device.discovery.observedHostname.trim()
    : "";
  if (rawName.startsWith("未知终端") && hint) {
    return hint;
  }
  return rawName || hint || "未知设备";
}

export function formatOsDisplayName(os) {
  if (!os || typeof os !== "object") return "已确认系统";
  const name = typeof os.name === "string" ? os.name.trim() : "";
  const version = typeof os.version === "string" ? os.version.trim() : "";
  if (!name && !version) return "已确认系统";
  if (!name) return version;
  if (!version) return name;
  const escaped = version.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const dupRe = new RegExp(`(?:^|[\\s(/_\\-])${escaped}(?:$|[\\s)/_.,;:\\-])`, "i");
  if (dupRe.test(name)) return name;
  return `${name} ${version}`;
}

export const EXPLICIT_ROLE_SHORT_LABELS = Object.freeze({
  main_router: "主路由",
  proxy_node: "代理/旁路由",
  switch: "交换机",
  ap: "AP",
  dns_server: "DNS",
  overlay_node: "组网",
  endpoint: "终端",
});

export function getExplicitPrimaryRoles(device) {
  if (!device || !Array.isArray(device.networkRoles) || device.networkRoles.length === 0) {
    return { confirmed: [], pending: [] };
  }
  // Never show generic "endpoint" as a prominent spatial badge; highlight infrastructure roles only.
  const infraOrder = ["main_router", "proxy_node", "switch", "ap", "dns_server", "overlay_node"];
  const confirmed = [];
  const pending = [];
  for (const roleKey of infraOrder) {
    const rec = device.networkRoles.find((r) => r && r.role === roleKey);
    if (!rec) continue;
    const item = {
      role: roleKey,
      label: EXPLICIT_ROLE_SHORT_LABELS[roleKey] || rec.label || roleKey,
      confirmation: rec.confirmation || "unknown",
    };
    if (rec.confirmation === "confirmed" || rec.confirmation === "manual") confirmed.push(item);
    else pending.push(item);
  }
  return { confirmed, pending };
}

export function deviceRoleInfo(device) {
  if (!device) return { key: "unknown", label: "未知设备", short: "未" };
  const grp = String(device.group || "");
  const kind = String(device.kind || "").toLowerCase();
  const id = String(device.id || "").toLowerCase();
  if (grp === "远程节点" || id === "relay" || kind.includes("中转")) {
    return { key: "remote", label: "远程节点", short: "远" };
  }
  if (kind.includes("未知") || id === "unknown" || (device.discovery?.tracked && device.discovery.confirmation === "pending")) {
    return { key: "unknown", label: "未知/待确认终端", short: "待" };
  }
  if (grp === "网络设备" || kind.includes("路由") || kind.includes("交换") || kind.includes("ap") || kind.includes("接入") || kind.includes("网关")) {
    return { key: "network", label: "网络设备", short: "网" };
  }
  if (grp === "服务主机" || kind.includes("服务器") || kind.includes("nas") || kind.includes("存储") || kind.includes("迷你")) {
    return { key: "host", label: "服务主机", short: "服" };
  }
  if (grp === "个人终端" || kind.includes("手机") || kind.includes("平板") || kind.includes("笔记本") || kind.includes("台式")) {
    return { key: "terminal", label: "终端设备", short: "端" };
  }
  return { key: "iot", label: "智能设备", short: "物" };
}

export function computeRoomGroups(devices, resolveZoneFn, { zoneLabelMap = null } = {}) {
  if (zoneLabelMap && typeof zoneLabelMap === "object") {
    const byZone = new Map();
    const preferredOrder = Object.keys(zoneLabelMap);
    for (const dev of devices || []) {
      const zoneKey = typeof resolveZoneFn === "function" ? resolveZoneFn(dev) : (dev?.placement?.zone || "unassigned");
      const key = `zone:${zoneKey}`;
      if (!byZone.has(zoneKey)) {
        byZone.set(zoneKey, {
          key,
          label: zoneLabelMap[zoneKey] || zoneKey,
          count: 0,
          zoneKeys: new Set([zoneKey]),
          deviceIds: [],
        });
      }
      const entry = byZone.get(zoneKey);
      entry.count += 1;
      entry.deviceIds.push(dev.id);
    }
    return Array.from(byZone.entries())
      .sort(([za, a], [zb, b]) => {
        if (za === "unassigned") return 1;
        if (zb === "unassigned") return -1;
        const ia = preferredOrder.indexOf(za);
        const ib = preferredOrder.indexOf(zb);
        if (ia !== -1 && ib !== -1) return ia - ib;
        if (ia !== -1) return -1;
        if (ib !== -1) return 1;
        return a.label.localeCompare(b.label, "zh-CN");
      })
      .map(([, entry]) => entry);
  }
  const rooms = new Map();
  let unassignedCount = 0;
  for (const dev of devices || []) {
    const rawRoom = typeof dev?.room === "string" ? dev.room.trim() : "";
    const zoneKey = typeof resolveZoneFn === "function" ? resolveZoneFn(dev) : (dev?.placement?.zone || "unassigned");
    if (rawRoom) {
      if (!rooms.has(rawRoom)) {
        rooms.set(rawRoom, { key: `room:${rawRoom}`, label: rawRoom, count: 0, zoneKeys: new Set(), deviceIds: [] });
      }
      const entry = rooms.get(rawRoom);
      entry.count += 1;
      entry.zoneKeys.add(zoneKey);
      entry.deviceIds.push(dev.id);
    } else if (zoneKey === "remote") {
      const lbl = "远程";
      if (!rooms.has(lbl)) {
        rooms.set(lbl, { key: "zone:remote", label: lbl, count: 0, zoneKeys: new Set(["remote"]), deviceIds: [] });
      }
      const entry = rooms.get(lbl);
      entry.count += 1;
      entry.deviceIds.push(dev.id);
    } else {
      unassignedCount += 1;
    }
  }
  const result = Array.from(rooms.values()).sort((a, b) => a.label.localeCompare(b.label, "zh-CN"));
  if (unassignedCount > 0) {
    result.push({
      key: "zone:unassigned",
      label: "未分配区",
      count: unassignedCount,
      zoneKeys: new Set(["unassigned"]),
      deviceIds: (devices || [])
        .filter((d) => !(typeof d?.room === "string" && d.room.trim()) && (typeof resolveZoneFn === "function" ? resolveZoneFn(d) : d?.placement?.zone) !== "remote")
        .map((d) => d.id),
    });
  }
  return result;
}

export function matchesRoomFilterKey(device, roomFilterKey, resolveZoneFn) {
  if (!roomFilterKey || roomFilterKey === "all") return true;
  if (roomFilterKey.startsWith("room:")) {
    const targetRoom = roomFilterKey.slice(5);
    return (typeof device?.room === "string" ? device.room.trim() : "") === targetRoom;
  }
  const zoneKey = typeof resolveZoneFn === "function" ? resolveZoneFn(device) : (device?.placement?.zone || "unassigned");
  if (roomFilterKey === "zone:remote") {
    return zoneKey === "remote" && !(typeof device?.room === "string" && device.room.trim());
  }
  if (roomFilterKey === "zone:unassigned") {
    return !(typeof device?.room === "string" && device.room.trim()) && zoneKey !== "remote";
  }
  if (roomFilterKey.startsWith("zone:")) {
    return zoneKey === roomFilterKey.slice(5);
  }
  return zoneKey === roomFilterKey;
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

export function formatCompactTime(iso, now = new Date()) {
  if (!iso || typeof iso !== "string") return "未知";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, "0");
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  if (sameDay) {
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }
  if (d.getFullYear() === now.getFullYear()) {
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatDateTime(iso) {
  if (!iso || typeof iso !== "string") return "未知";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function formatLatencyMs(ms) {
  if (ms === null || ms === undefined || ms === "" || typeof ms === "boolean") return "—";
  const n = Number(ms);
  if (!Number.isFinite(n) || n < 0) return "—";
  if (n < 1) return "<1 ms";
  if (n < 10) return `${n.toFixed(1)} ms`;
  return `${Math.round(n)} ms`;
}

export function formatLatency(ms) {
  return formatLatencyMs(ms);
}

export function formatVitalDisplayValue(value) {
  if (value === null || value === undefined) return "";
  const raw = String(value).trim();
  if (!raw) return "";
  const match = raw.match(/^(\d+(?:\.\d+)?)\s*ms$/i);
  if (match) {
    return formatLatencyMs(Number(match[1]));
  }
  return raw;
}

export function isManualService(svc) {
  if (!svc) return false;
  if (svc.origin === "report") return false;
  if (svc.managedSource) return false;
  if (svc.origin === "manual" || svc.confirmation === "manual") return true;
  if (typeof svc.source === "string" && svc.source.trim() === "手动登记") return true;
  return false;
}

export function isServiceExpectedRunning(svc) {
  if (!svc) return false;
  if (svc.expectedState === "running") return true;
  if (svc.expectedState === "stopped" || svc.expectedState === "idle" || svc.expectedState === "completed") {
    return false;
  }
  return isManualService(svc) || Boolean(svc.pinned);
}

export const SERVICE_CHECK_STALE_AFTER_MS = 15 * 60 * 1000;

export function isCheckStale(check, { nowMs = Date.now(), maxAgeMs = SERVICE_CHECK_STALE_AFTER_MS } = {}) {
  if (!check) return false;
  if (check.state === "stale" || check.stale === true) return true;
  if (typeof check.at === "string" && check.at.trim()) {
    const ms = new Date(check.at).getTime();
    if (!Number.isNaN(ms) && nowMs - ms > maxAgeMs) return true;
  }
  return false;
}

export function isServiceStale(svc) {
  if (!svc) return false;
  if (svc.stale) return true;
  return (svc.checks || []).some((c) => isCheckStale(c));
}

export function classifyServiceHealth(svc, { nowMs = Date.now() } = {}) {
  if (!svc) {
    return { kind: "unknown", isFault: false, isStale: false, tone: "muted", shortLabel: "未知", detailLabel: "未知" };
  }
  const checks = Array.isArray(svc.checks) ? svc.checks : [];
  const svcStale = Boolean(svc.stale);
  // A failed check counts as a current fault only when fresh (not marked stale and not past TTL).
  // On an already-stale service, an undated check cannot override staleness into an active fault.
  const failedCheck = checks.find((c) => {
    if (!c || c.state !== "failed") return false;
    if (isCheckStale(c, { nowMs })) return false;
    if (svcStale && !(typeof c.at === "string" && c.at.trim())) return false;
    return true;
  });
  const hasOkCheck = checks.some((c) => {
    if (!c || c.state !== "ok") return false;
    if (isCheckStale(c, { nowMs })) return false;
    if (svcStale && !(typeof c.at === "string" && c.at.trim())) return false;
    return true;
  });
  const stale = svcStale || checks.some((c) => isCheckStale(c, { nowMs }));
  const state = svc.state || "unknown";
  const expectedRunning = isServiceExpectedRunning(svc);
  const expectedNotRunning = svc.expectedState === "stopped" || svc.expectedState === "idle";

  // 1. Active non-stale probe failure always stays a fault.
  if (failedCheck) {
    return {
      kind: "probe_failed",
      isFault: true,
      isStale: stale,
      tone: "err",
      shortLabel: `${failedCheck.location || "探测"}异常`,
      detailLabel: "访问异常",
    };
  }

  // 2. Stale observation is never counted as an active fault or inferred healthy.
  if (stale) {
    const prevKey = svc.lastState || (state !== "unknown" ? state : null);
    const prevText = prevKey ? serviceStateInfo(prevKey).label : null;
    return {
      kind: "stale",
      isFault: false,
      isStale: true,
      tone: "warn",
      shortLabel: prevText ? `已过期(曾${prevText})` : "已过期",
      detailLabel: prevText ? `过期 · 曾${prevText}` : "已过期",
    };
  }

  // 3. Explicit failure evidence (systemd failed, non-zero container exit, manual failed).
  if (state === "failed") {
    return {
      kind: "failed",
      isFault: true,
      isStale: false,
      tone: "err",
      shortLabel: "失败",
      detailLabel: "运行失败",
    };
  }

  // 4. Expected running, but stopped / idle / exited.
  if (
    expectedRunning &&
    (state === "stopped" || state === "idle" || (svc.expectedState === "running" && state === "completed"))
  ) {
    return {
      kind: "expected_stopped",
      isFault: true,
      isStale: false,
      tone: "err",
      shortLabel: state === "completed" ? "已退出(预期运行)" : state === "idle" ? "未运行(预期运行)" : "已停止",
      detailLabel: state === "completed" ? "预期运行 · 已退出" : state === "idle" ? "预期运行 · 未运行" : "预期运行 · 已停止",
    };
  }

  // 5. Running (never claim available without an ok probe).
  if (state === "running") {
    if (hasOkCheck) {
      return {
        kind: "available",
        isFault: false,
        isStale: false,
        tone: "ok",
        shortLabel: "可用",
        detailLabel: "可用（已探测）",
      };
    }
    return {
      kind: "running_untested",
      isFault: false,
      isStale: false,
      tone: "muted",
      shortLabel: "运行中(未测)",
      detailLabel: "运行中 · 未测访问",
    };
  }

  // 6. Completed (oneshot active/exited, Docker Exited (0)).
  if (state === "completed") {
    return {
      kind: "completed",
      isFault: false,
      isStale: false,
      tone: "ok",
      shortLabel: "已完成",
      detailLabel: "已完成",
    };
  }

  // 7. Normal idle (inactive/dead, masked) or explicitly expected-stopped.
  if (state === "idle") {
    return {
      kind: "idle",
      isFault: false,
      isStale: false,
      tone: "muted",
      shortLabel: "空闲",
      detailLabel: "空闲 · 正常未运行",
    };
  }
  if (state === "stopped") {
    if (expectedNotRunning) {
      return {
        kind: "idle",
        isFault: false,
        isStale: false,
        tone: "muted",
        shortLabel: "已停用(预期)",
        detailLabel: "已停用（符合预期）",
      };
    }
    return {
      kind: "stopped_unverified",
      isFault: false,
      isStale: false,
      tone: "muted",
      shortLabel: "停止(待核实)",
      detailLabel: "已停止 · 无失败证据",
    };
  }

  // 8. Registered / waiting / listening.
  if (state === "registered") {
    return {
      kind: "registered",
      isFault: false,
      isStale: false,
      tone: "muted",
      shortLabel: "已登记",
      detailLabel: isManualService(svc) ? "已登记 · 未采集" : "待命 · 等待触发",
    };
  }

  return {
    kind: "unknown",
    isFault: false,
    isStale: false,
    tone: "muted",
    shortLabel: "未知",
    detailLabel: "未知",
  };
}

export function isServiceFailed(svc) {
  return classifyServiceHealth(svc).isFault;
}

export function classifyServiceTier(svc) {
  if (svc?.tier === "core" || svc?.tier === "system") return svc.tier;
  const isCore = Boolean(
    svc?.pinned
    || svc?.type !== "系统服务"
    || svc?.state === "failed"
    || isServiceFailed(svc)
    || svc?.endpoint,
  );
  return isCore ? "core" : "system";
}

export function summarizeDeviceServices(device) {
  const s = device?.serviceSummary;
  if (
    s
    && typeof s === "object"
    && typeof s.coreCount === "number"
    && Number.isFinite(s.coreCount)
    && typeof s.systemCount === "number"
    && Number.isFinite(s.systemCount)
  ) {
    return {
      coreCount: Math.max(0, Math.round(s.coreCount)),
      systemCount: Math.max(0, Math.round(s.systemCount)),
      systemFailedCount: typeof s.systemFailedCount === "number" && Number.isFinite(s.systemFailedCount) ? Math.max(0, Math.round(s.systemFailedCount)) : 0,
      systemRunningCount: typeof s.systemRunningCount === "number" && Number.isFinite(s.systemRunningCount) ? Math.max(0, Math.round(s.systemRunningCount)) : 0,
      systemIdleCount: typeof s.systemIdleCount === "number" && Number.isFinite(s.systemIdleCount) ? Math.max(0, Math.round(s.systemIdleCount)) : 0,
      systemCompletedCount: typeof s.systemCompletedCount === "number" && Number.isFinite(s.systemCompletedCount) ? Math.max(0, Math.round(s.systemCompletedCount)) : 0,
    };
  }
  const services = Array.isArray(device?.services) ? device.services : [];
  let coreCount = 0;
  let systemCount = 0;
  let systemFailedCount = 0;
  let systemRunningCount = 0;
  let systemIdleCount = 0;
  let systemCompletedCount = 0;
  for (const svc of services) {
    if (classifyServiceTier(svc) === "core") {
      coreCount += 1;
    } else {
      systemCount += 1;
      if (isServiceFailed(svc) || svc?.state === "failed") systemFailedCount += 1;
      else if (svc?.state === "running") systemRunningCount += 1;
      else if (svc?.state === "idle") systemIdleCount += 1;
      else if (svc?.state === "completed") systemCompletedCount += 1;
    }
  }
  return {
    coreCount,
    systemCount,
    systemFailedCount,
    systemRunningCount,
    systemIdleCount,
    systemCompletedCount,
  };
}

export function isSafeHttpEndpoint(endpoint) {
  if (typeof endpoint !== "string") return null;
  const raw = endpoint.trim();
  if (!raw) return null;
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  const host = parsed.hostname.toLowerCase();
  if (!host) return null;
  if (
    host === "localhost"
    || host.endsWith(".localhost")
    || host === "0.0.0.0"
    || host === "127.0.0.1"
    || host.startsWith("127.")
    || host === "::1"
    || host === "[::1]"
    || host === "::"
    || host === "[::]"
  ) {
    return null;
  }
  return parsed.href;
}

export function formatRelativeFreshness(iso, nowMs = Date.now()) {
  if (!iso) return "无观测时间";
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return String(iso);
  const diffSec = Math.round((nowMs - ts) / 1000);
  if (diffSec < -30) return formatCompactTime(iso, new Date(nowMs));
  if (diffSec < 5) return "刚刚更新";
  if (diffSec < 60) return `更新于 ${diffSec}s 前`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `更新于 ${diffMin}m 前`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `更新于 ${diffHr}h 前`;
  const diffDay = Math.floor(diffHr / 24);
  return `更新于 ${diffDay}d 前`;
}

export function servicePriorityScore(svc, isMatched = false) {
  // Lower score = higher priority on device card summary (strictly max 3 shown):
  // real faults first, then search-matched, stale, pinned, unknown, running, unverified stopped, completed, idle, other.
  if (isServiceFailed(svc)) return 0;
  if (isMatched) return 1;
  if (isServiceStale(svc)) return 2;
  if (svc.pinned) return 3;
  if (svc.state === "unknown") return 4;
  if (svc.state === "running") return 5;
  if (svc.state === "stopped") return 6;
  if (svc.state === "completed") return 7;
  if (svc.state === "idle") return 8;
  return 9;
}

export function serviceSummaryBadge(svc) {
  const info = classifyServiceHealth(svc);
  return { text: info.shortLabel, tone: info.tone };
}

export function deviceAnomalyCount(device) {
  if (!device || !Array.isArray(device.services)) return 0;
  return device.services.filter(isServiceFailed).length;
}

export const SELF_LIVENESS_STATUS_META = Object.freeze({
  online: { label: "有效", badgeLabel: "本机心跳", quickLabel: "本机心跳有效", tone: "ok", isAbnormal: false },
  stale: { label: "已过期", badgeLabel: "本机心跳过期", quickLabel: "本机心跳已过期", tone: "warn", isAbnormal: true },
  missing: { label: "缺失", badgeLabel: null, quickLabel: "本机心跳缺失", tone: "muted", isAbnormal: false },
  invalid: { label: "格式无效", badgeLabel: "本机心跳异常", quickLabel: "本机心跳格式无效", tone: "warn", isAbnormal: true },
  mismatch: { label: "身份不匹配", badgeLabel: "本机心跳异常", quickLabel: "本机心跳身份不匹配", tone: "warn", isAbnormal: true },
  time_anomaly: { label: "时间异常", badgeLabel: "本机心跳异常", quickLabel: "本机心跳时间异常", tone: "warn", isAbnormal: true },
  address_conflict: { label: "地址冲突", badgeLabel: "本机心跳异常", quickLabel: "本机心跳因地址冲突未应用", tone: "warn", isAbnormal: true },
  address_not_registered: { label: "地址未登记", badgeLabel: "本机心跳异常", quickLabel: "本机心跳地址未登记", tone: "warn", isAbnormal: true },
  managed_state_preserved: { label: "保留第一层发现", badgeLabel: null, quickLabel: "本机心跳未应用（保留第一层发现状态）", tone: "muted", isAbnormal: false },
  manual_state_preserved: { label: "保留手工状态", badgeLabel: null, quickLabel: "本机心跳未应用（保留手工状态）", tone: "muted", isAbnormal: false },
  unknown: { label: "未生效", badgeLabel: null, quickLabel: "本机心跳未生效", tone: "muted", isAbnormal: false },
});

export function isSelfLivenessApplied(device) {
  const sl = device?.selfLiveness;
  if (!sl || typeof sl !== "object" || !sl.applied || sl.stale) return false;
  if (device?.discovery?.tracked && device.discovery.managedState) return false;
  if (device?.state === "offline" || device?.state === "sleeping") return false;
  return true;
}

export function selfLivenessInfo(selfLiveness, device = null) {
  if (!selfLiveness || typeof selfLiveness !== "object") return null;
  const rawStatus = typeof selfLiveness.status === "string" && selfLiveness.status.trim()
    ? selfLiveness.status.trim()
    : "unknown";
  const isStale = Boolean(selfLiveness.stale || rawStatus === "stale");
  let effectiveStatus = rawStatus;
  let effectiveApplied = Boolean(selfLiveness.applied);

  if (effectiveApplied && device) {
    if (device.discovery?.tracked && device.discovery.managedState) {
      effectiveApplied = false;
      effectiveStatus = "managed_state_preserved";
    } else if (device.state === "offline" || device.state === "sleeping") {
      effectiveApplied = false;
      effectiveStatus = "manual_state_preserved";
    }
  }

  if (effectiveApplied && !isStale) {
    return {
      ...SELF_LIVENESS_STATUS_META.online,
      status: "online",
      applied: true,
      stale: false,
    };
  }
  if (effectiveApplied && isStale) {
    return {
      ...SELF_LIVENESS_STATUS_META.stale,
      status: "stale",
      applied: false,
      stale: true,
    };
  }

  if (effectiveStatus === "online") {
    return {
      label: "有效未应用",
      badgeLabel: null,
      quickLabel: "本机心跳有效（未应用）",
      tone: "muted",
      isAbnormal: false,
      status: "online",
      applied: false,
      stale: false,
    };
  }

  const base = SELF_LIVENESS_STATUS_META[effectiveStatus] || SELF_LIVENESS_STATUS_META.unknown;
  if (isStale && effectiveStatus !== "stale") {
    return {
      ...base,
      label: `${base.label}（心跳过期）`,
      badgeLabel: "本机心跳过期",
      quickLabel: `${base.quickLabel}，且心跳过期`,
      tone: "warn",
      isAbnormal: true,
      status: effectiveStatus,
      applied: false,
      stale: true,
    };
  }
  return {
    ...base,
    status: effectiveStatus,
    applied: false,
    stale: isStale,
  };
}

export function getDeviceLastObservedAt(device) {
  if (!device) return null;
  const candidates = [];
  if (device.seenAt) candidates.push(device.seenAt);
  if (device.discovery?.lastSeenAt) candidates.push(device.discovery.lastSeenAt);
  if (isSelfLivenessApplied(device) && device.selfLiveness?.observedAt) {
    candidates.push(device.selfLiveness.observedAt);
  }
  let bestIso = null;
  let bestMs = -Infinity;
  for (const iso of candidates) {
    if (typeof iso !== "string" || !iso.trim()) continue;
    const ms = new Date(iso).getTime();
    if (!Number.isNaN(ms) && ms > bestMs) {
      bestMs = ms;
      bestIso = iso;
    }
  }
  return bestIso;
}

export function deviceHasStale(device) {
  if (!device) return false;
  if (device.stale || device.freshness === "stale") return true;
  if (device.discovery?.stale) {
    const discManaged = Boolean(device.discovery.tracked && device.discovery.managedState);
    if (discManaged) return true;
    const nonManagedResolved = isSelfLivenessApplied(device)
      || device.state === "online"
      || device.state === "offline"
      || device.state === "sleeping";
    if (!nonManagedResolved) return true;
  }
  if (device.os?.stale) return true;
  if (device.inventory === "stale") return true;
  if (Array.isArray(device.services) && device.services.some(isServiceStale)) return true;
  return false;
}

export function isDeviceTrulyOnline(device, overview = null) {
  if (!device) return false;
  if (overview && isOverviewStale(overview)) return false;
  const disc = device.discovery;
  if (disc && disc.tracked) {
    if (disc.managedState) return disc.presence === "online" && !disc.stale;
    return device.state === "online" && !device.stale;
  }
  return device.state === "online" && !device.stale;
}

export function isDevicePendingDiscovery(device) {
  if (!device) return false;
  if (device.discovery?.tracked && device.discovery.confirmation === "pending") return true;
  if (Array.isArray(device.conflicts) && device.conflicts.length > 0) return true;
  return false;
}

export function isDeviceRecentlyDeparted(device) {
  if (!device) return false;
  const disc = device.discovery;
  if (disc?.tracked && disc.managedState) {
    return disc.presence === "offline" || disc.presence === "stale" || (disc.missingFromLatest && disc.presence !== "online");
  }
  if (device.state === "offline") return true;
  if (isSelfLivenessApplied(device) && device.state === "online" && !device.stale) return false;
  return Boolean(device.stale && getDeviceLastObservedAt(device));
}

export function discoveryPresenceMeta(device, staleAll = false) {
  if (staleAll) return { label: "已过期", tone: "warn" };
  const disc = device?.discovery;
  if (disc?.tracked && disc.managedState) {
    if (disc.presence === "online" && !disc.stale) return { label: "在线", tone: "ok" };
    if (disc.presence === "offline") return { label: "已失联", tone: "err" };
    if (disc.presence === "stale" || disc.stale) return { label: "观测过期", tone: "warn" };
    if (disc.evidenceClass === "cached") return { label: "仅缓存", tone: "muted" };
    if (disc.evidenceClass === "lease_only") return { label: "仅租约", tone: "muted" };
    return { label: "暂时未知", tone: "muted" };
  }
  if (device?.state === "offline" || device?.state === "sleeping") {
    return deviceStateInfo(device.state);
  }
  if (device?.state === "online") {
    return device.stale ? { label: "观测过期", tone: "warn" } : deviceStateInfo("online");
  }
  return deviceStateInfo(device?.state);
}

export const DISCOVERY_REASON_LABELS = Object.freeze({
  ip_reuse: "IP 复用待确认",
  identity_collision: "地址碰撞待确认",
  randomized_conflict: "随机 MAC 碰撞",
  cached_only: "仅旧缓存（未证明在线）",
  lease_only: "仅 DHCP 租约（未证明在线）",
});

export const DISCOVERY_SOURCE_KIND_LABELS = Object.freeze({
  host_neighbor: "宿主接口邻居缓存",
  router_clients: "路由器客户端列表",
  configured_reachability: "已配置可达性观测",
});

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
  // Any fresh device or online/freshly observed evidence means the overview as a whole is NOT stale.
  const anyFreshDevice = devices.some(
    (d) => d.freshness === "fresh" || d.state === "online" || (d.os?.at && !d.os?.stale && d.inventory === "complete"),
  );
  if (anyFreshDevice) return false;
  const observedDevices = devices.filter(
    (d) => d.freshness === "fresh" || d.freshness === "stale" || d.inventory === "stale" || d.inventory === "complete",
  );
  if (observedDevices.length > 0 && observedDevices.every((d) => d.stale || d.inventory === "stale")) {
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
    const devObs = getDeviceLastObservedAt(d);
    if (devObs) candidates.push(devObs);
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

export function formatPlacement(device, zoneLabelMap = {}) {
  const room = device?.room ? String(device.room).trim() : "";
  const zoneKey = device?.placement?.zone || "";
  const zoneLabel = zoneLabelMap[zoneKey] || zoneKey;
  const slot = device?.placement?.slot ? String(device.placement.slot).trim() : "";
  const parts = [];
  if (room) parts.push(room);
  else if (zoneLabel) parts.push(zoneLabel);
  if (slot) parts.push(`摆位 ${slot}`);
  return parts.length > 0 ? parts.join(" · ") : "未分配区";
}

export function isTimestampStale(iso, maxAgeMs = 24 * 60 * 60 * 1000) {
  if (!iso || typeof iso !== "string") return false;
  const ms = new Date(iso).getTime();
  if (Number.isNaN(ms)) return false;
  return Date.now() - ms > maxAgeMs;
}

export function inspectHostReportPayload(rawText, currentDevice = null) {
  const trimmed = String(rawText || "").trim();
  if (!trimmed) {
    return { ok: false, error: "请先粘贴结构化报告 JSON 或选择本地文件。", payload: null };
  }
  let parsed;
  try {
    parsed = JSON.parse(trimmed);
  } catch (err) {
    return { ok: false, error: `JSON 解析失败：${err?.message || "语法错误"}`, payload: null };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { ok: false, error: "报告顶层必须是 JSON 对象。", payload: null };
  }

  // Support both full API envelope ({ provenance, source, reportedAt, report: {...} })
  // and bare inner report object ({ platform, os, services, ... }).
  const isEnvelope = parsed.report && typeof parsed.report === "object" && !Array.isArray(parsed.report);
  const reportObj = isEnvelope ? parsed.report : parsed;
  const warnings = [];

  // Check forbidden command fields recursively (matching backend schema)
  const forbiddenKeys = new Set(["command", "cmd", "exec", "shell", "script", "run", "sudo", "powershell"]);
  const foundForbidden = [];
  function scanForbidden(node) {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) {
      for (const item of node) scanForbidden(item);
      return;
    }
    for (const [k, v] of Object.entries(node)) {
      if (forbiddenKeys.has(k.trim().toLowerCase())) foundForbidden.push(k);
      scanForbidden(v);
    }
  }
  scanForbidden(parsed);
  if (foundForbidden.length > 0) {
    return {
      ok: false,
      error: `报告包含禁止的命令类字段：${Array.from(new Set(foundForbidden)).join(", ")}。服务端仅接受只读结构化证据。`,
      payload: null,
    };
  }

  const os = reportObj.os && typeof reportObj.os === "object" && !Array.isArray(reportObj.os) ? reportObj.os : null;
  const services = Array.isArray(reportObj.services) ? reportObj.services : [];
  const rawAddresses = Array.isArray(reportObj.addresses) ? reportObj.addresses : [];
  const addresses = rawAddresses
    .map((a) => (typeof a === "string" ? a : a?.address ? String(a.address) : ""))
    .filter(Boolean);
  const reportedAt = typeof parsed.reportedAt === "string"
    ? parsed.reportedAt
    : typeof reportObj.reportedAt === "string"
      ? reportObj.reportedAt
      : typeof reportObj.collectedAt === "string"
        ? reportObj.collectedAt
        : os?.at || null;
  const source = typeof parsed.source === "string"
    ? parsed.source
    : typeof reportObj.source === "string"
      ? reportObj.source
      : os?.source || null;
  const provenance = isEnvelope && typeof parsed.provenance === "string"
    ? parsed.provenance
    : null;

  if (!os && services.length === 0 && addresses.length === 0 && !reportObj.hardwareModel && !reportObj.platform) {
    warnings.push("报告中未发现系统（os）、服务（services）、地址（addresses）或平台字段，提交前请核对。");
  }
  if (!source) {
    warnings.push("未填写采集来源（source），提交前请注明来源，避免手填被误标为自动采集。");
  }
  if (!reportedAt) {
    warnings.push("缺少报告时间（reportedAt），服务端将把置信度降为待确认（pending）并仅记录接收时间。");
  } else if (isTimestampStale(reportedAt)) {
    warnings.push(`报告时间 ${formatDateTime(reportedAt)} 已超过 24 小时，证据可能过期。`);
  }

  const platform = reportObj.platform ? String(reportObj.platform).toLowerCase() : null;
  const osConflicts = [];
  const osVersion = os?.productVersion || os?.VERSION_ID || os?.displayVersion || os?.version || null;
  const osName = os?.productName || os?.PRETTY_NAME || os?.caption || os?.name || null;
  const osBuild = os?.buildVersion || os?.buildNumber || os?.BUILD_ID || os?.build || null;
  const osKernel = os?.kernel || null;
  const osCpuArch = os?.cpuArch || os?.osArchitecture || null;
  const osProcessArch = os?.processArch || null;
  const productType = os?.productType ?? null;

  if (platform === "windows" && String(osBuild || "") === "26100" && productType === null) {
    osConflicts.push("Windows 构建号 26100 同时对应 Windows 11 24H2 与 Windows Server 2025，缺少 productType 时服务端将保持待确认（pending）。");
  }
  if (os && currentDevice?.os) {
    const cur = currentDevice.os;
    const checks = [
      [osName, cur.name, "系统名"],
      [osVersion, cur.version, "版本"],
      [osBuild, cur.build, "构建号"],
      [osKernel, cur.kernel, "内核"],
      [osCpuArch, cur.cpuArch, "CPU 架构"],
    ];
    for (const [nextVal, prevVal, label] of checks) {
      const nv = nextVal ? String(nextVal).trim() : "";
      const pv = prevVal ? String(prevVal).trim() : "";
      if (nv && pv && nv !== pv) {
        osConflicts.push(`${label}变化：当前「${pv}」→ 报告「${nv}」`);
      }
    }
    if (cur.confidence === "confirmed" && provenance === "pending") {
      osConflicts.push("报告分级为待核实（pending），不会覆盖当前已确认结果。");
    }
  }

  if (osProcessArch && osCpuArch && String(osProcessArch) !== String(osCpuArch)) {
    warnings.push(`检测到进程架构（${osProcessArch}）与主机 CPU 架构（${osCpuArch}）不同（如 Rosetta），系统将分开记录。`);
  }

  if (parsed.deviceId && currentDevice?.id && String(parsed.deviceId) !== currentDevice.id) {
    warnings.push(`报告内标注的 deviceId 为「${String(parsed.deviceId)}」，与当前目标设备「${currentDevice.id}」不一致！`);
  }

  const missingOsFields = [];
  if (os) {
    for (const [val, label] of [
      [osName, "系统名"],
      [osVersion, "版本"],
      [osBuild, "构建号"],
      [osKernel, "内核"],
      [osCpuArch, "CPU 架构"],
    ]) {
      if (!val) missingOsFields.push(label);
    }
  }

  return {
    ok: true,
    error: null,
    payload: reportObj,
    isEnvelope,
    envelopeProvenance: provenance,
    summary: {
      platform,
      hostname: reportObj.hostname ? String(reportObj.hostname) : null,
      hardwareModel: reportObj.hardwareModel ? String(reportObj.hardwareModel) : null,
      source,
      reportedAt,
      isStale: isTimestampStale(reportedAt),
      osName: osName ? String(osName) : null,
      osVersion: osVersion ? String(osVersion) : null,
      osBuild: osBuild ? String(osBuild) : null,
      osKernel: osKernel ? String(osKernel) : null,
      osCpuArch: osCpuArch ? String(osCpuArch) : null,
      osProcessArch: osProcessArch ? String(osProcessArch) : null,
      productType,
      osConflicts,
      missingOsFields,
      services,
      servicesCollected: typeof reportObj.servicesCollected === "boolean" ? reportObj.servicesCollected : null,
      addresses,
      warnings,
      hasRealEvidence: Boolean(source && reportedAt),
    },
  };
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
    ...(Array.isArray(device.aliases) ? device.aliases : []),
    device.kind,
    device.group,
    device.model,
    device.room,
    device.placement?.zone,
    device.placement?.slot,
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
