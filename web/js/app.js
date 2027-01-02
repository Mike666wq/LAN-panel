import { el, clear, safeAttributionUrl } from "./dom.js";
import {
  fetchOverview,
  fetchManifest,
  fetchDeviceDetail,
  fetchDiscoveryStatus,
  fetchDiscoveryPending,
  configureDiscoverySource,
  deleteDiscoverySource,
  syncDiscoveryNow,
  confirmDiscoveredDevice,
  linkDiscoveredDevice,
  mergeDevices,
  undoDeviceMerge,
  bindDeviceMac,
  resolveDiscoveryPending,
  saveDeviceSshBinding,
  deleteDeviceSshBinding,
  collectDeviceSsh,
  fetchDeviceNetworkRelations,
  saveDeviceNetworkRoles,
  createDeviceNetworkRelation,
  updateNetworkRelation,
  deleteNetworkRelation,
  fetchClassificationRules,
  saveClassificationRules,
  applyClassificationRules,
  createDevice,
  updateDevice,
  deleteDevice,
  importDeviceReport,
  checkAuth,
  createAdminSession,
  destroyAdminSession,
  hasAdminSession,
  setAdminSessionActive,
  listDeviceTokens,
  createDeviceToken,
  revokeDeviceToken,
  setAdminToken,
  clearAdminToken,
  hasAdminToken,
} from "./api.js";
import { getRawIconById } from "./assets.js";
import {
  loadFlowUiManifest,
  hydrateStaticFlowUiIcons,
  setThemeFlowUiIcon,
  installFlowUiIconResolver,
  getFlowUiCatalogSummary,
  getFlowUiCategoryLabel,
} from "./flow-ui-icons.js";
import { renderDeviceWall, buildOsLine, INVENTORY_FILTER_CHIPS, matchesInventoryFilterChip } from "./wall.js";
import { render2DTopologyView } from "./topology.js";
import { renderDeviceDetail, renderServiceDetail, renderHopChain, setDeviceDetailTab } from "./detail.js";
import { renderCommandPanel, countHiddenOfflineUnknown, resolveSseStatusMeta } from "./command-panel.js";
import { renderDiscoveryDrawer, renderLinkDeviceForm } from "./discovery-ui.js";
import { renderClassificationDrawer, CLASSIFICATION_PRESETS } from "./classification-ui.js";
import { createLayer2Hook, classifyDeviceOsEligibility } from "./linux-ssh.js";
import {
  createNetworkOverviewPanel,
  createDeviceNetworkRelationsPanel,
  detectRelationConflictIds,
  reconstructRelationPath,
  renderNetworkPathChain,
  NETWORK_ROLE_LABELS,
  NETWORK_MODE_LABELS,
} from "./network-relations.js";
import { IsoCanvasController } from "./iso-canvas.js";
import { SpatialSceneController } from "./spatial.js";
import { CONCEPT_DEMO_ZONE_LABELS } from "./spatial-scene.js";
import { ProductViewerController } from "./viewer.js";
import {
  renderAuthPrompt,
  createDeviceDraft,
  buildDevicePayloadFromDraft,
  renderDeviceForm,
  createServiceDraft,
  renderServiceForm,
  createReportDraft,
  renderReportImportForm,
} from "./forms.js";
import {
  GROUP_ORDER,
  SCENARIO_LABELS,
  computeRoomGroups,
  deviceRoleInfo,
  deviceStateInfo,
  deviceAnomalyCount,
  deviceHasStale,
  discoveryPresenceMeta,
  getDeviceLastObservedAt,
  isDeviceTrulyOnline,
  isDevicePendingDiscovery,
  isDeviceRecentlyDeparted,
  selfLivenessInfo,
  matchesRoomFilterKey,
  checkStateInfo,
  formatCompactTime,
  formatLatencyMs,
  formatRelativeFreshness,
  formatDateTime,
  formatVitalDisplayValue,
  resolveDeviceDisplayName,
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
import { resolveZoneKey } from "./catalog.js";
import { createRoleGlyph } from "./wall.js";

function appendNodes(parent, ...nodes) {
  for (const n of nodes) {
    if (n === null || n === undefined || n === false) continue;
    parent.append(n instanceof Node ? n : document.createTextNode(String(n)));
  }
}

function captureFocusKey(rootEl) {
  if (!rootEl) return null;
  const active = document.activeElement;
  if (!(active instanceof HTMLElement) || !rootEl.contains(active)) return null;
  return active.dataset.focusKey || null;
}

function restoreFocusKey(rootEl, key) {
  if (!rootEl || !key) return;
  const target = rootEl.querySelector(`[data-focus-key="${CSS.escape(key)}"]`);
  if (target instanceof HTMLElement) target.focus({ preventScroll: true });
}

function findSpatialDeviceLabelEl(deviceId) {
  if (!deviceId || !dom.spatialMount) return null;
  const esc = CSS.escape(deviceId);
  const webglBtn = dom.spatialMount.querySelector(`.spatial-label-btn[data-device-id="${esc}"]`);
  if (webglBtn instanceof HTMLElement && !webglBtn.hidden && webglBtn.offsetParent !== null) {
    return webglBtn;
  }
  const svgNode = dom.spatialMount.querySelector(`svg g[data-device-id="${esc}"]`);
  if (svgNode && typeof svgNode.focus === "function") {
    return svgNode;
  }
  return null;
}

function focusDeviceLabelIfFromQuickCard(prevDeviceId, wasInQuickCard) {
  if (!wasInQuickCard || !prevDeviceId || state.activeView !== "spatial") return;
  const labelEl = findSpatialDeviceLabelEl(prevDeviceId);
  if (labelEl) labelEl.focus({ preventScroll: true });
}

function recordDrawerOpener(fallbackDeviceId = null) {
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  state.lastFocusEl = active;
  const inQuickCard = Boolean(active && dom.spatialQuickCard && dom.spatialQuickCard.contains(active));
  if (inQuickCard) {
    const devId = state.spatialSelectedDeviceId
      || state.spatialSelectedNetworkPath?.deviceId
      || fallbackDeviceId
      || null;
    state.lastFocusMeta = {
      scope: "quick-card",
      focusKey: active.dataset.focusKey || null,
      deviceId: devId,
      pathId: state.spatialSelectedPathId || null,
      nrId: state.spatialSelectedNetworkPath?.id || state.spatialSelectedNetworkPath?.relationId || null,
    };
  } else if (active?.dataset?.deviceId) {
    state.lastFocusMeta = {
      scope: "spatial-label",
      focusKey: null,
      deviceId: active.dataset.deviceId,
      pathId: null,
      nrId: null,
    };
  } else if (fallbackDeviceId) {
    state.lastFocusMeta = {
      scope: "device",
      focusKey: null,
      deviceId: fallbackDeviceId,
      pathId: null,
      nrId: null,
    };
  } else {
    state.lastFocusMeta = null;
  }
}

function restoreDrawerFocus() {
  const elRef = state.lastFocusEl;
  const meta = state.lastFocusMeta;
  state.lastFocusEl = null;
  state.lastFocusMeta = null;

  const isElInHiddenQuickCard = Boolean(
    elRef && dom.spatialQuickCard && dom.spatialQuickCard.contains(elRef) && dom.spatialQuickCard.hidden,
  );
  if (elRef && document.body.contains(elRef) && !isElInHiddenQuickCard && elRef.offsetParent !== null) {
    elRef.focus({ preventScroll: true });
    if (document.activeElement === elRef) return;
  }

  // When poll/refresh rebuilt #spatial-quick-card DOM, restore original [data-focus-key] if card is still visible for same context
  if (meta?.scope === "quick-card" && meta.focusKey && dom.spatialQuickCard && !dom.spatialQuickCard.hidden) {
    const sameContext = meta.nrId
      ? (state.spatialSelectedNetworkPath?.id === meta.nrId || state.spatialSelectedNetworkPath?.relationId === meta.nrId)
      : meta.pathId
        ? state.spatialSelectedPathId === meta.pathId
        : meta.deviceId
          ? state.spatialSelectedDeviceId === meta.deviceId
          : true;
    if (sameContext) {
      const liveBtn = dom.spatialQuickCard.querySelector(`[data-focus-key="${CSS.escape(meta.focusKey)}"]`);
      if (liveBtn instanceof HTMLElement && liveBtn.offsetParent !== null) {
        liveBtn.focus({ preventScroll: true });
        if (document.activeElement === liveBtn) return;
      }
    }
  }

  // If the quick card was closed/hidden or the original button no longer exists, fall back to the original device label
  if (meta?.deviceId && state.activeView === "spatial") {
    const labelEl = findSpatialDeviceLabelEl(meta.deviceId);
    if (labelEl) {
      labelEl.focus({ preventScroll: true });
      if (document.activeElement === labelEl) return;
    }
  }

  if (elRef && document.body.contains(elRef) && !isElInHiddenQuickCard) {
    elRef.focus({ preventScroll: true });
  }
}

const POLL_INTERVAL_MS = 30000;
const SSE_DEBOUNCE_MS = 400;

const state = {
  overview: null,
  lastUpdatedOk: null,
  fetchError: null,
  authRequired: false,
  loading: false,
  requestSeq: 0,
  abortCtrl: null,
  sseState: "idle", // idle | connecting | open | disconnected | unsupported
  sseSource: null,
  sseRefreshTimer: null,
  scenario: null, // null lets server decide default (dns in demo, null in live)
  activeView: "spatial", // spatial (default hero) | topology | list | events
  topologyLayer: "all", // all | access | route | proxy | overlay
  topologySelectedDeviceId: null,
  search: "",
  spatialSearch: "",
  spatialSearchHits: [],
  spatialSearchIdx: 0,
  spatialEngine: "3d", // 3d (WebGL orbit hero) | iso (2.5D studio canvas)
  spatialLayer: "key", // key | access | route | proxy | overlay | all
  spatialSelectedDeviceId: null,
  spatialSelectedPathId: null,
  spatialSelectedNetworkPath: null, // traced network relation path
  spatialSelectedNetworkPathSegment: null,
  nrPanelOpen: false,
  nrPurposeFilter: null,
  detailNrSeq: 0,
  detailNrCache: null, // { deviceId, data, loading, error }
  spatialPresenceFilter: "all", // all | online | pending | departed
  spatialHideOfflineUnknown: true,
  commandPanelUserCollapsed: false,
  commandPanelForceOpen: false,
  spatialShowLabels: true,
  spatialRoomFocus: "all",
  spatialLabelStats: { visible: 0, total: 0 },
  discoveryCache: null, // { status, pending, loading, error }
  discoveryDraft: null,
  classificationState: null, // { rules, onlyUnclassified, loading, dirty, error }
  alertDnsExpanded: false,
  mobileStatusExpanded: false,
  mobileToolsExpanded: false,
  groupFilter: "all",
  inventoryChip: "all",
  statusFilter: "all",
  roomFilter: "all",
  eventsSearch: "",
  drawer: null, // { type: 'device' | 'service' | 'auth' | 'device-form' | 'service-form' | 'report-import', ... }
  drawerHistory: [],
  formDraft: null,
  formBusy: false,
  formError: null,
  formErrorStatus: 0,
  formErrorDetails: null,
  formConflict: null,
  formResultBanner: null,
  authResumeState: null,
  detailFetchSeq: 0,
  detailReportsCache: null, // { deviceId, reports, loading, error }
  detailTokensSeq: 0,
  detailTokensCache: null, // { deviceId, tokens, loading, error, newToken, busy }
  serviceFilter: "all",
  expandedPathId: null,
  lastFocusEl: null,
  lastFocusMeta: null,
  manifestCache: null,
  theme: "light",
};

const dom = {
  modeBadge: document.getElementById("mode-badge"),
  scenarioControl: document.getElementById("scenario-control"),
  scenarioSelect: document.getElementById("scenario-select"),
  authBtn: document.getElementById("auth-btn"),
  authBtnLabel: document.getElementById("auth-btn-label"),
  refreshBtn: document.getElementById("refresh-btn"),
  assetsBtn: document.getElementById("assets-btn"),
  themeBtn: document.getElementById("theme-btn"),
  themeSun: document.getElementById("theme-icon-sun"),
  themeMoon: document.getElementById("theme-icon-moon"),
  navTabs: Array.from(document.querySelectorAll(".nav-tab")),
  primaryNav: document.querySelector(".primary-nav"),
  statusStrip: document.getElementById("status-strip"),
  alertBanner: document.getElementById("alert-banner"),
  viewSpatial: document.getElementById("view-spatial"),
  viewTopology: document.getElementById("view-topology"),
  viewList: document.getElementById("view-list"),
  viewEvents: document.getElementById("view-events"),
  spatialToolbar: document.getElementById("spatial-toolbar"),
  spatialLegend: document.querySelector(".spatial-legend"),
  spatialHint: document.getElementById("spatial-hint"),
  spatialLayerTabs: Array.from(document.querySelectorAll("[data-spatial-layer]")),
  spatialPresenceBtns: Array.from(document.querySelectorAll("[data-presence-filter]")),
  spatialDiscoveryBtn: document.getElementById("spatial-discovery-btn"),
  spatialClassificationBtn: document.getElementById("spatial-classification-btn"),
  listClassificationBtn: document.getElementById("list-classification-btn"),
  spatialSvgZoom: document.getElementById("spatial-svg-zoom"),
  svgZoomIn: document.getElementById("svg-zoom-in"),
  svgZoomOut: document.getElementById("svg-zoom-out"),
  spatialSearchInput: document.getElementById("spatial-search-input"),
  spatialSearchCount: document.getElementById("spatial-search-count"),
  spatialSearchPrev: document.getElementById("spatial-search-prev"),
  spatialSearchNext: document.getElementById("spatial-search-next"),
  spatialSearchClear: document.getElementById("spatial-search-clear"),
  spatialRoomSelect: document.getElementById("spatial-room-select"),
  spatialEngineBtns: Array.from(document.querySelectorAll("[data-spatial-engine]")),
  spatialFilterBanner: document.getElementById("spatial-filter-banner"),
  spatialLabelStats: document.getElementById("spatial-label-stats"),
  nrToggleBtn: document.getElementById("nr-toggle-btn"),
  nrToggleMobileBtn: document.getElementById("nr-toggle-mobile-btn"),
  nrOverviewPanel: document.getElementById("nr-overview-panel"),
  nrOverviewMount: document.getElementById("nr-overview-mount"),
  nrClearTraceBtn: document.getElementById("nr-clear-trace-btn"),
  nrCloseBtn: document.getElementById("nr-close-btn"),
  commandPanel: document.getElementById("command-panel"),
  commandPanelToggleBtn: document.getElementById("command-panel-toggle-btn"),
  spatialHideUnknownBtn: document.getElementById("spatial-hide-unknown-btn"),
  spatialAddBtn: document.getElementById("spatial-add-btn"),
  spatialAddMobileBtn: document.getElementById("spatial-add-mobile-btn"),
  spatialLabelsBtn: document.getElementById("spatial-labels-btn"),
  spatialResetBtn: document.getElementById("spatial-reset-btn"),
  spatialResetMobileBtn: document.getElementById("spatial-reset-mobile-btn"),
  spatialToolsToggle: document.getElementById("spatial-tools-toggle"),
  spatialToolbarRight: document.getElementById("spatial-toolbar-right"),
  spatialMoreBtn: document.getElementById("spatial-more-btn"),
  spatialMoreDot: document.getElementById("spatial-more-dot"),
  spatialSecondaryPopover: document.getElementById("spatial-secondary-popover"),
  spatialMount: document.getElementById("spatial-mount"),
  spatialDisclaimer: document.getElementById("spatial-disclaimer"),
  spatialQuickCard: document.getElementById("spatial-quick-card"),
  spatialEmptyOverlay: document.getElementById("spatial-empty-overlay"),
  spatialEmptyTitle: document.getElementById("spatial-empty-title"),
  spatialEmptyDesc: document.getElementById("spatial-empty-desc"),
  spatialEmptyActions: document.getElementById("spatial-empty-actions"),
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

function canUseSshCollect() {
  return Boolean(state.overview?.mode === "live" && state.overview?.capabilities?.sshCollect);
}

const linuxSshHook = createLayer2Hook({
  onSaveBinding: (deviceId, payload, { signal }) => saveDeviceSshBinding(deviceId, payload, { signal }),
  onDeleteBinding: (deviceId, bindingVersion, { signal }) => deleteDeviceSshBinding(deviceId, bindingVersion, { signal }),
  onCollect: (deviceId, payload, { signal }) => collectDeviceSsh(deviceId, payload, { signal }),
  onAuthRequired: ({ message }) => {
    openAuthDrawer({ message: message || "管理令牌已失效，请重新验证。" });
  },
  onResult: async (deviceId, outcome) => {
    if (outcome?.kind === "binding_saved" || outcome?.kind === "binding_deleted") {
      await loadData({ silent: true, preserveCamera: true });
      return;
    }
    if (["success", "partial", "uncollected", "conflict"].includes(outcome?.kind)) {
      await loadData({ silent: true, preserveCamera: true });
      if (state.drawer?.type === "device" && state.drawer.deviceId === deviceId) {
        loadLiveDeviceReports(deviceId, { force: true });
      }
    }
  },
});
window.LAN_LAYER2_HOOKS = [linuxSshHook];

let nrOverviewPanel = null;
let activeDeviceNrPanel = null;
let activeDeviceNrId = null;

function destroyLayer2Hook() {
  try {
    linuxSshHook.destroy();
  } catch {
    // ignore cleanup errors
  }
}

function destroyRoleAccessHook() {
  if (activeDeviceNrPanel) {
    try {
      activeDeviceNrPanel.destroy();
    } catch {
      // ignore cleanup errors
    }
    activeDeviceNrPanel = null;
    activeDeviceNrId = null;
  }
}

function hasPendingRoleAccessInput() {
  return Boolean(activeDeviceNrPanel && typeof activeDeviceNrPanel.hasPendingInput === "function" && activeDeviceNrPanel.hasPendingInput());
}

function loadLiveDeviceNetworkRelations(deviceId, { force = false } = {}) {
  if (state.overview?.mode !== "live" || state.authRequired) return;
  if (!force && state.detailNrCache?.deviceId === deviceId && (state.detailNrCache.loading || state.detailNrCache.data)) {
    return;
  }
  const seq = ++state.detailNrSeq;
  state.detailNrCache = { deviceId, data: state.detailNrCache?.deviceId === deviceId ? state.detailNrCache.data : null, loading: true, error: null };
  fetchDeviceNetworkRelations(deviceId)
    .then((data) => {
      if (seq !== state.detailNrSeq || state.authRequired || !state.overview) return;
      state.detailNrCache = { deviceId, data, loading: false, error: null };
      if (activeDeviceNrPanel && activeDeviceNrId === deviceId && !hasPendingRoleAccessInput()) {
        const latestDev = data.device || findDevice(deviceId);
        activeDeviceNrPanel.update({
          device: latestDev,
          devices: state.overview?.devices || [],
          links: state.overview?.links || [],
          paths: data.paths || state.overview?.networkPaths || [],
          conflicts: data.conflicts || [],
          suggestedRoles: data.suggestedRoles || [],
          readOnly: !canWriteInventory(),
        });
      }
    })
    .catch((err) => {
      if (seq !== state.detailNrSeq || state.authRequired || !state.overview) return;
      state.detailNrCache = { deviceId, data: null, loading: false, error: err?.message || "读取失败" };
    });
}

const roleAccessHook = {
  render({ container, device, overview, canWrite, isLive, onOpenDevice }) {
    destroyRoleAccessHook();
    if (!container || !device) return;
    activeDeviceNrId = device.id;
    const nrCache = state.detailNrCache?.deviceId === device.id ? state.detailNrCache.data : null;
    const panel = createDeviceNetworkRelationsPanel({
      container,
      onSaveRoles: async (devId, payload) => {
        await saveDeviceNetworkRoles(devId, payload);
        await loadData({ silent: true, preserveCamera: true });
        loadLiveDeviceNetworkRelations(devId, { force: true });
      },
      onCreateRelation: async (devId, payload) => {
        await createDeviceNetworkRelation(devId, payload);
        await loadData({ silent: true, preserveCamera: true });
        loadLiveDeviceNetworkRelations(devId, { force: true });
      },
      onUpdateRelation: async (relId, payload) => {
        await updateNetworkRelation(relId, payload);
        await loadData({ silent: true, preserveCamera: true });
        loadLiveDeviceNetworkRelations(device.id, { force: true });
      },
      onDeleteRelation: async (relId, revision, devId) => {
        await deleteNetworkRelation(relId, { revision, deviceId: devId });
        await loadData({ silent: true, preserveCamera: true });
        loadLiveDeviceNetworkRelations(devId || device.id, { force: true });
      },
      onTracePath: (path, relation, dev) => {
        traceNetworkPath(path, { relation, device: dev || device, closeDetailDrawer: true });
      },
      onSelectDevice: (devId) => {
        if (typeof onOpenDevice === "function") onOpenDevice(devId);
        else openDeviceDrawer(devId, { pushHistory: true });
      },
      onAuthRequired: ({ message }) => {
        openAuthDrawer({ message: message || "管理令牌已失效，请重新验证。" });
      },
    });
    activeDeviceNrPanel = panel;
    panel.update({
      device: nrCache?.device || device,
      devices: overview?.devices || [],
      links: overview?.links || [],
      paths: nrCache?.paths || overview?.networkPaths || [],
      conflicts: nrCache?.conflicts || [],
      suggestedRoles: nrCache?.suggestedRoles || [],
      readOnly: !canWrite,
    });
    if (isLive && !nrCache) {
      loadLiveDeviceNetworkRelations(device.id, { force: false });
    }
  },
};
window.LAN_ROLE_ACCESS_HOOKS = [roleAccessHook];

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
  setThemeFlowUiIcon(state.theme);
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

function loadInitialSpatialEngine() {
  try {
    const saved = localStorage.getItem("lan-panel-spatial-engine-v2");
    if (saved === "3d" || saved === "iso") return saved;
  } catch {
    // ignore storage errors
  }
  return "3d";
}

function syncSpatialEngineBtns() {
  const cur = state.spatialEngine || "3d";
  for (const btn of dom.spatialEngineBtns || []) {
    const active = btn.dataset.spatialEngine === cur;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  }
  if (dom.spatialHint) {
    dom.spatialHint.textContent = cur === "iso"
      ? "拖拽平移 · 滚轮缩放 · 悬停高亮连线 · 点击设备查看详情"
      : "360° 拖拽环绕 · 滚轮/双指缩放 · 点击设备或连线 · / 检索";
  }
  if (dom.spatialDisclaimer) {
    dom.spatialDisclaimer.hidden = cur === "iso" || state.overview?.mode !== "demo";
  }
}

function mountSpatialEngine(engine = "3d") {
  if (spatialCtrl) {
    try { spatialCtrl.dispose(); } catch { /* ignore */ }
    spatialCtrl = null;
  }
  const callbacks = {
    onSelectDevice: (deviceId) => selectSpatialDevice(deviceId),
    onSelectPath: (pathId) => selectSpatialPath(pathId),
    onSelectNetworkPath: (np, { segmentIndex = null } = {}) => {
      const dev = np?.deviceId ? findDevice(np.deviceId) : null;
      const rel = dev && np?.relationId ? (dev.networkRelations || []).find((r) => r.id === np.relationId) : null;
      traceNetworkPath(np, { relation: rel, device: dev, segmentIndex });
    },
    onLabelStats: (stats) => updateSpatialLabelStats(stats),
  };
  spatialCtrl = engine === "3d"
    ? new SpatialSceneController(dom.spatialMount, callbacks)
    : new IsoCanvasController(dom.spatialMount, callbacks);

  spatialCtrl.setTheme(state.theme);
  spatialCtrl.setLayer(state.spatialLayer);
  spatialCtrl.setPresenceFilter(state.spatialPresenceFilter);
  spatialCtrl.setRoomFilter(state.spatialRoomFocus);
  spatialCtrl.setHideOfflineUnknown(state.spatialHideOfflineUnknown);
  spatialCtrl.setShowLabels(state.spatialShowLabels);
  if (dom.spatialSvgZoom) {
    dom.spatialSvgZoom.hidden = spatialCtrl.mode !== "svg";
  }
  syncSpatialEngineBtns();
}

function switchSpatialEngine(nextEngine) {
  const target = nextEngine === "iso" ? "iso" : "3d";
  if (state.spatialEngine === target && spatialCtrl) return;
  state.spatialEngine = target;
  try {
    localStorage.setItem("lan-panel-spatial-engine-v2", target);
  } catch {
    // ignore storage errors
  }
  mountSpatialEngine(target);
  if (state.overview && spatialCtrl) {
    spatialCtrl.updateData(state.overview, { isRefresh: false }).then(() => {
      reconcileSpatialFilters({ autoFocus: false });
      renderSpatialQuickCard();
    });
  }
}

function initSpatial() {
  state.spatialEngine = loadInitialSpatialEngine();
  mountSpatialEngine(state.spatialEngine);

  const modal = document.getElementById("viewer-modal");
  if (modal) {
    viewerCtrl = new ProductViewerController(modal, {
      onOpenServices: (deviceId) => openDeviceDrawer(deviceId),
    });
  }
}

function updateSpatialLabelStats(stats) {
  state.spatialLabelStats = stats || { visible: 0, total: 0 };
  if (!dom.spatialLabelStats) return;
  const { visible, total } = state.spatialLabelStats;
  if (!state.spatialShowLabels || total === 0 || spatialCtrl?.mode !== "webgl") {
    dom.spatialLabelStats.hidden = true;
    return;
  }
  if (visible < total) {
    dom.spatialLabelStats.hidden = false;
    dom.spatialLabelStats.textContent = `显示 ${visible}/${total} 标签 · 放大看全部`;
  } else {
    dom.spatialLabelStats.hidden = true;
  }
}

function openProductViewer(deviceId, triggerEl = null) {
  const dev = findDevice(deviceId);
  if (!dev || !viewerCtrl) return;
  viewerCtrl.open(dev, { theme: state.theme, triggerEl });
}

function canWriteInventory() {
  return state.overview?.mode === "live" && Boolean(state.overview?.capabilities?.inventoryWrite);
}

function canImportReports() {
  return state.overview?.mode === "live" && Boolean(state.overview?.capabilities?.reportImport);
}

function isFormDrawerType(type) {
  return type === "auth" || type === "device-form" || type === "service-form" || type === "report-import" || type === "discovery" || type === "link-device";
}

function clearFormFeedback() {
  state.formBusy = false;
  state.formError = null;
  state.formErrorStatus = 0;
  state.formErrorDetails = null;
  state.formConflict = null;
  state.formResultBanner = null;
}

async function loadData({ scenarioOverride = undefined, silent = false, preserveCamera = true } = {}) {
  const reqScenario = scenarioOverride !== undefined ? scenarioOverride : state.scenario;
  const seq = ++state.requestSeq;
  if (state.abortCtrl) state.abortCtrl.abort();
  const ctrl = new AbortController();
  state.abortCtrl = ctrl;

  state.loading = true;
  if (!silent) dom.refreshBtn.classList.add("is-loading");

  try {
    await loadFlowUiManifest({ force: !silent });
    hydrateStaticFlowUiIcons(document, { theme: state.theme });
    const data = await fetchOverview({ scenario: reqScenario, signal: ctrl.signal });
    if (seq !== state.requestSeq) return; // guard against late response

    const hadOverview = Boolean(state.overview);
    state.overview = data;
    state.fetchError = null;
    state.authRequired = false;
    state.lastUpdatedOk = data.updatedAt || new Date().toISOString();

    if (data.mode === "live") {
      setAdminSessionActive(Boolean(data.capabilities?.inventoryWrite) && !hasAdminToken());
    } else {
      setAdminSessionActive(false);
    }

    if (data.mode === "demo") {
      state.scenario = data.scenario || reqScenario || "dns";
    } else {
      state.scenario = null;
    }

    state.loading = false;
    syncSseConnection();
    await renderAll({ isRefresh: preserveCamera && (silent || hadOverview) });
  } catch (err) {
    if (err && err.name === "AbortError") return;
    if (seq !== state.requestSeq) return;
    if (err && err.status === 401) {
      state.authRequired = true;
      setAdminSessionActive(false);
      disconnectSse();
      // Preserve form draft ONLY when user already had an active form/draft; otherwise clear any stale data immediately
      const hasActiveForm = Boolean(state.drawer && isFormDrawerType(state.drawer.type));
      if (!hasActiveForm) {
        clearSensitiveState({ keepFormDraft: false });
      }
      state.fetchError = "需要输入管理令牌以访问此面板";
    } else {
      state.fetchError = err?.message || "无法连接数据接口";
    }
    state.loading = false;
    await renderAll({ isRefresh: true });
  } finally {
    if (seq === state.requestSeq) {
      state.loading = false;
      dom.refreshBtn.classList.remove("is-loading");
    }
  }
}

function syncUiChromeVisibility() {
  const isLocked = Boolean(state.authRequired && !state.overview);
  const hasOverview = Boolean(state.overview);
  const hideSpatialControls = isLocked || !hasOverview;
  if (dom.spatialToolbar) dom.spatialToolbar.hidden = hideSpatialControls;
  if (dom.spatialLegend) dom.spatialLegend.hidden = hideSpatialControls;
  if (dom.spatialHint) dom.spatialHint.hidden = hideSpatialControls;
  if (dom.primaryNav) dom.primaryNav.hidden = isLocked;
  if (hideSpatialControls) {
    if (dom.spatialSvgZoom) dom.spatialSvgZoom.hidden = true;
    if (dom.spatialDiscoveryBtn) dom.spatialDiscoveryBtn.hidden = true;
    if (dom.spatialAddBtn) dom.spatialAddBtn.hidden = true;
    if (dom.spatialAddMobileBtn) dom.spatialAddMobileBtn.hidden = true;
    if (dom.spatialToolbarRight) dom.spatialToolbarRight.classList.remove("is-expanded");
    if (dom.spatialToolsToggle) dom.spatialToolsToggle.setAttribute("aria-expanded", "false");
    state.mobileToolsExpanded = false;
    for (const btn of dom.spatialPresenceBtns) {
      const cEl = btn.querySelector("[data-presence-count]");
      if (cEl) cEl.textContent = "";
    }
  }
}

function switchView(view) {
  if (state.authRequired && !state.overview && view !== "spatial") {
    view = "spatial";
  }
  state.activeView = view;
  for (const tab of dom.navTabs) {
    const active = tab.dataset.view === view;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-current", active ? "page" : "false");
  }
  dom.viewSpatial.hidden = view !== "spatial";
  if (dom.viewTopology) dom.viewTopology.hidden = view !== "topology";
  dom.viewList.hidden = view !== "list";
  dom.viewEvents.hidden = view !== "events";
  if (view === "spatial" && spatialCtrl) {
    renderCommandPanelView();
    spatialCtrl.resize();
  } else if (view === "topology") {
    renderTopologyView();
  } else if (view === "list") {
    renderListView();
  } else if (view === "events") {
    renderEventsView();
  }
}

function renderTopologyView() {
  if (!dom.viewTopology) return;
  render2DTopologyView(dom.viewTopology, {
    overview: state.overview,
    layer: state.topologyLayer,
    selectedDeviceId: state.topologySelectedDeviceId,
    hideOfflineUnknown: state.spatialHideOfflineUnknown,
    onLayerChange: (nextLayer) => {
      state.topologyLayer = nextLayer || "all";
      renderTopologyView();
    },
    onSelectDevice: (deviceId) => {
      if (!deviceId) return;
      state.topologySelectedDeviceId = deviceId;
      renderTopologyView();
      openDeviceDrawer(deviceId);
    },
    onClearSelection: () => {
      state.topologySelectedDeviceId = null;
      renderTopologyView();
    },
    onToggleHideOfflineUnknown: () => {
      state.spatialHideOfflineUnknown = !state.spatialHideOfflineUnknown;
      syncHideUnknownBtn();
      renderTopologyView();
    },
  });
}

function syncNetworkOverviewButtons() {
  const open = Boolean(state.nrPanelOpen);
  for (const btn of [dom.nrToggleBtn, dom.nrToggleMobileBtn]) {
    if (!btn) continue;
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    btn.classList.toggle("is-active", open);
  }
  if (dom.nrClearTraceBtn) {
    dom.nrClearTraceBtn.hidden = !state.spatialSelectedNetworkPath;
  }
}

function ensureNetworkOverviewPanel() {
  if (nrOverviewPanel || !dom.nrOverviewMount) return nrOverviewPanel;
  nrOverviewPanel = createNetworkOverviewPanel({
    container: dom.nrOverviewMount,
    onSelectDevice: (deviceId) => {
      if (!deviceId) return;
      switchView("spatial");
      selectSpatialDevice(deviceId, { focus: true });
    },
    onSelectPath: (path) => {
      if (!path) return;
      traceNetworkPath(path, { switchLayer: true });
    },
    onChangePurpose: (purpose) => {
      state.nrPurposeFilter = purpose || null;
      renderNetworkOverviewPanel();
    },
    onEditDeviceRelations: (deviceId) => {
      if (deviceId) openDeviceAccessSection(deviceId);
    },
  });
  return nrOverviewPanel;
}

function renderNetworkOverviewPanel() {
  syncNetworkOverviewButtons();
  if (!dom.nrOverviewPanel) return;
  if (!state.nrPanelOpen || !state.overview) {
    dom.nrOverviewPanel.hidden = true;
    return;
  }
  dom.nrOverviewPanel.hidden = false;
  const panel = ensureNetworkOverviewPanel();
  if (!panel) return;
  panel.update({
    devices: state.overview.devices || [],
    links: state.overview.links || [],
    networkPaths: state.overview.networkPaths || [],
    networkSummary: state.overview.networkSummary || null,
    purpose: state.nrPurposeFilter,
    readOnly: !canWriteInventory(),
  });
}

function shouldShowCommandPanel() {
  if (!dom.commandPanel || !state.overview || state.authRequired) return false;
  if (state.activeView !== "spatial") return false;
  if (state.nrPanelOpen) return false;
  if (state.drawer && (state.drawer.type === "device" || state.drawer.type === "service")) return false;
  const isWide = typeof window !== "undefined" ? window.innerWidth >= 1200 : true;
  if (state.commandPanelForceOpen) return true;
  return isWide && !state.commandPanelUserCollapsed;
}

function renderCommandPanelView() {
  if (!dom.commandPanel) return;
  const wasHidden = dom.commandPanel.hidden;
  const show = shouldShowCommandPanel();
  if (dom.commandPanelToggleBtn) {
    dom.commandPanelToggleBtn.hidden = !state.overview || state.authRequired;
    dom.commandPanelToggleBtn.setAttribute("aria-expanded", show ? "true" : "false");
    dom.commandPanelToggleBtn.classList.toggle("is-active", show);
  }
  if (!show) {
    dom.commandPanel.hidden = true;
    if (!wasHidden && spatialCtrl) {
      requestAnimationFrame(() => spatialCtrl.resize());
    }
    return;
  }
  dom.commandPanel.hidden = false;
  renderCommandPanel(dom.commandPanel, {
    overview: state.overview,
    onSelectDevice: (deviceId) => selectSpatialDevice(deviceId, { focus: true }),
    onCollapse: () => {
      state.commandPanelUserCollapsed = true;
      state.commandPanelForceOpen = false;
      renderCommandPanelView();
    },
  });
  if (wasHidden && spatialCtrl) {
    requestAnimationFrame(() => spatialCtrl.resize());
  }
}

function syncHideUnknownBtn() {
  if (!dom.spatialHideUnknownBtn) return;
  const hiddenCount = countHiddenOfflineUnknown(state.overview);
  if (!state.overview || state.overview.mode !== "live" || hiddenCount === 0) {
    dom.spatialHideUnknownBtn.hidden = true;
    return;
  }
  dom.spatialHideUnknownBtn.hidden = false;
  const isHiding = Boolean(state.spatialHideOfflineUnknown);
  dom.spatialHideUnknownBtn.setAttribute("aria-pressed", isHiding ? "true" : "false");
  dom.spatialHideUnknownBtn.classList.toggle("is-active", isHiding);
  dom.spatialHideUnknownBtn.textContent = isHiding ? `隐藏离线 (${hiddenCount})` : "显示离线";
  dom.spatialHideUnknownBtn.title = isHiding
    ? `已隐藏 ${hiddenCount} 个未确认的离线未知终端，点击显示全部`
    : "点击隐藏未确认的离线未知终端";
}

function syncSpatialMoreIndicator() {
  if (!dom.spatialMoreBtn) return;
  const hasFilter = state.spatialPresenceFilter !== "all" || state.spatialRoomFocus !== "all";
  const pendingQueue = state.overview?.discoverySummary?.pendingCount || 0;
  dom.spatialMoreBtn.classList.toggle("is-has-filter", hasFilter);
  if (dom.spatialMoreDot) {
    dom.spatialMoreDot.hidden = !hasFilter && pendingQueue === 0;
  }
}

function closeSpatialSecondaryPopover() {
  if (!dom.spatialSecondaryPopover || !dom.spatialMoreBtn) return;
  dom.spatialSecondaryPopover.classList.remove("is-open");
  dom.spatialMoreBtn.setAttribute("aria-expanded", "false");
  dom.spatialMoreBtn.classList.remove("is-active");
}

function toggleCommandPanel(force) {
  const currentlyOpen = shouldShowCommandPanel();
  const next = typeof force === "boolean" ? force : !currentlyOpen;
  const isWide = typeof window !== "undefined" ? window.innerWidth >= 1200 : true;
  if (next) {
    if (state.activeView !== "spatial") switchView("spatial");
    if (state.nrPanelOpen) {
      state.nrPanelOpen = false;
      renderNetworkOverviewPanel();
    }
    state.commandPanelUserCollapsed = false;
    state.commandPanelForceOpen = !isWide;
  } else {
    state.commandPanelUserCollapsed = true;
    state.commandPanelForceOpen = false;
  }
  renderCommandPanelView();
}

function toggleNetworkOverviewPanel(force) {
  const next = typeof force === "boolean" ? force : !state.nrPanelOpen;
  state.nrPanelOpen = next;
  if (next && state.activeView !== "spatial") {
    switchView("spatial");
  }
  renderNetworkOverviewPanel();
  renderCommandPanelView();
}

function traceNetworkPath(path, { switchLayer = true, closeDetailDrawer = false, segmentIndex = null } = {}) {
  if (!path) return;
  if (closeDetailDrawer) {
    closeDrawer();
    switchView("spatial");
  }
  state.spatialSelectedNetworkPath = path;
  state.spatialSelectedNetworkPathSegment = Number.isInteger(segmentIndex) ? segmentIndex : null;
  state.spatialSelectedPathId = null;
  state.spatialSelectedDeviceId = null;
  if (switchLayer && state.spatialLayer !== "all" && state.spatialLayer !== "key") {
    const targetLayer = path.mode === "device_tunnel" ? "overlay" : (path.mode === "lan_direct" || path.mode === "router_direct") ? "route" : "proxy";
    if (state.spatialLayer !== targetLayer) {
      state.spatialLayer = targetLayer;
      syncSpatialLayerTabs();
      if (spatialCtrl) spatialCtrl.setLayer(targetLayer);
    }
  }
  if (spatialCtrl) {
    spatialCtrl.setNetworkPath(path);
  }
  syncNetworkOverviewButtons();
  renderSpatialQuickCard();
}

function clearNetworkPathTrace({ render = true } = {}) {
  const prevDeviceId = state.spatialSelectedNetworkPath?.deviceId || null;
  const wasInQuickCard = Boolean(dom.spatialQuickCard && dom.spatialQuickCard.contains(document.activeElement));
  state.spatialSelectedNetworkPath = null;
  state.spatialSelectedNetworkPathSegment = null;
  if (spatialCtrl) {
    spatialCtrl.setNetworkPath(null);
  }
  syncNetworkOverviewButtons();
  if (render) {
    reconcileSpatialFilters({ autoFocus: false });
    renderSpatialQuickCard();
    if (dom.spatialQuickCard?.hidden) {
      focusDeviceLabelIfFromQuickCard(prevDeviceId, wasInQuickCard);
    }
  }
}

function openDeviceAccessSection(deviceId) {
  if (!deviceId) return;
  setDeviceDetailTab(deviceId, "paths");
  openDeviceDrawer(deviceId, { pushHistory: false });
  requestAnimationFrame(() => {
    const slot = dom.drawerBody?.querySelector("#dd-sec-access") || dom.drawerBody?.querySelector("[data-role-access-slot]");
    if (slot) slot.scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

function selectSpatialDevice(deviceId, { focus = false } = {}) {
  const prevDeviceId = state.spatialSelectedDeviceId;
  const wasInQuickCard = !deviceId && Boolean(dom.spatialQuickCard && dom.spatialQuickCard.contains(document.activeElement));
  state.spatialSelectedDeviceId = deviceId;
  state.spatialSelectedPathId = null;
  state.spatialSelectedNetworkPath = null;
  state.spatialSelectedNetworkPathSegment = null;
  if (spatialCtrl) {
    spatialCtrl.setNetworkPath(null);
    const q = state.spatialSearch.trim().toLowerCase();
    const hitIds = q ? state.spatialSearchHits.map((d) => d.id) : [];
    spatialCtrl.setSelection({
      deviceId,
      pathId: null,
      highlightedIds: q ? hitIds : deviceId ? [deviceId] : [],
      filterActive: Boolean(q),
    });
    if (focus && deviceId) spatialCtrl.focusDevice(deviceId);
  }
  syncNetworkOverviewButtons();
  // Retire bottom-right floating quick card for device selection; open docked right drawer directly!
  clear(dom.spatialQuickCard);
  dom.spatialQuickCard.hidden = true;
  if (deviceId) {
    openDeviceDrawer(deviceId, { pushHistory: false });
  } else {
    if (state.drawer?.type === "device" || state.drawer?.type === "service") {
      closeDrawer();
    }
    focusDeviceLabelIfFromQuickCard(prevDeviceId, wasInQuickCard);
  }
  renderCommandPanelView();
}

function selectSpatialPath(pathId, { switchLayer = true } = {}) {
  state.spatialSelectedPathId = pathId;
  state.spatialSelectedDeviceId = null;
  state.spatialSelectedNetworkPath = null;
  state.spatialSelectedNetworkPathSegment = null;
  if (spatialCtrl) spatialCtrl.setNetworkPath(null);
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
    spatialCtrl.setSelection({ deviceId: null, pathId, highlightedIds, filterActive: false });
  }
  syncNetworkOverviewButtons();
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
    state.spatialSelectedNetworkPath = null;
    state.spatialSelectedNetworkPathSegment = null;
    if (spatialCtrl) spatialCtrl.setNetworkPath(null);
    syncNetworkOverviewButtons();
    reconcileSpatialFilters({ autoFocus: false });
    renderSpatialQuickCard();
  }
}

function syncSpatialLayerTabs() {
  for (const tab of dom.spatialLayerTabs) {
    const active = tab.dataset.spatialLayer === state.spatialLayer;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", active ? "true" : "false");
    tab.setAttribute("tabindex", active ? "0" : "-1");
  }
}

function getDemoZoneLabelMap() {
  return state.overview?.mode === "demo" ? CONCEPT_DEMO_ZONE_LABELS : null;
}

function resolveDemoZoneLabel(dev) {
  const map = getDemoZoneLabelMap();
  if (!map) return null;
  const zk = resolveZoneKey(dev);
  return map[zk] || map.unassigned || "终端群";
}

function renderRoomFocusSelect() {
  if (!dom.spatialRoomSelect) return;
  const devices = state.overview?.devices || [];
  const demoZoneMap = getDemoZoneLabelMap();
  const groups = computeRoomGroups(devices, resolveZoneKey, { zoneLabelMap: demoZoneMap });
  const validKeys = new Set(["all", ...groups.map((g) => g.key)]);
  if (!validKeys.has(state.spatialRoomFocus)) {
    state.spatialRoomFocus = "all";
    if (spatialCtrl) spatialCtrl.setRoomFilter("all");
  }
  const sig = `${demoZoneMap ? "demo" : "live"}|` + groups.map((g) => `${g.key}:${g.label}:${g.count}`).join("|") + `|${devices.length}`;
  if (dom.spatialRoomSelect.dataset.sig !== sig) {
    clear(dom.spatialRoomSelect);
    dom.spatialRoomSelect.append(el("option", { value: "all", text: `全部区域 (${devices.length})` }));
    for (const g of groups) {
      dom.spatialRoomSelect.append(el("option", { value: g.key, text: `${g.label} (${g.count})` }));
    }
    dom.spatialRoomSelect.dataset.sig = sig;
  }
  dom.spatialRoomSelect.value = state.spatialRoomFocus;
}

function resetAllSpatialFilters() {
  state.spatialSearch = "";
  state.spatialSearchHits = [];
  state.spatialSearchIdx = 0;
  if (dom.spatialSearchInput) dom.spatialSearchInput.value = "";
  state.spatialPresenceFilter = "all";
  state.spatialRoomFocus = "all";
  if (dom.spatialRoomSelect) dom.spatialRoomSelect.value = "all";
  if (spatialCtrl) {
    spatialCtrl.setPresenceFilter("all");
    spatialCtrl.setRoomFilter("all");
    spatialCtrl.resetCamera();
  }
  renderPresenceFilterBar();
  reconcileSpatialFilters({ autoFocus: false });
  renderSpatialQuickCard();
}

function clearSpatialSearch() {
  state.spatialSearch = "";
  state.spatialSearchHits = [];
  state.spatialSearchIdx = 0;
  if (dom.spatialSearchInput) dom.spatialSearchInput.value = "";
  reconcileSpatialFilters({ autoFocus: false });
  renderSpatialQuickCard();
}

function reconcileSpatialFilters({ autoFocus = false } = {}) {
  const ov = state.overview;
  const devices = ov?.devices || [];
  const q = state.spatialSearch.trim().toLowerCase();
  const hasSearch = q.length > 0;
  const hasPresence = state.spatialPresenceFilter !== "all";
  const hasRoom = state.spatialRoomFocus !== "all";

  const scoped = devices.filter((d) => {
    if (hasPresence) {
      if (state.spatialPresenceFilter === "online" && !isDeviceTrulyOnline(d, ov)) return false;
      if (state.spatialPresenceFilter === "pending" && !isDevicePendingDiscovery(d)) return false;
      if (state.spatialPresenceFilter === "departed" && !isDeviceRecentlyDeparted(d)) return false;
    }
    if (hasRoom && !matchesRoomFilterKey(d, state.spatialRoomFocus, resolveZoneKey)) return false;
    return true;
  });

  const hits = hasSearch ? scoped.filter((d) => matchDeviceSearch(d, q).matched) : scoped;
  state.spatialSearchHits = hasSearch ? hits : [];
  if (state.spatialSearchIdx >= hits.length) state.spatialSearchIdx = 0;

  // Sync search input controls (count badge, prev/next stepper, clear button)
  if (dom.spatialSearchClear) dom.spatialSearchClear.hidden = !hasSearch;
  if (dom.spatialSearchCount) {
    if (hasSearch) {
      dom.spatialSearchCount.hidden = false;
      dom.spatialSearchCount.className = `spatial-search-count${hits.length === 0 ? " is-zero" : ""}`;
      dom.spatialSearchCount.textContent = hits.length === 0
        ? "0 命中"
        : hits.length === 1
          ? "1 台"
          : `${state.spatialSearchIdx + 1}/${hits.length}`;
    } else {
      dom.spatialSearchCount.hidden = true;
    }
  }
  const showStepper = hasSearch && hits.length > 1;
  if (dom.spatialSearchPrev) dom.spatialSearchPrev.hidden = !showStepper;
  if (dom.spatialSearchNext) dom.spatialSearchNext.hidden = !showStepper;

  // Update 3D / SVG highlights so count, dimming, and selected item stay 100% consistent
  if (hasSearch) {
    if (hits.length > 0) {
      const target = hits[state.spatialSearchIdx] || hits[0];
      if (autoFocus || !hits.some((h) => h.id === state.spatialSelectedDeviceId)) {
        state.spatialSelectedDeviceId = target.id;
        state.spatialSelectedPathId = null;
      }
      if (spatialCtrl) {
        spatialCtrl.setSelection({
          deviceId: state.spatialSelectedDeviceId,
          pathId: null,
          highlightedIds: hits.map((d) => d.id),
          filterActive: true,
        });
        if (autoFocus) spatialCtrl.focusDevice(target.id);
      }
    } else {
      state.spatialSelectedDeviceId = null;
      state.spatialSelectedPathId = null;
      if (spatialCtrl) {
        spatialCtrl.setSelection({ deviceId: null, pathId: null, highlightedIds: [], filterActive: true });
      }
    }
  } else if (spatialCtrl) {
    if (state.spatialSelectedNetworkPath) {
      const prevNp = state.spatialSelectedNetworkPath;
      const netPaths = Array.isArray(ov?.networkPaths) ? ov.networkPaths : [];
      let refreshed = netPaths.find((p) => (prevNp.id && p.id === prevNp.id) || (prevNp.relationId && p.relationId === prevNp.relationId)) || null;
      if (!refreshed && prevNp.deviceId && prevNp.relationId) {
        const dev = devices.find((d) => d.id === prevNp.deviceId);
        const rel = (dev?.networkRelations || []).find((r) => r.id === prevNp.relationId);
        if (rel) {
          const devByIdMap = Object.fromEntries(devices.map((d) => [d.id, d]));
          const hasConflict = detectRelationConflictIds(dev?.networkRelations || [], { device: dev, devicesById: devByIdMap }).has(rel.id);
          refreshed = reconstructRelationPath(rel, devByIdMap, ov?.links || [], { hasConflict });
        }
      }
      if (refreshed) {
        state.spatialSelectedNetworkPath = refreshed;
        const segIdx = state.spatialSelectedNetworkPathSegment;
        if (Number.isInteger(segIdx) && (!Array.isArray(refreshed.hops) || segIdx < 0 || segIdx >= refreshed.hops.length - 1)) {
          state.spatialSelectedNetworkPathSegment = null;
        }
        spatialCtrl.setNetworkPath(refreshed);
      } else {
        state.spatialSelectedNetworkPath = null;
        state.spatialSelectedNetworkPathSegment = null;
        spatialCtrl.setNetworkPath(null);
        syncNetworkOverviewButtons();
        spatialCtrl.setSelection({ deviceId: null, pathId: null, highlightedIds: [], filterActive: false });
      }
    } else {
      const keepSel = state.spatialSelectedDeviceId && devices.some((d) => d.id === state.spatialSelectedDeviceId)
        ? state.spatialSelectedDeviceId
        : null;
      if (keepSel !== state.spatialSelectedDeviceId) state.spatialSelectedDeviceId = keepSel;
      spatialCtrl.setSelection({
        deviceId: keepSel,
        pathId: state.spatialSelectedPathId,
        highlightedIds: keepSel ? [keepSel] : [],
        filterActive: false,
      });
    }
  }

  // Zero-hit / active-filter banner inside viewport (recoverable, never blank!)
  if (dom.spatialFilterBanner) {
    clear(dom.spatialFilterBanner);
    if (devices.length === 0 || (!hasSearch && !hasPresence && !hasRoom)) {
      dom.spatialFilterBanner.hidden = true;
    } else if (hits.length === 0) {
      const reasons = [];
      if (hasPresence) reasons.push(state.spatialPresenceFilter === "online" ? "在线" : state.spatialPresenceFilter === "pending" ? "待认领" : "离线/过期");
      if (hasRoom) {
        const optText = dom.spatialRoomSelect?.selectedOptions?.[0]?.textContent || state.spatialRoomFocus;
        reasons.push(optText.replace(/\s*\(\d+\)$/, ""));
      }
      if (hasSearch) reasons.push(`关键词「${state.spatialSearch.trim()}」`);
      dom.spatialFilterBanner.hidden = false;
      dom.spatialFilterBanner.className = "spatial-filter-banner is-zero";
      appendNodes(
        dom.spatialFilterBanner,
        el("span", { text: `未找到匹配设备（${reasons.join(" · ")}）` }),
        hasSearch ? el("button", { type: "button", class: "alert-btn", text: "清空搜索", onClick: () => clearSpatialSearch() }) : null,
        (hasPresence || hasRoom) ? el("button", { type: "button", class: "alert-btn", text: "恢复全部", onClick: () => resetAllSpatialFilters() }) : null,
      );
    } else {
      dom.spatialFilterBanner.hidden = false;
      dom.spatialFilterBanner.className = "spatial-filter-banner";
      appendNodes(
        dom.spatialFilterBanner,
        el("span", { text: `已高亮 ${hits.length} / ${devices.length} 台设备` }),
        el("button", { type: "button", class: "text-btn", text: "重置筛选", onClick: () => resetAllSpatialFilters() }),
      );
    }
  }
}

function stepSpatialSearch(delta) {
  const hits = state.spatialSearchHits || [];
  if (hits.length <= 1) return;
  state.spatialSearchIdx = (state.spatialSearchIdx + delta + hits.length) % hits.length;
  const target = hits[state.spatialSearchIdx];
  state.spatialSelectedDeviceId = target.id;
  state.spatialSelectedPathId = null;
  if (dom.spatialSearchCount) {
    dom.spatialSearchCount.textContent = `${state.spatialSearchIdx + 1}/${hits.length}`;
  }
  if (spatialCtrl) {
    spatialCtrl.setSelection({
      deviceId: target.id,
      pathId: null,
      highlightedIds: hits.map((d) => d.id),
      filterActive: true,
    });
    spatialCtrl.focusDevice(target.id);
  }
  renderSpatialQuickCard();
}

function findDevice(id) {
  return (state.overview?.devices || []).find((d) => d.id === id) || null;
}

function loadLiveDeviceReports(deviceId, { force = false } = {}) {
  if (state.overview?.mode !== "live" || state.authRequired) return;
  if (!force && state.detailReportsCache?.deviceId === deviceId && (state.detailReportsCache.loading || Array.isArray(state.detailReportsCache.reports))) {
    return;
  }
  const seq = ++state.detailFetchSeq;
  state.detailReportsCache = { deviceId, reports: null, loading: true, error: null };
  fetchDeviceDetail(deviceId)
    .then((detail) => {
      if (seq !== state.detailFetchSeq || state.authRequired || !state.overview) return;
      state.detailReportsCache = { deviceId, reports: detail.reports || [], loading: false, error: null };
      if (state.drawer?.type === "device" && state.drawer.deviceId === deviceId && !linuxSshHook.hasPendingInput()) {
        renderDrawer();
      }
    })
    .catch((err) => {
      if (seq !== state.detailFetchSeq || state.authRequired || !state.overview) return;
      state.detailReportsCache = { deviceId, reports: null, loading: false, error: err?.message || "读取失败" };
      if (state.drawer?.type === "device" && state.drawer.deviceId === deviceId && !linuxSshHook.hasPendingInput()) {
        renderDrawer();
      }
    });
}

function loadLiveDeviceTokens(deviceId, { force = false } = {}) {
  if (state.overview?.mode !== "live" || !canWriteInventory() || state.authRequired) return;
  const dev = findDevice(deviceId);
  if (!dev || dev.isProjected) return;
  const existing = state.detailTokensCache?.deviceId === deviceId ? state.detailTokensCache : null;
  if (!force && existing && (existing.loading || Array.isArray(existing.tokens))) {
    return;
  }
  const seq = ++state.detailTokensSeq;
  state.detailTokensCache = {
    deviceId,
    tokens: existing?.tokens ?? null,
    loading: true,
    error: null,
    newToken: existing?.newToken ?? null,
    busy: false,
  };
  listDeviceTokens(deviceId)
    .then((tokens) => {
      if (seq !== state.detailTokensSeq || state.authRequired || !state.overview) return;
      const prev = state.detailTokensCache?.deviceId === deviceId ? state.detailTokensCache : null;
      state.detailTokensCache = {
        deviceId,
        tokens,
        loading: false,
        error: null,
        newToken: prev?.newToken ?? null,
        busy: false,
      };
      if (state.drawer?.type === "device" && state.drawer.deviceId === deviceId && !linuxSshHook.hasPendingInput() && !prev?.newToken) {
        renderDrawer();
      }
    })
    .catch((err) => {
      if (seq !== state.detailTokensSeq || state.authRequired || !state.overview) return;
      const prev = state.detailTokensCache?.deviceId === deviceId ? state.detailTokensCache : null;
      state.detailTokensCache = {
        deviceId,
        tokens: prev?.tokens ?? null,
        loading: false,
        error: err?.message || "读取失败",
        newToken: prev?.newToken ?? null,
        busy: false,
      };
      if (state.drawer?.type === "device" && state.drawer.deviceId === deviceId && !linuxSshHook.hasPendingInput() && !prev?.newToken) {
        renderDrawer();
      }
    });
}

async function handleCreateDeviceToken(deviceId, label) {
  if (!canWriteInventory() || !deviceId) return;
  const prev = state.detailTokensCache?.deviceId === deviceId ? state.detailTokensCache : { deviceId, tokens: [], loading: false, error: null, newToken: null, busy: false };
  state.detailTokensCache = { ...prev, busy: true, error: null };
  renderDrawer();
  try {
    const res = await createDeviceToken(deviceId, { label });
    const nextTokens = await listDeviceTokens(deviceId).catch(() => (prev.tokens ? [...prev.tokens, res.record].filter(Boolean) : res.record ? [res.record] : []));
    state.detailTokensCache = {
      deviceId,
      tokens: nextTokens,
      loading: false,
      error: null,
      newToken: res.token ? { token: res.token, record: res.record } : null,
      busy: false,
    };
    renderDrawer();
  } catch (err) {
    if (err?.status === 401) {
      openAuthDrawer({ message: "管理会话已失效，请重新验证。" });
      return;
    }
    state.detailTokensCache = { ...prev, busy: false, error: err?.message || "生成采集令牌失败" };
    renderDrawer();
  }
}

async function handleRevokeDeviceToken(deviceId, tokenId) {
  if (!canWriteInventory() || !deviceId || !tokenId) return;
  if (!window.confirm("确定撤销此采集令牌吗？撤销后对应主机将无法再使用它上报。")) return;
  const prev = state.detailTokensCache?.deviceId === deviceId ? state.detailTokensCache : { deviceId, tokens: [], loading: false, error: null, newToken: null, busy: false };
  state.detailTokensCache = { ...prev, busy: true, error: null };
  renderDrawer();
  try {
    await revokeDeviceToken(deviceId, tokenId);
    const nextTokens = await listDeviceTokens(deviceId).catch(() => (prev.tokens || []).filter((t) => t.id !== tokenId));
    const clearedNew = prev.newToken?.record?.id === tokenId ? null : prev.newToken;
    state.detailTokensCache = {
      deviceId,
      tokens: nextTokens,
      loading: false,
      error: null,
      newToken: clearedNew,
      busy: false,
    };
    renderDrawer();
  } catch (err) {
    if (err?.status === 401) {
      openAuthDrawer({ message: "管理会话已失效，请重新验证。" });
      return;
    }
    state.detailTokensCache = { ...prev, busy: false, error: err?.message || "撤销采集令牌失败" };
    renderDrawer();
  }
}

function openDeviceDrawer(deviceId, { pushHistory = false } = {}) {
  const dev = findDevice(deviceId);
  if (!dev) return;
  if (state.drawer?.type !== "device" || state.drawer.deviceId !== dev.id) {
    destroyLayer2Hook();
    if (state.detailTokensCache && state.detailTokensCache.deviceId !== dev.id) {
      state.detailTokensCache = null;
    }
  }
  if (pushHistory && state.drawer) {
    state.drawerHistory.push({ ...state.drawer, serviceFilter: state.serviceFilter, expandedPathId: state.expandedPathId });
  } else if (!state.drawer) {
    recordDrawerOpener(dev.id);
    state.drawerHistory = [];
  }
  state.drawer = { type: "device", deviceId: dev.id };
  state.serviceFilter = "all";
  state.expandedPathId = null;
  if (state.overview?.mode === "live") {
    loadLiveDeviceReports(dev.id, { force: true });
    if (canWriteInventory() && !dev.isProjected) {
      loadLiveDeviceTokens(dev.id, { force: true });
    }
    if (canWriteInventory() && (!state.discoveryCache || state.discoveryCache.loading === false && !state.discoveryCache.status)) {
      refreshDiscoveryCache();
    }
  }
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
    recordDrawerOpener(dev.id);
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

let _toastStackEl = null;
function showToast(message, { tone = "ok", actionLabel = null, onAction = null, timeoutMs = 8000 } = {}) {
  if (!_toastStackEl) {
    _toastStackEl = el("div", { class: "app-toast-stack", role: "status", "aria-live": "polite" });
    document.body.append(_toastStackEl);
  }
  const dismiss = () => {
    if (toastEl.parentNode) toastEl.remove();
  };
  const toastEl = el("div", { class: `app-toast is-${tone}` }, [
    el("span", { class: "app-toast-text", text: message }),
    actionLabel && typeof onAction === "function"
      ? el("button", {
          type: "button",
          class: "app-toast-action",
          text: actionLabel,
          onClick: async () => {
            dismiss();
            await onAction();
          },
        })
      : null,
    el("button", {
      type: "button",
      class: "app-toast-close",
      "aria-label": "关闭提示",
      text: "×",
      onClick: dismiss,
    }),
  ]);
  _toastStackEl.append(toastEl);
  if (timeoutMs > 0) {
    window.setTimeout(dismiss, timeoutMs);
  }
}

function showDrawer(open) {
  const isDockedSpatial = open
    && state.activeView === "spatial"
    && (state.drawer?.type === "device" || state.drawer?.type === "service");
  dom.detailDrawer.classList.toggle("is-docked", isDockedSpatial);
  dom.drawerBackdrop.hidden = !open || isDockedSpatial;
  dom.detailDrawer.hidden = !open;
  if (open) {
    if (!isDockedSpatial) {
      dom.drawerBody.focus({ preventScroll: true });
      document.body.style.overflow = "hidden";
    } else {
      document.body.style.overflow = "";
    }
  } else {
    dom.detailDrawer.classList.remove("is-docked");
    document.body.style.overflow = "";
    restoreDrawerFocus();
  }
}

function closeDrawer() {
  destroyLayer2Hook();
  destroyRoleAccessHook();
  const prevType = state.drawer?.type;
  state.drawer = null;
  state.drawerHistory = [];
  state.expandedPathId = null;
  state.formDraft = null;
  state.authResumeState = null;
  clearFormFeedback();
  showDrawer(false);
  if (prevType === "device" || prevType === "service") {
    state.spatialSelectedDeviceId = null;
    state.topologySelectedDeviceId = null;
    if (state.detailTokensCache) {
      state.detailTokensCache = { ...state.detailTokensCache, newToken: null };
    }
    if (state.activeView === "topology") {
      renderTopologyView();
    }
    if (spatialCtrl) {
      const q = state.spatialSearch.trim().toLowerCase();
      const hitIds = q ? state.spatialSearchHits.map((d) => d.id) : [];
      spatialCtrl.setSelection({
        deviceId: null,
        pathId: state.spatialSelectedPathId,
        highlightedIds: q ? hitIds : [],
        filterActive: Boolean(q),
      });
    }
  }
  renderCommandPanelView();
}

function openAuthDrawer({ message = null, preserveCurrentDraft = false } = {}) {
  destroyLayer2Hook();
  destroyRoleAccessHook();
  if (preserveCurrentDraft && state.drawer && isFormDrawerType(state.drawer.type) && state.drawer.type !== "auth") {
    state.authResumeState = {
      drawer: { ...state.drawer },
      formDraft: state.formDraft,
      formError: state.formError,
      formErrorStatus: state.formErrorStatus,
      formErrorDetails: state.formErrorDetails,
    };
  } else {
    state.authResumeState = null;
  }
  if (!state.drawer) {
    recordDrawerOpener(null);
  }
  state.drawer = { type: "auth", message };
  clearFormFeedback();
  renderDrawer();
  showDrawer(true);
}

function buildSseIndicatorEl() {
  const meta = resolveSseStatusMeta(state.sseState, { mode: state.overview?.mode });
  return el("span", {
    class: `sse-live-pill${meta.isOpen ? " is-open" : ""}`,
    dataset: { sseIndicator: "true" },
    title: meta.title || "实时推送状态",
    hidden: !meta.visible ? true : undefined,
  }, [
    el("i", { class: "sse-live-dot", "aria-hidden": "true" }),
    el("span", { text: meta.label || "实时推送" }),
  ]);
}

function syncSseIndicator() {
  const meta = resolveSseStatusMeta(state.sseState, { mode: state.overview?.mode });
  const nodes = dom.statusStrip ? dom.statusStrip.querySelectorAll("[data-sse-indicator='true']") : [];
  for (const node of nodes) {
    node.hidden = !meta.visible;
    node.classList.toggle("is-open", meta.isOpen);
    if (meta.title) node.title = meta.title;
    const textEl = node.querySelector("span");
    if (textEl) textEl.textContent = meta.label || "实时推送";
  }
}

function disconnectSse() {
  if (state.sseRefreshTimer !== null) {
    window.clearTimeout(state.sseRefreshTimer);
    state.sseRefreshTimer = null;
  }
  if (state.sseSource) {
    try {
      state.sseSource.close();
    } catch {
      // ignore close errors during teardown
    }
    state.sseSource = null;
  }
  if (state.sseState !== "unsupported") {
    state.sseState = "idle";
  }
  syncSseIndicator();
}

function shouldConnectSse() {
  return Boolean(
    state.overview?.mode === "live"
      && !state.authRequired
      && (hasAdminSession() || canWriteInventory()),
  );
}

function connectSse() {
  if (typeof window.EventSource !== "function") {
    state.sseState = "unsupported";
    syncSseIndicator();
    return;
  }
  if (state.sseSource) return;
  try {
    state.sseState = "connecting";
    const es = new window.EventSource("/api/events", { withCredentials: true });
    state.sseSource = es;

    es.addEventListener("open", () => {
      if (state.sseSource !== es) return;
      state.sseState = "open";
      syncSseIndicator();
    });

    es.addEventListener("refresh", () => {
      if (state.sseSource !== es) return;
      if (state.sseRefreshTimer !== null) {
        window.clearTimeout(state.sseRefreshTimer);
      }
      state.sseRefreshTimer = window.setTimeout(() => {
        state.sseRefreshTimer = null;
        if (!document.hidden && !state.authRequired && state.overview?.mode === "live") {
          loadData({ silent: true, preserveCamera: true });
        }
      }, SSE_DEBOUNCE_MS);
    });

    es.addEventListener("error", () => {
      if (state.sseSource !== es) return;
      state.sseState = "disconnected";
      syncSseIndicator();
      if (es.readyState === window.EventSource.CLOSED) {
        try { es.close(); } catch { /* ignore */ }
        state.sseSource = null;
      }
    });
  } catch {
    state.sseSource = null;
    state.sseState = "disconnected";
    syncSseIndicator();
  }
}

function syncSseConnection() {
  if (shouldConnectSse()) {
    connectSse();
  } else {
    disconnectSse();
  }
}

function clearSensitiveState({ keepFormDraft = false } = {}) {
  disconnectSse();
  destroyLayer2Hook();
  destroyRoleAccessHook();
  // Abort in-flight overview requests and invalidate all sequence counters to block late responses
  if (state.abortCtrl) {
    state.abortCtrl.abort();
    state.abortCtrl = null;
  }
  state.requestSeq += 1;
  state.detailFetchSeq += 1;
  state.detailTokensSeq += 1;
  state.detailNrSeq += 1;
  state.loading = false;
  dom.refreshBtn.classList.remove("is-loading");

  state.overview = null;
  state.lastUpdatedOk = null;
  state.fetchError = null;
  state.detailReportsCache = null;
  state.detailTokensCache = null;
  state.detailNrCache = null;
  state.topologySelectedDeviceId = null;
  state.discoveryCache = null;
  state.discoveryDraft = null;
  state.spatialPresenceFilter = "all";
  state.spatialRoomFocus = "all";
  state.spatialSelectedDeviceId = null;
  state.spatialSelectedPathId = null;
  state.spatialSelectedNetworkPath = null;
  state.spatialSelectedNetworkPathSegment = null;
  state.nrPanelOpen = false;
  state.nrPurposeFilter = null;
  if (dom.nrOverviewPanel) dom.nrOverviewPanel.hidden = true;
  if (dom.commandPanel) dom.commandPanel.hidden = true;
  if (dom.spatialHideUnknownBtn) dom.spatialHideUnknownBtn.hidden = true;
  if (spatialCtrl) spatialCtrl.setNetworkPath(null);
  syncNetworkOverviewButtons();
  state.spatialSearch = "";
  state.spatialSearchHits = [];
  state.spatialSearchIdx = 0;
  if (dom.spatialSearchInput) dom.spatialSearchInput.value = "";
  if (dom.spatialRoomSelect) dom.spatialRoomSelect.value = "all";
  if (dom.spatialSearchCount) dom.spatialSearchCount.hidden = true;
  if (dom.spatialSearchPrev) dom.spatialSearchPrev.hidden = true;
  if (dom.spatialSearchNext) dom.spatialSearchNext.hidden = true;
  if (dom.spatialSearchClear) dom.spatialSearchClear.hidden = true;
  if (dom.spatialFilterBanner) dom.spatialFilterBanner.hidden = true;
  if (dom.spatialLabelStats) dom.spatialLabelStats.hidden = true;
  state.search = "";
  dom.searchInput.value = "";
  dom.searchClear.hidden = true;
  state.eventsSearch = "";
  dom.eventsSearch.value = "";
  state.groupFilter = "all";
  state.inventoryChip = "all";
  state.statusFilter = "all";
  dom.statusFilter.value = "all";
  state.roomFilter = "all";
  dom.roomFilter.value = "all";
  state.expandedPathId = null;
  state.serviceFilter = "all";

  if (viewerCtrl?.isOpen) viewerCtrl.close({ restoreFocus: false });
  if (!dom.assetsDrawer.hidden) closeAssetsDrawer();

  if (!keepFormDraft) {
    state.authResumeState = null;
    state.formDraft = null;
    clearFormFeedback();
    state.drawer = null;
    state.drawerHistory = [];
    dom.drawerTitle.textContent = "详情";
    clear(dom.drawerBody);
    showDrawer(false);
  }

  // Wipe every rendered DOM surface & 3D/SVG scene so zero private names/drafts linger in locked view
  clear(dom.spatialQuickCard);
  dom.spatialQuickCard.hidden = true;
  if (dom.viewTopology) clear(dom.viewTopology);
  clear(dom.deviceWall);
  clear(dom.eventsTimeline);
  dom.filterSummary.textContent = "";
  clear(dom.statusStrip);
  dom.statusStrip.hidden = true;
  clear(dom.alertBanner);
  dom.alertBanner.hidden = true;
  syncUiChromeVisibility();
  if (spatialCtrl) spatialCtrl.clearScene();
}

async function exitAdminMode() {
  disconnectSse();
  try {
    await destroyAdminSession();
  } catch {
    // Always clear local state even if the network request fails.
  }
  clearAdminToken();
  setAdminSessionActive(false);
  clearSensitiveState({ keepFormDraft: false });
  switchView("spatial");
  await loadData({ silent: false, preserveCamera: false });
}

async function handleQuickRoomChange(deviceId, room, zone, selectEl = null) {
  if (!canWriteInventory() || !deviceId) return;
  const dev = findDevice(deviceId);
  if (!dev || dev.isProjected) return;
  const prevRoom = String(dev.room || "").trim() || "未分配";
  const nextRoomLabel = room || "未分配";
  if (selectEl) selectEl.disabled = true;
  try {
    await updateDevice(dev.id, {
      room,
      placement: { zone },
      revision: dev.revision,
    });
    await loadData({ silent: true, preserveCamera: true });
    showToast(`已移至 ${nextRoomLabel}`, { tone: "ok", timeoutMs: 3200 });
  } catch (err) {
    if (selectEl) {
      selectEl.value = prevRoom;
      selectEl.disabled = false;
    }
    if (err?.status === 401) {
      openAuthDrawer({ message: "管理令牌已失效，请重新解锁后调整房间。" });
      return;
    }
    showToast(`调整房间失败：${err?.message || err}`, { tone: "err", timeoutMs: 6000 });
    await loadData({ silent: true, preserveCamera: true });
  }
}

async function openClassificationDrawer() {
  closeSpatialSecondaryPopover();
  if (!state.drawer) {
    recordDrawerOpener(null);
    state.drawerHistory = [];
  }
  clearFormFeedback();
  state.drawer = { type: "classification-rules" };
  if (state.overview?.mode === "demo") {
    state.classificationState = {
      rules: CLASSIFICATION_PRESETS.map((r) => ({ ...r })),
      onlyUnclassified: true,
      loading: false,
      dirty: false,
      error: null,
    };
    state.formResultBanner = {
      tone: "warn",
      text: "演示模式仅展示内置分类规则参考，接入实时服务端后可保存并一键应用。",
    };
    renderDrawer();
    showDrawer(true);
    return;
  }
  state.classificationState = {
    rules: [],
    onlyUnclassified: true,
    loading: true,
    dirty: false,
    error: null,
  };
  renderDrawer();
  showDrawer(true);
  try {
    const res = await fetchClassificationRules();
    state.classificationState = {
      ...state.classificationState,
      rules: Array.isArray(res?.rules) ? res.rules : [],
      loading: false,
      dirty: false,
      error: null,
    };
  } catch (err) {
    state.classificationState = {
      ...state.classificationState,
      loading: false,
      error: err?.message || "读取分类规则失败",
    };
  }
  if (state.drawer?.type === "classification-rules") renderDrawer();
}

async function openDiscoveryDrawer() {
  if (state.overview?.mode !== "live") return;
  if (!state.drawer) {
    recordDrawerOpener(null);
    state.drawerHistory = [];
  }
  if (!state.discoveryDraft) {
    state.discoveryDraft = {
      source: "",
      sourceKind: "host_neighbor",
      allowedInterfacesText: "",
      ttlSeconds: 900,
      visibilityScope: "",
    };
  }
  clearFormFeedback();
  state.drawer = { type: "discovery" };
  state.discoveryCache = { status: state.overview?.discoverySummary || null, pending: [], loading: true, error: null };
  renderDrawer();
  showDrawer(true);
  await refreshDiscoveryCache();
}

async function refreshDiscoveryCache() {
  if (state.overview?.mode !== "live" || state.authRequired) return;
  try {
    const [status, pend] = await Promise.all([
      fetchDiscoveryStatus(),
      fetchDiscoveryPending({ status: "open" }),
    ]);
    state.discoveryCache = { status, pending: pend?.pending || [], loading: false, error: null };
  } catch (err) {
    state.discoveryCache = {
      status: state.overview?.discoverySummary || null,
      pending: [],
      loading: false,
      error: err?.message || "读取采集状态失败",
    };
  }
  if (state.drawer?.type === "discovery" || state.drawer?.type === "device") renderDrawer();
}

async function handleMergeDevice(targetDeviceId, sourceDeviceId) {
  if (!canWriteInventory()) return;
  const target = findDevice(targetDeviceId);
  const source = findDevice(sourceDeviceId);
  if (!target || !source) return;
  const targetLabel = resolveDeviceDisplayName(target);
  const sourceLabel = resolveDeviceDisplayName(source);
  try {
    const res = await mergeDevices(targetDeviceId, { sourceDeviceId });
    const mergeId = res?.mergeId || null;
    await loadData({ silent: true, preserveCamera: true });
    await refreshDiscoveryCache();
    state.spatialSelectedDeviceId = targetDeviceId;
    if (state.drawer?.type === "device") {
      state.drawer.deviceId = targetDeviceId;
      renderDrawer();
    }
    showToast(`已将「${sourceLabel}」合并至「${targetLabel}」`, {
      tone: "ok",
      actionLabel: mergeId ? "撤销合并" : null,
      timeoutMs: 12000,
      onAction: mergeId ? async () => {
        try {
          await undoDeviceMerge(mergeId);
          await loadData({ silent: true, preserveCamera: true });
          await refreshDiscoveryCache();
          showToast(`已撤销合并，恢复「${sourceLabel}」`, { tone: "ok", timeoutMs: 5000 });
        } catch (err) {
          showToast(`撤销合并失败：${err?.message || err}`, { tone: "err", timeoutMs: 7000 });
        }
      } : null,
    });
  } catch (err) {
    if (err?.status === 401) {
      openAuthDrawer({ message: "管理令牌已失效，请重新验证。" });
      return;
    }
    showToast(`合并失败：${err?.message || err}`, { tone: "err", timeoutMs: 7000 });
  }
}

async function handleBindMac(deviceId, mac, pendingId = null) {
  if (!canWriteInventory()) return;
  const dev = findDevice(deviceId);
  if (!dev || !mac) return;
  try {
    await bindDeviceMac(deviceId, { mac, pendingId });
    await loadData({ silent: true, preserveCamera: true });
    await refreshDiscoveryCache();
    if (state.drawer?.type === "device" && state.drawer.deviceId === deviceId) renderDrawer();
    showToast(`已将 MAC ${mac} 绑定至「${resolveDeviceDisplayName(dev)}」`, { tone: "ok", timeoutMs: 6000 });
  } catch (err) {
    if (err?.status === 401) {
      openAuthDrawer({ message: "管理令牌已失效，请重新验证。" });
      return;
    }
    showToast(`绑定 MAC 失败：${err?.message || err}`, { tone: "err", timeoutMs: 7000 });
  }
}

async function handleConfirmDiscoveredDevice(deviceId) {
  if (!canWriteInventory()) return;
  const dev = findDevice(deviceId);
  if (!dev) return;
  try {
    await confirmDiscoveredDevice(dev.id, { revision: dev.revision });
    await loadData({ silent: true, preserveCamera: true });
    if (state.drawer?.type === "device" && state.drawer.deviceId === dev.id) renderDrawer();
  } catch (err) {
    if (err?.status === 401) {
      openAuthDrawer({ message: "管理令牌已失效，请重新验证。" });
      return;
    }
    window.alert(err?.message || "确认终端失败");
  }
}

function openLinkDeviceDrawer(deviceId) {
  if (!canWriteInventory()) return;
  const dev = findDevice(deviceId);
  if (!dev) return;
  if (state.drawer) {
    state.drawerHistory.push({ ...state.drawer, serviceFilter: state.serviceFilter, expandedPathId: state.expandedPathId });
  } else {
    recordDrawerOpener(dev.id);
    state.drawerHistory = [];
  }
  clearFormFeedback();
  state.drawer = { type: "link-device", deviceId: dev.id };
  renderDrawer();
  showDrawer(true);
}

function renderPresenceFilterBar() {
  const ov = state.overview;
  const devices = ov?.devices || [];
  const onlineCount = devices.filter((d) => isDeviceTrulyOnline(d, ov)).length;
  const pendingDevsCount = devices.filter((d) => isDevicePendingDiscovery(d)).length;
  const pendingQueueCount = ov?.discoverySummary?.pendingCount || 0;
  const departedCount = devices.filter((d) => isDeviceRecentlyDeparted(d)).length;
  const counts = {
    all: devices.length,
    online: onlineCount,
    // Strictly device count so clicking this chip always matches its displayed number.
    pending: pendingDevsCount,
    departed: departedCount,
  };
  for (const btn of dom.spatialPresenceBtns) {
    const key = btn.dataset.presenceFilter;
    const active = state.spatialPresenceFilter === key;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
    if (key === "pending") {
      btn.title = "仅筛选发现待认领或含待核实冲突的设备";
      const firstNode = btn.firstChild;
      if (firstNode && firstNode.nodeType === Node.TEXT_NODE) {
        firstNode.nodeValue = "待认领 ";
      }
    }
    const cEl = btn.querySelector("[data-presence-count]");
    if (cEl) cEl.textContent = String(counts[key] ?? 0);
  }
  if (dom.spatialDiscoveryBtn) {
    const show = ov?.mode === "live" && (canWriteInventory() || Boolean(ov?.discoverySummary?.configured) || pendingQueueCount > 0);
    dom.spatialDiscoveryBtn.hidden = !show;
    dom.spatialDiscoveryBtn.textContent = pendingQueueCount > 0 ? `候选记录 (${pendingQueueCount})` : "采集源";
    dom.spatialDiscoveryBtn.title = pendingQueueCount > 0
      ? `打开第一层采集源与 ${pendingQueueCount} 条待处理候选记录队列`
      : "第一层采集源授权与同步";
  }
  renderRoomFocusSelect();
  syncSpatialMoreIndicator();
}

function openCreateDeviceDrawer() {
  if (!canWriteInventory()) return;
  if (!state.drawer) {
    recordDrawerOpener(null);
    state.drawerHistory = [];
  }
  state.formDraft = createDeviceDraft(null, []);
  clearFormFeedback();
  state.drawer = { type: "device-form" };
  renderDrawer();
  showDrawer(true);
}

function openEditDeviceDrawer(deviceId) {
  if (!canWriteInventory()) return;
  const dev = findDevice(deviceId);
  if (!dev) return;
  if (state.drawer) {
    state.drawerHistory.push({ type: state.drawer.type, deviceId: state.drawer.deviceId, serviceId: state.drawer.serviceId, serviceFilter: state.serviceFilter, expandedPathId: state.expandedPathId });
  } else {
    recordDrawerOpener(dev.id);
    state.drawerHistory = [];
  }
  state.formDraft = createDeviceDraft(dev, state.overview?.links || []);
  clearFormFeedback();
  state.drawer = { type: "device-form", deviceId: dev.id };
  renderDrawer();
  showDrawer(true);
}

function openServiceFormDrawer(deviceId, serviceId = null) {
  if (!canWriteInventory()) return;
  const dev = findDevice(deviceId);
  if (!dev) return;
  const svc = serviceId ? (dev.services || []).find((s) => s.id === serviceId) : null;
  if (state.drawer) {
    state.drawerHistory.push({ type: state.drawer.type, deviceId: state.drawer.deviceId, serviceId: state.drawer.serviceId, serviceFilter: state.serviceFilter, expandedPathId: state.expandedPathId });
  } else {
    recordDrawerOpener(dev.id);
    state.drawerHistory = [];
  }
  state.formDraft = createServiceDraft(dev, svc);
  clearFormFeedback();
  state.drawer = { type: "service-form", deviceId: dev.id, serviceId: svc?.id || null };
  renderDrawer();
  showDrawer(true);
}

function openReportImportDrawer(deviceId) {
  if (!canImportReports()) return;
  const dev = findDevice(deviceId);
  if (!dev) return;
  if (state.drawer) {
    state.drawerHistory.push({ type: state.drawer.type, deviceId: state.drawer.deviceId, serviceId: state.drawer.serviceId, serviceFilter: state.serviceFilter, expandedPathId: state.expandedPathId });
  } else {
    recordDrawerOpener(dev.id);
    state.drawerHistory = [];
  }
  state.formDraft = createReportDraft(dev);
  clearFormFeedback();
  state.drawer = { type: "report-import", deviceId: dev.id };
  renderDrawer();
  showDrawer(true);
}

async function handleDeleteDevice(deviceId) {
  if (!canWriteInventory()) return;
  const dev = findDevice(deviceId);
  if (!dev) return;
  const ok = window.confirm(`确定删除设备「${dev.name}」（${dev.id}）吗？此操作将移除其服务与接入关系。`);
  if (!ok) return;
  try {
    await deleteDevice(dev.id, dev.revision);
    if (state.spatialSelectedDeviceId === dev.id) {
      state.spatialSelectedDeviceId = null;
      if (spatialCtrl) spatialCtrl.setSelection({ deviceId: null, pathId: null, highlightedIds: [] });
    }
    closeDrawer();
    await loadData({ silent: true, preserveCamera: true });
  } catch (err) {
    if (err?.status === 401) {
      openAuthDrawer({ message: "管理令牌已失效，请重新输入。" });
      return;
    }
    window.alert(err?.message || "删除设备失败");
  }
}

async function handleDeleteService(deviceId, serviceId) {
  if (!canWriteInventory()) return;
  const dev = findDevice(deviceId);
  if (!dev) return;
  const svc = (dev.services || []).find((s) => s.id === serviceId);
  if (!svc) return;
  const ok = window.confirm(`确定从「${dev.name}」移除服务「${svc.name}」吗？`);
  if (!ok) return;
  const remaining = (dev.services || []).filter((s) => s.id !== serviceId);
  try {
    await updateDevice(dev.id, {
      revision: dev.revision,
      services: remaining.map((s) => ({
        id: s.id,
        name: s.name,
        type: s.type,
        version: s.version,
        environment: s.environment,
        endpoint: s.endpoint,
        source: s.source,
        at: s.at,
        pinned: Boolean(s.pinned),
        // Preserve raw pre-projection state & expectation so untouched report-owned services keep origin/managedSource/lastState!
        state: s.lastState || s.state,
        expectedState: s.expectedState || null,
        confirmation: s.confirmation || "unknown",
        checks: Array.isArray(s.checks) ? s.checks : [],
      })),
    });
    await loadData({ silent: true, preserveCamera: true });
    openDeviceDrawer(dev.id);
  } catch (err) {
    if (err?.status === 401) {
      openAuthDrawer({ message: "管理令牌已失效，请重新输入。" });
      return;
    }
    window.alert(err?.message || "删除服务失败");
  }
}

function renderHeaderAndMode() {
  const ov = state.overview;
  if (state.authRequired && !ov) {
    dom.modeBadge.className = "mode-badge is-demo";
    dom.modeBadge.textContent = "需要管理授权";
    dom.scenarioControl.hidden = true;
    dom.authBtn.hidden = false;
    dom.authBtnLabel.textContent = "解锁管理";
    dom.spatialAddBtn.hidden = true;
    if (dom.spatialAddMobileBtn) dom.spatialAddMobileBtn.hidden = true;
    dom.spatialDisclaimer.textContent = "受保护的普通模式";
    return;
  }
  if (!ov && state.fetchError) {
    const unlocked = hasAdminSession() || hasAdminToken();
    dom.modeBadge.className = "mode-badge is-error";
    dom.modeBadge.textContent = "连接失败";
    dom.scenarioControl.hidden = true;
    dom.authBtn.hidden = !unlocked;
    dom.authBtnLabel.textContent = "退出管理";
    dom.spatialAddBtn.hidden = true;
    if (dom.spatialAddMobileBtn) dom.spatialAddMobileBtn.hidden = true;
    dom.spatialDisclaimer.textContent = "数据连接失败";
    return;
  }
  if (!ov) {
    dom.modeBadge.className = "mode-badge";
    dom.modeBadge.textContent = "连接中…";
    dom.scenarioControl.hidden = true;
    dom.authBtn.hidden = true;
    dom.spatialAddBtn.hidden = true;
    if (dom.spatialAddMobileBtn) dom.spatialAddMobileBtn.hidden = true;
    return;
  }

  if (ov.mode === "demo") {
    const label = SCENARIO_LABELS[ov.scenario] || ov.scenario || "示例";
    dom.modeBadge.className = "mode-badge is-demo";
    dom.modeBadge.textContent = `演示数据 · ${label}`;
    dom.scenarioControl.hidden = false;
    dom.authBtn.hidden = true;
    dom.spatialAddBtn.hidden = true;
    if (dom.spatialAddMobileBtn) dom.spatialAddMobileBtn.hidden = true;
    dom.spatialDisclaimer.hidden = state.spatialEngine !== "3d";
    dom.spatialDisclaimer.textContent = "演示概念布局 · 非真实拓扑";
    if (ov.scenario && dom.scenarioSelect.value !== ov.scenario) {
      dom.scenarioSelect.value = ov.scenario;
    }
  } else if (ov.mode === "live") {
    const writable = canWriteInventory();
    dom.modeBadge.className = state.fetchError ? "mode-badge is-error" : "mode-badge is-live";
    dom.modeBadge.textContent = state.fetchError
      ? "实时数据 · 刷新失败"
      : writable
        ? "实时数据 · 可管理"
        : "实时数据 · 只读";
    dom.scenarioControl.hidden = true;
    dom.spatialAddBtn.hidden = !writable;
    if (dom.spatialAddMobileBtn) dom.spatialAddMobileBtn.hidden = !writable;
    const isUnlocked = hasAdminSession() || hasAdminToken() || writable;
    dom.authBtn.hidden = !(isUnlocked || state.authRequired || !writable);
    dom.authBtnLabel.textContent = isUnlocked ? "退出管理" : "解锁管理";
    dom.spatialDisclaimer.hidden = true;
    dom.spatialDisclaimer.textContent = "";
  } else {
    dom.modeBadge.className = "mode-badge";
    dom.modeBadge.textContent = "未知模式";
    dom.scenarioControl.hidden = true;
    dom.authBtn.hidden = true;
    dom.spatialAddBtn.hidden = true;
    if (dom.spatialAddMobileBtn) dom.spatialAddMobileBtn.hidden = true;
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
    const router = devices.find((d) => (d.networkRoles || []).some((r) => r.role === "main_router" && (r.confirmation === "confirmed" || r.confirmation === "manual")))
      || devices.find((d) => (d.kind || "").includes("路由") || d.name.includes("主路由"));
    if (!router) return { tone: "muted", text: "无数据", action: null };
    if (staleAll) return { tone: "warn", text: "过期", action: () => jumpToSpatial({ deviceId: router.id }) };
    const rState = discoveryPresenceMeta(router, false);
    if (router.state === "offline" || (router.discovery?.tracked && router.discovery.managedState && router.discovery.presence === "offline")) {
      return { tone: "err", text: "离线", action: () => jumpToSpatial({ deviceId: router.id }) };
    }
    if ((router.services || []).some(isServiceFailed)) return { tone: "err", text: "异常", action: () => jumpToSpatial({ deviceId: router.id }) };
    if (isDeviceTrulyOnline(router, ov)) {
      const hasProbe = paths.some((p) => (p.hops || []).some((h) => h.deviceId === router.id && h.evidence === "probed" && h.state === "ok"));
      return { tone: "ok", text: hasProbe ? "在线" : "在线(未测)", action: () => jumpToSpatial({ deviceId: router.id }) };
    }
    if (rState.tone === "warn") return { tone: "warn", text: rState.label, action: () => jumpToSpatial({ deviceId: router.id }) };
    if (router.state === "unknown") return { tone: "warn", text: "未知", action: () => jumpToSpatial({ deviceId: router.id }) };
    return { tone: "muted", text: rState.label, action: () => jumpToSpatial({ deviceId: router.id }) };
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
  const prevFocusKey = captureFocusKey(dom.statusStrip);
  clear(dom.statusStrip);
  if (state.authRequired && !state.overview) {
    dom.statusStrip.hidden = true;
    return;
  }
  dom.statusStrip.hidden = false;
  dom.statusStrip.classList.toggle("is-expanded", state.mobileStatusExpanded);
  const ov = state.overview;
  const stale = isOverviewStale(ov);
  const paths = ov?.paths || [];
  const peers = !stale && ov ? getOverlayPeers(ov) : [];
  const devices = ov?.devices || [];
  const onlineCount = devices.filter((d) => isDeviceTrulyOnline(d, ov)).length;
  const pendingDevs = devices.filter((d) => isDevicePendingDiscovery(d)).length;
  const confirmedDevs = Math.max(0, devices.length - pendingDevs);
  const pendingQueue = ov?.discoverySummary?.pendingCount || 0;
  const departedCount = devices.filter((d) => isDeviceRecentlyDeparted(d)).length;
  const anomSvcs = devices.reduce((acc, d) => acc + deviceAnomalyCount(d), 0);
  const failedPaths = paths.filter((p) => p.state === "failed");
  const lastObs = getLastObservedAt(ov);
  const faultTotal = anomSvcs + (anomSvcs === 0 ? failedPaths.length : 0);

  // Locate primary fault helper
  const jumpToFirstFault = () => {
    for (const d of devices) {
      const fs = (d.services || []).find(isServiceFailed);
      if (fs) {
        openServiceDrawer(d.id, fs.id, { pushHistory: false });
        return;
      }
    }
    if (failedPaths[0]) {
      jumpToSpatial({ pathId: failedPaths[0].id, layer: failedPaths[0].view === "dns" ? "proxy" : undefined });
    }
  };

  // Toggle presence filter directly from status strip
  const togglePresence = (key) => {
    const next = state.spatialPresenceFilter === key ? "all" : key;
    state.spatialPresenceFilter = next;
    switchView("spatial");
    if (spatialCtrl) spatialCtrl.setPresenceFilter(next);
    renderPresenceFilterBar();
    reconcileSpatialFilters({ autoFocus: false });
    renderSpatialQuickCard();
  };

  // Compact single-line mobile summary + expand toggle
  const mobTone = state.fetchError || stale ? "is-warn" : faultTotal > 0 ? "is-err" : onlineCount > 0 ? "is-ok" : "is-muted";
  const mobKind = state.fetchError || stale ? "is-stale" : faultTotal > 0 ? "is-fault" : onlineCount > 0 ? "is-online" : "is-unknown";
  const mobParts = [];
  if (state.fetchError) mobParts.push("刷新失败");
  else if (stale) mobParts.push("数据过期");
  else if (faultTotal > 0) mobParts.push(`故障 ${faultTotal}`);
  if (devices.length === 0 && !state.fetchError) mobParts.push(state.loading ? "加载中…" : "暂无设备");
  else mobParts.push(`在线 ${onlineCount}/${devices.length}`);
  if (pendingDevs > 0) mobParts.push(`待认领 ${pendingDevs}`);
  if (pendingQueue > 0) mobParts.push(`候选 ${pendingQueue}`);
  if (lastObs) mobParts.push(formatRelativeFreshness(lastObs));

  dom.statusStrip.append(
    el("div", { class: "status-mobile-bar" }, [
      el("span", { class: "status-mobile-summary" }, [
        el("i", { class: `state-mark ${mobTone} ${mobKind}`, "aria-hidden": "true" }),
        el("span", { class: "mono", text: mobParts.join(" · ") }),
      ]),
      el("button", {
        type: "button",
        class: "status-mobile-toggle",
        dataset: { focusKey: "mob-toggle" },
        "aria-expanded": state.mobileStatusExpanded ? "true" : "false",
        text: state.mobileStatusExpanded ? "收起 ▴" : "详情 ▾",
        onClick: () => {
          state.mobileStatusExpanded = !state.mobileStatusExpanded;
          renderStatusStrip();
          if (spatialCtrl) spatialCtrl.resize();
        },
      }),
    ]),
  );

  const detailsWrap = el("div", { class: "status-pills-wrap" });

  // v0.4.0 Network Vitals Strip: when backend provides diagnostics.pills, show live health vitals directly!
  const diagPills = Array.isArray(ov?.diagnostics?.pills) ? ov.diagnostics.pills : [];
  if (diagPills.length > 0) {
    const vitalsGroup = el("div", { class: "strip-vitals-group", role: "group", "aria-label": "网络实时状态" });
    for (const pill of diagPills) {
      const isBad = pill.tone === "bad" || pill.tone === "err";
      const tone = pill.tone === "ok" ? "is-ok" : pill.tone === "warn" ? "is-warn" : isBad ? "is-err" : "is-muted";
      const kindCls = pill.tone === "ok" ? "is-online" : pill.tone === "warn" ? "is-stale" : isBad ? "is-fault" : "is-unknown";
      if (state.overview) {
        syncSpatialMoreIndicator();
      }
      vitalsGroup.append(
        el("button", {
          type: "button",
          class: `strip-vital-pill ${tone}`,
          dataset: { focusKey: `vital-${pill.id}` },
          title: pill.detail || `${pill.label} ${formatVitalDisplayValue(pill.value)}`,
          onClick: () => {
            if (pill.targetDeviceId) {
              jumpToSpatial({ deviceId: pill.targetDeviceId });
            } else {
              toggleCommandPanel(true);
            }
          },
        }, [
          el("i", { class: `state-mark ${tone} ${kindCls}`, "aria-hidden": "true" }),
          el("span", { class: "vital-label", text: pill.label }),
          pill.value !== undefined && pill.value !== null && String(pill.value) !== ""
            ? el("strong", { class: "mono vital-val", text: formatVitalDisplayValue(pill.value) })
            : null,
        ]),
      );
    }
    detailsWrap.append(vitalsGroup);
    detailsWrap.append(el("span", { class: "strip-divider", "aria-hidden": "true" }));
    detailsWrap.append(
      el("button", {
        type: "button",
        class: `strip-kpi is-compact ${devices.length === 0 ? "is-muted" : onlineCount > 0 && !stale ? "is-ok" : "is-warn"}${state.spatialPresenceFilter === "online" ? " is-active" : ""}`,
        dataset: { focusKey: "kpi-online-compact" },
        onClick: () => togglePresence("online"),
      }, [
        el("span", { text: "在线" }),
        el("strong", { class: "mono", text: `${onlineCount}/${devices.length}` }),
      ]),
    );
    if (pendingQueue > 0) {
      detailsWrap.append(
        el("button", {
          type: "button",
          class: "strip-kpi is-warn is-compact",
          dataset: { focusKey: "kpi-candidates" },
          title: "打开采集源抽屉处理待确认候选记录",
          onClick: () => openDiscoveryDrawer(),
        }, [
          el("span", { text: "候选" }),
          el("strong", { class: "mono", text: String(pendingQueue) }),
        ]),
      );
    }
    detailsWrap.append(
      el("div", { class: "strip-meta" }, [
        buildSseIndicatorEl(),
        el("span", {
          class: `strip-stat${stale || state.fetchError ? " is-warn" : ""}`,
          title: lastObs ? `证据时间：${formatDateTime(lastObs)}` : "暂无观测时间戳",
        }, [
          el("strong", { class: "mono", text: lastObs ? formatRelativeFreshness(lastObs) : "无观测时间" }),
        ]),
      ]),
    );
    dom.statusStrip.append(detailsWrap);
    restoreFocusKey(dom.statusStrip, prevFocusKey);
    return;
  }

  // Daily observability KPI pills (v0.3 fallback when diagnostics.pills absent)
  const kpiGroup = el("div", { class: "strip-kpi-group", role: "group", "aria-label": "核心状态" });
  kpiGroup.append(
    el("button", {
      type: "button",
      class: `strip-kpi ${devices.length === 0 ? "is-muted" : onlineCount > 0 && !stale ? "is-ok" : stale ? "is-warn" : "is-muted"}${state.spatialPresenceFilter === "online" ? " is-active" : ""}`,
      dataset: { focusKey: "kpi-online" },
      "aria-pressed": state.spatialPresenceFilter === "online" ? "true" : "false",
      onClick: () => togglePresence("online"),
    }, [
      el("i", { class: `state-mark ${onlineCount > 0 && !stale ? "is-ok is-online" : stale ? "is-warn is-stale" : "is-muted is-unknown"}`, "aria-hidden": "true" }),
      el("span", { text: "在线" }),
      el("strong", { class: "mono", text: `${onlineCount}/${devices.length}` }),
    ]),
  );
  kpiGroup.append(
    el("button", {
      type: "button",
      class: `strip-kpi ${confirmedDevs > 0 ? "is-muted" : "is-muted"}`,
      dataset: { focusKey: "kpi-confirmed" },
      title: `已确认身份设备 ${confirmedDevs} 台 / 待认领 ${pendingDevs} 台`,
      onClick: () => togglePresence("all"),
    }, [
      el("span", { text: "已确认" }),
      el("strong", { class: "mono", text: String(confirmedDevs) }),
    ]),
  );
  if (pendingDevs > 0 || (ov?.mode === "live" && pendingQueue === 0)) {
    kpiGroup.append(
      el("button", {
        type: "button",
        class: `strip-kpi ${pendingDevs > 0 ? "is-warn" : "is-muted"}${state.spatialPresenceFilter === "pending" ? " is-active" : ""}`,
        dataset: { focusKey: "kpi-pending" },
        "aria-pressed": state.spatialPresenceFilter === "pending" ? "true" : "false",
        title: "筛选发现待认领或含待核实冲突的设备",
        onClick: () => togglePresence("pending"),
      }, [
        el("i", { class: `state-mark ${pendingDevs > 0 ? "is-warn is-pending" : "is-muted is-unknown"}`, "aria-hidden": "true" }),
        el("span", { text: "待认领" }),
        el("strong", { class: "mono", text: String(pendingDevs) }),
      ]),
    );
  }
  if (pendingQueue > 0) {
    kpiGroup.append(
      el("button", {
        type: "button",
        class: "strip-kpi is-warn",
        dataset: { focusKey: "kpi-candidates" },
        title: "打开采集源抽屉处理待确认候选记录",
        onClick: () => openDiscoveryDrawer(),
      }, [
        el("i", { class: "state-mark is-warn is-pending", "aria-hidden": "true" }),
        el("span", { text: "待处理候选" }),
        el("strong", { class: "mono", text: String(pendingQueue) }),
      ]),
    );
  }
  kpiGroup.append(
    el("button", {
      type: "button",
      class: `strip-kpi ${stale || departedCount > 0 ? "is-warn" : "is-muted"}${state.spatialPresenceFilter === "departed" ? " is-active" : ""}`,
      dataset: { focusKey: "kpi-departed" },
      "aria-pressed": state.spatialPresenceFilter === "departed" ? "true" : "false",
      onClick: () => togglePresence("departed"),
    }, [
      el("i", { class: `state-mark ${stale || departedCount > 0 ? "is-warn is-stale" : "is-muted is-unknown"}`, "aria-hidden": "true" }),
      el("span", { text: stale ? "已过期" : "离线/过期" }),
      el("strong", { class: "mono", text: stale ? String(devices.length) : String(departedCount) }),
    ]),
  );
  if (faultTotal > 0) {
    kpiGroup.append(
      el("button", {
        type: "button",
        class: "strip-kpi is-err",
        dataset: { focusKey: "kpi-fault" },
        onClick: jumpToFirstFault,
      }, [
        el("i", { class: "state-mark is-err is-fault", "aria-hidden": "true" }),
        el("span", { text: anomSvcs > 0 ? "异常服务" : "故障" }),
        el("strong", { class: "mono", text: String(faultTotal) }),
      ]),
    );
  }
  detailsWrap.append(kpiGroup);

  // Secondary link probes: ONLY display indicators backed by actual paths/data (zero fake empty pills in unconnected live!)
  const probeItems = [];
  if (paths.some(isInternetExitPath)) probeItems.push(["出口", "exit"]);
  if (paths.some((p) => p.view === "proxy")) probeItems.push(["代理", "proxy"]);
  if (paths.some((p) => p.view === "dns")) probeItems.push(["DNS", "dns"]);

  if (probeItems.length > 0 || peers.length > 0) {
    detailsWrap.append(el("span", { class: "strip-divider", "aria-hidden": "true" }));
    const probeGroup = el("div", { class: "strip-probe-group", role: "group", "aria-label": "链路观测" });
    for (const [label, kind] of probeItems) {
      const info = deriveKeyIndicator(kind);
      const toneCls = info.tone === "ok" ? "is-ok" : info.tone === "err" ? "is-err" : info.tone === "warn" ? "is-warn" : "is-muted";
      const kindCls = info.tone === "ok" ? "is-online" : info.tone === "err" ? "is-fault" : info.tone === "warn" ? "is-stale" : "is-unknown";
      probeGroup.append(
        el("button", {
          type: "button",
          class: `strip-pill ${toneCls}`,
          dataset: { focusKey: `probe-${kind}` },
          onClick: () => info.action && info.action(),
        }, [
          el("i", { class: `state-mark ${toneCls} ${kindCls}`, "aria-hidden": "true" }),
          el("span", { text: `${label} ${info.text}` }),
        ]),
      );
    }
    for (const peer of peers) {
      const tone = peer.state === "failed" ? "is-err" : peer.state === "stale" || peer.mode === "中转" ? "is-warn" : peer.state === "ok" ? "is-ok" : "is-muted";
      const kindCls = peer.state === "failed" ? "is-fault" : peer.state === "stale" || peer.mode === "中转" ? "is-stale" : peer.state === "ok" ? "is-online" : "is-unknown";
      const statusTxt = peer.state === "failed"
        ? `${peer.mode}异常`
        : peer.state === "stale"
          ? "过期"
          : `${peer.mode}${typeof peer.latencyMs === "number" ? ` ${formatLatencyMs(peer.latencyMs)}` : ""}`;
      probeGroup.append(
        el("button", {
          type: "button",
          class: `strip-pill ${tone}`,
          dataset: { focusKey: `peer-${peer.path.id}` },
          onClick: () => jumpToSpatial({ layer: "overlay", pathId: peer.path.id }),
        }, [
          el("i", { class: `state-mark ${tone} ${kindCls}`, "aria-hidden": "true" }),
          el("span", { text: `${peer.deviceName} · ${statusTxt}` }),
        ]),
      );
    }
    detailsWrap.append(probeGroup);
  }

  detailsWrap.append(
    el("div", { class: "strip-meta" }, [
      buildSseIndicatorEl(),
      el("span", {
        class: `strip-stat${stale || state.fetchError ? " is-warn" : ""}`,
        title: lastObs ? `证据时间：${formatDateTime(lastObs)}` : "暂无观测时间戳",
      }, [
        stale || state.fetchError ? "上次观测 " : "",
        el("strong", { class: "mono", text: lastObs ? formatRelativeFreshness(lastObs) : "无观测时间" }),
      ]),
    ]),
  );
  dom.statusStrip.append(detailsWrap);
  restoreFocusKey(dom.statusStrip, prevFocusKey);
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

  // v0.4.0 Actionable 1-sentence Fault Banner from diagnostics (collapsed when healthy)
  const diag = ov?.diagnostics;
  if (diag && diag.status === "degraded" && diag.headline) {
    const firstAlert = Array.isArray(diag.alerts) && diag.alerts.length > 0 ? diag.alerts[0] : null;
    const isWarnAlert = firstAlert?.severity === "warning" || firstAlert?.severity === "warn";
    const jumpDevId = firstAlert?.targetDeviceId || null;
    dom.alertBanner.hidden = false;
    dom.alertBanner.className = isWarnAlert ? "alert-banner is-warn" : "alert-banner";
    dom.alertBanner.append(
      el("div", { class: "alert-row" }, [
        el("div", { class: "alert-text" }, [
          el("i", { class: `state-mark ${isWarnAlert ? "is-warn is-stale" : "is-err is-fault"}`, "aria-hidden": "true" }),
          el("span", { text: String(diag.headline) }),
        ]),
        el("div", { class: "alert-actions" }, [
          jumpDevId
            ? el("button", {
                type: "button",
                class: "alert-btn",
                text: "定位异常 →",
                onClick: () => jumpToSpatial({ deviceId: jumpDevId }),
              })
            : el("button", {
                type: "button",
                class: "alert-btn",
                text: "查看详情 →",
                onClick: () => toggleCommandPanel(true),
              }),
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
  const prevFocusKey = captureFocusKey(card);
  clear(card);
  const ov = state.overview;
  if (!ov) {
    card.hidden = true;
    return;
  }
  const devByIdMap = Object.fromEntries((ov.devices || []).map((d) => [d.id, d]));

  // Case 0: Traced network relation path (主路由与代理路径)
  if (state.spatialSelectedNetworkPath) {
    const np = state.spatialSelectedNetworkPath;
    const srcDev = findDevice(np.deviceId);
    const srcRel = (srcDev?.networkRelations || []).find((r) => r.id === np.relationId);
    const modeLabel = np.modeLabel || NETWORK_MODE_LABELS[np.mode] || np.mode || "未知模式";
    const isDnsOnly = np.mode === "dns_only";
    const npEdges = Array.isArray(np.edges) ? np.edges : [];
    const npHops = Array.isArray(np.hops) ? np.hops : [];
    const isSolid = npEdges.length > 0 && npEdges.every((e) => e.style === "solid");
    const cfgState = np.configuredState || srcRel?.configuredState || "unknown";
    const obsState = np.observedState || srcRel?.effectiveObservedState || srcRel?.observedState || "unknown";
    const cfgLabel = cfgState === "configured" ? "已配置" : cfgState === "not_configured" ? "未配置" : "未知";
    const rawObsLabel = obsState === "observed" ? "已观测" : obsState === "untested" ? "未测" : obsState === "failed" ? "失败" : "未知";
    const flags = Array.isArray(np.flags) ? np.flags : [];
    const upstreamUnconfirmed = np.upstreamConfirmed === false || flags.includes("upstream_unconfirmed");
    const hasConflict = np.status === "conflict" || flags.includes("conflict") || flags.includes("dangling_ref") || flags.includes("dangling_target");
    const provesProxyTraffic = Boolean(np.provesProxyTraffic) && !hasConflict && !np.stale;
    const provesProxySegment = (Boolean(np.provesProxySegment) || npHops.some((h) => h?.isObservedProxy)) && !hasConflict && !np.stale;
    const obsLabel = hasConflict ? "冲突待核实" : np.stale ? "已过期" : rawObsLabel;
    const badges = [
      el("span", { class: `badge ${isDnsOnly ? "is-warn" : hasConflict ? "is-err" : isSolid ? "is-ok" : ""}`, text: isDnsOnly ? "仅 DNS（非代理）" : modeLabel }),
      el("span", { class: `badge ${cfgState === "configured" ? "is-ok" : ""}`, text: `配置：${cfgLabel}` }),
      el("span", { class: `badge ${hasConflict || obsState === "failed" ? "is-err" : obsState === "observed" && !np.stale ? "is-ok" : "is-warn"}`, text: `观测：${obsLabel}` }),
    ];
    if (provesProxyTraffic) {
      badges.push(el("span", { class: "badge is-ok", text: "已证实经代理" }));
    } else if (provesProxySegment) {
      badges.push(el("span", { class: "badge is-warn", text: "仅本段经代理·部分可证" }));
    }
    const warnNotes = [];
    if (isDnsOnly) warnNotes.push("仅 DNS 解析，不等于业务流量走代理。");
    if (upstreamUnconfirmed) warnNotes.push("上游出站未证实（虚线/点线展示）。");
    if (np.stale) warnNotes.push("观测证据已过期，按未证实处理。");
    if (hasConflict) {
      const rawSource = np.source || srcRel?.source || "未注明";
      const rawTime = np.observedAt || srcRel?.observedAt || np.at || srcRel?.at;
      warnNotes.push(`存在冲突或引用待核实，不可视为已证实（保留原始观测：${rawObsLabel} · 来源：${rawSource}${rawTime ? ` · ${formatCompactTime(rawTime)}` : ""}）。`);
    }

    const segIdx = state.spatialSelectedNetworkPathSegment;
    let segCallout = null;
    if (Number.isInteger(segIdx) && segIdx >= 0 && segIdx < npHops.length - 1) {
      const hopA = npHops[segIdx];
      const hopB = npHops[segIdx + 1];
      const edge = npEdges.find((e) => e.from === segIdx && e.to === segIdx + 1) || { style: "dotted", label: "" };
      const styleText = edge.style === "solid" ? "实线：已观测" : edge.style === "dashed" ? "虚线：已配置/手工/仅 DNS" : "点线：未核实/上游未确认";
      const segProofHint = hopB?.state === "conflict"
        ? " · 冲突待核实"
        : hopB?.isObservedProxy
          ? " · 本段已观测经代理"
          : "";
      const lookupBtns = [];
      if (hopA?.deviceId) {
        lookupBtns.push(el("button", { type: "button", class: "nr-link-btn", text: `定位 ${hopA.label}`, onClick: () => selectSpatialDevice(hopA.deviceId, { focus: true }) }));
      }
      if (hopB?.deviceId && hopB.deviceId !== hopA?.deviceId) {
        lookupBtns.push(el("button", { type: "button", class: "nr-link-btn", text: `定位 ${hopB.label}`, onClick: () => selectSpatialDevice(hopB.deviceId, { focus: true }) }));
      }
      segCallout = el("div", { class: "quick-nr-segment" }, [
        el("div", { class: "quick-nr-segment-title", text: `点击路径段：${hopA?.label || "节点"} → ${hopB?.label || "节点"}` }),
        el("div", { class: "meta-row", text: `${edge.label ? `${edge.label} · ` : ""}${styleText}${segProofHint}` }),
        lookupBtns.length > 0 ? el("div", { class: "quick-nr-segment-actions" }, lookupBtns) : null,
      ]);
    }

    card.hidden = false;
    appendNodes(
      card,
      el("div", { class: "quick-head" }, [
        el("div", {}, [
          el("h3", { class: "quick-title", text: `${srcDev?.name || np.deviceId || "设备"} · ${np.purpose || "默认用途"}` }),
          el("div", { class: "meta-row" }, badges),
        ]),
        el("button", { type: "button", class: "text-btn", dataset: { focusKey: "qc-nr-close" }, text: "×", "aria-label": "清除路径追踪", onClick: () => clearNetworkPathTrace() }),
      ]),
      warnNotes.length > 0 ? el("div", { class: "meta-row", text: warnNotes.join(" ") }) : null,
      segCallout,
      renderNetworkPathChain(np, {
        onSelectDevice: (devId) => selectSpatialDevice(devId, { focus: true }),
        highlightSegmentIndex: segIdx,
        devicesById: devByIdMap,
      }),
      el("div", { class: "quick-actions" }, [
        np.deviceId
          ? el("button", {
              type: "button",
              class: "alert-btn",
              dataset: { focusKey: "qc-nr-manage" },
              text: "路由与代理详情 →",
              onClick: () => openDeviceAccessSection(np.deviceId),
            })
          : null,
        el("button", {
          type: "button",
          class: "icon-btn is-compact-btn",
          dataset: { focusKey: "qc-nr-clear" },
          text: "清除追踪",
          onClick: () => clearNetworkPathTrace(),
        }),
      ]),
    );
    restoreFocusKey(card, prevFocusKey);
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
    appendNodes(
      card,
      el("div", { class: "quick-head" }, [
        el("div", {}, [
          el("h3", { class: "quick-title", text: p.name }),
          el("div", { class: "meta-row" }, [
            el("span", { class: `badge ${pm.tone === "ok" ? "is-ok" : pm.tone === "err" ? "is-err" : pm.tone === "warn" ? "is-warn" : ""}` }, [
              el("i", { class: `state-mark ${pm.tone === "ok" ? "is-ok is-online" : pm.tone === "err" ? "is-err is-fault" : pm.tone === "warn" ? "is-warn is-stale" : "is-muted is-unknown"}`, "aria-hidden": "true" }),
              el("span", { text: pm.label }),
            ]),
            el("span", { class: "mono", text: `${TOPO_VIEW_LABELS[p.view] || p.view} · ${p.protocol || ""}` }),
          ]),
        ]),
        el("button", { type: "button", class: "text-btn", dataset: { focusKey: "qc-close" }, text: "×", "aria-label": "关闭路径卡", onClick: () => jumpToSpatial({}) }),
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
            el("button", { type: "button", class: "alert-btn", dataset: { focusKey: "qc-svc" }, text: "查看关联服务详情 →", onClick: () => openServiceDrawer(owner.id, p.serviceId, { pushHistory: false }) }),
          ]),
        );
      }
    }
    restoreFocusKey(card, prevFocusKey);
    return;
  }

  // Case 2: Selected device -> retired bottom-right floating quick card in favor of docked right drawer
  if (state.spatialSelectedDeviceId) {
    card.hidden = true;
    return;
  }

  card.hidden = true;
}

function renderFilterControls() {
  const devices = state.overview?.devices || [];
  clear(dom.groupChips);
  for (const chip of INVENTORY_FILTER_CHIPS) {
    const count = devices.filter((d) => matchesInventoryFilterChip(d, chip.key, state.overview)).length;
    const isActive = state.inventoryChip === chip.key;
    dom.groupChips.append(
      el("button", {
        type: "button",
        class: `chip${isActive ? " is-active" : ""}`,
        "aria-pressed": isActive ? "true" : "false",
        onClick: () => {
          state.inventoryChip = chip.key;
          renderListView();
        },
      }, [
        el("span", { text: chip.label }),
        el("span", { class: "chip-count", text: String(count) }),
      ]),
    );
  }

  const demoZoneMap = getDemoZoneLabelMap();
  const prevRoom = state.roomFilter;
  clear(dom.roomFilter);
  dom.roomFilter.append(el("option", { value: "all", text: "全部位置" }));
  if (demoZoneMap) {
    const groups = computeRoomGroups(devices, resolveZoneKey, { zoneLabelMap: demoZoneMap });
    const validKeys = groups.map((g) => g.key);
    for (const g of groups) dom.roomFilter.append(el("option", { value: g.key, text: g.label }));
    dom.roomFilter.value = validKeys.includes(prevRoom) ? prevRoom : "all";
  } else {
    const rooms = Array.from(new Set(devices.map((d) => d.room).filter(Boolean)));
    for (const r of rooms) dom.roomFilter.append(el("option", { value: r, text: r }));
    dom.roomFilter.value = rooms.includes(prevRoom) ? prevRoom : "all";
  }
  if (dom.roomFilter.value !== state.roomFilter) state.roomFilter = "all";

  const isFiltered = state.search.trim() !== "" || state.inventoryChip !== "all" || state.groupFilter !== "all" || state.statusFilter !== "all" || state.roomFilter !== "all";
  dom.resetFiltersBtn.hidden = !isFiltered;
  dom.searchClear.hidden = state.search.length === 0;
}

function filterDevices() {
  const devices = state.overview?.devices || [];
  const q = state.search.trim().toLowerCase();
  const matchMap = new Map();
  const filtered = [];
  const demoZoneMap = getDemoZoneLabelMap();
  for (const dev of devices) {
    if (state.inventoryChip !== "all" && !matchesInventoryFilterChip(dev, state.inventoryChip, state.overview)) continue;
    if (state.groupFilter !== "all" && dev.group !== state.groupFilter) continue;
    if (state.roomFilter !== "all") {
      if (demoZoneMap) {
        if (!matchesRoomFilterKey(dev, state.roomFilter, resolveZoneKey)) continue;
      } else if (dev.room !== state.roomFilter) {
        continue;
      }
    }
    if (state.statusFilter === "online" && !isDeviceTrulyOnline(dev, state.overview)) continue;
    if (state.statusFilter === "offline" && dev.state !== "offline") continue;
    if (state.statusFilter === "sleeping" && dev.state !== "sleeping") continue;
    if (state.statusFilter === "anomaly" && deviceAnomalyCount(dev) === 0) continue;
    if (state.statusFilter === "os-pending" && dev.os?.confidence !== "pending" && dev.os?.confidence !== "unknown") continue;
    if (state.statusFilter === "uncollected") {
      const collected = typeof dev.servicesCollected === "boolean"
        ? dev.servicesCollected
        : dev.inventory === "complete";
      if (collected || (dev.services || []).length > 0) continue;
    }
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
  const isFiltered = state.search.trim() !== "" || state.inventoryChip !== "all" || state.groupFilter !== "all" || state.statusFilter !== "all" || state.roomFilter !== "all";
  dom.filterSummary.textContent = total === 0
    ? ""
    : isFiltered
      ? `显示 ${filtered.length} / ${total} 台设备`
      : `辅助清单共 ${total} 台设备 · 主视图请返回「空间视图」`;

  renderDeviceWall(dom.deviceWall, {
    devices: filtered,
    matchMap,
    selectedDeviceId: state.drawer?.deviceId || null,
    resolveZoneLabel: getDemoZoneLabelMap() ? resolveDemoZoneLabel : null,
    onSelectDevice: (id) => openDeviceDrawer(id),
    onSelectService: (devId, svcId) => openServiceDrawer(devId, svcId, { pushHistory: false }),
    onResetFilters: () => {
      state.search = "";
      dom.searchInput.value = "";
      state.groupFilter = "all";
      state.inventoryChip = "all";
      state.statusFilter = "all";
      dom.statusFilter.value = "all";
      state.roomFilter = "all";
      dom.roomFilter.value = "all";
      renderListView();
    },
    isFiltered,
    hasData: total > 0,
    staleAll: isOverviewStale(state.overview),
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
      el("p", { text: `未找到包含「${state.eventsSearch.trim()}」的记录。` }),
      el("button", {
        type: "button",
        class: "btn-primary is-sm",
        text: "清空筛选",
        onClick: () => {
          state.eventsSearch = "";
          dom.eventsSearch.value = "";
          renderEventsView();
        },
      }),
    ]));
    return;
  }
  for (const ev of filtered) {
    const isErr = /超时|失败|异常|失联|离线|502/.test(ev.text || "");
    const isWarn = /过期|待确认|冲突|中转/.test(ev.text || "");
    const kindLabel = isErr ? "异常" : isWarn ? "提示" : "观察";
    const kindTone = isErr ? "is-err" : isWarn ? "is-warn" : "is-muted";
    const kindShape = isErr ? "is-fault" : isWarn ? "is-stale" : "is-unknown";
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
      el("div", { class: `event-card${isErr ? " is-err" : isWarn ? " is-warn" : ""}` }, [
        el("div", { class: "event-main" }, [
          el("span", { class: `badge ${kindTone}` }, [
            el("i", { class: `state-mark ${kindTone} ${kindShape}`, "aria-hidden": "true" }),
            el("span", { text: kindLabel }),
          ]),
          el("span", { class: "event-time", text: ev.at ? formatDateTime(ev.at) : "时间未知" }),
          el("span", { class: "event-text", text: ev.text }),
        ]),
        links.childNodes.length > 0 ? links : null,
      ]),
    );
  }
}

function renderDrawer({ isRefresh = false } = {}) {
  if (!state.drawer) return;
  // Critical: 30s background poll must NEVER reset an open form or clear user drafts / SSH credentials / network-relation edits!
  if (isRefresh && isFormDrawerType(state.drawer.type)) return;
  if (isRefresh && state.drawer.type === "device" && (linuxSshHook.hasPendingInput() || hasPendingRoleAccessInput() || Boolean(state.detailTokensCache?.newToken))) return;
  if (state.drawer.type !== "device") {
    destroyLayer2Hook();
    destroyRoleAccessHook();
  }

  const prevScroll = dom.drawerBody.scrollTop;
  dom.drawerBackBtn.hidden = state.drawerHistory.length === 0;

  if (state.drawer.type === "auth") {
    dom.drawerTitle.textContent = "管理授权";
    renderAuthPrompt(dom.drawerBody, {
      message: state.drawer.message || null,
      busy: state.formBusy,
      error: state.formError,
      onCancel: () => {
        if (state.authResumeState) {
          const r = state.authResumeState;
          state.authResumeState = null;
          state.drawer = r.drawer;
          state.formDraft = r.formDraft;
          state.formError = r.formError;
          state.formErrorStatus = r.formErrorStatus;
          state.formErrorDetails = r.formErrorDetails;
          renderDrawer();
        } else {
          closeDrawer();
        }
      },
      onSubmit: async (token) => {
        state.formBusy = true;
        state.formError = null;
        renderDrawer();
        try {
          await createAdminSession(token);
          state.authRequired = false;
          const resume = state.authResumeState;
          state.authResumeState = null;
          await loadData({ silent: true, preserveCamera: false });
          if (resume) {
            state.drawer = resume.drawer;
            state.formDraft = resume.formDraft;
            clearFormFeedback();
            renderDrawer();
          } else {
            closeDrawer();
          }
        } catch (err) {
          clearAdminToken();
          setAdminSessionActive(false);
          state.formBusy = false;
          state.formError = err?.status === 401
            ? "管理令牌无效（401），请核对后重试。"
            : (err?.message || "验证失败");
          renderDrawer();
        }
      },
    });
    return;
  }

  if (state.drawer.type === "device-form" && state.formDraft) {
    const isCreate = state.formDraft.mode === "create";
    dom.drawerTitle.textContent = isCreate ? "新建设备" : `编辑设备 · ${state.formDraft.name || state.formDraft.deviceId}`;
    renderDeviceForm(dom.drawerBody, {
      draft: state.formDraft,
      devices: state.overview?.devices || [],
      busy: state.formBusy,
      error: state.formError,
      errorStatus: state.formErrorStatus,
      errorDetails: state.formErrorDetails,
      conflictState: state.formConflict,
      onRerender: () => renderDrawer(),
      onCancel: () => goBackDrawer(),
      onUnlockAuth: () => openAuthDrawer({ message: "管理令牌已失效，重新验证后可保留当前草稿继续提交。", preserveCurrentDraft: true }),
      onRefreshConflict: async () => {
        if (!state.formDraft?.deviceId) return;
        try {
          const detail = await fetchDeviceDetail(state.formDraft.deviceId);
          state.formConflict = { latestDevice: detail.device };
          renderDrawer();
        } catch (e) {
          state.formError = e?.message || "读取最新版本失败";
          renderDrawer();
        }
      },
      onApplyConflictRevision: async (latest) => {
        if (!state.formDraft?.deviceId) return;
        state.formBusy = true;
        state.formConflict = null;
        state.formError = null;
        state.formErrorStatus = 0;
        renderDrawer();
        let fresh = latest;
        try {
          const detail = await fetchDeviceDetail(state.formDraft.deviceId);
          if (detail?.device) fresh = detail.device;
        } catch {
          // Fall back to latest snapshot already rendered in conflict panel
        }
        state.formDraft.revision = fresh.revision;
        state.formBusy = false;
        await submitDeviceForm();
      },
      onSubmit: () => submitDeviceForm(),
    });
    dom.drawerBody.scrollTop = prevScroll;
    return;
  }

  if (state.drawer.type === "service-form" && state.formDraft) {
    const dev = findDevice(state.drawer.deviceId);
    if (!dev) {
      closeDrawer();
      return;
    }
    dom.drawerTitle.textContent = state.formDraft.mode === "create"
      ? `登记服务 · ${dev.name}`
      : `编辑服务 · ${state.formDraft.name}`;
    renderServiceForm(dom.drawerBody, {
      device: dev,
      draft: state.formDraft,
      busy: state.formBusy,
      error: state.formError,
      errorStatus: state.formErrorStatus,
      errorDetails: state.formErrorDetails,
      conflictState: state.formConflict,
      onCancel: () => goBackDrawer(),
      onUnlockAuth: () => openAuthDrawer({ message: "管理令牌已失效，重新验证后可保留当前服务草稿。", preserveCurrentDraft: true }),
      onRefreshConflict: async () => {
        try {
          const detail = await fetchDeviceDetail(dev.id);
          state.formConflict = { latestDevice: detail.device };
          renderDrawer();
        } catch (e) {
          state.formError = e?.message || "读取最新版本失败";
          renderDrawer();
        }
      },
      onApplyConflictRevision: async (latest) => {
        state.formBusy = true;
        state.formConflict = null;
        state.formError = null;
        state.formErrorStatus = 0;
        renderDrawer();
        let fresh = latest;
        try {
          const detail = await fetchDeviceDetail(dev.id);
          if (detail?.device) fresh = detail.device;
        } catch {
          // Fall back to latest snapshot already rendered in conflict panel
        }
        state.formDraft.revision = fresh.revision;
        state.formBusy = false;
        await submitServiceForm(fresh);
      },
      onSubmit: () => submitServiceForm(null),
    });
    dom.drawerBody.scrollTop = prevScroll;
    return;
  }

  if (state.drawer.type === "report-import" && state.formDraft) {
    const dev = findDevice(state.drawer.deviceId);
    if (!dev) {
      closeDrawer();
      return;
    }
    dom.drawerTitle.textContent = `导入主机报告 · ${dev.name}`;
    renderReportImportForm(dom.drawerBody, {
      device: dev,
      draft: state.formDraft,
      busy: state.formBusy,
      error: state.formError,
      errorStatus: state.formErrorStatus,
      errorDetails: state.formErrorDetails,
      resultBanner: state.formResultBanner,
      conflictState: state.formConflict,
      onClearResult: () => { state.formResultBanner = null; },
      onRerender: () => renderDrawer(),
      onCancel: () => goBackDrawer(),
      onUnlockAuth: () => openAuthDrawer({ message: "管理令牌已失效，重新验证后可保留报告草稿。", preserveCurrentDraft: true }),
      onRefreshConflict: async () => {
        try {
          const detail = await fetchDeviceDetail(dev.id);
          state.formConflict = { latestDevice: detail.device };
          renderDrawer();
        } catch (e) {
          state.formError = e?.message || "读取最新版本失败";
          renderDrawer();
        }
      },
      onApplyConflictRevision: async (latest) => {
        let fresh = latest;
        try {
          const detail = await fetchDeviceDetail(dev.id);
          if (detail?.device) fresh = detail.device;
        } catch {
          // Fall back to snapshot
        }
        state.formDraft.revision = fresh.revision;
        state.formConflict = null;
        state.formError = null;
        state.formErrorStatus = 0;
        renderDrawer();
      },
      onSubmit: (envelope) => submitReportImport(envelope),
    });
    dom.drawerBody.scrollTop = prevScroll;
    return;
  }

  if (state.drawer.type === "classification-rules") {
    dom.drawerTitle.textContent = "IP 主机位与组网分类规则";
    const cls = state.classificationState || { rules: [], onlyUnclassified: true, loading: false, dirty: false, error: null };
    renderClassificationDrawer(dom.drawerBody, {
      rules: cls.rules,
      onlyUnclassified: cls.onlyUnclassified,
      canWrite: canWriteInventory(),
      loading: cls.loading,
      busy: state.formBusy,
      dirty: cls.dirty,
      error: state.formError || cls.error,
      resultBanner: state.formResultBanner,
      onRerender: () => renderDrawer(),
      onToggleOnlyUnclassified: (val) => {
        if (state.classificationState) state.classificationState.onlyUnclassified = Boolean(val);
        renderDrawer();
      },
      onMutateRules: (nextRules, { silent = false } = {}) => {
        if (!state.classificationState) return;
        state.classificationState.rules = nextRules;
        state.classificationState.dirty = true;
        if (!silent) renderDrawer();
      },
      onSave: async (rulesToSave) => {
        if (!canWriteInventory() || state.formBusy) return;
        state.formBusy = true;
        state.formError = null;
        state.formResultBanner = null;
        renderDrawer();
        try {
          const res = await saveClassificationRules(rulesToSave);
          state.classificationState = {
            ...state.classificationState,
            rules: Array.isArray(res?.rules) ? res.rules : rulesToSave,
            dirty: false,
            error: null,
          };
          state.formBusy = false;
          state.formResultBanner = { tone: "ok", text: `已保存 ${state.classificationState.rules.length} 条分类规则。` };
          showToast(`已保存 ${state.classificationState.rules.length} 条分类规则`, { tone: "ok", timeoutMs: 4000 });
        } catch (err) {
          state.formBusy = false;
          state.formError = err?.message || "保存规则失败";
        }
        renderDrawer();
      },
      onApply: async ({ onlyUnclassified, rules: currentRules, dirty }) => {
        if (!canWriteInventory() || state.formBusy) return;
        state.formBusy = true;
        state.formError = null;
        state.formResultBanner = null;
        renderDrawer();
        try {
          if (dirty) {
            const saved = await saveClassificationRules(currentRules);
            if (state.classificationState) {
              state.classificationState.rules = Array.isArray(saved?.rules) ? saved.rules : currentRules;
              state.classificationState.dirty = false;
            }
          }
          const res = await applyClassificationRules({ onlyUnclassified });
          const count = res?.updatedCount ?? 0;
          state.formBusy = false;
          const msg = count > 0
            ? `已按规则分类 ${count} 台设备`
            : "没有需要更新的设备（已全部匹配当前规则或无匹配项）";
          state.formResultBanner = { tone: count > 0 ? "ok" : "warn", text: msg };
          showToast(msg, { tone: count > 0 ? "ok" : "warn", timeoutMs: 5000 });
          await loadData({ silent: true, preserveCamera: true });
        } catch (err) {
          state.formBusy = false;
          state.formError = err?.message || "应用分类规则失败";
        }
        renderDrawer();
      },
      onClose: () => goBackDrawer(),
    });
    dom.drawerBody.scrollTop = prevScroll;
    return;
  }

  if (state.drawer.type === "discovery") {
    dom.drawerTitle.textContent = "第一层发现与待确认";
    const cache = state.discoveryCache || { status: state.overview?.discoverySummary || null, pending: [], error: null };
    renderDiscoveryDrawer(dom.drawerBody, {
      status: cache.status,
      pending: cache.pending || [],
      devices: state.overview?.devices || [],
      canWrite: canWriteInventory(),
      busy: state.formBusy,
      error: state.formError || cache.error,
      resultBanner: state.formResultBanner,
      draft: state.discoveryDraft,
      onRerender: () => renderDrawer(),
      onOpenDevice: (devId) => openDeviceDrawer(devId, { pushHistory: true }),
      onSyncNow: async () => {
        state.formBusy = true;
        state.formError = null;
        state.formResultBanner = null;
        renderDrawer();
        try {
          const res = await syncDiscoveryNow();
          state.formBusy = false;
          const errs = Array.isArray(res?.errors) ? res.errors : [];
          state.formResultBanner = errs.length > 0
            ? { tone: "warn", text: `同步完成（有警告/错误）：${errs.join("；")}` }
            : { tone: "ok", text: `同步完成，处理 ${(res?.results || []).length} 个快照文件。` };
          await loadData({ silent: true, preserveCamera: true });
          await refreshDiscoveryCache();
        } catch (err) {
          state.formBusy = false;
          state.formError = err?.message || "同步失败";
          renderDrawer();
        }
      },
      onSaveSource: async () => {
        const d = state.discoveryDraft;
        if (!d || !String(d.source || "").trim()) return;
        const srcId = String(d.source).trim();
        const ifaces = String(d.allowedInterfacesText || "")
          .split(/[,，\s]+/)
          .map((x) => x.trim())
          .filter(Boolean);
        state.formBusy = true;
        state.formError = null;
        state.formResultBanner = null;
        renderDrawer();
        try {
          await configureDiscoverySource(srcId, {
            sourceKind: d.sourceKind || "host_neighbor",
            enabled: true,
            allowedInterfaces: ifaces,
            ttlSeconds: Number(d.ttlSeconds) || 900,
            visibilityScope: String(d.visibilityScope || "").trim() || null,
            completeness: "partial",
          });
          state.formBusy = false;
          state.formResultBanner = { tone: "ok", text: `已授权采集源「${srcId}」` };
          d.source = "";
          d.allowedInterfacesText = "";
          d.visibilityScope = "";
          await loadData({ silent: true, preserveCamera: true });
          await refreshDiscoveryCache();
        } catch (err) {
          state.formBusy = false;
          state.formError = err?.message || "保存采集源失败";
          renderDrawer();
        }
      },
      onDeleteSource: async (srcId) => {
        if (!window.confirm(`确定撤销采集源「${srcId}」的授权吗？已有设备记录会保留。`)) return;
        state.formBusy = true;
        state.formError = null;
        renderDrawer();
        try {
          await deleteDiscoverySource(srcId);
          state.formBusy = false;
          state.formResultBanner = { tone: "ok", text: `已撤销采集源「${srcId}」` };
          await loadData({ silent: true, preserveCamera: true });
          await refreshDiscoveryCache();
        } catch (err) {
          state.formBusy = false;
          state.formError = err?.message || "撤销失败";
          renderDrawer();
        }
      },
      onResolvePending: async (pendingId, payload) => {
        state.formBusy = true;
        state.formError = null;
        state.formResultBanner = null;
        renderDrawer();
        try {
          const res = await resolveDiscoveryPending(pendingId, payload);
          state.formBusy = false;
          state.formResultBanner = {
            tone: "ok",
            text: payload.action === "dismiss"
              ? "已忽略该待确认记录。"
              : payload.action === "link"
                ? `已关联至「${res?.device?.name || payload.targetDeviceId}」（保留原系统与服务）。`
                : `已创建独立设备「${res?.device?.name || "新设备"}」。`,
          };
          await loadData({ silent: true, preserveCamera: true });
          await refreshDiscoveryCache();
        } catch (err) {
          state.formBusy = false;
          state.formError = err?.message || "处理待确认项失败";
          renderDrawer();
        }
      },
    });
    return;
  }

  if (!state.overview) return;
  const dev = findDevice(state.drawer.deviceId);
  if (!dev) {
    closeDrawer();
    return;
  }

  if (state.drawer.type === "link-device") {
    const dev = findDevice(state.drawer.deviceId);
    if (!dev) {
      closeDrawer();
      return;
    }
    dom.drawerTitle.textContent = `关联已有设备 · ${dev.name}`;
    const targets = (state.overview?.devices || []).filter((d) => d.id !== dev.id);
    renderLinkDeviceForm(dom.drawerBody, {
      sourceDevice: dev,
      targetDevices: targets,
      busy: state.formBusy,
      error: state.formError,
      onCancel: () => goBackDrawer(),
      onSubmit: async (targetDeviceId) => {
        state.formBusy = true;
        state.formError = null;
        renderDrawer();
        try {
          const target = findDevice(targetDeviceId);
          const res = await linkDiscoveredDevice(dev.id, {
            revision: dev.revision,
            targetDeviceId,
            targetRevision: target?.revision,
          });
          state.formBusy = false;
          state.spatialSelectedDeviceId = res?.device?.id || targetDeviceId;
          await loadData({ silent: true, preserveCamera: true });
          state.drawer = { type: "device", deviceId: res?.device?.id || targetDeviceId };
          state.drawerHistory = [];
          renderDrawer();
        } catch (err) {
          state.formBusy = false;
          state.formError = err?.message || "关联失败";
          renderDrawer();
        }
      },
    });
    return;
  }

  if (state.drawer.type === "device") {
    dom.drawerTitle.textContent = resolveDeviceDisplayName(dev);
    const repCache = state.detailReportsCache?.deviceId === dev.id ? state.detailReportsCache : null;
    const tokCache = state.detailTokensCache?.deviceId === dev.id ? state.detailTokensCache : null;
    const pendingConflicts = Array.isArray(state.discoveryCache?.pending)
      ? state.discoveryCache.pending.filter((p) => Array.isArray(p.conflictDeviceIds) && p.conflictDeviceIds.includes(dev.id))
      : [];
    renderDeviceDetail(dom.drawerBody, {
      device: dev,
      overview: state.overview,
      serviceFilter: state.serviceFilter,
      canWrite: canWriteInventory(),
      canImport: canImportReports(),
      sshEnabled: canUseSshCollect(),
      isLive: state.overview.mode === "live",
      resolveZoneLabel: getDemoZoneLabelMap() ? resolveDemoZoneLabel : null,
      reports: repCache?.reports ?? null,
      reportsLoading: Boolean(repCache?.loading),
      reportsError: repCache?.error ?? null,
      deviceTokens: tokCache?.tokens ?? null,
      deviceTokensLoading: Boolean(tokCache?.loading),
      deviceTokensError: tokCache?.error ?? null,
      deviceTokenBusy: Boolean(tokCache?.busy),
      newlyIssuedToken: tokCache?.newToken ?? null,
      pendingConflicts,
      onServiceFilterChange: (val) => {
        state.serviceFilter = val;
        renderDrawer();
      },
      onOpenService: (devId, svcId) => openServiceDrawer(devId, svcId, { pushHistory: true }),
      onTracePath: (pathId) => jumpToSpatial({ pathId }),
      onOpenDevice: (devId) => openDeviceDrawer(devId, { pushHistory: true }),
      onOpenTopology: (devId) => jumpToSpatial({ deviceId: devId }),
      onInspectModel: (devId, triggerEl) => openProductViewer(devId, triggerEl),
      onEditDevice: (devId) => openEditDeviceDrawer(devId),
      onConfirmDevice: (devId) => handleConfirmDiscoveredDevice(devId),
      onLinkDevice: (devId) => openLinkDeviceDrawer(devId),
      onMergeDevice: (targetId, sourceId) => handleMergeDevice(targetId, sourceId),
      onBindMac: (devId, mac, pendingId) => handleBindMac(devId, mac, pendingId),
      onImportReport: (devId) => openReportImportDrawer(devId),
      onDeleteDevice: (devId) => handleDeleteDevice(devId),
      onAddService: (devId) => openServiceFormDrawer(devId, null),
      onEditService: (devId, svcId) => openServiceFormDrawer(devId, svcId),
      onDeleteService: (devId, svcId) => handleDeleteService(devId, svcId),
      onCreateDeviceToken: (devId, label) => handleCreateDeviceToken(devId, label),
      onRevokeDeviceToken: (devId, tokenId) => handleRevokeDeviceToken(devId, tokenId),
      onDismissNewToken: (devId) => {
        if (state.detailTokensCache?.deviceId === devId) {
          state.detailTokensCache = { ...state.detailTokensCache, newToken: null };
          renderDrawer();
        }
      },
      onQuickRoomChange: (devId, room, zone, selectEl) => handleQuickRoomChange(devId, room, zone, selectEl),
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
      canWrite: canWriteInventory(),
      onToggleExpandPath: (pathId) => {
        state.expandedPathId = state.expandedPathId === pathId ? null : pathId;
        renderDrawer();
      },
      onTracePath: (pathId) => jumpToSpatial({ pathId }),
      onOpenDevice: (devId) => openDeviceDrawer(devId, { pushHistory: true }),
      onEditService: (devId, svcId) => openServiceFormDrawer(devId, svcId),
      onDeleteService: (devId, svcId) => handleDeleteService(devId, svcId),
    });
  }
  dom.drawerBody.scrollTop = prevScroll;
}

async function submitDeviceForm() {
  const draft = state.formDraft;
  if (!draft || state.formBusy) return;
  const isCreate = draft.mode === "create";
  const { payload, noChanges } = buildDevicePayloadFromDraft(draft, { isCreate });
  if (isCreate && !payload.name) {
    state.formError = "请填写设备名称。";
    state.formErrorStatus = 422;
    renderDrawer();
    return;
  }
  if (!isCreate && "name" in payload && !payload.name) {
    state.formError = "设备名称不能为空。";
    state.formErrorStatus = 422;
    renderDrawer();
    return;
  }
  if (!isCreate && noChanges) {
    state.formError = "未检测到任何字段修改，已保持原记录不变。";
    state.formErrorStatus = 0;
    renderDrawer();
    return;
  }

  state.formBusy = true;
  state.formError = null;
  state.formErrorStatus = 0;
  state.formErrorDetails = null;
  renderDrawer();

  const hadZeroDevices = (state.overview?.devices?.length || 0) === 0;
  try {
    const res = isCreate
      ? await createDevice(payload)
      : await updateDevice(draft.deviceId, payload);
    const saved = res?.device;
    await loadData({ silent: true, preserveCamera: !hadZeroDevices });
    if (saved) {
      state.spatialSelectedDeviceId = saved.id;
      state.spatialSelectedPathId = null;
      if (spatialCtrl) {
        spatialCtrl.setSelection({ deviceId: saved.id, pathId: null, highlightedIds: [saved.id] });
        if (hadZeroDevices) spatialCtrl.resetCamera();
      }
      renderSpatialQuickCard();
      state.formDraft = null;
      clearFormFeedback();
      state.drawer = { type: "device", deviceId: saved.id };
      state.drawerHistory = [];
      if (state.overview?.mode === "live") loadLiveDeviceReports(saved.id, { force: true });
      renderDrawer();
    } else {
      closeDrawer();
    }
  } catch (err) {
    state.formBusy = false;
    state.formError = err?.message || "保存失败";
    state.formErrorStatus = err?.status || 0;
    state.formErrorDetails = err?.details || null;
    if (err?.status === 409 && !isCreate && draft.deviceId) {
      try {
        const detail = await fetchDeviceDetail(draft.deviceId);
        if (detail?.device) {
          state.formConflict = { latestDevice: detail.device };
        }
      } catch {
        // User can still click refresh conflict button manually
      }
    }
    renderDrawer();
  }
}

async function submitServiceForm(latestDeviceOverride = null) {
  const draft = state.formDraft;
  if (!draft || state.formBusy) return;
  const dev = latestDeviceOverride || findDevice(draft.deviceId);
  if (!dev) return;
  const name = String(draft.name || "").trim();
  if (!name) {
    state.formError = "请填写服务名称。";
    state.formErrorStatus = 422;
    renderDrawer();
    return;
  }

  state.formBusy = true;
  state.formError = null;
  state.formErrorStatus = 0;
  state.formErrorDetails = null;
  renderDrawer();

  const entry = {
    name,
    type: draft.type || "应用",
    environment: draft.environment || "宿主",
    endpoint: String(draft.endpoint || "").trim() || null,
    version: String(draft.version || "").trim() || null,
    state: draft.state || "unknown",
    source: String(draft.source || "手动登记").trim() || "手动登记",
    pinned: Boolean(draft.pinned),
    confirmation: "manual",
  };
  if (draft.mode === "edit" && draft.serviceId) {
    entry.id = draft.serviceId;
  }

  // Preserve exact id, at, source, confirmation, checks on all untouched sibling services!
  const baseList = (dev.services || []).map((s) => ({
    id: s.id,
    name: s.name,
    type: s.type,
    version: s.version,
    environment: s.environment,
    endpoint: s.endpoint,
    source: s.source,
    at: s.at,
    pinned: Boolean(s.pinned),
    // Preserve raw pre-projection state & expectation so editing another service never corrupts report-owned sibling services!
    state: s.lastState || s.state,
    expectedState: s.expectedState || null,
    confirmation: s.confirmation || "unknown",
    checks: Array.isArray(s.checks) ? s.checks : [],
  }));
  const nextServices = draft.mode === "edit"
    ? baseList.map((s) => (s.id === draft.serviceId ? { ...s, ...entry } : s))
    : [...baseList, entry];

  try {
    await updateDevice(dev.id, {
      revision: draft.revision,
      services: nextServices,
    });
    await loadData({ silent: true, preserveCamera: true });
    state.formDraft = null;
    clearFormFeedback();
    state.drawer = { type: "device", deviceId: dev.id };
    state.drawerHistory = [];
    if (state.overview?.mode === "live") loadLiveDeviceReports(dev.id, { force: true });
    renderDrawer();
  } catch (err) {
    state.formBusy = false;
    state.formError = err?.message || "保存服务失败";
    state.formErrorStatus = err?.status || 0;
    state.formErrorDetails = err?.details || null;
    renderDrawer();
  }
}

async function submitReportImport(envelope) {
  const draft = state.formDraft;
  if (!draft || state.formBusy) return;
  const dev = findDevice(draft.deviceId);
  if (!dev) return;

  state.formBusy = true;
  state.formError = null;
  state.formErrorStatus = 0;
  state.formErrorDetails = null;
  state.formResultBanner = null;
  renderDrawer();

  try {
    const res = await importDeviceReport(dev.id, envelope);
    const status = res?.status || "applied";
    const statusLabels = {
      applied: { tone: "ok", text: "报告已应用，已更新设备系统与服务证据。" },
      duplicate: { tone: "warn", text: "检测到完全相同的重复报告，未重复写入（revision 未变化）。" },
      stale_ignored: { tone: "warn", text: "报告观测时间早于现有记录，已保留审计记录但未覆盖新快照。" },
      conflict: { tone: "warn", text: "报告存在证据冲突，已保留双方来源与时间供核实。" },
    };
    state.formBusy = false;
    state.formResultBanner = statusLabels[status] || { tone: "ok", text: `导入完成（${status}）` };
    if (res?.device?.revision) {
      draft.revision = res.device.revision;
    }
    await loadData({ silent: true, preserveCamera: true });
    loadLiveDeviceReports(dev.id, { force: true });
    renderDrawer();
  } catch (err) {
    state.formBusy = false;
    state.formError = err?.message || "导入报告失败";
    state.formErrorStatus = err?.status || 0;
    state.formErrorDetails = err?.details || null;
    renderDrawer();
  }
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

  // Unified 2D monochrome geometric Flow icon inventory
  const flowUiSummary = getFlowUiCatalogSummary();
  const statusLabels = {
    ready: { text: "已启用", cls: "is-ok" },
    missing: { text: "回退中", cls: "" },
    error: { text: "回退中", cls: "is-err" },
  };
  const fGrid = el("div", { class: "flow-ui-catalog-grid" });
  for (const item of flowUiSummary.items) {
    const st = statusLabels[item.status] || statusLabels.missing;
    const thumb = item.src
      ? el("div", { class: "flow-ui-catalog-thumb" }, [
          item.mask
            ? el("span", {
                class: `flow-ui-mask-mark flow-ui-mask-${item.key} flow-ui-icon-section`,
                "aria-hidden": "true",
              })
            : el("img", { src: item.src, alt: "", "aria-hidden": "true", loading: "lazy" }),
        ])
      : el("div", { class: "flow-ui-catalog-thumb is-missing", text: "—" });
    fGrid.append(
      el("div", { class: "flow-ui-catalog-item" }, [
        thumb,
        el("div", { class: "flow-ui-catalog-info" }, [
          el("div", { class: "mono flow-ui-catalog-key", text: item.key }),
          el("div", { class: "flow-ui-catalog-sub", text: `${getFlowUiCategoryLabel(item.category)} · ${item.label}` }),
          el("div", { class: "event-links" }, [
            el("span", { class: `badge ${st.cls}`, text: st.text }),
          ]),
        ]),
      ]),
    );
  }
  dom.assetsBody.append(
    el("section", { class: "drawer-section" }, [
      el("h3", { class: "drawer-section-title", text: `项目图标集（${flowUiSummary.total} 项）` }),
      el("div", {
        class: "meta-row",
        text: flowUiSummary.note || "项目标识（头标与 favicon）采用全彩 RJ45 接口原图，其余 43 项单色几何符号通过 CSS mask 按深浅主题着色。",
      }),
      el("div", { class: "flow-ui-status-summary" }, [
        el("span", { class: "badge is-ok", text: `已启用 ${flowUiSummary.readyCount} / ${flowUiSummary.total}` }),
        flowUiSummary.missingCount > 0
          ? el("span", { class: "badge", text: `回退中 ${flowUiSummary.missingCount}` })
          : null,
      ]),
      fGrid,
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

function renderEmptyOverlay() {
  const hasDevices = Boolean(state.overview && state.overview.devices.length > 0);
  if (hasDevices) {
    dom.spatialEmptyOverlay.hidden = true;
    return;
  }
  dom.spatialEmptyOverlay.hidden = false;
  clear(dom.spatialEmptyActions);

  if (state.authRequired) {
    dom.spatialEmptyTitle.textContent = "已锁定 · 需要管理令牌";
    dom.spatialEmptyDesc.textContent = "首次验证后将在当前浏览器保持 30 天登录（HttpOnly Cookie），刷新无需重复输入；点击「退出管理」可随时注销。";
    dom.spatialEmptyActions.append(
      el("button", {
        type: "button",
        class: "btn-primary",
        text: "输入管理令牌并解锁",
        onClick: () => openAuthDrawer(),
      }),
    );
    return;
  }

  if (state.loading && !state.overview && !state.fetchError) {
    dom.spatialEmptyTitle.textContent = "正在加载空间数据…";
    dom.spatialEmptyDesc.textContent = "正在连接本机接口读取设备清单与最新观测状态。";
    return;
  }

  if (state.fetchError && !state.overview) {
    dom.spatialEmptyTitle.textContent = "无法连接数据接口";
    dom.spatialEmptyDesc.textContent = `${state.fetchError}。请确认本地服务正常运行后重试。`;
    dom.spatialEmptyActions.append(
      el("button", {
        type: "button",
        class: "btn-primary",
        text: "重新连接",
        onClick: () => loadData({ silent: false }),
      }),
    );
    return;
  }

  if (state.overview?.mode === "live" && canWriteInventory()) {
    dom.spatialEmptyTitle.textContent = "空间为空 · 从零登记第一台设备";
    dom.spatialEmptyDesc.textContent = "登记后设备将立即显示在三维空间中，可继续配置房间、接入关系、服务或导入主机报告。";
    dom.spatialEmptyActions.append(
      el("button", {
        type: "button",
        class: "btn-primary",
        text: "+ 新建第一台设备",
        onClick: () => openCreateDeviceDrawer(),
      }),
    );
    return;
  }

  if (state.overview?.mode === "live") {
    dom.spatialEmptyTitle.textContent = "未接入真实数据（当前只读）";
    dom.spatialEmptyDesc.textContent = "服务端未配置写入权限。配置 LAN_DATA_DIR 与 LAN_ADMIN_TOKEN 后即可解锁设备登记与采集。";
    return;
  }

  dom.spatialEmptyTitle.textContent = "暂无设备记录";
  dom.spatialEmptyDesc.textContent = "当前服务端未返回任何设备。接入真实清单后将自动排布至对应空间区域。";
}

async function renderAll({ isRefresh = false } = {}) {
  if (state.authRequired && !state.overview) {
    // Ensure locked state never leaks previously loaded devices, labels, list, timeline, or viewer
    const preserveAuthDrawer = state.drawer?.type === "auth";
    if (!preserveAuthDrawer) {
      clearSensitiveState({ keepFormDraft: Boolean(state.authResumeState) });
    } else if (spatialCtrl) {
      spatialCtrl.clearScene();
      clear(dom.spatialQuickCard);
      dom.spatialQuickCard.hidden = true;
      clear(dom.deviceWall);
      clear(dom.eventsTimeline);
    }
    renderHeaderAndMode();
    syncUiChromeVisibility();
    renderEmptyOverlay();
    return;
  }

  syncUiChromeVisibility();
  renderHeaderAndMode();
  renderStatusStrip();
  renderPresenceFilterBar();
  renderAlertBanner();
  renderEmptyOverlay();
  syncHideUnknownBtn();

  if (spatialCtrl && state.overview) {
    spatialCtrl.setHideOfflineUnknown(state.spatialHideOfflineUnknown);
    await spatialCtrl.updateData(state.overview, { isRefresh });
    reconcileSpatialFilters({ autoFocus: false });
    renderSpatialQuickCard();
    renderNetworkOverviewPanel();
    renderCommandPanelView();
  }
  if (state.activeView === "topology") renderTopologyView();
  if (state.activeView === "list") renderListView();
  if (state.activeView === "events") renderEventsView();
  if (state.drawer) renderDrawer({ isRefresh });
}

function bindEvents() {
  for (const tab of dom.navTabs) {
    tab.addEventListener("click", () => switchView(tab.dataset.view));
  }
  for (const btn of dom.spatialEngineBtns || []) {
    btn.addEventListener("click", () => switchSpatialEngine(btn.dataset.spatialEngine));
  }

  if (dom.nrToggleBtn) {
    dom.nrToggleBtn.addEventListener("click", () => toggleNetworkOverviewPanel());
  }
  if (dom.nrToggleMobileBtn) {
    dom.nrToggleMobileBtn.addEventListener("click", () => toggleNetworkOverviewPanel());
  }
  if (dom.nrCloseBtn) {
    dom.nrCloseBtn.addEventListener("click", () => toggleNetworkOverviewPanel(false));
  }
  if (dom.commandPanelToggleBtn) {
    dom.commandPanelToggleBtn.addEventListener("click", () => toggleCommandPanel());
  }
  if (dom.spatialHideUnknownBtn) {
    dom.spatialHideUnknownBtn.addEventListener("click", () => {
      state.spatialHideOfflineUnknown = !state.spatialHideOfflineUnknown;
      syncHideUnknownBtn();
      if (spatialCtrl) {
        spatialCtrl.setHideOfflineUnknown(state.spatialHideOfflineUnknown);
      }
      renderPresenceFilterBar();
    });
  }
  window.addEventListener("resize", () => {
    renderCommandPanelView();
  });
  if (dom.nrClearTraceBtn) {
    dom.nrClearTraceBtn.addEventListener("click", () => clearNetworkPathTrace());
  }

  dom.scenarioSelect.addEventListener("change", () => {
    const val = dom.scenarioSelect.value;
    state.scenario = val;
    state.alertDnsExpanded = false;
    state.spatialSelectedPathId = null;
    state.spatialSelectedDeviceId = null;
    clearNetworkPathTrace({ render: false });
    state.spatialLayer = "key";
    state.spatialPresenceFilter = "all";
    state.spatialRoomFocus = "all";
    state.spatialSearch = "";
    state.spatialSearchHits = [];
    state.spatialSearchIdx = 0;
    if (dom.spatialSearchInput) dom.spatialSearchInput.value = "";
    if (dom.spatialRoomSelect) dom.spatialRoomSelect.value = "all";
    syncSpatialLayerTabs();
    if (spatialCtrl) {
      spatialCtrl.setLayer("key");
      spatialCtrl.setPresenceFilter("all");
      spatialCtrl.setRoomFilter("all");
    }
    loadData({ scenarioOverride: val });
  });

  dom.refreshBtn.addEventListener("click", () => loadData({ silent: false }));
  if (dom.authBtn) {
    dom.authBtn.addEventListener("click", () => {
      if (hasAdminSession() || hasAdminToken() || canWriteInventory()) {
        exitAdminMode();
      } else {
        openAuthDrawer();
      }
    });
  }
  if (dom.spatialAddBtn) {
    dom.spatialAddBtn.addEventListener("click", () => openCreateDeviceDrawer());
  }
  if (dom.spatialAddMobileBtn) {
    dom.spatialAddMobileBtn.addEventListener("click", () => openCreateDeviceDrawer());
  }
  dom.themeBtn.addEventListener("click", toggleTheme);
  dom.assetsBtn.addEventListener("click", openAssetsDrawer);
  dom.assetsCloseBtn.addEventListener("click", closeAssetsDrawer);
  dom.assetsBackdrop.addEventListener("click", closeAssetsDrawer);

  dom.drawerCloseBtn.addEventListener("click", closeDrawer);
  dom.drawerBackdrop.addEventListener("click", closeDrawer);
  dom.drawerBackBtn.addEventListener("click", goBackDrawer);

  for (const btn of dom.spatialPresenceBtns) {
    btn.addEventListener("click", () => {
      state.spatialPresenceFilter = btn.dataset.presenceFilter || "all";
      if (spatialCtrl) spatialCtrl.setPresenceFilter(state.spatialPresenceFilter);
      renderPresenceFilterBar();
      reconcileSpatialFilters({ autoFocus: false });
      renderSpatialQuickCard();
      syncSpatialMoreIndicator();
    });
  }
  if (dom.spatialDiscoveryBtn) {
    dom.spatialDiscoveryBtn.addEventListener("click", () => openDiscoveryDrawer());
  }
  if (dom.spatialClassificationBtn) {
    dom.spatialClassificationBtn.addEventListener("click", () => openClassificationDrawer());
  }
  if (dom.listClassificationBtn) {
    dom.listClassificationBtn.addEventListener("click", () => openClassificationDrawer());
  }
  if (dom.svgZoomIn) {
    dom.svgZoomIn.addEventListener("click", () => spatialCtrl && spatialCtrl.zoomSvg(0.2));
  }
  if (dom.svgZoomOut) {
    dom.svgZoomOut.addEventListener("click", () => spatialCtrl && spatialCtrl.zoomSvg(-0.2));
  }

  dom.spatialLayerTabs.forEach((tab, idx) => {
    tab.addEventListener("click", () => {
      state.spatialLayer = tab.dataset.spatialLayer;
      state.spatialSelectedPathId = null;
      syncSpatialLayerTabs();
      if (spatialCtrl) spatialCtrl.setLayer(state.spatialLayer);
      reconcileSpatialFilters({ autoFocus: false });
      renderSpatialQuickCard();
    });
    tab.addEventListener("keydown", (e) => {
      let nextIdx = -1;
      if (e.key === "ArrowRight") nextIdx = (idx + 1) % dom.spatialLayerTabs.length;
      else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + dom.spatialLayerTabs.length) % dom.spatialLayerTabs.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = dom.spatialLayerTabs.length - 1;
      if (nextIdx >= 0) {
        e.preventDefault();
        const target = dom.spatialLayerTabs[nextIdx];
        target.click();
        target.focus();
      }
    });
  });

  dom.spatialLabelsBtn.addEventListener("click", () => {
    state.spatialShowLabels = !state.spatialShowLabels;
    dom.spatialLabelsBtn.setAttribute("aria-pressed", state.spatialShowLabels ? "true" : "false");
    dom.spatialLabelsBtn.classList.toggle("is-active", state.spatialShowLabels);
    if (spatialCtrl) spatialCtrl.setShowLabels(state.spatialShowLabels);
    updateSpatialLabelStats(state.spatialLabelStats);
  });

  if (dom.spatialMoreBtn && dom.spatialSecondaryPopover) {
    dom.spatialMoreBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = !dom.spatialSecondaryPopover.classList.contains("is-open");
      dom.spatialSecondaryPopover.classList.toggle("is-open", willOpen);
      dom.spatialMoreBtn.setAttribute("aria-expanded", willOpen ? "true" : "false");
      dom.spatialMoreBtn.classList.toggle("is-active", willOpen);
    });
    document.addEventListener("click", (e) => {
      if (!dom.spatialSecondaryPopover.classList.contains("is-open")) return;
      if (dom.spatialSecondaryPopover.contains(e.target) || dom.spatialMoreBtn.contains(e.target)) return;
      closeSpatialSecondaryPopover();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeSpatialSecondaryPopover();
    });
  }

  const doResetCamera = () => {
    state.spatialRoomFocus = "all";
    if (dom.spatialRoomSelect) dom.spatialRoomSelect.value = "all";
    if (spatialCtrl) {
      spatialCtrl.setRoomFilter("all");
      spatialCtrl.resetCamera();
    }
    reconcileSpatialFilters({ autoFocus: false });
    renderSpatialQuickCard();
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

  if (dom.spatialRoomSelect) {
    dom.spatialRoomSelect.addEventListener("change", () => {
      const key = dom.spatialRoomSelect.value || "all";
      state.spatialRoomFocus = key;
      if (spatialCtrl) {
        spatialCtrl.setRoomFilter(key);
        spatialCtrl.focusRoom(key);
      }
      reconcileSpatialFilters({ autoFocus: false });
      renderSpatialQuickCard();
      syncSpatialMoreIndicator();
    });
  }

  dom.spatialSearchInput.addEventListener("input", () => {
    state.spatialSearch = dom.spatialSearchInput.value;
    state.spatialSearchIdx = 0;
    reconcileSpatialFilters({ autoFocus: true });
    renderSpatialQuickCard();
  });
  dom.spatialSearchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && state.spatialSearchHits.length > 1) {
      e.preventDefault();
      stepSpatialSearch(e.shiftKey ? -1 : 1);
    } else if (e.key === "Escape" && state.spatialSearch) {
      e.preventDefault();
      clearSpatialSearch();
    }
  });
  if (dom.spatialSearchPrev) dom.spatialSearchPrev.addEventListener("click", () => stepSpatialSearch(-1));
  if (dom.spatialSearchNext) dom.spatialSearchNext.addEventListener("click", () => stepSpatialSearch(1));
  if (dom.spatialSearchClear) {
    dom.spatialSearchClear.addEventListener("click", () => {
      clearSpatialSearch();
      dom.spatialSearchInput.focus();
    });
  }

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
    state.inventoryChip = "all";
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
      else if (state.spatialSelectedNetworkPath) clearNetworkPathTrace();
      else if (state.nrPanelOpen) toggleNetworkOverviewPanel(false);
      else if (state.spatialSelectedDeviceId || state.spatialSelectedPathId) {
        const prevDevId = state.spatialSelectedDeviceId;
        const wasInQuickCard = Boolean(dom.spatialQuickCard && dom.spatialQuickCard.contains(document.activeElement));
        jumpToSpatial({});
        focusDeviceLabelIfFromQuickCard(prevDevId, wasInQuickCard);
      }
      return;
    }
    if (!typing && e.key === "/") {
      if (state.authRequired && !state.overview) return;
      e.preventDefault();
      if (state.activeView === "spatial" && dom.spatialToolbar && !dom.spatialToolbar.hidden) dom.spatialSearchInput.focus();
      else if (state.activeView === "list") dom.searchInput.focus();
    } else if (!typing && (e.key === "r" || e.key === "R") && !e.metaKey && !e.ctrlKey) {
      e.preventDefault();
      loadData({ silent: false });
    }
  });
}

function start() {
  installFlowUiIconResolver();
  initTheme();
  initSpatial();
  syncUiChromeVisibility();
  bindEvents();
  window.addEventListener("beforeunload", () => disconnectSse());
  window.addEventListener("pagehide", () => {
    disconnectSse();
    clearAdminToken();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !state.authRequired && state.overview?.mode === "live") {
      syncSseConnection();
      if (state.sseState !== "open") {
        loadData({ silent: true, preserveCamera: true });
      }
    }
  });
  loadData({ silent: false });
  window.setInterval(() => {
    if (!document.hidden && !state.authRequired && state.sseState !== "open") {
      loadData({ silent: true });
    }
  }, POLL_INTERVAL_MS);
}

start();
