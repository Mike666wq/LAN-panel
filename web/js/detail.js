import { el, clear } from "./dom.js";
import { classifyDeviceOsEligibility } from "./linux-ssh.js";
import { getLocalOsIcon, getCandidateOsIcon } from "./assets.js";
import { buildPhotoBox } from "./wall.js";
import { getModelPngPath } from "./models.js";
import { resolveServiceFlowUiKey, createFlowUiIconEl } from "./flow-ui-icons.js";
import { findMatchingProbe, renderHeartbeatStrip, formatExternalVantageLabel } from "./command-panel.js";
import {
  inventoryInfo,
  osConfidenceInfo,
  discoveryPresenceMeta,
  DISCOVERY_SOURCE_KIND_LABELS,
  getDeviceLastObservedAt,
  selfLivenessInfo,
  checkStateInfo,
  evidenceInfo,
  classifyServiceHealth,
  classifyServiceTier,
  summarizeDeviceServices,
  isSafeHttpEndpoint,
  resolveDeviceDisplayName,
  formatOsDisplayName,
  formatCompactTime,
  formatDateTime,
  formatLatencyMs,
  formatPlacement,
  displayOrDash,
  isServiceFailed,
  isServiceStale,
  matchServiceSearch,
  findSameQueryDnsComparisons,
  getPathFailureHop,
  TOPO_VIEW_LABELS,
} from "./format.js";
import { ZONE_LABEL_MAP } from "./catalog.js";

function connectionBadgeToneClass(connText) {
  const s = String(connText || "").trim().toLowerCase();
  if (!s) return "";
  if (s.includes("easytier") || s.includes("p2p") || s.includes("组网") || s.includes("relay") || s.includes("中转")) return " is-overlay";
  if (s.includes("有线") || s.includes("ethernet") || s.includes("lan")) return " is-wired";
  if (s.includes("wi-fi") || s.includes("wifi") || s.includes("无线") || s.includes("5ghz") || s.includes("2.4ghz")) return " is-wifi";
  return "";
}

function renderDetailOsLine(device, { showPendingDetail = true } = {}) {
  const os = device.os || {};
  const conf = os.confidence || "unknown";
  const row = el("div", { class: "os-row" });
  const pendingCandidate = conf === "pending" && typeof os.candidate === "string" && os.candidate.trim()
    ? os.candidate.trim()
    : "";
  const iconMeta = pendingCandidate
    ? (getCandidateOsIcon(pendingCandidate) || getLocalOsIcon(os.id, conf))
    : getLocalOsIcon(os.id, conf);
  row.append(
    el("img", {
      class: `os-icon${iconMeta.mono ? " is-mono" : ""}`,
      src: iconMeta.src,
      alt: "",
      "aria-hidden": "true",
      decoding: "async",
    }),
  );
  if (conf === "confirmed" || conf === "manual") {
    row.append(el("span", { class: "os-text", text: formatOsDisplayName(os) }));
    if (conf === "manual") row.append(el("span", { class: "badge is-accent", text: "手动" }));
    if (os.stale) row.append(el("span", { class: "badge is-warn", text: "已过期" }));
  } else if (pendingCandidate) {
    row.append(el("span", { class: "os-text", text: pendingCandidate }));
  } else if (conf === "pending") {
    row.append(el("span", { class: "os-text is-pending", text: "系统待确认" }));
  } else {
    row.append(el("span", { class: "os-text is-unknown", text: "系统未知" }));
  }
  return row;
}

// Lightweight per-device UI state (non-sensitive only: active tab, search queries, open fold keys, collector OS tab & probe flag).
const _deviceServiceSearch = new Map();
const _deviceSystemSearch = new Map();
const _deviceSystemExpanded = new Map();
const _deviceActiveTab = new Map();
const _deviceOpenFolds = new Map();
const _deviceCollectorOs = new Map();
const _deviceCollectorLanProbe = new Map();

export const PRESET_ROOMS = Object.freeze(["未分配", "客厅", "书房", "卧室", "玄关", "机柜"]);

/**
 * Pure helper: map a human room label to a 3D spatial zone key (v1.0.0 1-click assignment).
 * Safe to import in Node tests without DOM.
 */
export function mapRoomToZone(room) {
  const r = String(room || "").trim();
  if (!r || r === "未分配") return "unassigned";
  if (r === "客厅" || r === "机柜") return "living";
  if (r === "书房") return "study";
  if (r === "玄关") return "entry";
  if (r.includes("客厅") || r.includes("机柜")) return "living";
  if (r.includes("书房")) return "study";
  if (r.includes("玄关")) return "entry";
  if (r.includes("远程") || r.includes("云端") || r.includes("异地")) return "remote";
  return "unassigned";
}

/**
 * Pure helper: build quick room selector options merging presets with existing custom rooms.
 */
export function buildRoomOptions(devices = [], currentRoom = "") {
  const seen = new Set(PRESET_ROOMS);
  const options = [...PRESET_ROOMS];
  const extras = [];
  const addCustom = (val) => {
    const r = String(val || "").trim();
    if (!r || seen.has(r)) return;
    seen.add(r);
    extras.push(r);
  };
  for (const d of Array.isArray(devices) ? devices : []) {
    addCustom(d?.room);
  }
  addCustom(currentRoom);
  extras.sort((a, b) => a.localeCompare(b, "zh-CN"));
  return [...options, ...extras];
}

function shellSingleQuote(val) {
  return `'${String(val ?? "").replace(/'/g, "'\\''")}'`;
}

function psSingleQuote(val) {
  return `'${String(val ?? "").replace(/'/g, "''")}'`;
}

/**
 * Pure helper: generate a safe one-line host collector command for macOS, Windows, or Linux.
 * Passes LAN_DEVICE_TOKEN via environment variable — NEVER puts the token in the URL.
 */
export function buildCollectorCommand({
  os = "macos",
  origin = "",
  deviceId = "",
  token = "<LAN_DEVICE_TOKEN>",
  withLanProbe = false,
} = {}) {
  const base = String(origin || "").trim().replace(/\/+$/, "");
  const id = String(deviceId || "").trim();
  const tok = String(token || "<LAN_DEVICE_TOKEN>").trim();
  const targetOs = os === "windows" || os === "linux" ? os : "macos";
  if (targetOs === "windows") {
    const scriptUrl = `${base}/scripts/report-windows.ps1`;
    const lanFlag = withLanProbe ? " -WithLanProbe" : "";
    return `$f = Join-Path $env:TEMP 'lan-report-windows.ps1'; Invoke-WebRequest -UseBasicParsing -Uri ${psSingleQuote(scriptUrl)} -OutFile $f; $env:LAN_DEVICE_TOKEN=${psSingleQuote(tok)}; try { & $f -PanelUrl ${psSingleQuote(base)} -DeviceId ${psSingleQuote(id)}${lanFlag} } finally { Remove-Item -Force -ErrorAction SilentlyContinue $f; Remove-Item Env:LAN_DEVICE_TOKEN -ErrorAction SilentlyContinue }`;
  }
  const scriptFile = targetOs === "linux" ? "report-linux.sh" : "report-macos.sh";
  const shellBin = targetOs === "linux" ? "sh" : "bash";
  const tmpFile = `/tmp/lan-${scriptFile}`;
  const scriptUrl = `${base}/scripts/${scriptFile}`;
  const lanFlag = withLanProbe && targetOs === "macos" ? " --with-lan-probe" : "";
  return `curl -fsSL ${shellSingleQuote(scriptUrl)} -o ${tmpFile} && LAN_DEVICE_TOKEN=${shellSingleQuote(tok)} ${shellBin} ${tmpFile} --panel ${shellSingleQuote(base)} --device ${shellSingleQuote(id)}${lanFlag}; rm -f ${tmpFile}`;
}

export function setDeviceDetailTab(deviceId, tabKey) {
  if (!deviceId || !tabKey) return;
  _deviceActiveTab.set(deviceId, tabKey);
}

function toneBadgeClass(tone) {
  if (tone === "ok") return "is-ok";
  if (tone === "err") return "is-err";
  if (tone === "warn") return "is-warn";
  if (tone === "accent") return "is-accent";
  return "";
}

function getServiceOriginMeta(svc) {
  const managed = svc?.managedSource || "";
  const source = svc?.source || "";
  if (managed === "linux-ssh-host" || source === "linux-ssh-host") {
    return { key: "ssh-host", cls: "is-ssh-host", label: "Linux 宿主", badgeCls: "is-ok" };
  }
  if (managed === "linux-ssh-docker" || source === "linux-ssh-docker") {
    return { key: "ssh-docker", cls: "is-ssh-docker", label: "容器采集", badgeCls: "" };
  }
  if (svc?.origin === "report" || (managed && managed !== "manual")) {
    return { key: "report", cls: "is-ssh-host", label: managed ? `报告 · ${managed}` : "报告采集", badgeCls: "" };
  }
  if (svc?.origin === "manual" || svc?.confirmation === "manual" || source === "手动登记") {
    return { key: "manual", cls: "is-manual", label: "手工", badgeCls: "is-accent" };
  }
  return { key: "unknown", cls: "", label: null, badgeCls: "" };
}

function getServiceStatusBadgeMeta(svc) {
  const info = classifyServiceHealth(svc);
  return {
    label: info.detailLabel,
    tone: info.tone,
    isUntested: info.kind === "running_untested" || info.kind === "registered" || info.kind === "unknown",
  };
}

function isServiceUntested(svc) {
  const checks = Array.isArray(svc?.checks) ? svc.checks : [];
  if (checks.length > 0 || isServiceFailed(svc)) return false;
  return svc?.state === "running" || svc?.state === "registered" || svc?.state === "unknown";
}

function getOpenSet(deviceId) {
  if (!_deviceOpenFolds.has(deviceId)) {
    _deviceOpenFolds.set(deviceId, new Set());
  }
  return _deviceOpenFolds.get(deviceId);
}

function buildFoldSection({ deviceId, foldKey, id, title, summaryBadge = null, summaryRight = null, defaultOpen = false, children = [] }) {
  const openSet = getOpenSet(deviceId);
  const isOpen = openSet.has(foldKey) || defaultOpen;
  const details = el("details", {
    class: "dd-fold",
    id: id || undefined,
    open: isOpen ? true : undefined,
  }, [
    el("summary", {}, [
      el("span", { class: "dd-fold-summary-left" }, [
        el("span", { text: title }),
        summaryBadge,
      ]),
      summaryRight ? el("span", { class: "dd-fold-summary-right", text: summaryRight }) : null,
    ]),
    el("div", { class: "dd-fold-body" }, children),
  ]);
  details.addEventListener("toggle", () => {
    if (details.open) openSet.add(foldKey);
    else openSet.delete(foldKey);
  });
  return details;
}

function scrollToSection(body, id, openFoldKey = null, deviceId = null) {
  const target = body.querySelector(`#${id}`);
  if (!target) return;
  if (target.tagName === "DETAILS") {
    target.open = true;
    if (openFoldKey && deviceId) getOpenSet(deviceId).add(openFoldKey);
  }
  target.scrollIntoView({ behavior: "smooth", block: "start" });
}

