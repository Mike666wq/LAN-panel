import { el, clear, safeAttributionUrl } from "./dom.js";
import { fetchOverview, fetchManifest } from "./api.js";
import { getRawIconById } from "./assets.js";
import { renderDeviceWall, buildOsLine } from "./wall.js";
import { renderDeviceDetail, renderServiceDetail, renderHopChain } from "./detail.js";
import { SpatialSceneController } from "./spatial.js";
import { ProductViewerController } from "./viewer.js";
import {
  GROUP_ORDER,
  SCENARIO_LABELS,
  deviceStateInfo,
  deviceAnomalyCount,
  deviceHasStale,
  checkStateInfo,
  formatTime,
  formatDateTime,
  getLastObservedAt,
  getOverlayPeers,
  getPathFailureHop,
  findSameQueryDnsComparisons,
  isInternetExitPath,
  isOverviewStale,
  isServiceFailed,
  matchDeviceSearch,
  servicePriorityScore,
  serviceSummaryBadge,
  TOPO_VIEW_LABELS,
  displayOrDash,
} from "./format.js";

const POLL_INTERVAL_MS = 30000;

const state = {
  overview: null,
  lastUpdatedOk: null,
  fetchError: null,
  loading: false,
  requestSeq: 0,
  abortCtrl: null,
  scenario: null, // null lets server decide default (dns in demo, null in live)
  activeView: "spatial", // spatial (default hero) | list | events
  search: "",
  spatialSearch: "",
  spatialLayer: "key", // key | access | route | proxy | overlay | all
  spatialSelectedDeviceId: null,
  spatialSelectedPathId: null,
  spatialShowLabels: true,
  spatialRoomFocus: "all",
  alertDnsExpanded: false,
  mobileStatusExpanded: false,
  mobileToolsExpanded: false,
  groupFilter: "all",
  statusFilter: "all",
  roomFilter: "all",
  eventsSearch: "",
  drawer: null, // { type: 'device', deviceId } | { type: 'service', deviceId, serviceId }
  drawerHistory: [],
  serviceFilter: "all",
  expandedPathId: null,
  lastFocusEl: null,
  manifestCache: null,
  theme: "light",
};

const dom = {
  modeBadge: document.getElementById("mode-badge"),
  scenarioControl: document.getElementById("scenario-control"),
  scenarioSelect: document.getElementById("scenario-select"),
  refreshBtn: document.getElementById("refresh-btn"),
  assetsBtn: document.getElementById("assets-btn"),
  themeBtn: document.getElementById("theme-btn"),
  themeSun: document.getElementById("theme-icon-sun"),
  themeMoon: document.getElementById("theme-icon-moon"),
  navTabs: Array.from(document.querySelectorAll(".nav-tab")),
  statusStrip: document.getElementById("status-strip"),
  alertBanner: document.getElementById("alert-banner"),
  viewSpatial: document.getElementById("view-spatial"),
  viewList: document.getElementById("view-list"),
  viewEvents: document.getElementById("view-events"),
  spatialLayerTabs: Array.from(document.querySelectorAll("[data-spatial-layer]")),
  spatialSearchInput: document.getElementById("spatial-search-input"),
  spatialLabelsBtn: document.getElementById("spatial-labels-btn"),
  spatialResetBtn: document.getElementById("spatial-reset-btn"),
  spatialResetMobileBtn: document.getElementById("spatial-reset-mobile-btn"),
  spatialToolsToggle: document.getElementById("spatial-tools-toggle"),
  spatialToolbarRight: document.getElementById("spatial-toolbar-right"),
  roomFocusBtns: Array.from(document.querySelectorAll("[data-room-focus]")),
  spatialMount: document.getElementById("spatial-mount"),
  spatialDisclaimer: document.getElementById("spatial-disclaimer"),
  spatialQuickCard: document.getElementById("spatial-quick-card"),
  spatialEmptyOverlay: document.getElementById("spatial-empty-overlay"),
  searchInput: document.getElementById("search-input"),
  searchClear: document.getElementById("search-clear"),
  groupChips: document.getElementById("group-chips"),
  statusFilter: document.getElementById("status-filter"),
  roomFilter: document.getElementById("room-filter"),
  resetFiltersBtn: document.getElementById("reset-filters-btn"),
  filterSummary: document.getElementById("filter-summary"),
  deviceWall: document.getElementById("device-wall"),
  eventsSearch: document.getElementById("events-search"),
  eventsTimeline: document.getElementById("events-timeline"),
  drawerBackdrop: document.getElementById("drawer-backdrop"),
  detailDrawer: document.getElementById("detail-drawer"),
  drawerBackBtn: document.getElementById("drawer-back-btn"),
  drawerTitle: document.getElementById("drawer-title"),
  drawerCloseBtn: document.getElementById("drawer-close-btn"),
  drawerBody: document.getElementById("drawer-body"),
  assetsBackdrop: document.getElementById("assets-backdrop"),
  assetsDrawer: document.getElementById("assets-drawer"),
  assetsCloseBtn: document.getElementById("assets-close-btn"),
  assetsBody: document.getElementById("assets-body"),
};

let spatialCtrl = null;
let viewerCtrl = null;

function initTheme() {
  let saved = null;
  try {
    saved = localStorage.getItem("lan-panel-theme");
  } catch {
    saved = null;
  }
  const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  state.theme = saved === "dark" || saved === "light" ? saved : prefersDark ? "dark" : "light";
  applyTheme();
}

function applyTheme() {
  document.documentElement.dataset.theme = state.theme;
  dom.themeSun.hidden = state.theme === "dark";
  dom.themeMoon.hidden = state.theme !== "dark";
  if (spatialCtrl) spatialCtrl.setTheme(state.theme);
}

function toggleTheme() {
  state.theme = state.theme === "dark" ? "light" : "dark";
  try {
    localStorage.setItem("lan-panel-theme", state.theme);
  } catch {
    // ignore storage errors
  }
  applyTheme();
}

function initSpatial() {
  spatialCtrl = new SpatialSceneController(dom.spatialMount, {
    onSelectDevice: (deviceId) => selectSpatialDevice(deviceId),
    onSelectPath: (pathId) => selectSpatialPath(pathId),
  });
  spatialCtrl.setTheme(state.theme);
  spatialCtrl.setLayer(state.spatialLayer);
  spatialCtrl.setShowLabels(state.spatialShowLabels);

  const modal = document.getElementById("viewer-modal");
  if (modal) {
    viewerCtrl = new ProductViewerController(modal, {
      onOpenServices: (deviceId) => openDeviceDrawer(deviceId),
    });
  }
}

function openProductViewer(deviceId, triggerEl = null) {
  const dev = findDevice(deviceId);
  if (!dev || !viewerCtrl) return;
  viewerCtrl.open(dev, { theme: state.theme, triggerEl });
}

async function loadData({ scenarioOverride = undefined, silent = false } = {}) {
  const reqScenario = scenarioOverride !== undefined ? scenarioOverride : state.scenario;
  const seq = ++state.requestSeq;
  if (state.abortCtrl) state.abortCtrl.abort();
  const ctrl = new AbortController();
  state.abortCtrl = ctrl;

  state.loading = true;
  if (!silent) dom.refreshBtn.classList.add("is-loading");

  try {
    const data = await fetchOverview({ scenario: reqScenario, signal: ctrl.signal });
    if (seq !== state.requestSeq) return; // guard against late response

    const hadOverview = Boolean(state.overview);
    state.overview = data;
    state.fetchError = null;
    state.lastUpdatedOk = data.updatedAt || new Date().toISOString();

    if (data.mode === "demo") {
      state.scenario = data.scenario || reqScenario || "dns";
    } else {
      state.scenario = null;
    }

    await renderAll({ isRefresh: silent || hadOverview });
  } catch (err) {
    if (err && err.name === "AbortError") return;
    if (seq !== state.requestSeq) return;
    state.fetchError = err?.message || "无法连接数据接口";
    await renderAll({ isRefresh: true });
  } finally {
    if (seq === state.requestSeq) {
      state.loading = false;
      dom.refreshBtn.classList.remove("is-loading");
    }
  }
}

function switchView(view) {
  state.activeView = view;
  for (const tab of dom.navTabs) {
    const active = tab.dataset.view === view;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-current", active ? "page" : "false");
  }
  dom.viewSpatial.hidden = view !== "spatial";
  dom.viewList.hidden = view !== "list";
  dom.viewEvents.hidden = view !== "events";
  if (view === "spatial" && spatialCtrl) {
    spatialCtrl.resize();
  } else if (view === "list") {
    renderListView();
  } else if (view === "events") {
    renderEventsView();
  }
}

function selectSpatialDevice(deviceId, { focus = false } = {}) {
  state.spatialSelectedDeviceId = deviceId;
  state.spatialSelectedPathId = null;
  if (spatialCtrl) {
    spatialCtrl.setSelection({
      deviceId,
      pathId: null,
      highlightedIds: deviceId ? [deviceId] : [],
    });
    if (focus && deviceId) spatialCtrl.focusDevice(deviceId);
  }
  renderSpatialQuickCard();
}

function selectSpatialPath(pathId, { switchLayer = true } = {}) {
  state.spatialSelectedPathId = pathId;
  state.spatialSelectedDeviceId = null;
  const p = (state.overview?.paths || []).find((x) => x.id === pathId);
  if (switchLayer && p && state.spatialLayer !== "all") {
    // Switch to matching layer only if current layer doesn't contain this path
    if (state.spatialLayer !== "key") {
      if (p.view === "dns" || p.view === "proxy") state.spatialLayer = "proxy";
      else if (p.view === "route" || p.view === "overlay") state.spatialLayer = p.view;
      syncSpatialLayerTabs();
      if (spatialCtrl) spatialCtrl.setLayer(state.spatialLayer);
    }
  }
  const highlightedIds = [];
  if (p) {
    if (p.from) highlightedIds.push(p.from);
    for (const h of p.hops || []) {
      if (h.deviceId) highlightedIds.push(h.deviceId);
    }
  }
  if (spatialCtrl) {
    spatialCtrl.setSelection({ deviceId: null, pathId, highlightedIds });
  }
  renderSpatialQuickCard();
}

function jumpToSpatial({ deviceId = null, pathId = null, layer = null } = {}) {
  closeDrawer();
  if (layer) {
    state.spatialLayer = layer;
    syncSpatialLayerTabs();
    if (spatialCtrl) spatialCtrl.setLayer(layer);
  }
  switchView("spatial");
  if (pathId) {
    selectSpatialPath(pathId, { switchLayer: !layer });
  } else if (deviceId) {
    selectSpatialDevice(deviceId, { focus: true });
  } else {
    state.spatialSelectedDeviceId = null;
    state.spatialSelectedPathId = null;
    if (spatialCtrl) spatialCtrl.setSelection({ deviceId: null, pathId: null, highlightedIds: [] });
    renderSpatialQuickCard();
  }
}

function syncSpatialLayerTabs() {
  for (const tab of dom.spatialLayerTabs) {
    const active = tab.dataset.spatialLayer === state.spatialLayer;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", active ? "true" : "false");
  }
}

function findDevice(id) {
  return (state.overview?.devices || []).find((d) => d.id === id) || null;
}

function openDeviceDrawer(deviceId, { pushHistory = false } = {}) {
  const dev = findDevice(deviceId);
  if (!dev) return;
  if (pushHistory && state.drawer) {
    state.drawerHistory.push({ ...state.drawer, serviceFilter: state.serviceFilter, expandedPathId: state.expandedPathId });
  } else if (!state.drawer) {
    state.lastFocusEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    state.drawerHistory = [];
  }
  state.drawer = { type: "device", deviceId: dev.id };
  state.serviceFilter = "all";
  state.expandedPathId = null;
  renderDrawer();
  showDrawer(true);
}

function openServiceDrawer(deviceId, serviceId, { pushHistory = true } = {}) {
  const dev = findDevice(deviceId);
  if (!dev) return;
  const svc = (dev.services || []).find((s) => s.id === serviceId);
  if (!svc) {
    openDeviceDrawer(deviceId, { pushHistory });
    return;
  }
  if (pushHistory && state.drawer) {
    state.drawerHistory.push({ ...state.drawer, serviceFilter: state.serviceFilter, expandedPathId: state.expandedPathId });
  } else if (!state.drawer) {
    state.lastFocusEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    state.drawerHistory = [];
  }
  state.drawer = { type: "service", deviceId: dev.id, serviceId: svc.id };
  state.expandedPathId = null;
  renderDrawer();
  showDrawer(true);
}

function goBackDrawer() {
  if (state.drawerHistory.length === 0) {
    closeDrawer();
    return;
  }
  const prev = state.drawerHistory.pop();
  state.drawer = { type: prev.type, deviceId: prev.deviceId, serviceId: prev.serviceId };
  state.serviceFilter = prev.serviceFilter || "all";
  state.expandedPathId = prev.expandedPathId || null;
  renderDrawer();
}

function showDrawer(open) {
  dom.drawerBackdrop.hidden = !open;
  dom.detailDrawer.hidden = !open;
  if (open) {
    dom.drawerBody.focus({ preventScroll: true });
    document.body.style.overflow = "hidden";
  } else {
    document.body.style.overflow = "";
    if (state.lastFocusEl && document.body.contains(state.lastFocusEl)) {
      state.lastFocusEl.focus({ preventScroll: true });
    }
    state.lastFocusEl = null;
  }
}

function closeDrawer() {
  state.drawer = null;
  state.drawerHistory = [];
  state.expandedPathId = null;
  showDrawer(false);
}