export function renderHopChain(path, { overview, onOpenDevice, compact = false } = {}) {
  const wrap = el("div", { class: "hop-chain" });
  const deviceMap = new Map((overview?.devices || []).map((d) => [d.id, d]));

  if (!path || !Array.isArray(path.hops) || path.hops.length === 0) {
    wrap.append(el("div", { class: "meta-row", text: "无逐跳观测数据，中间路径未知。" }));
    return wrap;
  }

  for (const hop of path.hops) {
    const st = checkStateInfo(hop.state);
    const ev = evidenceInfo(hop.evidence);
    const itemCls = [
      "hop-item",
      st.tone === "ok" ? "is-ok" : st.tone === "err" ? "is-err" : st.tone === "warn" ? "is-warn" : "",
      hop.evidence === "configured" || hop.evidence === "manual" ? "is-configured" : "",
    ]
      .filter(Boolean)
      .join(" ");

    const linkedDevice = hop.deviceId ? deviceMap.get(hop.deviceId) : null;

    wrap.append(
      el("div", { class: itemCls }, [
        el("div", { class: "hop-head" }, [
          el("span", { class: "hop-label", text: hop.label }),
          el("div", { class: "event-links" }, [
            el("span", { class: `badge ${toneBadgeClass(st.tone)}`, text: st.label }),
            el("span", { class: "badge", text: ev.label }),
          ]),
        ]),
        hop.detail ? el("div", { class: "hop-detail", text: hop.detail }) : null,
        el("div", { class: "hop-meta" }, [
          el("span", {
            text: `来源：${displayOrDash(hop.source, "未注明")} · ${hop.at ? formatDateTime(hop.at) : "时间未知"}`,
          }),
          linkedDevice && onOpenDevice && !compact
            ? el("button", {
                type: "button",
                class: "link-btn",
                text: `查看 ${linkedDevice.name}`,
                onClick: () => onOpenDevice(linkedDevice.id),
              })
            : null,
        ]),
      ]),
    );
  }
  return wrap;
}