function renderHeaderAndMode() {
  const ov = state.overview;
  if (!ov && state.fetchError) {
    dom.modeBadge.className = "mode-badge is-error";
    dom.modeBadge.textContent = "连接失败";
    dom.scenarioControl.hidden = true;
    dom.spatialDisclaimer.textContent = "数据连接失败";
    return;
  }
  if (!ov) {
    dom.modeBadge.className = "mode-badge";
    dom.modeBadge.textContent = "连接中…";
    dom.scenarioControl.hidden = true;
    return;
  }

  if (ov.mode === "demo") {
    const label = SCENARIO_LABELS[ov.scenario] || ov.scenario || "示例";
    dom.modeBadge.className = "mode-badge is-demo";
    dom.modeBadge.textContent = `演示数据 · ${label}`;
    dom.scenarioControl.hidden = false;
    dom.spatialDisclaimer.textContent = "演示布局 · 非真实户型";
    if (ov.scenario && dom.scenarioSelect.value !== ov.scenario) {
      dom.scenarioSelect.value = ov.scenario;
    }
  } else if (ov.mode === "live") {
    dom.modeBadge.className = state.fetchError ? "mode-badge is-error" : "mode-badge is-live";
    dom.modeBadge.textContent = state.fetchError ? "实时数据 · 刷新失败" : "实时数据";
    dom.scenarioControl.hidden = true;
    dom.spatialDisclaimer.textContent = "示意分区 · 非真实户型";
  } else {
    dom.modeBadge.className = "mode-badge";
    dom.modeBadge.textContent = "未知模式";
    dom.scenarioControl.hidden = true;
  }
}

function deriveKeyIndicator(kind) {
  const ov = state.overview;
  if (!ov) return { tone: "muted", text: "未知", action: null };
  const devices = ov.devices || [];
  const paths = ov.paths || [];
  const staleAll = isOverviewStale(ov);

  if (kind === "exit") {
    const exitPaths = paths.filter(isInternetExitPath);
    if (exitPaths.length === 0) return { tone: "muted", text: "未测", action: () => jumpToSpatial({ layer: "route" }) };
    if (staleAll || exitPaths.every((p) => p.state === "stale")) return { tone: "warn", text: "过期", action: () => jumpToSpatial({ layer: "route" }) };
    if (exitPaths.some((p) => p.state === "failed")) return { tone: "err", text: "异常", action: () => jumpToSpatial({ layer: "route", pathId: exitPaths.find((p) => p.state === "failed").id }) };
    if (exitPaths.some((p) => p.state === "ok")) return { tone: "ok", text: "已探测正常", action: () => jumpToSpatial({ layer: "route", pathId: exitPaths.find((p) => p.state === "ok").id }) };
    return { tone: "muted", text: "未测", action: () => jumpToSpatial({ layer: "route" }) };
  }

  if (kind === "router") {
    const router = devices.find((d) => (d.kind || "").includes("路由") || d.name.includes("主路由"));
    if (!router) return { tone: "muted", text: "无数据", action: null };
    if (staleAll || router.inventory === "stale" || router.state === "unknown") return { tone: "warn", text: staleAll ? "过期" : "未知", action: () => jumpToSpatial({ deviceId: router.id }) };
    if (router.state === "offline") return { tone: "err", text: "离线", action: () => jumpToSpatial({ deviceId: router.id }) };
    if ((router.services || []).some(isServiceFailed)) return { tone: "err", text: "异常", action: () => jumpToSpatial({ deviceId: router.id }) };
    const hasProbe = paths.some((p) => (p.hops || []).some((h) => h.deviceId === router.id && h.evidence === "probed" && h.state === "ok"));
    if (router.state === "online") return { tone: "ok", text: hasProbe ? "在线" : "在线(未测)", action: () => jumpToSpatial({ deviceId: router.id }) };
    return { tone: "muted", text: "未知", action: () => jumpToSpatial({ deviceId: router.id }) };
  }

  if (kind === "proxy") {
    const proxyPaths = paths.filter((p) => p.view === "proxy");
    if (proxyPaths.length === 0) return { tone: "muted", text: "未测", action: () => jumpToSpatial({ layer: "proxy" }) };
    if (staleAll || proxyPaths.every((p) => p.state === "stale")) return { tone: "warn", text: "过期", action: () => jumpToSpatial({ layer: "proxy" }) };
    const fp = proxyPaths.find((p) => p.state === "failed");
    if (fp) return { tone: "err", text: "异常", action: () => jumpToSpatial({ layer: "proxy", pathId: fp.id }) };
    if (proxyPaths.some((p) => p.state === "ok")) return { tone: "ok", text: "已测可用", action: () => jumpToSpatial({ layer: "proxy" }) };
    return { tone: "muted", text: "未测", action: () => jumpToSpatial({ layer: "proxy" }) };
  }

  if (kind === "dns") {
    const dnsPaths = paths.filter((p) => p.view === "dns");
    if (dnsPaths.length === 0) return { tone: "muted", text: "未测", action: () => jumpToSpatial({ layer: "proxy" }) };
    if (staleAll || dnsPaths.every((p) => p.state === "stale")) return { tone: "warn", text: "过期", action: () => jumpToSpatial({ layer: "proxy" }) };
    const fp = dnsPaths.find((p) => p.state === "failed");
    if (fp) {
      const owner = fp.serviceId ? devices.find((d) => (d.services || []).some((s) => s.id === fp.serviceId)) : null;
      return {
        tone: "err",
        text: "入口超时",
        action: owner ? () => openServiceDrawer(owner.id, fp.serviceId) : () => jumpToSpatial({ layer: "proxy", pathId: fp.id }),
      };
    }
    if (dnsPaths.some((p) => p.state === "ok")) return { tone: "ok", text: "已测正常", action: () => jumpToSpatial({ layer: "proxy" }) };
    return { tone: "muted", text: "未测", action: () => jumpToSpatial({ layer: "proxy" }) };
  }

  if (kind === "overlay") {
    const peers = getOverlayPeers(ov);
    if (peers.length === 0) return { tone: "muted", text: "未测", action: () => jumpToSpatial({ layer: "overlay" }) };
    if (staleAll || peers.every((p) => p.state === "stale")) return { tone: "warn", text: "过期", action: () => jumpToSpatial({ layer: "overlay" }) };
    if (peers.some((p) => p.state === "failed")) return { tone: "err", text: "隧道异常", action: () => jumpToSpatial({ layer: "overlay", pathId: peers.find((p) => p.state === "failed").path.id }) };
    return { tone: "ok", text: "已连接", action: () => jumpToSpatial({ layer: "overlay" }) };
  }

  return { tone: "muted", text: "未知", action: null };
}