export function renderDeviceDetail(body, {
  device,
  overview,
  serviceFilter,
  canWrite = false,
  canImport = false,
  sshEnabled = false,
  isLive = false,
  resolveZoneLabel = null,
  reports = null,
  reportsLoading = false,
  reportsError = null,
  deviceTokens = null,
  deviceTokensLoading = false,
  deviceTokensError = null,
  deviceTokenBusy = false,
  newlyIssuedToken = null,
  pendingConflicts = [],
  onServiceFilterChange,
  onOpenService,
  onTracePath,
  onOpenDevice,
  onOpenTopology,
  onInspectModel,
  onEditDevice,
  onConfirmDevice,
  onLinkDevice,
  onMergeDevice,
  onBindMac,
  onImportReport,
  onDeleteDevice,
  onAddService,
  onEditService,
  onDeleteService,
  onCreateDeviceToken,
  onRevokeDeviceToken,
  onDismissNewToken,
  onQuickRoomChange,
}) {
  clear(body);

  const st = discoveryPresenceMeta(device, false);
  const inv = inventoryInfo(device.inventory);
  const os = device.os || {};
  const osConf = osConfidenceInfo(os.confidence);
  const services = Array.isArray(device.services) ? device.services : [];
  const servicesCollected = typeof device.servicesCollected === "boolean"
    ? device.servicesCollected
    : device.inventory === "complete";
  const disc = device.discovery;
  const isPendingTerminal = Boolean(disc?.tracked && disc.confirmation === "pending");
  const devConflicts = Array.isArray(device.conflicts) ? device.conflicts : [];
  const sshElig = classifyDeviceOsEligibility(device);
  const addrs = Array.isArray(device.addresses) ? device.addresses : [];
  const displayName = resolveDeviceDisplayName(device);
  const primaryMac = disc?.macs?.[0]?.mac || null;
  const vendorLabel = disc?.vendor || null;
  const svcSummary = summarizeDeviceServices(device);
  const coreServices = services.filter((s) => classifyServiceTier(s) === "core");
  const systemServices = services.filter((s) => classifyServiceTier(s) !== "core");
  const allDevices = Array.isArray(overview?.devices) ? overview.devices : [];
  const mergeCandidates = allDevices.filter((d) => d.id !== device.id);
  const openBindCandidates = (Array.isArray(pendingConflicts) ? pendingConflicts : []).filter(
    (p) => p && p.mac && (Array.isArray(p.conflictDeviceIds) ? p.conflictDeviceIds.includes(device.id) : false),
  );

  // 1. Compact Fixed Header (model thumbnail, editable name, OS icon, IP, MAC + vendor, status)
  const modelPng = getModelPngPath(device);
  const heroMedia = modelPng
    ? el("div", { class: "dd-hero-media" }, [
        el("img", {
          src: modelPng,
          alt: `${displayName} 3D 模型渲染图`,
          loading: "eager",
        }),
      ])
    : buildPhotoBox(device, "lg", "dd-hero-media");

  const selfLive = device.selfLiveness || null;
  const selfLiveMeta = selfLivenessInfo(selfLive, device);
  const selfLiveAbnormal = Boolean(selfLiveMeta?.isAbnormal);
  const statusBadges = [
    el("span", { class: `badge ${toneBadgeClass(st.tone)}`, text: st.label }),
    selfLiveMeta?.badgeLabel
      ? el("span", {
          class: `badge ${toneBadgeClass(selfLiveMeta.tone)}`,
          text: selfLiveMeta.badgeLabel,
          title: selfLive?.message || selfLiveMeta.quickLabel,
        })
      : null,
    (device.freshness === "stale" || device.stale) && st.label !== "已过期" && st.label !== "观测过期"
      ? el("span", { class: "badge is-warn", text: "观测已过期" })
      : null,
    isPendingTerminal
      ? el("span", { class: "badge is-warn", text: "待确认" })
      : null,
  ];

  const lastObs = getDeviceLastObservedAt(device);
  const lastSeenStr = lastObs ? formatCompactTime(lastObs) : "未观测";
  const currentRoomVal = String(device.room || "").trim() || "未分配";
  const roomControl = (isLive && canWrite && !device.isProjected && onQuickRoomChange)
    ? el("select", {
        class: "select-compact dd-room-select",
        "aria-label": "快速分配房间",
        title: "快速调整设备所在房间与 3D 分区",
        onChange: (ev) => {
          const rawVal = String(ev.currentTarget.value || "未分配");
          const nextRoom = rawVal === "未分配" ? "" : rawVal;
          const nextZone = mapRoomToZone(nextRoom);
          onQuickRoomChange(device.id, nextRoom, nextZone, ev.currentTarget);
        },
      }, buildRoomOptions(allDevices, device.room).map((roomName) =>
        el("option", {
          value: roomName,
          selected: roomName === currentRoomVal ? true : undefined,
          text: roomName,
        }),
      ))
    : (device.room
        ? el("span", { class: "badge dd-room-badge", text: String(device.room).trim(), title: "所在房间" })
        : null);

  const connText = typeof device.connection === "string" ? device.connection.trim() : "";

  body.append(
    el("div", { class: "dd-hero" }, [
      heroMedia,
      el("div", { class: "dd-hero-body" }, [
        el("div", { class: "dd-title-row" }, [
          el("div", { class: "dd-name-wrap" }, [
            el("h3", { class: "dd-name", text: displayName, title: displayName !== device.name ? `${displayName}（${device.name}）` : device.name }),
            canWrite && onEditDevice
              ? el("button", {
                  type: "button",
                  class: "dd-edit-name-btn",
                  title: "编辑名称与信息",
                  "aria-label": "编辑名称与信息",
                  text: "编辑",
                  onClick: () => onEditDevice(device.id),
                })
              : null,
          ]),
          el("div", { class: "event-links" }, statusBadges),
        ]),
        renderDetailOsLine(device, { showPendingDetail: true }),
        el("div", { class: "dd-ip-line" }, [
          addrs.length > 0
            ? el("span", { class: "dd-ip-pill", text: addrs[0] })
            : el("span", { class: "dd-alias", text: "无 IP" }),
          connText
            ? el("span", {
                class: `badge conn-badge${connectionBadgeToneClass(connText)}`,
                text: connText,
                title: `接入方式：${connText}`,
              })
            : null,
          primaryMac
            ? el("span", { class: "dd-mac-pill mono", text: primaryMac })
            : null,
          vendorLabel
            ? el("span", { class: "badge dd-vendor-badge", text: vendorLabel, title: "IEEE OUI 厂商" })
            : null,
        ]),
        el("div", { class: "dd-meta-line" }, [
          roomControl,
          el("span", { class: "dd-alias mono", text: `观测：${lastSeenStr}` }),
          onInspectModel
            ? el("button", {
                type: "button",
                class: "link-btn",
                text: "3D 近看",
                onClick: (ev) => onInspectModel(device.id, ev.currentTarget),
              })
            : null,
          onOpenTopology
            ? el("button", {
                type: "button",
                class: "link-btn",
                text: "空间聚焦 →",
                onClick: () => onOpenTopology(device.id),
              })
            : null,
        ]),
      ]),
    ]),
  );

  // Build 5 tab panels
  const devMap = new Map(allDevices.map((d) => [d.id, d]));
  const relLinks = (overview?.links || []).filter((l) => l.from === device.id || l.to === device.id);
  const relPaths = (overview?.paths || []).filter(
    (p) => p.from === device.id || (p.hops || []).some((h) => h.deviceId === device.id),
  );
  const relEvents = (overview?.events || []).filter((e) => e.deviceId === device.id);
  const totalHist = (Array.isArray(reports) ? reports.length : 0) + relEvents.length;

  const TAB_DEFS = [
    ["overview", "概览"],
    ["services", svcSummary.coreCount > 0 ? `服务 (${svcSummary.coreCount})` : `服务 (${services.length})`],
    ["paths", "路径与探测"],
    ["system", "系统与硬件"],
    ["history", totalHist > 0 ? `历史 (${totalHist})` : "历史"],
  ];

  let activeTab = _deviceActiveTab.get(device.id) || "overview";
  if (!TAB_DEFS.some(([k]) => k === activeTab)) activeTab = "overview";

  const tabPanels = new Map();
  const tabButtons = new Map();

  const switchTab = (nextKey) => {
    activeTab = nextKey;
    _deviceActiveTab.set(device.id, nextKey);
    for (const [k, btn] of tabButtons.entries()) {
      const sel = k === nextKey;
      btn.classList.toggle("is-active", sel);
      btn.setAttribute("aria-selected", sel ? "true" : "false");
      btn.tabIndex = sel ? 0 : -1;
    }
    for (const [k, panel] of tabPanels.entries()) {
      panel.hidden = k !== nextKey;
    }
  };

  const tabList = el("div", { class: "dd-tabs", role: "tablist", "aria-label": "设备详情标签页" });
  TAB_DEFS.forEach(([key, label], idx) => {
    const isSel = key === activeTab;
    const btn = el("button", {
      type: "button",
      role: "tab",
      id: `dd-tab-${key}`,
      class: `dd-tab${isSel ? " is-active" : ""}`,
      "aria-selected": isSel ? "true" : "false",
      "aria-controls": `dd-panel-${key}`,
      tabindex: isSel ? "0" : "-1",
      text: label,
      onClick: () => switchTab(key),
    });
    btn.addEventListener("keydown", (ev) => {
      if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
        ev.preventDefault();
        const dir = ev.key === "ArrowRight" ? 1 : -1;
        const nextIdx = (idx + dir + TAB_DEFS.length) % TAB_DEFS.length;
        const nextKey = TAB_DEFS[nextIdx][0];
        switchTab(nextKey);
        tabButtons.get(nextKey)?.focus();
      }
    });
    tabButtons.set(key, btn);
    tabList.append(btn);
  });
  body.append(tabList);

  const makePanel = (key) => {
    const p = el("div", {
      class: "dd-tab-panel",
      id: `dd-panel-${key}`,
      role: "tabpanel",
      "aria-labelledby": `dd-tab-${key}`,
      hidden: key !== activeTab ? true : undefined,
    });
    tabPanels.set(key, p);
    body.append(p);
    return p;
  };

  const overviewPanel = makePanel("overview");
  const servicesPanel = makePanel("services");
  const pathsPanel = makePanel("paths");
  const systemPanel = makePanel("system");
  const historyPanel = makePanel("history");

  const isUnknownIdentityOrOs = Boolean(
    String(device.name || "").startsWith("未知终端")
    || !device.os?.confidence
    || device.os?.confidence === "unknown",
  );
  const showSshAutoIdentifyCard = isUnknownIdentityOrOs && sshElig.status !== "non_linux";
  const focusSshSection = () => {
    switchTab("system");
    requestAnimationFrame(() => {
      const sec = document.getElementById("dd-sec-ssh");
      if (sec && typeof sec.scrollIntoView === "function") {
        sec.scrollIntoView({ behavior: "smooth", block: "start" });
      }
      const target = sec?.querySelector?.("input:not([disabled]), select:not([disabled]), button:not([disabled])");
      if (target && typeof target.focus === "function") {
        target.focus({ preventScroll: true });
      }
    });
  };
  const createSshIdentifyCard = (compact = false) => el(
    "div",
    { class: `dd-ssh-identify-card${compact ? " is-compact" : ""}`, role: "region", "aria-label": "跨平台 SSH 自动识别" },
    [
      el("div", { class: "dd-ssh-identify-head" }, [
        createFlowUiIconEl("service-ssh", { sizeClass: "flow-ui-icon-section", allowLegacyFallback: false }),
        el("strong", { class: "dd-ssh-identify-title", text: "通过 SSH 自动识别硬件、系统与服务" }),
        el("span", { class: "badge is-accent", text: "Linux / macOS / Windows" }),
      ]),
      el("p", {
        class: "dd-ssh-identify-desc",
        text: "只读探测设备系统版本、硬件型号、IP 地址与监听服务；成功后自动确认未知终端身份。",
      }),
      el("div", { class: "drawer-action-bar" }, [
        el("button", {
          type: "button",
          class: "btn-primary is-sm",
          text: compact ? "定位到下方 SSH 表单 ↓" : "立即通过 SSH 自动识别 →",
          onClick: () => focusSshSection(),
        }),
      ]),
    ],
  );

  // ================= TAB 1: OVERVIEW =================
  if (showSshAutoIdentifyCard) {
    overviewPanel.append(createSshIdentifyCard(false));
  }
  if (isPendingTerminal && canWrite) {
    overviewPanel.append(
      el("div", { class: "dd-claim-banner", role: "region", "aria-label": "待确认终端处理" }, [
        el("div", { class: "dd-claim-title" }, [
          el("span", { text: "新发现终端 · 待确认身份" }),
          disc?.observedHostname ? el("span", { class: "badge mono", text: `线索：${disc.observedHostname}` }) : null,
        ]),
        el("div", {
          class: "dd-claim-desc",
          text: "确认后将保留为独立设备；若是已有设备的新地址，请选择「关联到已有设备」以避免重复登记。",
        }),
        el("div", { class: "drawer-action-bar" }, [
          onConfirmDevice
            ? el("button", {
                type: "button",
                class: "btn-primary is-sm",
                text: "确认为独立设备",
                onClick: () => onConfirmDevice(device.id),
              })
            : null,
          onLinkDevice
            ? el("button", {
                type: "button",
                class: "alert-btn",
                text: "关联到已有设备…",
                onClick: () => onLinkDevice(device.id),
              })
            : null,
        ]),
      ]),
    );
  }

  // 1-Click Bind MAC banner when open discovery_pending conflict mentions this device
  if (canWrite && onBindMac && openBindCandidates.length > 0) {
    for (const cand of openBindCandidates) {
      overviewPanel.append(
        el("div", { class: "dd-bind-mac-banner", role: "region", "aria-label": "一键绑定 MAC" }, [
          el("div", { class: "dd-claim-title" }, [
            el("span", { text: "检测到待确认 MAC 冲突" }),
            el("span", { class: "badge is-warn mono", text: cand.mac }),
          ]),
          el("div", {
            class: "dd-claim-desc",
            text: cand.message || `将 ${cand.mac}${(cand.addresses || []).length > 0 ? ` (${cand.addresses.join(", ")})` : ""} 绑定到「${displayName}」。`,
          }),
          el("div", { class: "drawer-action-bar" }, [
            el("button", {
              type: "button",
              class: "btn-primary is-sm",
              text: `一键绑定 MAC (${cand.mac})`,
              onClick: () => onBindMac(device.id, cand.mac, cand.id || null),
            }),
          ]),
        ]),
      );
    }
  }

  if (devConflicts.length > 0) {
    const cSec = el("section", { class: "drawer-section" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: `待核实冲突（${devConflicts.length} 项）` }),
        el("span", { class: "badge is-warn", text: "未自动覆盖" }),
      ]),
    ]);
    for (const c of devConflicts) {
      const text = typeof c === "string"
        ? c
        : c?.message || c?.detail || (c?.type === "address_reuse"
          ? `地址 ${c.address || ""} 与其他设备重复（${(c.deviceIds || []).join(", ")}），未自动合并。`
          : JSON.stringify(c));
      cSec.append(el("div", { class: "conflict-banner", text }));
    }
    overviewPanel.append(cSec);
  }

  overviewPanel.append(
    el("section", { class: "drawer-section" }, [
      el("h4", { class: "drawer-section-title", text: "身份与网络摘要" }),
      el("div", { class: "kv-grid" }, [
        kvItem("设备名称", device.name),
        displayName !== device.name ? kvItem("发现主机名", displayName, true) : null,
        kvItem("设备分组", displayOrDash(device.group, "智能设备")),
        kvItem("型号", displayOrDash(device.model, "未登记")),
        kvItem(
          "位置",
          typeof resolveZoneLabel === "function" && resolveZoneLabel(device)
            ? [resolveZoneLabel(device), device?.placement?.slot ? `摆位 ${String(device.placement.slot).trim()}` : ""].filter(Boolean).join(" · ")
            : formatPlacement(device, ZONE_LABEL_MAP),
        ),
        kvItem("主 IP", addrs[0] || "未登记", true),
        kvItem("MAC 地址", primaryMac || "无", true),
        vendorLabel ? kvItem("OUI 厂商", vendorLabel) : null,
        addrs.length > 1 ? kvItem("其他地址", addrs.slice(1).join("、"), true, true) : null,
        Array.isArray(device.aliases) && device.aliases.length > 0 ? kvItem("别名", device.aliases.join("、"), false, true) : null,
        device.notes ? kvItem("备注", device.notes, false, true) : null,
      ]),
    ]),
  );

  // Quick 1-Click Merge control when admin mode & other devices exist
  if (canWrite && onMergeDevice && mergeCandidates.length > 0) {
    const mergeSelectId = `dd-merge-select-${device.id}`;
    const mergeBtn = el("button", {
      type: "button",
      class: "alert-btn",
      disabled: true,
      text: "合并至此设备",
      onClick: () => {
        const srcId = mergeSelect.value;
        if (!srcId) return;
        onMergeDevice(device.id, srcId);
      },
    });
    const mergeSelect = el("select", {
      id: mergeSelectId,
      class: "select-compact dd-merge-select",
      "aria-label": "选择要合并进当前设备的重复设备",
      onChange: () => {
        mergeBtn.disabled = !mergeSelect.value;
      },
    }, [
      el("option", { value: "", text: "选择重复设备进行合并…" }),
      ...mergeCandidates.map((cand) => {
        const candName = resolveDeviceDisplayName(cand);
        const candIp = cand.addresses?.[0] || cand.discovery?.macs?.[0]?.mac || cand.id;
        return el("option", {
          value: cand.id,
          text: `${candName} (${candIp})`,
        });
      }),
    ]);
    overviewPanel.append(
      el("section", { class: "drawer-section dd-merge-box" }, [
        el("div", { class: "drawer-section-head" }, [
          el("h4", { class: "drawer-section-title", text: "一键合并重复设备" }),
          el("span", { class: "badge", text: "可撤销" }),
        ]),
        el("div", { class: "dd-alias", text: `将选中的重复记录并入「${displayName}」，保留当前设备名称与系统信息；合并后支持一键撤销。` }),
        el("div", { class: "dd-merge-controls" }, [
          el("label", { class: "sr-only", for: mergeSelectId, text: "选择要合并的设备" }),
          mergeSelect,
          mergeBtn,
        ]),
      ]),
    );
  }

  if (canWrite || canImport) {
    overviewPanel.append(
      el("div", { class: "dd-actions-bar" }, [
        canWrite && onEditDevice
          ? el("button", {
              type: "button",
              class: "btn-primary is-sm",
              text: "编辑设备",
              onClick: () => onEditDevice(device.id),
            })
          : null,
        canImport && onImportReport
          ? el("button", {
              type: "button",
              class: "alert-btn",
              text: "导入报告",
              onClick: () => onImportReport(device.id),
            })
          : null,
        el("span", { class: "dd-actions-spacer" }),
        canWrite && onDeleteDevice
          ? el("button", {
              type: "button",
              class: "btn-danger is-sm",
              text: "删除",
              onClick: () => onDeleteDevice(device.id),
            })
          : null,
      ]),
    );
  } else if (isLive) {
    overviewPanel.append(
      el("div", { class: "passive-note", text: "当前为只读模式，如需编辑、合并或绑定 MAC，请先解锁管理权限。" }),
    );
  }

  // ================= TAB 2: SERVICES (3-TIER CURATION) =================
  const svcSection = el("section", { class: "drawer-section", id: "dd-sec-services" });
  const filterKey = serviceFilter || "all";
  const countMap = {
    all: coreServices.length,
    running: coreServices.filter((s) => s.state === "running").length,
    idle: services.filter((s) => s.state === "idle").length,
    completed: services.filter((s) => s.state === "completed").length,
    stopped: coreServices.filter((s) => s.state === "stopped").length,
    anomaly: services.filter((s) => isServiceFailed(s)).length,
    untested: coreServices.filter(isServiceUntested).length,
    stale: coreServices.filter(isServiceStale).length,
    pinned: coreServices.filter((s) => s.pinned).length,
  };

  const svcTitleText = !servicesCollected && services.length === 0
    ? "服务 · 未采集"
    : servicesCollected && services.length === 0
      ? "服务 · 已采集 0 项"
      : `核心服务与应用（${coreServices.length} 项）`;

  svcSection.append(
    el("div", { class: "drawer-section-head" }, [
      el("div", { class: "event-links" }, [
        el("h4", { class: "drawer-section-title", text: svcTitleText }),
        el("span", { class: `badge ${toneBadgeClass(inv.tone)}`, text: inv.label }),
      ]),
      canWrite && onAddService
        ? el("button", {
            type: "button",
            class: "alert-btn",
            text: "+ 手工登记",
            onClick: () => onAddService(device.id),
          })
        : null,
    ]),
  );

  const renderSingleServiceCard = (svc, { promotedFromSystem = false } = {}) => {
    const stBadge = getServiceStatusBadgeMeta(svc);
    const originMeta = getServiceOriginMeta(svc);
    const failed = isServiceFailed(svc);
    const stale = isServiceStale(svc);
    const isContainer = svc.environment === "容器";
    const safeOpenUrl = isSafeHttpEndpoint(svc.endpoint);

    const itemCls = [
      "dd-svc-item",
      originMeta.cls,
      failed ? "is-err" : stale ? "is-warn" : "",
    ].filter(Boolean).join(" ");

    const checksRow = el("div", { class: "service-checks-mini" });
    for (const c of svc.checks || []) {
      const cm = checkStateInfo(c.state);
      const lat = typeof c.latencyMs === "number" && Number.isFinite(c.latencyMs) ? ` ${formatLatencyMs(c.latencyMs)}` : "";
      checksRow.append(
        el("span", {
          class: `badge ${toneBadgeClass(cm.tone)}`,
          text: `${c.location}：${cm.label}${lat}`,
        }),
      );
    }
    const matchedProbe = findMatchingProbe(overview, {
      deviceId: device.id,
      serviceName: svc.name,
      serviceId: svc.id,
    });
    const probeHistory = Array.isArray(svc.probeHistory) && svc.probeHistory.length > 0
      ? svc.probeHistory
      : Array.isArray(matchedProbe?.history) && matchedProbe.history.length > 0
        ? matchedProbe.history
        : null;
    const hbRow = probeHistory
      ? el("div", { class: "dd-svc-hb-row" }, [
          renderHeartbeatStrip(probeHistory, { maxBars: 12, label: `${svc.name} 探测历史` }),
          matchedProbe && typeof matchedProbe.latencyMs === "number"
            ? el("span", { class: "badge mono", text: formatLatencyMs(matchedProbe.latencyMs) })
            : null,
        ])
      : null;

    const obsParts = [
      svc.source ? `来源：${svc.source}` : "来源未知",
      svc.at ? formatCompactTime(svc.at) : "时间未知",
    ];

    return el("div", { class: itemCls }, [
      el(
        "button",
        {
          type: "button",
          class: "dd-svc-row-btn",
          onClick: () => onOpenService(device.id, svc.id),
        },
        [
          el("div", { class: "dd-svc-main" }, [
            el("div", { class: "dd-svc-title" }, [
              (() => {
                const svcUiKey = resolveServiceFlowUiKey(svc);
                return svcUiKey ? createFlowUiIconEl(svcUiKey, { sizeClass: "flow-ui-icon-service" }) : null;
              })(),
              el("span", { text: svc.name }),
              svc.pinned ? el("span", { class: "badge is-accent", text: "置顶" }) : null,
              promotedFromSystem ? el("span", { class: "badge is-err", text: "故障置顶" }) : null,
              svc.environment
                ? el("span", { class: `dd-env-pill${isContainer ? " is-container" : ""}`, text: svc.environment })
                : null,
              originMeta.label
                ? el("span", { class: `badge ${originMeta.badgeCls}`, text: originMeta.label })
                : null,
            ]),
            el("div", {
              class: "dd-svc-sub mono",
              text: [svc.type, svc.version ? `v${svc.version}` : null, svc.endpoint].filter(Boolean).join(" · ") || "无入口信息",
            }),
            (svc.checks || []).length > 0 ? checksRow : null,
            hbRow,
          ]),
          el("div", { class: "dd-svc-side" }, [
            el("span", { class: `badge ${toneBadgeClass(stBadge.tone)}`, text: stBadge.label }),
            el("span", { class: "dd-alias", text: "详情 ›" }),
          ]),
        ],
      ),
      el("div", { class: "dd-svc-footer" }, [
        el("span", { text: obsParts.join(" · ") }),
        el("span", { class: "event-links" }, [
          safeOpenUrl
            ? el("a", {
                class: "dd-svc-open-link",
                href: safeOpenUrl,
                target: "_blank",
                rel: "noopener noreferrer",
                text: "打开 ↗",
                onClick: (ev) => ev.stopPropagation(),
              })
            : null,
          canWrite && onEditService
            ? el("button", { type: "button", class: "link-btn", text: "编辑", onClick: () => onEditService(device.id, svc.id) })
            : null,
          canWrite && onDeleteService
            ? el("button", { type: "button", class: "link-btn is-danger-link", text: "删除", onClick: () => onDeleteService(device.id, svc.id) })
            : null,
        ]),
      ]),
    ]);
  };

  if (services.length === 0) {
    const canJumpSsh = sshElig.status !== "non_linux" && isLive && canWrite && sshEnabled;
    if (servicesCollected) {
      svcSection.append(
        el("div", { class: "dd-svc-empty is-collected-zero" }, [
          el("div", { class: "dd-svc-empty-title", text: "已确认采集完成，当前为 0 项服务" }),
          el("div", {
            text: [
              device.servicesSource ? `来源：${device.servicesSource}` : null,
              device.servicesCollectedAt ? `观测：${formatDateTime(device.servicesCollectedAt)}` : null,
              "这表示主机上未检出目标服务，不等同于采集失败。",
            ].filter(Boolean).join(" · "),
          }),
          el("div", { class: "event-links" }, [
            canJumpSsh
              ? el("button", {
                  type: "button",
                  class: "alert-btn",
                  text: "前往 SSH 采集 →",
                  onClick: () => switchTab("system"),
                })
              : null,
            canWrite && onAddService
              ? el("button", {
                  type: "button",
                  class: "link-btn",
                  text: "+ 登记手工服务",
                  onClick: () => onAddService(device.id),
                })
              : null,
          ]),
        ]),
      );
    } else {
      svcSection.append(
        el("div", { class: "dd-svc-empty" }, [
          el("div", { class: "dd-svc-empty-title", text: "暂无服务数据（未采集）" }),
          el("div", {
            text: sshElig.status === "non_linux"
              ? "非 Linux 设备无需 SSH 采集；如需记录常用入口，可手工登记服务。"
              : canJumpSsh
                ? "可通过「系统与硬件」标签页中的 Linux SSH 只读采集获取宿主/容器服务，或手工登记。"
                : "当前尚未采集该设备服务，不显示虚假可用状态。",
          }),
          el("div", { class: "event-links" }, [
            canJumpSsh
              ? el("button", {
                  type: "button",
                  class: "btn-primary is-sm",
                  text: "前往 SSH 采集 →",
                  onClick: () => switchTab("system"),
                })
              : null,
            canWrite && onAddService
              ? el("button", {
                  type: "button",
                  class: "alert-btn",
                  text: "+ 手工登记服务",
                  onClick: () => onAddService(device.id),
                })
              : null,
          ]),
        ]),
      );
    }
  } else {
    const searchInputId = `dd-svc-search-${device.id}`;
    const coreListWrap = el("div", { class: "dd-svc-list" });
    const countNote = el("div", { class: "dd-alias" });
    const searchValInit = _deviceServiceSearch.get(device.id) || "";

    const renderCoreRows = (queryText) => {
      clear(coreListWrap);
      const q = String(queryText || "").trim().toLowerCase();
      const filtered = coreServices.filter((s) => {
        if (filterKey === "anomaly" && !isServiceFailed(s)) return false;
        if (filterKey === "running" && s.state !== "running") return false;
        if (filterKey === "idle" && s.state !== "idle") return false;
        if (filterKey === "completed" && s.state !== "completed") return false;
        if (filterKey === "stopped" && s.state !== "stopped") return false;
        if (filterKey === "untested" && !isServiceUntested(s)) return false;
        if (filterKey === "stale" && !isServiceStale(s)) return false;
        if (filterKey === "pinned" && !s.pinned) return false;
        if (q && !matchServiceSearch(s, q)) return false;
        return true;
      });

      countNote.textContent = q || filterKey !== "all"
        ? `核心服务匹配 ${filtered.length} / ${coreServices.length} 项`
        : "";

      if (filtered.length === 0) {
        coreListWrap.append(
          el("div", { class: "dd-svc-empty" }, [
            el("div", {
              text: coreServices.length === 0
                ? "当前无核心应用服务（系统单元见下方折叠区）。"
                : "当前搜索或筛选条件下无匹配核心服务。",
            }),
            q || filterKey !== "all"
              ? el("div", { class: "event-links" }, [
                  el("button", {
                    type: "button",
                    class: "link-btn",
                    text: "清空搜索与筛选",
                    onClick: () => {
                      _deviceServiceSearch.set(device.id, "");
                      searchInput.value = "";
                      if (filterKey !== "all") onServiceFilterChange("all");
                      else renderCoreRows("");
                    },
                  }),
                ])
              : null,
          ]),
        );
        return;
      }

      for (const svc of filtered) {
        const promoted = (svc.type === "系统服务" || svc.tier === "system") && isServiceFailed(svc);
        coreListWrap.append(renderSingleServiceCard(svc, { promotedFromSystem: promoted }));
      }
    };

    const searchInput = el("input", {
      type: "search",
      id: searchInputId,
      class: "dd-svc-search",
      placeholder: "搜索核心服务、入口、端口…",
      autocomplete: "off",
      value: searchValInit,
      onInput: (e) => {
        _deviceServiceSearch.set(device.id, e.target.value);
        renderCoreRows(e.target.value);
      },
    });

    const filterDefs = [
      ["all", "核心全部"],
      ["anomaly", "异常"],
      ["running", "运行中"],
      ["stopped", "已停止"],
      ["untested", "未测访问"],
      ["stale", "过期"],
      ...(countMap.pinned > 0 ? [["pinned", "置顶"]] : []),
    ];

    svcSection.append(
      el("div", { class: "dd-svc-toolbar" }, [
        el("div", { class: "dd-svc-search-row" }, [
          el("label", { class: "sr-only", for: searchInputId, text: "搜索当前设备核心服务" }),
          searchInput,
        ]),
        el("div", { class: "dd-svc-chips", role: "group", "aria-label": "按服务状态筛选" },
          filterDefs.map(([val, label]) =>
            el("button", {
              type: "button",
              class: `chip is-mini${filterKey === val ? " is-active" : ""}`,
              "aria-pressed": filterKey === val ? "true" : "false",
              onClick: () => onServiceFilterChange(val),
            }, [
              el("span", { text: label }),
              el("span", { class: "dd-chip-count", text: String(countMap[val] ?? 0) }),
            ]),
          ),
        ),
        countNote,
      ]),
      coreListWrap,
    );
    renderCoreRows(searchValInit);

    // Tier 3: System Units collapsed by default with inline search
    if (systemServices.length > 0) {
      const sysTotal = svcSummary.systemCount || systemServices.length;
      const sysFailed = svcSummary.systemFailedCount;
      const sysRunning = svcSummary.systemRunningCount;
      const sysIdle = svcSummary.systemIdleCount;
      const sysCompleted = svcSummary.systemCompletedCount;
      const summaryParts = [
        String(sysTotal),
        `${sysFailed} 失败`,
        `${sysRunning} 运行`,
        `${sysIdle} 空闲`,
      ];
      if (sysCompleted > 0) summaryParts.push(`${sysCompleted} 已完成`);

      const sysSearchId = `dd-sys-search-${device.id}`;
      const sysListWrap = el("div", { class: "dd-svc-list dd-sys-list" });
      const sysSearchInit = _deviceSystemSearch.get(device.id) || "";
      const isSysOpen = Boolean(_deviceSystemExpanded.get(device.id));

      const renderSystemRows = (qText) => {
        clear(sysListWrap);
        const q = String(qText || "").trim().toLowerCase();
        const filteredSys = q ? systemServices.filter((s) => matchServiceSearch(s, q)) : systemServices;
        if (filteredSys.length === 0) {
          sysListWrap.append(el("div", { class: "dd-alias", text: "无匹配的系统单元。" }));
          return;
        }
        for (const svc of filteredSys) {
          sysListWrap.append(renderSingleServiceCard(svc));
        }
      };

      const sysSearchInput = el("input", {
        type: "search",
        id: sysSearchId,
        class: "dd-svc-search",
        placeholder: `在 ${systemServices.length} 个系统单元中搜索…`,
        autocomplete: "off",
        value: sysSearchInit,
        onInput: (e) => {
          _deviceSystemSearch.set(device.id, e.target.value);
          renderSystemRows(e.target.value);
        },
      });

      const sysDetails = el("details", {
        class: "dd-tier-system",
        open: isSysOpen ? true : undefined,
      }, [
        el("summary", { class: "dd-tier-system-summary" }, [
          el("span", { text: `系统单元 (${summaryParts.join(" · ")})` }),
          el("span", { class: "frm-fold-meta", text: "默认折叠" }),
        ]),
        el("div", { class: "dd-tier-system-body" }, [
          el("label", { class: "sr-only", for: sysSearchId, text: "搜索系统单元" }),
          sysSearchInput,
          sysListWrap,
        ]),
      ]);
      sysDetails.addEventListener("toggle", () => {
        _deviceSystemExpanded.set(device.id, sysDetails.open);
      });
      renderSystemRows(sysSearchInit);
      svcSection.append(sysDetails);
    }
  }
  servicesPanel.append(svcSection);

  // ================= TAB 3: PATHS & PROBES =================
  const accessSlot = el("div", {
    class: "dd-access-slot",
    dataset: { deviceId: device.id, roleAccessSlot: "router-proxy" },
  });
  const accessHooks = Array.isArray(window.LAN_ROLE_ACCESS_HOOKS) ? window.LAN_ROLE_ACCESS_HOOKS : [];
  for (const hook of accessHooks) {
    if (hook && typeof hook.render === "function") {
      try {
        hook.render({
          container: accessSlot,
          device,
          overview,
          canWrite,
          isLive,
          onOpenDevice,
          onTracePath,
        });
      } catch (err) {
        accessSlot.append(el("div", { class: "conflict-banner", text: `接入关系模块渲染失败：${err?.message || err}` }));
      }
    }
  }
  const hasQuickAccessFacts = Boolean(device.connection || device.gateway || device.dns);
  pathsPanel.append(
    el("section", { class: "dd-access-wrap", id: "dd-sec-access" }, [
      accessSlot,
      hasQuickAccessFacts
        ? el("div", { class: "dd-meta-line" }, [
            device.connection ? el("span", { text: `接入：${device.connection}` }) : null,
            device.gateway ? el("span", { class: "mono", text: `网关：${device.gateway}` }) : null,
            device.dns ? el("span", { class: "mono", text: `DNS：${device.dns}` }) : null,
          ])
        : null,
    ]),
  );
  window.dispatchEvent(new CustomEvent("lan:device-access-rendered", {
    detail: { device, overview, container: accessSlot, canWrite, isLive, onOpenDevice, onTracePath },
  }));

  if (relLinks.length > 0 || relPaths.length > 0) {
    const linkSec = el("section", { class: "drawer-section", id: "dd-sec-links" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: "接入关系与关联路径" }),
        el("span", { class: "badge", text: `${relLinks.length} 关系 · ${relPaths.length} 路径` }),
      ]),
    ]);
    for (const l of relLinks) {
      const isOut = l.from === device.id;
      const peerId = isOut ? l.to : l.from;
      const peer = devMap.get(peerId);
      const ev = evidenceInfo(l.evidence);
      linkSec.append(
        el("div", { class: "link-rel-row" }, [
          el("div", { class: "link-rel-main" }, [
            el("div", { class: "event-links" }, [
              el("span", { class: "badge", text: isOut ? "下游 →" : "← 上游" }),
              el("strong", { text: peer ? resolveDeviceDisplayName(peer) : peerId }),
              el("span", { class: `badge ${l.evidence === "observed" ? "is-ok" : l.evidence === "manual" ? "is-accent" : ""}`, text: ev.label }),
            ]),
            el("div", {
              class: "hop-meta",
              text: [l.label || null, l.source ? `来源：${l.source}` : null, l.at ? formatDateTime(l.at) : null].filter(Boolean).join(" · ") || "未标注细节",
            }),
          ]),
          peer && onOpenDevice
            ? el("button", { type: "button", class: "link-btn", text: "查看 →", onClick: () => onOpenDevice(peer.id) })
            : null,
        ]),
      );
    }
    for (const p of relPaths) {
      const stMeta = checkStateInfo(p.state);
      linkSec.append(
        el(
          "button",
          {
            type: "button",
            class: `path-card${stMeta.tone === "err" ? " is-err" : ""}`,
            onClick: () => onTracePath(p.id),
          },
          [
            el("div", { class: "path-card-head" }, [
              el("span", { class: "path-card-name", text: p.name }),
              el("span", { class: `badge ${toneBadgeClass(stMeta.tone)}`, text: stMeta.label }),
            ]),
            el("div", {
              class: "path-card-meta",
              text: `${TOPO_VIEW_LABELS[p.view] || p.view} · ${p.protocol || "未标注协议"} → ${displayOrDash(p.target, "未知目标")}`,
            }),
          ],
        ),
      );
    }
    pathsPanel.append(linkSec);
  } else if (accessHooks.length === 0) {
    pathsPanel.append(el("div", { class: "passive-note", text: "暂无关联链路或探测路径数据。" }));
  }

  // Live probe heartbeat history targeting this device (v0.4.0)
  const devProbes = Array.isArray(overview?.probes?.probes)
    ? overview.probes.probes.filter((p) => p.targetDeviceId === device.id)
    : [];
  if (devProbes.length > 0) {
    const probeSec = el("section", { class: "drawer-section" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: `实时探测心跳（${devProbes.length} 项）` }),
        overview.probes.vantage
          ? el("span", { class: "badge", text: overview.probes.vantage === "host" ? "本机探测" : overview.probes.vantage === "lan" ? "LAN 探测" : overview.probes.vantage })
          : null,
      ]),
    ]);
    for (const pr of devProbes) {
      const pTone = pr.state === "ok" ? "is-ok" : pr.state === "failed" ? "is-err" : pr.state === "warn" ? "is-warn" : "";
      probeSec.append(
        el("div", { class: `check-card dd-probe-hb-card ${pTone}` }, [
          el("div", { class: "check-head" }, [
            el("span", { class: "check-loc", text: pr.label || pr.serviceName || pr.id }),
            el("div", { class: "event-links" }, [
              typeof pr.latencyMs === "number" ? el("span", { class: "badge mono", text: formatLatencyMs(pr.latencyMs) }) : null,
              el("span", { class: `badge ${pTone}`, text: pr.state === "ok" ? "正常" : pr.state === "failed" ? "异常" : pr.state === "warn" ? "告警" : "未知" }),
            ]),
          ]),
          el("div", { class: "dd-svc-hb-row" }, [
            renderHeartbeatStrip(pr.history, { maxBars: 12, label: `${pr.label || pr.id} 探测历史` }),
            pr.target ? el("span", { class: "check-meta mono", text: pr.target }) : null,
          ]),
          pr.detail ? el("div", { class: "check-detail", text: pr.detail }) : null,
        ]),
      );
    }
    pathsPanel.prepend(probeSec);
  }

  // External LAN / remote vantage probes (v1.0.0)
  const allExtProbes = Array.isArray(overview?.probes?.externalProbes)
    ? overview.probes.externalProbes
    : [];
  const devExtProbes = allExtProbes.filter(
    (p) => p && (p.targetDeviceId === device.id || p.sourceDeviceId === device.id || (!p.targetDeviceId && !p.sourceDeviceId)),
  );
  if (devExtProbes.length > 0) {
    const extSec = el("section", { class: "drawer-section" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: "外部终端探测 (LAN / 远端)" }),
        el("span", { class: "badge mono", text: `${devExtProbes.length} 项` }),
      ]),
    ]);
    for (const pr of devExtProbes) {
      const pTone = pr.state === "ok" ? "is-ok" : pr.state === "failed" || pr.state === "err" ? "is-err" : pr.state === "warn" ? "is-warn" : "";
      const vantageText = formatExternalVantageLabel(pr.vantage);
      const srcDev = pr.sourceDeviceId ? devMap.get(pr.sourceDeviceId) : null;
      const srcText = srcDev ? resolveDeviceDisplayName(srcDev) : pr.sourceDeviceId;
      extSec.append(
        el("div", { class: `check-card dd-probe-hb-card dd-ext-probe-card ${pTone}` }, [
          el("div", { class: "check-head" }, [
            el("span", { class: "check-loc", text: pr.label || pr.serviceName || pr.id || "外部探测" }),
            el("div", { class: "event-links" }, [
              el("span", {
                class: `badge dd-vantage-badge ${pr.vantage === "remote" ? "is-remote" : "is-lan"}`,
                text: vantageText,
              }),
              typeof pr.latencyMs === "number" && Number.isFinite(pr.latencyMs)
                ? el("span", { class: "badge mono", text: formatLatencyMs(pr.latencyMs) })
                : null,
              el("span", {
                class: `badge ${pTone}`,
                text: pr.state === "ok" ? "正常" : pr.state === "failed" || pr.state === "err" ? "异常" : pr.state === "warn" ? "告警" : "未知",
              }),
            ]),
          ]),
          el("div", { class: "dd-ext-probe-meta" }, [
            srcText ? el("span", { class: "check-meta", text: `来自：${srcText}` }) : null,
            pr.target ? el("span", { class: "check-meta mono", text: pr.target }) : null,
            pr.at ? el("span", { class: "check-meta mono", text: formatCompactTime(pr.at) }) : null,
          ]),
          pr.detail ? el("div", { class: "check-detail", text: pr.detail }) : null,
        ]),
      );
    }
    pathsPanel.prepend(extSec);
  }

  // ================= TAB 4: SYSTEM & HARDWARE =================
  const osChildren = [
    el("div", { class: "kv-grid" }, [
      kvItem("系统名称", displayOrDash(os.name || (os.confidence === "pending" ? os.candidate : null), "未知")),
      kvItem("发行版本", displayOrDash(os.version, "未采集/未知")),
      os.edition ? kvItem("版本分支", os.edition) : null,
      os.release ? kvItem("Release", os.release) : null,
      kvItem("构建号", displayOrDash(os.build, "未知"), true),
      kvItem("内核版本", displayOrDash(os.kernel, "未知"), true),
      kvItem("操作系统架构", displayOrDash(os.arch, "未知"), true),
      kvItem("CPU 架构", displayOrDash(os.cpuArch, "未知"), true),
      os.processArch ? kvItem("进程架构", os.processArch, true) : null,
      os.productType !== null && os.productType !== undefined ? kvItem("产品类型", String(os.productType), true) : null,
      (device.hardwareModel || os.hardwareModel)
        ? kvItem("硬件标识（参考）", device.hardwareModel || os.hardwareModel, true, true)
        : null,
      vendorLabel ? kvItem("OUI 厂商", vendorLabel) : null,
      kvItem("来源依据", displayOrDash(os.source, "未注明"), false, true),
      kvItem("采集时间", os.at ? formatDateTime(os.at) : "未知", true, true),
      typeof device.revision === "number" ? kvItem("记录版本", `rev ${device.revision}`, true) : null,
    ]),
  ];
  if (os.confidence === "unknown" && os.candidate) {
    osChildren.push(el("div", { class: "meta-row", text: `参考系统：${os.candidate}` }));
  }
  const hasOsConflicts = Array.isArray(os.conflicts) && os.conflicts.length > 0;
  if (hasOsConflicts) {
    for (const c of os.conflicts) {
      osChildren.push(el("div", { class: "conflict-banner", text: typeof c === "string" ? c : c?.message || JSON.stringify(c) }));
    }
  }
  systemPanel.append(
    el("section", { class: "drawer-section", id: "dd-sec-os" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: "操作系统与硬件证据" }),
        el("span", { class: `badge ${toneBadgeClass(osConf.tone)}`, text: osConf.label }),
      ]),
      ...osChildren,
    ]),
  );

  if (showSshAutoIdentifyCard) {
    systemPanel.append(createSshIdentifyCard(true));
  }

  // Layer-2 Multi-OS SSH Auto-Identify & Collection Integration Slot
  const layer2Slot = el("div", {
    class: "layer2-ssh-slot",
    dataset: { deviceId: device.id, layer2Slot: "linux-ssh" },
  });
  const registeredAddons = Array.isArray(window.LAN_LAYER2_HOOKS) ? window.LAN_LAYER2_HOOKS : [];
  const layer2BadgeText = registeredAddons.length === 0
    ? "未接入"
    : sshElig.status === "non_linux"
      ? "移动端"
      : !sshEnabled
        ? "默认禁用"
        : device.sshBinding?.status === "needs_reconfirm"
          ? "指纹待重确认"
          : device.sshBinding?.status === "active"
            ? (Number(device.sshBinding?.autoPollSeconds) > 0 ? "已绑定 · 自动巡检" : "已绑定")
            : sshElig.status === "unknown"
              ? "可自动识别"
              : "待绑定指纹";
  const layer2Tone = device.sshBinding?.status === "needs_reconfirm"
    ? "is-warn"
    : (sshEnabled && sshElig.status !== "non_linux" && device.sshBinding?.status === "active" ? "is-ok" : "");

  systemPanel.append(
    el("section", { class: "drawer-section", id: "dd-sec-ssh" }, [
      sshElig.status === "non_linux"
        ? null
        : el("div", { class: "drawer-section-head" }, [
            el("h4", { class: "drawer-section-title dd-sec-title-with-icon" }, [
              createFlowUiIconEl("service-ssh", { sizeClass: "flow-ui-icon-section", allowLegacyFallback: false }),
              el("span", { text: "第二层 · 跨平台 SSH 自动识别（Linux / macOS / Windows OpenSSH）" }),
            ]),
            el("span", { class: `badge ${layer2Tone}`, text: layer2BadgeText }),
          ]),
      layer2Slot,
    ]),
  );
  if (registeredAddons.length === 0) {
    layer2Slot.append(
      el("div", {
        class: "passive-note",
        text: "第二层跨平台 SSH 模块尚未接入，当前仅展示第一层观测与手工服务。",
      }),
    );
  } else {
    for (const addon of registeredAddons) {
      if (addon && typeof addon.render === "function") {
        try {
          addon.render({ container: layer2Slot, device, canWrite, isLive, sshEnabled, apiBase: "/api" });
        } catch (err) {
          layer2Slot.append(el("div", { class: "conflict-banner", text: `第二层模块渲染失败：${err?.message || err}` }));
        }
      }
    }
  }
  window.dispatchEvent(new CustomEvent("lan:device-detail-rendered", {
    detail: { device, container: layer2Slot, canWrite, isLive, sshEnabled, apiBase: "/api" },
  }));

  // v0.5.0 Cross-Platform Host Collector Wizard (admin live mode, non-projected devices only)
  if (isLive && canWrite && !device.isProjected) {
    const selectedOs = _deviceCollectorOs.get(device.id) || (
      String(device.os?.id || "").toLowerCase().includes("win") ? "windows"
        : String(device.os?.id || "").toLowerCase().includes("mac") || String(device.os?.name || "").toLowerCase().includes("mac") ? "macos"
          : "linux"
    );
    const origin = (typeof window !== "undefined" && window.location?.origin) ? window.location.origin : "";
    const osTabs = [
      ["macos", "macOS"],
      ["windows", "Windows"],
      ["linux", "Linux"],
    ];
    let currentOs = selectedOs;
    let withLanProbe = Boolean(_deviceCollectorLanProbe.get(device.id));
    const activeTokens = Array.isArray(deviceTokens) ? deviceTokens.filter((t) => !t.revokedAt) : [];
    const renderCmd = () => buildCollectorCommand({
      os: currentOs,
      origin,
      deviceId: device.id,
      token: newlyIssuedToken?.token || "<LAN_DEVICE_TOKEN>",
      withLanProbe: (currentOs === "macos" || currentOs === "windows") ? withLanProbe : false,
    });
    const cmdTextEl = el("code", {
      class: "collector-cmd-code mono",
      text: renderCmd(),
    });
    const lanProbeCheckbox = el("input", {
      type: "checkbox",
      class: "collector-lan-probe-input",
      checked: withLanProbe ? true : undefined,
      onChange: (ev) => {
        withLanProbe = Boolean(ev.currentTarget.checked);
        _deviceCollectorLanProbe.set(device.id, withLanProbe);
        cmdTextEl.textContent = renderCmd();
      },
    });
    const lanProbeOptRow = el("label", {
      class: "collector-lan-probe-opt",
      hidden: !(currentOs === "macos" || currentOs === "windows") ? true : undefined,
    }, [
      lanProbeCheckbox,
      el("span", { text: "同时上报局域网视角探测（--with-lan-probe）" }),
    ]);
    const copyBtn = el("button", {
      type: "button",
      class: "btn-primary is-sm",
      text: "复制命令",
      onClick: async () => {
        const text = cmdTextEl.textContent || "";
        try {
          if (navigator?.clipboard?.writeText) {
            await navigator.clipboard.writeText(text);
          } else {
            throw new Error("clipboard unavailable");
          }
          copyBtn.textContent = "已复制";
          window.setTimeout(() => { copyBtn.textContent = "复制命令"; }, 1800);
        } catch {
          copyBtn.textContent = "请手动选择复制";
          window.setTimeout(() => { copyBtn.textContent = "复制命令"; }, 2200);
        }
      },
    });
    const osTabBtns = osTabs.map(([key, label]) =>
      el("button", {
        type: "button",
        role: "tab",
        class: `chip is-mini${currentOs === key ? " is-active" : ""}`,
        "aria-selected": currentOs === key ? "true" : "false",
        text: label,
        onClick: () => {
          currentOs = key;
          _deviceCollectorOs.set(device.id, key);
          for (const b of osTabBtns) {
            const active = b.dataset.os === key;
            b.classList.toggle("is-active", active);
            b.setAttribute("aria-selected", active ? "true" : "false");
          }
          lanProbeOptRow.hidden = !(key === "macos" || key === "windows");
          cmdTextEl.textContent = renderCmd();
        },
      }),
    );
    osTabBtns.forEach((b, i) => { b.dataset.os = osTabs[i][0]; });

    let labelDraft = `${resolveDeviceDisplayName(device)} 只读采集`;
    const labelInput = el("input", {
      type: "text",
      class: "form-input collector-label-input",
      placeholder: "令牌备注（如：Mac mini 定时上报）",
      value: labelDraft,
      disabled: deviceTokenBusy,
      onInput: (e) => { labelDraft = e.target.value; },
    });

    const tokenListWrap = el("div", { class: "collector-token-list" });
    if (deviceTokensLoading) {
      tokenListWrap.append(el("div", { class: "meta-row", text: "正在读取已签发采集令牌…" }));
    } else if (deviceTokensError) {
      tokenListWrap.append(el("div", { class: "conflict-banner", text: `读取采集令牌失败：${deviceTokensError}` }));
    } else if (activeTokens.length === 0) {
      tokenListWrap.append(el("div", { class: "meta-row", text: "尚未生成专用采集令牌。" }));
    } else {
      for (const tok of activeTokens) {
        tokenListWrap.append(
          el("div", { class: "collector-token-row" }, [
            el("div", { class: "collector-token-info" }, [
              el("div", { class: "collector-token-label" }, [
                el("span", { text: tok.label || "未命名令牌" }),
                el("span", { class: "badge mono", text: tok.scope || "device:report" }),
              ]),
              el("div", {
                class: "hop-meta mono",
                text: [
                  tok.createdAt ? `创建 ${formatCompactTime(tok.createdAt)}` : null,
                  tok.lastUsedAt ? `最近使用 ${formatCompactTime(tok.lastUsedAt)}` : "未使用",
                ].filter(Boolean).join(" · "),
              }),
            ]),
            onRevokeDeviceToken
              ? el("button", {
                  type: "button",
                  class: "link-btn is-danger-link",
                  disabled: deviceTokenBusy,
                  text: "撤销",
                  onClick: () => onRevokeDeviceToken(device.id, tok.id),
                })
              : null,
          ]),
        );
      }
    }

    systemPanel.append(
      el("section", { class: "drawer-section collector-card", id: "dd-sec-collector" }, [
        el("div", { class: "drawer-section-head" }, [
          el("h4", { class: "drawer-section-title", text: "主机只读采集（macOS / Windows / Linux）" }),
          el("span", { class: "badge", text: "专用作用域令牌" }),
        ]),
        el("div", { class: "meta-row", text: "令牌仅授权向当前设备上报只读系统与服务清单，无法访问管理接口；通过环境变量传递，不会出现在 URL 中。" }),
        el("div", { class: "chip-group collector-os-tabs", role: "tablist", "aria-label": "选择采集目标系统" }, osTabBtns),
        lanProbeOptRow,
        el("div", { class: "collector-create-row" }, [
          labelInput,
          onCreateDeviceToken
            ? el("button", {
                type: "button",
                class: "btn-primary is-sm",
                disabled: deviceTokenBusy,
                text: deviceTokenBusy ? "生成中…" : "生成专用采集令牌",
                onClick: () => onCreateDeviceToken(device.id, labelDraft),
              })
            : null,
        ]),
        newlyIssuedToken?.token
          ? el("div", { class: "collector-new-token-box", role: "region", "aria-label": "一次性采集令牌" }, [
              el("div", { class: "drawer-section-head" }, [
                el("span", { class: "badge is-warn", text: "仅显示一次 · 请立即复制" }),
                onDismissNewToken
                  ? el("button", { type: "button", class: "link-btn", text: "收起令牌", onClick: () => onDismissNewToken(device.id) })
                  : null,
              ]),
              el("div", { class: "collector-token-value mono", text: newlyIssuedToken.token }),
              el("pre", { class: "collector-cmd-pre" }, [cmdTextEl]),
              el("div", { class: "event-links" }, [copyBtn]),
            ])
          : el("div", { class: "collector-cmd-preview" }, [
              el("div", { class: "dd-alias", text: "生成令牌后自动填入命令：" }),
              el("pre", { class: "collector-cmd-pre" }, [cmdTextEl]),
              el("div", { class: "event-links" }, [copyBtn]),
            ]),
        el("div", { class: "collector-token-list-wrap" }, [
          el("div", { class: "dd-alias", text: `当前有效令牌（${activeTokens.length}）` }),
          tokenListWrap,
        ]),
      ]),
    );
  }

  if (selfLive && selfLiveMeta) {
    systemPanel.append(
      buildFoldSection({
        deviceId: device.id,
        foldKey: "self-liveness",
        id: "dd-sec-self-liveness",
        title: "本机在线证据（宿主本地心跳）",
        summaryBadge: el("span", { class: `badge ${toneBadgeClass(selfLiveMeta.tone)}`, text: selfLiveMeta.label }),
        summaryRight: displayOrDash(selfLive.source, selfLiveMeta.label),
        defaultOpen: selfLiveAbnormal,
        children: [
          el("div", { class: "meta-row", text: displayOrDash(selfLive.message, "无说明") }),
          el("div", { class: "kv-grid" }, [
            kvItem("状态", selfLiveMeta.label),
            kvItem("独立来源", displayOrDash(selfLive.source, "未读取"), true),
            kvItem("绑定本机地址", displayOrDash(selfLive.address, "未指定"), true),
            selfLive.interface ? kvItem("绑定接口", selfLive.interface, true) : null,
            kvItem("心跳时间", selfLive.observedAt ? formatDateTime(selfLive.observedAt) : "未知", true),
            kvItem("TTL", selfLive.ttlSeconds ? `${selfLive.ttlSeconds}s` : "未知", true),
          ]),
        ],
      }),
    );
  }

  if (disc?.tracked) {
    const macTexts = (disc.macs || []).map((m) =>
      `${m.mac}${m.randomized ? "（随机）" : ""}${m.interface ? ` @${m.interface}` : ""}`,
    );
    const discSummaryBadge = disc.stale
      ? el("span", { class: `badge is-warn`, text: disc.managedState ? "观测过期" : "证据过期（未托管）" })
      : disc.missingFromLatest
        ? el("span", { class: "badge", text: "最近未见" })
        : !disc.managedState
          ? el("span", { class: "badge", text: "未托管状态" })
          : disc.confirmation === "confirmed"
            ? el("span", { class: "badge is-ok", text: "已确认" })
            : null;
    systemPanel.append(
      buildFoldSection({
        deviceId: device.id,
        foldKey: "discovery",
        id: "dd-sec-discovery",
        title: "第一层 · 发现证据",
        summaryBadge: discSummaryBadge,
        summaryRight: displayOrDash(disc.source, "未知来源"),
        defaultOpen: false,
        children: [
          el("div", { class: "kv-grid" }, [
            kvItem("采集来源", displayOrDash(disc.source, "未知"), true),
            kvItem("来源类型", DISCOVERY_SOURCE_KIND_LABELS[disc.sourceKind] || displayOrDash(disc.sourceKind, "未知")),
            kvItem("状态托管", disc.managedState ? "是" : "否"),
            kvItem("采集接口", displayOrDash(disc.interface, "未指定"), true),
            kvItem("证据等级", displayOrDash(disc.evidenceClass, "unknown"), true),
            kvItem("首次发现", disc.firstSeenAt ? formatDateTime(disc.firstSeenAt) : "未知", true),
            kvItem("最近出现", disc.lastSeenAt ? formatDateTime(disc.lastSeenAt) : "未知", true),
            kvItem("最近活跃", disc.lastActiveAt ? formatDateTime(disc.lastActiveAt) : "未知", true),
            kvItem("主机名线索", displayOrDash(disc.observedHostname, "无")),
            vendorLabel ? kvItem("OUI 厂商", vendorLabel) : null,
            kvItem("观测 MAC", macTexts.length > 0 ? macTexts.join("；") : "无（仅来源 ID）", true, true),
            kvItem("来源可见范围", displayOrDash(disc.visibilityScope, "未声明"), false, true),
          ]),
        ],
      }),
    );
  }

  // ================= TAB 5: HISTORY =================
  const historyChildren = [];
  if (isLive) {
    historyChildren.push(
      el("div", { class: "drawer-section-head" }, [
        el("span", { class: "dd-alias", text: `已导入报告${Array.isArray(reports) ? `（${reports.length} 条）` : ""}` }),
        canImport && onImportReport
          ? el("button", { type: "button", class: "link-btn", text: "+ 导入报告", onClick: () => onImportReport(device.id) })
          : null,
      ]),
    );
    if (reportsLoading) {
      historyChildren.push(el("div", { class: "meta-row", text: "正在读取报告历史…" }));
    } else if (reportsError) {
      historyChildren.push(el("div", { class: "meta-row", text: `读取失败：${reportsError}` }));
    } else if (!Array.isArray(reports) || reports.length === 0) {
      historyChildren.push(el("div", { class: "meta-row", text: "暂无已导入的主机报告。" }));
    } else {
      const statusMetaMap = {
        applied: { label: "已应用", tone: "ok" },
        duplicate: { label: "重复跳过", tone: "muted" },
        stale_ignored: { label: "过期未覆盖", tone: "warn" },
        conflict: { label: "存在冲突", tone: "warn" },
      };
      const provLabelMap = {
        collected: "采集报告",
        manual: "手工报告",
        pending: "待核实",
      };
      const list = el("div", { class: "report-history-list" });
      for (const r of reports) {
        const sm = statusMetaMap[r.status] || { label: r.status || "未知", tone: "muted" };
        const pLabel = provLabelMap[r.provenance] || r.provenance || "未知来源";
        const card = el("div", { class: `report-history-item${r.status === "conflict" ? " is-warn" : ""}` }, [
          el("div", { class: "event-links" }, [
            el("span", { class: `badge ${toneBadgeClass(sm.tone)}`, text: sm.label }),
            el("span", { class: `badge ${r.provenance === "manual" ? "is-accent" : r.provenance === "pending" ? "is-warn" : ""}`, text: pLabel }),
          ]),
          r.summary ? el("div", { class: "report-history-summary", text: r.summary }) : null,
          r.hardwareModel ? el("div", { class: "hop-meta mono", text: `硬件标识（参考）：${r.hardwareModel}` }) : null,
          el("div", {
            class: "hop-meta",
            text: [
              `来源：${displayOrDash(r.source, "未注明")}`,
              `观测：${r.reportedAt ? formatDateTime(r.reportedAt) : "未知"}`,
            ].join(" · "),
          }),
        ]);
        if (Array.isArray(r.conflicts) && r.conflicts.length > 0) {
          for (const c of r.conflicts) {
            card.append(el("div", {
              class: "conflict-banner",
              text: typeof c === "string" ? c : (c?.message || c?.detail || JSON.stringify(c)),
            }));
          }
        }
        list.append(card);
      }
      historyChildren.push(list);
    }
  }

  if (relEvents.length > 0) {
    historyChildren.push(el("div", { class: "dd-alias", text: `最近变化（${relEvents.length} 条）` }));
    for (const ev of relEvents) {
      historyChildren.push(
        el("div", { class: "event-row" }, [
          el("div", { class: "event-main" }, [
            el("span", { class: "event-time", text: formatDateTime(ev.at) }),
            el("span", { class: "event-text", text: ev.text }),
          ]),
          ev.serviceId || ev.pathId
            ? el("div", { class: "event-links" }, [
                ev.serviceId
                  ? el("button", {
                      type: "button",
                      class: "link-btn",
                      text: "看服务",
                      onClick: () => onOpenService(device.id, ev.serviceId),
                    })
                  : null,
                ev.pathId
                  ? el("button", {
                      type: "button",
                      class: "link-btn",
                      text: "看路径",
                      onClick: () => onTracePath(ev.pathId),
                    })
                  : null,
              ])
            : null,
        ]),
      );
    }
  }

  if (historyChildren.length === 0) {
    historyPanel.append(el("div", { class: "passive-note", text: "暂无历史记录。" }));
  } else {
    historyPanel.append(el("section", { class: "drawer-section", id: "dd-sec-history" }, historyChildren));
  }
}

export function renderDnsComparisonBlock(paths, { overview, expandedPathId, onToggleExpandPath, onTracePath, onOpenDevice }) {
  if (!paths || paths.length < 2) return null;
  const wrap = el("section", { class: "drawer-section dns-compare-section" }, [
    el("div", { class: "drawer-section-head" }, [
      el("h4", { class: "drawer-section-title", text: "同一 DNS 查询对照（独立探测）" }),
      el("span", { class: "badge is-warn", text: "具体原因待确认" }),
    ]),
  ]);

  const list = el("div", { class: "dns-compare-list" });
  for (const p of paths) {
    const pm = checkStateInfo(p.state);
    const failHop = getPathFailureHop(p);
    const endHop = (p.hops || [])[p.hops.length - 1];
    const resultDetail = failHop?.detail || endHop?.detail || "未注明结果";
    const isExpanded = expandedPathId === p.id;
    const toneCls = pm.tone === "err" ? "is-err" : pm.tone === "ok" ? "is-ok" : pm.tone === "warn" ? "is-warn" : "";

    const card = el("div", { class: `check-card ${toneCls}` }, [
      el("div", { class: "check-head" }, [
        el("span", { class: "check-loc", text: p.name }),
        el("div", { class: "event-links" }, [
          el("span", { class: `badge ${toneBadgeClass(pm.tone)}`, text: pm.label }),
        ]),
      ]),
      el("div", { class: "check-detail", text: resultDetail }),
      el("div", { class: "check-meta mono", text: `${displayOrDash(p.protocol, "—")} · ${displayOrDash(p.target, "未知目标")}` }),
      el("div", { class: "check-meta", text: `探测时间：${p.at ? formatDateTime(p.at) : "未知"}` }),
      el("div", { class: "event-links" }, [
        el("button", {
          type: "button",
          class: "alert-btn",
          text: isExpanded ? "收起路径证据" : "展开路径证据",
          onClick: () => onToggleExpandPath && onToggleExpandPath(p.id),
        }),
        onTracePath
          ? el("button", {
              type: "button",
              class: "link-btn",
              text: "在空间中定位 →",
              onClick: () => onTracePath(p.id),
            })
          : null,
      ]),
    ]);

    if (isExpanded) {
      card.append(
        el("div", { class: "inline-path-panel" }, [
          renderHopChain(p, { overview, onOpenDevice }),
        ]),
      );
    }
    list.append(card);
  }
  wrap.append(list);
  return wrap;
}