function renderStatusStrip() {
  clear(dom.statusStrip);
  dom.statusStrip.classList.toggle("is-expanded", state.mobileStatusExpanded);
  const ov = state.overview;
  const stale = isOverviewStale(ov);
  const peers = !stale && ov ? getOverlayPeers(ov) : [];
  const devices = ov?.devices || [];
  const onlineCount = devices.filter((d) => d.state === "online").length;
  const totalSvcs = devices.reduce((acc, d) => acc + (d.services?.length || 0), 0);
  const anomSvcs = devices.reduce((acc, d) => acc + deviceAnomalyCount(d), 0);
  const lastObs = getLastObservedAt(ov);

  // Compact single-line mobile summary + expand toggle (desktop hides via CSS)
  const mobTone = state.fetchError || stale ? "is-warn" : anomSvcs > 0 ? "is-err" : onlineCount > 0 ? "is-ok" : "is-muted";
  const mobText = state.fetchError
    ? `刷新失败 · 上次 ${lastObs ? formatTime(lastObs) : "—"}`
    : stale
      ? `数据过期 · 上次 ${lastObs ? formatTime(lastObs) : "—"}`
      : anomSvcs > 0
        ? `异常 ${anomSvcs} · 在线 ${onlineCount}/${devices.length} · ${lastObs ? formatTime(lastObs) : "—"}`
        : `在线 ${onlineCount}/${devices.length} · 服务 ${totalSvcs} · ${lastObs ? formatTime(lastObs) : "—"}`;

  dom.statusStrip.append(
    el("div", { class: "status-mobile-bar" }, [
      el("span", { class: "status-mobile-summary" }, [
        el("i", { class: `dot ${mobTone}`, "aria-hidden": "true" }),
        el("span", { class: "mono", text: mobText }),
      ]),
      el("button", {
        type: "button",
        class: "status-mobile-toggle",
        "aria-expanded": state.mobileStatusExpanded ? "true" : "false",
        text: state.mobileStatusExpanded ? "收起 ▴" : "状态 ▾",
        onClick: () => {
          state.mobileStatusExpanded = !state.mobileStatusExpanded;
          renderStatusStrip();
          if (spatialCtrl) spatialCtrl.resize();
        },
      }),
    ]),
  );

  const detailsWrap = el("div", { class: "status-pills-wrap" });

  const items = [
    ["互联网出口", "exit"],
    ["主路由", "router"],
    ["代理", "proxy"],
    ["DNS", "dns"],
  ];
  if (peers.length === 0) items.push(["回家组网", "overlay"]);

  for (const [label, kind] of items) {
    const info = deriveKeyIndicator(kind);
    const pillCls = `strip-pill ${info.tone === "ok" ? "is-ok" : info.tone === "err" ? "is-err" : info.tone === "warn" ? "is-warn" : "is-muted"}`;
    const dotCls = `dot ${info.tone === "ok" ? "is-ok" : info.tone === "err" ? "is-err" : info.tone === "warn" ? "is-warn" : "is-muted"}`;
    detailsWrap.append(
      el("button", { type: "button", class: pillCls, onClick: () => info.action && info.action() }, [
        el("i", { class: dotCls, "aria-hidden": "true" }),
        el("span", { text: `${label} ${info.text}` }),
      ]),
    );
  }

  for (const peer of peers) {
    const tone = peer.state === "failed" ? "is-err" : peer.state === "stale" || peer.mode === "中转" ? "is-warn" : peer.state === "ok" ? "is-ok" : "is-muted";
    const statusTxt = peer.state === "failed"
      ? `${peer.mode}异常`
      : peer.state === "stale"
        ? "过期"
        : `${peer.mode}${typeof peer.latencyMs === "number" ? ` ${Math.round(peer.latencyMs)}ms` : ""}`;
    detailsWrap.append(
      el("button", {
        type: "button",
        class: `strip-pill ${tone}`,
        onClick: () => jumpToSpatial({ layer: "overlay", pathId: peer.path.id }),
      }, [
        el("i", { class: `dot ${tone}`, "aria-hidden": "true" }),
        el("span", { text: `${peer.deviceName} · ${statusTxt}` }),
      ]),
    );
  }

  detailsWrap.append(el("span", { class: "strip-divider", "aria-hidden": "true" }));

  detailsWrap.append(
    el("div", { class: "strip-meta" }, [
      el("span", { class: "strip-stat" }, ["在线 ", el("strong", { text: `${onlineCount}/${devices.length}` })]),
      el("span", { class: "strip-stat" }, ["服务 ", el("strong", { text: String(totalSvcs) })]),
      anomSvcs > 0
        ? el("span", { class: "strip-stat is-err" }, ["异常 ", el("strong", { text: String(anomSvcs) })])
        : null,
      el("span", { class: `strip-stat${stale || state.fetchError ? " is-warn" : ""}` }, [
        stale || state.fetchError ? "上次观测 " : "观测 ",
        el("strong", { class: "mono", text: lastObs ? formatTime(lastObs) : "—" }),
      ]),
    ]),
  );
  dom.statusStrip.append(detailsWrap);
}