export function renderServiceDetail(body, {
  device,
  service,
  overview,
  expandedPathId,
  canWrite = false,
  onToggleExpandPath,
  onTracePath,
  onOpenDevice,
  onEditService,
  onDeleteService,
}) {
  clear(body);

  const stBadge = getServiceStatusBadgeMeta(service);
  const originMeta = getServiceOriginMeta(service);
  const pathMap = new Map((overview?.paths || []).map((p) => [p.id, p]));
  const isContainer = service.environment === "容器";

  body.append(
    el("div", { class: "drawer-hero-info" }, [
      el("div", { class: "meta-row" }, [
        el("span", { class: "badge", text: `所属：${device.name}` }),
        service.environment
          ? el("span", { class: `dd-env-pill${isContainer ? " is-container" : ""}`, text: service.environment })
          : null,
        originMeta.label
          ? el("span", { class: `badge ${originMeta.badgeCls}`, text: originMeta.label })
          : null,
        service.pinned ? el("span", { class: "badge is-accent", text: "置顶" }) : null,
      ]),
      el("h3", { class: "dd-name", text: service.name }),
      el("div", { class: "meta-row" }, [
        el("span", { class: `badge ${toneBadgeClass(stBadge.tone)}`, text: stBadge.label }),
        service.type ? el("span", { text: `类型：${service.type}` }) : null,
        service.version ? el("span", { class: "mono", text: `v${service.version}` }) : null,
      ]),
      canWrite && (onEditService || onDeleteService)
        ? el("div", { class: "dd-actions-bar" }, [
            onEditService
              ? el("button", { type: "button", class: "alert-btn", text: "编辑服务", onClick: () => onEditService(device.id, service.id) })
              : null,
            el("span", { class: "dd-actions-spacer" }),
            onDeleteService
              ? el("button", { type: "button", class: "btn-danger is-sm", text: "删除服务", onClick: () => onDeleteService(device.id, service.id) })
              : null,
          ])
        : null,
    ]),
  );

  // Entry & runtime info (strict plain text — never auto-link untrusted endpoint strings!)
  body.append(
    el("section", { class: "drawer-section" }, [
      el("h4", { class: "drawer-section-title", text: "归属与入口" }),
      el("div", { class: "kv-grid" }, [
        kvItem("确认入口", displayOrDash(service.endpoint, "未提供"), true, true),
        kvItem("运行环境", displayOrDash(service.environment, "未知")),
        kvItem("服务类型", displayOrDash(service.type, "未标注")),
        kvItem("数据来源", displayOrDash(service.source, "未注明")),
        kvItem("观测时间", service.at ? formatDateTime(service.at) : "未知", true),
      ]),
    ]),
  );

  // Independent access checks
  const checks = Array.isArray(service.checks) ? service.checks : [];
  const checkSec = el("section", { class: "drawer-section" }, [
    el("h4", { class: "drawer-section-title", text: `各位置访问探测（${checks.length} 项）` }),
  ]);

  const svcMatchedProbe = findMatchingProbe(overview, {
    deviceId: device.id,
    serviceName: service.name,
    serviceId: service.id,
  });
  const svcProbeHist = Array.isArray(service.probeHistory) && service.probeHistory.length > 0
    ? service.probeHistory
    : Array.isArray(svcMatchedProbe?.history) && svcMatchedProbe.history.length > 0
      ? svcMatchedProbe.history
      : null;
  if (svcProbeHist) {
    const pTone = svcMatchedProbe?.state === "ok" ? "is-ok" : svcMatchedProbe?.state === "failed" ? "is-err" : "";
    checkSec.append(
      el("div", { class: `check-card dd-probe-hb-card ${pTone}` }, [
        el("div", { class: "check-head" }, [
          el("span", { class: "check-loc", text: svcMatchedProbe?.label || `${service.name} 实时心跳` }),
          el("div", { class: "event-links" }, [
            svcMatchedProbe && typeof svcMatchedProbe.latencyMs === "number"
              ? el("span", { class: "badge mono", text: formatLatencyMs(svcMatchedProbe.latencyMs) })
              : null,
            svcMatchedProbe?.state
              ? el("span", { class: `badge ${pTone}`, text: svcMatchedProbe.state === "ok" ? "正常" : svcMatchedProbe.state === "failed" ? "异常" : "未知" })
              : null,
          ]),
        ]),
        el("div", { class: "dd-svc-hb-row" }, [
          renderHeartbeatStrip(svcProbeHist, { maxBars: 12, label: `${service.name} 探测历史` }),
          svcMatchedProbe?.target ? el("span", { class: "check-meta mono", text: svcMatchedProbe.target }) : null,
        ]),
      ]),
    );
  }

  if (checks.length === 0) {
    checkSec.append(
      el("div", { class: "dd-svc-empty" }, [
        el("div", { class: "dd-svc-empty-title", text: "尚未进行访问探测" }),
        el("div", { text: "服务状态仅代表进程或登记记录，缺访问探测时不视为外部可用。" }),
      ]),
    );
  } else {
    for (const c of checks) {
      const cm = checkStateInfo(c.state);
      const cardTone = cm.tone === "err" ? "is-err" : cm.tone === "warn" ? "is-warn" : cm.tone === "ok" ? "is-ok" : "";
      const linkedPath = c.pathId ? pathMap.get(c.pathId) : null;
      const isExpanded = linkedPath && expandedPathId === linkedPath.id;

      const card = el("div", { class: `check-card ${cardTone}` }, [
        el("div", { class: "check-head" }, [
          el("span", { class: "check-loc", text: c.location }),
          el("div", { class: "event-links" }, [
            el("span", { class: `badge ${toneBadgeClass(cm.tone)}`, text: cm.label }),
            c.latencyMs !== null && c.latencyMs !== undefined
              ? el("span", { class: "badge mono", text: formatLatencyMs(c.latencyMs) })
              : null,
          ]),
        ]),
        c.detail ? el("div", { class: "check-detail", text: c.detail }) : null,
        el("div", { class: "check-meta mono" }, [
          el("span", { text: [c.protocol, c.target].filter(Boolean).join(" · ") || "未标注目标" }),
        ]),
        el("div", { class: "check-meta" }, [
          el("span", { text: `探测时间：${c.at ? formatDateTime(c.at) : "未知"}` }),
        ]),
      ]);

      if (linkedPath) {
        card.append(
          el("div", { class: "event-links" }, [
            el("button", {
              type: "button",
              class: "alert-btn",
              text: isExpanded ? "收起实际路径" : "展开实际路径",
              onClick: () => onToggleExpandPath(linkedPath.id),
            }),
            el("button", {
              type: "button",
              class: "link-btn",
              text: "在空间中定位 →",
              onClick: () => onTracePath(linkedPath.id),
            }),
          ]),
        );

        if (isExpanded) {
          card.append(
            el("div", { class: "inline-path-panel" }, [
              el("div", { class: "path-card-head inline-path-head" }, [
                el("strong", { text: linkedPath.name }),
                el("span", { class: "badge", text: TOPO_VIEW_LABELS[linkedPath.view] || linkedPath.view }),
              ]),
              renderHopChain(linkedPath, { overview, onOpenDevice }),
            ]),
          );
        }
      }

      checkSec.append(card);
    }
  }
  body.append(checkSec);

  const svcDnsPath = (overview?.paths || []).find((p) => p.serviceId === service.id && p.view === "dns");
  if (svcDnsPath) {
    const comparePaths = findSameQueryDnsComparisons(overview, svcDnsPath);
    if (comparePaths.length >= 2) {
      const cmp = renderDnsComparisonBlock(comparePaths, {
        overview,
        expandedPathId,
        onToggleExpandPath,
        onTracePath,
        onOpenDevice,
      });
      if (cmp) body.append(cmp);
    }
  }

  const extraPaths = (overview?.paths || []).filter(
    (p) => p.serviceId === service.id && !checks.some((c) => c.pathId === p.id),
  );
  if (extraPaths.length > 0) {
    const pSec = el("section", { class: "drawer-section" }, [
      el("h4", { class: "drawer-section-title", text: "其他关联路径" }),
    ]);
    for (const p of extraPaths) {
      const pm = checkStateInfo(p.state);
      pSec.append(
        el(
          "button",
          {
            type: "button",
            class: `path-card${pm.tone === "err" ? " is-err" : ""}`,
            onClick: () => onTracePath(p.id),
          },
          [
            el("div", { class: "path-card-head" }, [
              el("span", { class: "path-card-name", text: p.name }),
              el("span", { class: `badge ${toneBadgeClass(pm.tone)}`, text: pm.label }),
            ]),
            el("div", { class: "path-card-meta", text: `${p.protocol || ""} → ${displayOrDash(p.target)}` }),
          ],
        ),
      );
    }
    body.append(pSec);
  }
}

function kvItem(label, value, isMono = false, isFull = false) {
  return el("div", { class: `kv-item${isFull ? " is-full" : ""}` }, [
    el("div", { class: "kv-label", text: label }),
    el("div", { class: `kv-val${isMono ? " mono" : ""}`, text: value }),
  ]);
}