function renderAlertBanner() {
  clear(dom.alertBanner);
  const ov = state.overview;

  if (state.fetchError) {
    const lastObs = ov ? getLastObservedAt(ov) : null;
    dom.alertBanner.hidden = false;
    dom.alertBanner.className = ov ? "alert-banner is-warn" : "alert-banner";
    dom.alertBanner.append(
      el("div", { class: "alert-row" }, [
        el("div", { class: "alert-text" }, [
          el("span", {
            text: ov
              ? `刷新失败（${state.fetchError}）。保留上次观测快照（最后观测 ${lastObs ? formatDateTime(lastObs) : "未知"}），不视为当前正常。`
              : `无法加载 /api/overview：${state.fetchError}。`,
          }),
        ]),
        el("div", { class: "alert-actions" }, [
          el("button", { type: "button", class: "alert-btn", text: "立即重试", onClick: () => loadData() }),
        ]),
      ]),
    );
    return;
  }

  if (!ov) {
    dom.alertBanner.hidden = true;
    return;
  }

  if (isOverviewStale(ov)) {
    const lastObs = getLastObservedAt(ov);
    dom.alertBanner.hidden = false;
    dom.alertBanner.className = "alert-banner is-warn";
    dom.alertBanner.append(
      el("div", { class: "alert-row" }, [
        el("div", { class: "alert-text" }, [
          el("span", { text: `采集数据已过期，当前显示上次观测（${lastObs ? formatDateTime(lastObs) : "未知"}）。缺证项标为未知或过期，不视为当前正常。` }),
        ]),
        el("div", { class: "alert-actions" }, [
          el("button", { type: "button", class: "alert-btn", text: "重新刷新", onClick: () => loadData() }),
        ]),
      ]),
    );
    return;
  }

  const failedPaths = (ov.paths || []).filter((p) => p.state === "failed");
  const failedSvcs = [];
  for (const d of ov.devices || []) {
    for (const s of d.services || []) {
      if (isServiceFailed(s)) failedSvcs.push({ d, s });
    }
  }
  if (failedPaths.length === 0 && failedSvcs.length === 0) {
    dom.alertBanner.hidden = true;
    return;
  }

  const firstFailSvc = failedSvcs[0];
  const firstFailPath = failedPaths[0];
  const dnsCmp = findSameQueryDnsComparisons(ov, firstFailPath?.view === "dns" ? firstFailPath : null);
  const summaryParts = [];

  if (dnsCmp.length >= 2) {
    const f = dnsCmp.find((p) => p.state === "failed");
    const ok = dnsCmp.find((p) => p.state === "ok");
    summaryParts.push(`${f.name} 超时，同一查询的 ${ok.name} 仍有应答（原因待确认）`);
  } else if (firstFailSvc) {
    const fc = (firstFailSvc.s.checks || []).find((c) => c.state === "failed");
    const fh = firstFailPath ? getPathFailureHop(firstFailPath) : null;
    if (firstFailPath?.serviceId === firstFailSvc.s.id && fh && fh.detail?.includes("502")) {
      summaryParts.push(`${firstFailSvc.d.name} · ${firstFailSvc.s.name}：反向代理/应用段返回 502（组网对端隧道本身仍正常）`);
    } else {
      summaryParts.push(`${firstFailSvc.d.name} · ${firstFailSvc.s.name}${fc?.detail ? `：${fc.detail}` : "异常"}`);
    }
  } else if (firstFailPath) {
    summaryParts.push(`路径异常：${firstFailPath.name}`);
  }

  dom.alertBanner.hidden = false;
  dom.alertBanner.className = "alert-banner";
  dom.alertBanner.append(
    el("div", { class: "alert-row" }, [
      el("div", { class: "alert-text" }, [el("span", { text: summaryParts.join("；") })]),
      el("div", { class: "alert-actions" }, [
        dnsCmp.length >= 2
          ? el("button", {
              type: "button",
              class: "alert-btn",
              "aria-expanded": state.alertDnsExpanded ? "true" : "false",
              text: state.alertDnsExpanded ? "收起对照" : "展开对照",
              onClick: () => {
                state.alertDnsExpanded = !state.alertDnsExpanded;
                renderAlertBanner();
                if (spatialCtrl) spatialCtrl.resize();
              },
            })
          : null,
        firstFailSvc
          ? el("button", { type: "button", class: "alert-btn", text: dnsCmp.length >= 2 ? "查看两次探测" : "查看异常服务", onClick: () => openServiceDrawer(firstFailSvc.d.id, firstFailSvc.s.id) })
          : null,
        firstFailPath
          ? el("button", { type: "button", class: "alert-btn", text: "定位故障", onClick: () => jumpToSpatial({ pathId: firstFailPath.id, layer: firstFailPath.view === "dns" ? "proxy" : undefined }) })
          : null,
      ]),
    ]),
  );

  // Collapsed by default on compact viewports/home so the 3D diorama rises cleanly above the fold!
  if (dnsCmp.length >= 2 && state.alertDnsExpanded) {
    const cmpBar = el("div", { class: "alert-dns-compare" });
    for (const p of dnsCmp) {
      const fh = getPathFailureHop(p);
      const last = (p.hops || [])[p.hops.length - 1];
      const ok = p.state === "ok";
      cmpBar.append(
        el("button", {
          type: "button",
          class: `dns-cmp-pill ${ok ? "is-ok" : "is-err"}`,
          onClick: () => jumpToSpatial({ pathId: p.id, layer: "proxy" }),
        }, [
          el("strong", { text: p.name }),
          el("span", { class: "mono", text: p.target || "" }),
          el("span", { text: `${p.protocol || ""} · ${ok ? (last?.detail || "有应答") : (fh?.detail || "超时")}` }),
        ]),
      );
    }
    dom.alertBanner.append(cmpBar);
  }
}

function renderSpatialQuickCard() {
  const card = dom.spatialQuickCard;
  clear(card);
  const ov = state.overview;
  if (!ov) {
    card.hidden = true;
    return;
  }

  // Case 1: Selected path -> show hop-by-hop trace right beside the 3D space
  if (state.spatialSelectedPathId) {
    const p = (ov.paths || []).find((x) => x.id === state.spatialSelectedPathId);
    if (!p) {
      card.hidden = true;
      return;
    }
    const pm = checkStateInfo(p.state);
    card.hidden = false;
    card.append(
      el("div", { class: "quick-head" }, [
        el("div", {}, [
          el("h3", { class: "quick-title", text: p.name }),
          el("div", { class: "meta-row" }, [
            el("span", { class: `badge ${pm.tone === "ok" ? "is-ok" : pm.tone === "err" ? "is-err" : pm.tone === "warn" ? "is-warn" : ""}`, text: pm.label }),
            el("span", { class: "mono", text: `${TOPO_VIEW_LABELS[p.view] || p.view} · ${p.protocol || ""}` }),
          ]),
        ]),
        el("button", { type: "button", class: "text-btn", text: "×", "aria-label": "关闭路径卡", onClick: () => jumpToSpatial({}) }),
      ]),
      el("div", { class: "meta-row mono", text: displayOrDash(p.target, "未知目标") }),
      renderHopChain(p, {
        overview: ov,
        onOpenDevice: (devId) => openDeviceDrawer(devId),
        compact: false,
      }),
    );
    if (p.serviceId) {
      const owner = (ov.devices || []).find((d) => (d.services || []).some((s) => s.id === p.serviceId));
      if (owner) {
        card.append(
          el("div", { class: "quick-actions" }, [
            el("button", { type: "button", class: "alert-btn", text: "查看关联服务详情 →", onClick: () => openServiceDrawer(owner.id, p.serviceId, { pushHistory: false }) }),
          ]),
        );
      }
    }
    return;
  }

  // Case 2: Selected device -> show compact identity + max 3 clickable services + open full drawer
  if (state.spatialSelectedDeviceId) {
    const dev = findDevice(state.spatialSelectedDeviceId);
    if (!dev) {
      card.hidden = true;
      return;
    }
    const staleAll = isOverviewStale(ov);
    const st = staleAll ? { tone: "warn", label: "过期" } : deviceStateInfo(dev.state);
    const q = state.spatialSearch.trim().toLowerCase();
    const matchedIds = q ? new Set(matchDeviceSearch(dev, q).matchedServiceIds) : new Set();

    card.hidden = false;
    card.append(
      el("div", { class: "quick-head" }, [
        el("div", {}, [
          el("h3", { class: "quick-title", text: dev.name }),
          el("div", { class: "meta-row" }, [
            el("span", { class: `badge ${st.tone === "ok" ? "is-ok" : st.tone === "err" ? "is-err" : st.tone === "warn" ? "is-warn" : ""}`, text: st.label }),
            dev.addresses[0] ? el("span", { class: "mono", text: dev.addresses[0] }) : null,
            dev.room ? el("span", { text: dev.room }) : null,
          ]),
        ]),
        el("button", { type: "button", class: "text-btn", text: "×", "aria-label": "关闭设备卡", onClick: () => selectSpatialDevice(null) }),
      ]),
      buildOsLine(dev),
    );

    const services = dev.services || [];
    if (services.length > 0) {
      const indexed = services.map((s, idx) => ({ s, idx, score: servicePriorityScore(s, matchedIds.has(s.id)) }));
      indexed.sort((a, b) => (a.score !== b.score ? a.score - b.score : a.idx - b.idx));
      const list = el("div", { class: "card-svc-list" });
      for (const { s } of indexed.slice(0, 3)) {
        const sm = serviceSummaryBadge(s);
        const cls = `svc-mini-row ${sm.tone === "err" ? "is-err" : sm.tone === "warn" ? "is-warn" : ""}${matchedIds.has(s.id) ? " is-match" : ""}`;
        list.append(
          el("button", {
            type: "button",
            class: cls,
            onClick: () => openServiceDrawer(dev.id, s.id, { pushHistory: false }),
          }, [
            el("span", { class: "svc-mini-name" }, [
              el("i", { class: `dot ${sm.tone === "err" ? "is-err" : sm.tone === "warn" ? "is-warn" : sm.tone === "ok" ? "is-ok" : "is-muted"}`, "aria-hidden": "true" }),
              el("span", { text: s.name }),
            ]),
            el("span", { class: `svc-mini-state ${sm.tone === "err" ? "is-err" : sm.tone === "warn" ? "is-warn" : sm.tone === "ok" ? "is-ok" : ""}`, text: `${sm.text} ›` }),
          ]),
        );
      }
      card.append(list);
    } else {
      card.append(el("div", { class: "meta-row", text: dev.inventory === "uncollected" ? "服务未采集" : "暂无登记服务" }));
    }

    card.append(
      el("div", { class: "quick-actions" }, [
        el("button", {
          type: "button",
          class: "icon-btn is-compact-btn",
          text: "近看外观",
          onClick: (ev) => openProductViewer(dev.id, ev.currentTarget),
        }),
        el("button", { type: "button", class: "alert-btn", text: `全部服务 (${services.length}) →`, onClick: () => openDeviceDrawer(dev.id) }),
      ]),
    );
    return;
  }

  card.hidden = true;
}

function renderFilterControls() {
  const devices = state.overview?.devices || [];
  clear(dom.groupChips);
  const groupDefs = [["all", "全部", devices.length]];
  for (const g of GROUP_ORDER) {
    const c = devices.filter((d) => d.group === g).length;
    if (c > 0) groupDefs.push([g, g, c]);
  }
  for (const [val, label, count] of groupDefs) {
    dom.groupChips.append(
      el("button", {
        type: "button",
        class: `chip${state.groupFilter === val ? " is-active" : ""}`,
        onClick: () => {
          state.groupFilter = val;
          renderListView();
        },
      }, [
        el("span", { text: label }),
        el("span", { class: "chip-count", text: String(count) }),
      ]),
    );
  }

  const rooms = Array.from(new Set(devices.map((d) => d.room).filter(Boolean)));
  const prevRoom = state.roomFilter;
  clear(dom.roomFilter);
  dom.roomFilter.append(el("option", { value: "all", text: "全部位置" }));
  for (const r of rooms) dom.roomFilter.append(el("option", { value: r, text: r }));
  dom.roomFilter.value = rooms.includes(prevRoom) ? prevRoom : "all";
  if (dom.roomFilter.value !== state.roomFilter) state.roomFilter = "all";

  const isFiltered = state.search.trim() !== "" || state.groupFilter !== "all" || state.statusFilter !== "all" || state.roomFilter !== "all";
  dom.resetFiltersBtn.hidden = !isFiltered;
  dom.searchClear.hidden = state.search.length === 0;
}

function filterDevices() {
  const devices = state.overview?.devices || [];
  const q = state.search.trim().toLowerCase();
  const matchMap = new Map();
  const filtered = [];
  for (const dev of devices) {
    if (state.groupFilter !== "all" && dev.group !== state.groupFilter) continue;
    if (state.roomFilter !== "all" && dev.room !== state.roomFilter) continue;
    if (state.statusFilter === "online" && dev.state !== "online") continue;
    if (state.statusFilter === "offline" && dev.state !== "offline") continue;
    if (state.statusFilter === "sleeping" && dev.state !== "sleeping") continue;
    if (state.statusFilter === "anomaly" && deviceAnomalyCount(dev) === 0) continue;
    if (state.statusFilter === "os-pending" && dev.os?.confidence !== "pending" && dev.os?.confidence !== "unknown") continue;
    if (state.statusFilter === "uncollected" && dev.inventory !== "uncollected") continue;
    if (state.statusFilter === "stale" && !deviceHasStale(dev)) continue;

    const m = matchDeviceSearch(dev, q);
    if (!m.matched) continue;
    matchMap.set(dev.id, m.matchedServiceIds);
    filtered.push(dev);
  }
  return { filtered, matchMap };
}

function renderListView() {
  renderFilterControls();
  const { filtered, matchMap } = filterDevices();
  const total = state.overview?.devices?.length || 0;
  const isFiltered = state.search.trim() !== "" || state.groupFilter !== "all" || state.statusFilter !== "all" || state.roomFilter !== "all";
  dom.filterSummary.textContent = total === 0
    ? ""
    : isFiltered
      ? `显示 ${filtered.length} / ${total} 台设备`
      : `辅助清单共 ${total} 台设备 · 主视图请返回「空间视图」`;

  renderDeviceWall(dom.deviceWall, {
    devices: filtered,
    matchMap,
    selectedDeviceId: state.drawer?.deviceId || null,
    onSelectDevice: (id) => openDeviceDrawer(id),
    onSelectService: (devId, svcId) => openServiceDrawer(devId, svcId, { pushHistory: false }),
    isFiltered,
    hasData: total > 0,
    emptyReason: state.fetchError && !state.overview ? "暂时无法获取设备清单" : "暂无设备记录",
  });
}

function renderEventsView() {
  clear(dom.eventsTimeline);
  const events = state.overview?.events || [];
  const q = state.eventsSearch.trim().toLowerCase();
  const filtered = q
    ? events.filter((e) => e.text.toLowerCase().includes(q) || (e.at || "").toLowerCase().includes(q))
    : events;

  if (events.length === 0) {
    dom.eventsTimeline.append(el("div", { class: "state-panel" }, [
      el("h3", { text: "暂无变化记录" }),
      el("p", { text: "服务端上报变化后将在此按时间展示。" }),
    ]));
    return;
  }
  if (filtered.length === 0) {
    dom.eventsTimeline.append(el("div", { class: "state-panel" }, [
      el("h3", { text: "没有匹配的变化记录" }),
      el("p", { text: "请尝试调整筛选关键词。" }),
    ]));
    return;
  }
  for (const ev of filtered) {
    const links = el("div", { class: "event-links" });
    if (ev.deviceId && findDevice(ev.deviceId)) {
      links.append(el("button", { type: "button", class: "link-btn", text: "空间定位", onClick: () => jumpToSpatial({ deviceId: ev.deviceId }) }));
    }
    if (ev.serviceId && ev.deviceId && findDevice(ev.deviceId)) {
      links.append(el("button", { type: "button", class: "link-btn", text: "服务", onClick: () => openServiceDrawer(ev.deviceId, ev.serviceId, { pushHistory: false }) }));
    }
    if (ev.pathId) {
      links.append(el("button", { type: "button", class: "link-btn", text: "追踪路径", onClick: () => jumpToSpatial({ pathId: ev.pathId }) }));
    }
    dom.eventsTimeline.append(
      el("div", { class: "event-card" }, [
        el("div", { class: "event-main" }, [
          el("span", { class: "event-time", text: ev.at ? formatDateTime(ev.at) : "时间未知" }),
          el("span", { class: "event-text", text: ev.text }),
        ]),
        links.childNodes.length > 0 ? links : null,
      ]),
    );
  }
}

function renderDrawer() {
  if (!state.drawer || !state.overview) return;
  const dev = findDevice(state.drawer.deviceId);
  if (!dev) {
    closeDrawer();
    return;
  }
  const prevScroll = dom.drawerBody.scrollTop;
  dom.drawerBackBtn.hidden = state.drawerHistory.length === 0;

  if (state.drawer.type === "device") {
    dom.drawerTitle.textContent = dev.name;
    renderDeviceDetail(dom.drawerBody, {
      device: dev,
      overview: state.overview,
      serviceFilter: state.serviceFilter,
      onServiceFilterChange: (val) => {
        state.serviceFilter = val;
        renderDrawer();
      },
      onOpenService: (devId, svcId) => openServiceDrawer(devId, svcId, { pushHistory: true }),
      onTracePath: (pathId) => jumpToSpatial({ pathId }),
      onOpenDevice: (devId) => openDeviceDrawer(devId, { pushHistory: true }),
      onOpenTopology: (devId) => jumpToSpatial({ deviceId: devId }),
      onInspectModel: (devId, triggerEl) => openProductViewer(devId, triggerEl),
    });
  } else if (state.drawer.type === "service") {
    const svc = (dev.services || []).find((s) => s.id === state.drawer.serviceId);
    if (!svc) {
      openDeviceDrawer(dev.id);
      return;
    }
    dom.drawerTitle.textContent = `${dev.name} / ${svc.name}`;
    renderServiceDetail(dom.drawerBody, {
      device: dev,
      service: svc,
      overview: state.overview,
      expandedPathId: state.expandedPathId,
      onToggleExpandPath: (pathId) => {
        state.expandedPathId = state.expandedPathId === pathId ? null : pathId;
        renderDrawer();
      },
      onTracePath: (pathId) => jumpToSpatial({ pathId }),
      onOpenDevice: (devId) => openDeviceDrawer(devId, { pushHistory: true }),
    });
  }
  dom.drawerBody.scrollTop = prevScroll;
}

async function openAssetsDrawer() {
  dom.assetsBackdrop.hidden = false;
  dom.assetsDrawer.hidden = false;
  document.body.style.overflow = "hidden";
  clear(dom.assetsBody);

  if (!state.manifestCache) {
    dom.assetsBody.append(el("div", { class: "meta-row", text: "正在读取本地素材清单…" }));
    try {
      state.manifestCache = await fetchManifest();
    } catch (err) {
      clear(dom.assetsBody);
      dom.assetsBody.append(el("div", { class: "state-panel" }, [
        el("h3", { text: "读取素材清单失败" }),
        el("p", { text: err?.message || "未找到 assets/manifest.json" }),
      ]));
      return;
    }
  }

  clear(dom.assetsBody);
  const m = state.manifestCache;
  const photos = Array.isArray(m.photos) ? m.photos : [];
  const icons = Array.isArray(m.icons) ? m.icons : [];

  dom.assetsBody.append(
    el("section", { class: "drawer-section" }, [
      el("h3", { class: "drawer-section-title", text: "本地 3D 渲染引擎" }),
      el("div", { class: "meta-row", text: "Three.js 0.174.0（MIT 许可，官方 npm 发布包本地静态引入，包含 OrbitControls / GLTFLoader / RoomEnvironment / MeshoptDecoder，零 CDN）。许可全文见 web/vendor/three/LICENSE。" }),
    ]),
  );

  const pGrid = el("div", { class: "asset-grid" });
  for (const p of photos) {
    const safePage = safeAttributionUrl(p.pageUrl);
    const safeLic = safeAttributionUrl(p.licenseUrl);
    pGrid.append(
      el("div", { class: "asset-card" }, [
        el("div", { class: "asset-thumb-box" }, [el("img", { src: p.file, alt: p.label, loading: "lazy" })]),
        el("strong", { text: p.label }),
        el("div", { class: "asset-meta" }, [
          el("div", { text: `素材键：${p.key}` }),
          el("div", { text: `作者：${p.author || "未知"}` }),
          el("div", { text: `许可：${p.license || "未注明"}` }),
        ]),
        el("div", { class: "event-links" }, [
          safePage ? el("a", { href: safePage, target: "_blank", rel: "noopener noreferrer", class: "link-btn", text: "来源文件页" }) : null,
          safeLic ? el("a", { href: safeLic, target: "_blank", rel: "noopener noreferrer", class: "link-btn", text: "许可说明" }) : null,
        ]),
      ]),
    );
  }
  dom.assetsBody.append(
    el("section", { class: "drawer-section" }, [
      el("h3", { class: "drawer-section-title", text: `参考外观图片署名（${photos.length} 张）` }),
      pGrid,
    ]),
  );

  const iGrid = el("div", { class: "asset-icon-grid" });
  for (const ic of icons) {
    const meta = getRawIconById(ic.id);
    const safeSrc = safeAttributionUrl(ic.source);
    iGrid.append(
      el("div", { class: "asset-icon-item" }, [
        el("img", { src: ic.file, alt: ic.id, class: meta?.mono ? "is-mono" : "" }),
        el("div", { class: "asset-icon-info" }, [
          el("div", { class: "mono asset-icon-id", text: ic.id }),
          el("div", { class: "asset-icon-sub", text: `${ic.author} · ${ic.license}` }),
          safeSrc ? el("a", { href: safeSrc, target: "_blank", rel: "noopener noreferrer", class: "link-btn link-btn-flush", text: "来源" }) : null,
        ]),
      ]),
    );
  }
  dom.assetsBody.append(
    el("section", { class: "drawer-section" }, [
      el("h3", { class: "drawer-section-title", text: `系统与通用图标（${icons.length} 个 SVG）` }),
      iGrid,
    ]),
  );
  dom.assetsBody.focus({ preventScroll: true });
}

function closeAssetsDrawer() {
  dom.assetsBackdrop.hidden = true;
  dom.assetsDrawer.hidden = true;
  if (!state.drawer) document.body.style.overflow = "";
  dom.assetsBtn.focus({ preventScroll: true });
}

async function renderAll({ isRefresh = false } = {}) {
  renderHeaderAndMode();
  renderStatusStrip();
  renderAlertBanner();

  const hasDevices = Boolean(state.overview && state.overview.devices.length > 0);
  dom.spatialEmptyOverlay.hidden = hasDevices;

  if (spatialCtrl && state.overview) {
    await spatialCtrl.updateData(state.overview, { isRefresh });
    renderSpatialQuickCard();
  }
  if (state.activeView === "list") renderListView();
  if (state.activeView === "events") renderEventsView();
  if (state.drawer) renderDrawer();
}

function bindEvents() {
  for (const tab of dom.navTabs) {
    tab.addEventListener("click", () => switchView(tab.dataset.view));
  }

  dom.scenarioSelect.addEventListener("change", () => {
    const val = dom.scenarioSelect.value;
    state.scenario = val;
    state.alertDnsExpanded = false;
    state.spatialSelectedPathId = null;
    state.spatialSelectedDeviceId = null;
    state.spatialLayer = "key";
    syncSpatialLayerTabs();
    if (spatialCtrl) spatialCtrl.setLayer("key");
    loadData({ scenarioOverride: val });
  });

  dom.refreshBtn.addEventListener("click", () => loadData({ silent: false }));
  dom.themeBtn.addEventListener("click", toggleTheme);
  dom.assetsBtn.addEventListener("click", openAssetsDrawer);
  dom.assetsCloseBtn.addEventListener("click", closeAssetsDrawer);
  dom.assetsBackdrop.addEventListener("click", closeAssetsDrawer);

  dom.drawerCloseBtn.addEventListener("click", closeDrawer);
  dom.drawerBackdrop.addEventListener("click", closeDrawer);
  dom.drawerBackBtn.addEventListener("click", goBackDrawer);

  for (const tab of dom.spatialLayerTabs) {
    tab.addEventListener("click", () => {
      state.spatialLayer = tab.dataset.spatialLayer;
      state.spatialSelectedPathId = null;
      syncSpatialLayerTabs();
      if (spatialCtrl) {
        spatialCtrl.setLayer(state.spatialLayer);
        spatialCtrl.setSelection({ deviceId: state.spatialSelectedDeviceId, pathId: null, highlightedIds: state.spatialSelectedDeviceId ? [state.spatialSelectedDeviceId] : [] });
      }
      renderSpatialQuickCard();
    });
  }

  dom.spatialLabelsBtn.addEventListener("click", () => {
    state.spatialShowLabels = !state.spatialShowLabels;
    dom.spatialLabelsBtn.setAttribute("aria-pressed", state.spatialShowLabels ? "true" : "false");
    if (spatialCtrl) spatialCtrl.setShowLabels(state.spatialShowLabels);
  });

  const doResetCamera = () => {
    state.spatialRoomFocus = "all";
    for (const b of dom.roomFocusBtns) b.classList.toggle("is-active", b.dataset.roomFocus === "all");
    if (spatialCtrl) spatialCtrl.resetCamera();
  };
  dom.spatialResetBtn.addEventListener("click", doResetCamera);
  if (dom.spatialResetMobileBtn) dom.spatialResetMobileBtn.addEventListener("click", doResetCamera);
  if (dom.spatialToolsToggle && dom.spatialToolbarRight) {
    dom.spatialToolsToggle.addEventListener("click", () => {
      state.mobileToolsExpanded = !state.mobileToolsExpanded;
      dom.spatialToolbarRight.classList.toggle("is-expanded", state.mobileToolsExpanded);
      dom.spatialToolsToggle.setAttribute("aria-expanded", state.mobileToolsExpanded ? "true" : "false");
      if (spatialCtrl) spatialCtrl.resize();
    });
  }

  for (const btn of dom.roomFocusBtns) {
    btn.addEventListener("click", () => {
      const key = btn.dataset.roomFocus;
      state.spatialRoomFocus = key;
      for (const b of dom.roomFocusBtns) b.classList.toggle("is-active", b === btn);
      if (spatialCtrl) spatialCtrl.focusZone(key);
    });
  }

  dom.spatialSearchInput.addEventListener("input", () => {
    state.spatialSearch = dom.spatialSearchInput.value;
    const q = state.spatialSearch.trim().toLowerCase();
    if (!q || !state.overview) {
      if (spatialCtrl) spatialCtrl.setSelection({ deviceId: state.spatialSelectedDeviceId, pathId: state.spatialSelectedPathId, highlightedIds: [] });
      return;
    }
    const hits = state.overview.devices.filter((d) => matchDeviceSearch(d, q).matched);
    if (hits.length > 0) {
      state.spatialSelectedDeviceId = hits[0].id;
      state.spatialSelectedPathId = null;
      if (spatialCtrl) {
        spatialCtrl.setSelection({
          deviceId: hits[0].id,
          pathId: null,
          highlightedIds: hits.map((d) => d.id),
        });
        spatialCtrl.focusDevice(hits[0].id);
      }
      renderSpatialQuickCard();
    } else if (spatialCtrl) {
      spatialCtrl.setSelection({ deviceId: null, pathId: null, highlightedIds: [] });
    }
  });

  dom.searchInput.addEventListener("input", () => {
    state.search = dom.searchInput.value;
    renderListView();
  });
  dom.searchClear.addEventListener("click", () => {
    state.search = "";
    dom.searchInput.value = "";
    dom.searchInput.focus();
    renderListView();
  });
  dom.statusFilter.addEventListener("change", () => {
    state.statusFilter = dom.statusFilter.value;
    renderListView();
  });
  dom.roomFilter.addEventListener("change", () => {
    state.roomFilter = dom.roomFilter.value;
    renderListView();
  });
  dom.resetFiltersBtn.addEventListener("click", () => {
    state.search = "";
    dom.searchInput.value = "";
    state.groupFilter = "all";
    state.statusFilter = "all";
    dom.statusFilter.value = "all";
    state.roomFilter = "all";
    dom.roomFilter.value = "all";
    renderListView();
  });
  dom.eventsSearch.addEventListener("input", () => {
    state.eventsSearch = dom.eventsSearch.value;
    renderEventsView();
  });

  document.addEventListener("keydown", (e) => {
    const typing = document.activeElement && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);
    if (e.key === "Escape") {
      if (viewerCtrl?.isOpen) viewerCtrl.close();
      else if (!dom.assetsDrawer.hidden) closeAssetsDrawer();
      else if (state.drawer) closeDrawer();
      else if (state.spatialSelectedDeviceId || state.spatialSelectedPathId) jumpToSpatial({});
      return;
    }
    if (!typing && e.key === "/") {
      e.preventDefault();
      if (state.activeView === "spatial") dom.spatialSearchInput.focus();
      else if (state.activeView === "list") dom.searchInput.focus();
    } else if (!typing && (e.key === "r" || e.key === "R") && !e.metaKey && !e.ctrlKey) {
      e.preventDefault();
      loadData({ silent: false });
    }
  });
}

function start() {
  initTheme();
  initSpatial();
  bindEvents();
  loadData({ silent: false });
  window.setInterval(() => {
    if (!document.hidden) loadData({ silent: true });
  }, POLL_INTERVAL_MS);
}

start();
