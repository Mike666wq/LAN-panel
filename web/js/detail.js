import { el, clear } from "./dom.js";
import { classifyDeviceOsEligibility } from "./linux-ssh.js";
import { getLocalOsIcon } from "./assets.js";
import { buildPhotoBox } from "./wall.js";
import { getModelPngPath } from "./models.js";
import { resolveServiceFlowUiKey, createFlowUiIconEl } from "./flow-ui-icons.js";
import {
  deviceStateInfo,
  inventoryInfo,
  osConfidenceInfo,
  discoveryPresenceMeta,
  DISCOVERY_SOURCE_KIND_LABELS,
  serviceStateInfo,
  checkStateInfo,
  evidenceInfo,
  classifyServiceHealth,
  formatOsDisplayName,
  formatCompactTime,
  formatDateTime,
  formatLatency,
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

function renderDetailOsLine(device, { showPendingDetail = true } = {}) {
  const os = device.os || {};
  const conf = os.confidence || "unknown";
  const row = el("div", { class: "os-row" });
  const iconMeta = getLocalOsIcon(os.id, conf);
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
  } else if (conf === "pending") {
    const label = showPendingDetail && os.candidate
      ? `系统待确认（候选：${os.candidate}）`
      : "系统待确认";
    row.append(el("span", { class: "os-text is-pending", text: label }));
  } else {
    row.append(el("span", { class: "os-text is-unknown", text: "系统未知" }));
  }
  return row;
}

// Lightweight per-device UI state (non-sensitive only: service search query & open fold keys).
const _deviceServiceSearch = new Map();
const _deviceOpenFolds = new Map();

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
  onServiceFilterChange,
  onOpenService,
  onTracePath,
  onOpenDevice,
  onOpenTopology,
  onInspectModel,
  onEditDevice,
  onConfirmDevice,
  onLinkDevice,
  onImportReport,
  onDeleteDevice,
  onAddService,
  onEditService,
  onDeleteService,
}) {
  clear(body);

  const st = device.discovery?.tracked
    ? discoveryPresenceMeta(device, false)
    : deviceStateInfo(device.state);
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

  // 1. Compact, readable top-to-bottom Device Header
  const modelPng = getModelPngPath(device);
  const heroMedia = modelPng
    ? el("div", { class: "dd-hero-media" }, [
        el("img", {
          src: modelPng,
          alt: `${device.name} 3D 模型渲染图`,
          loading: "eager",
        }),
      ])
    : buildPhotoBox(device, "lg", "dd-hero-media");

  const selfLive = device.selfLiveness || null;
  const selfLiveAbnormal = Boolean(
    selfLive &&
      !selfLive.applied &&
      ["stale", "invalid", "mismatch", "time_anomaly", "address_conflict", "address_not_registered"].includes(selfLive.status),
  );
  const statusBadges = [
    el("span", { class: `badge ${toneBadgeClass(st.tone)}`, text: st.label }),
    selfLive?.applied
      ? el("span", { class: "badge is-ok", text: "本机心跳" })
      : selfLiveAbnormal
        ? el("span", { class: "badge is-warn", text: selfLive.status === "stale" ? "本机心跳过期" : "本机心跳异常" })
        : null,
    device.freshness === "stale" || device.stale
      ? el("span", { class: "badge is-warn", text: "观测已过期" })
      : null,
    isPendingTerminal
      ? el("span", { class: "badge is-warn", text: "待确认终端" })
      : null,
    device.group ? el("span", { class: "badge", text: device.group }) : null,
  ];

  const lastSeenStr = disc?.lastSeenAt
    ? formatCompactTime(disc.lastSeenAt)
    : device.seenAt
      ? formatCompactTime(device.seenAt)
      : "未观测";

  body.append(
    el("div", { class: "dd-hero" }, [
      heroMedia,
      el("div", { class: "dd-hero-body" }, [
        el("div", { class: "dd-title-row" }, [
          el("h3", { class: "dd-name", text: device.name }),
          el("div", { class: "event-links" }, statusBadges),
        ]),
        Array.isArray(device.aliases) && device.aliases.length > 0
          ? el("div", { class: "dd-alias", text: `别名：${device.aliases.join("、")}` })
          : null,
        renderDetailOsLine(device, { showPendingDetail: true }),
        el("div", { class: "dd-meta-line" }, [
          el("span", { text: device.model ? `型号：${device.model}` : "型号：未登记" }),
          el("span", {
            text: `位置：${
              typeof resolveZoneLabel === "function" && resolveZoneLabel(device)
                ? [resolveZoneLabel(device), device?.placement?.slot ? `摆位 ${String(device.placement.slot).trim()}` : ""].filter(Boolean).join(" · ")
                : formatPlacement(device, ZONE_LABEL_MAP)
            }`,
          }),
        ]),
        el("div", { class: "dd-ip-line" }, [
          addrs.length > 0
            ? el("span", { class: "dd-ip-pill", text: addrs[0] })
            : el("span", { class: "dd-alias", text: "无 IP 记录" }),
          addrs.length > 1
            ? el("span", { class: "dd-alias", text: `另 ${addrs.length - 1} 个地址` })
            : null,
          el("span", { class: "dd-alias mono", text: `观测：${lastSeenStr}` }),
        ]),
        el("div", { class: "dd-hero-links" }, [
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

  // 2. Unknown pending terminal direct claim / link banner (prevents accidental duplicate registration)
  if (isPendingTerminal && canWrite) {
    body.append(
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

  // 3. Conflicts always stay prominent at the top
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
    body.append(cSec);
  }

  // 4. Compact management action bar (destructive button separated cleanly to the right)
  if (canWrite || canImport) {
    body.append(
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
    body.append(
      el("div", { class: "passive-note", text: "当前为只读模式，如需编辑或采集，请先解锁管理权限。" }),
    );
  }

  // 5. Quick-jump pills for direct section navigation
  const devMap = new Map((overview?.devices || []).map((d) => [d.id, d]));
  const relLinks = (overview?.links || []).filter((l) => l.from === device.id || l.to === device.id);
  const relPaths = (overview?.paths || []).filter(
    (p) => p.from === device.id || (p.hops || []).some((h) => h.deviceId === device.id),
  );
  const relEvents = (overview?.events || []).filter((e) => e.deviceId === device.id);

  const jumpItems = [
    ["dd-sec-services", `服务 (${services.length})`, null],
    ["dd-sec-ssh", sshElig.status === "non_linux" ? "SSH（不适用）" : "Linux 采集", null],
    ["dd-sec-access", "当前接入", null],
    disc?.tracked ? ["dd-sec-discovery", "发现证据", "discovery"] : null,
    ["dd-sec-os", "系统与硬件", "os"],
    ["dd-sec-net", "网络接入", "net"],
    (relLinks.length > 0 || relPaths.length > 0) ? ["dd-sec-links", "接入路径", "links"] : null,
    (isLive || relEvents.length > 0) ? ["dd-sec-history", "历史", "history"] : null,
  ].filter(Boolean);

  body.append(
    el("nav", { class: "dd-jump-nav", "aria-label": "详情分区快捷跳转" },
      jumpItems.map(([id, label, foldKey]) =>
        el("button", {
          type: "button",
          class: "dd-jump-btn",
          text: label,
          onClick: () => scrollToSection(body, id, foldKey, device.id),
        }),
      ),
    ),
  );

  // 6. PRIMARY SECTION: Services list (search + status filter + manual vs Linux host vs docker)
  const svcSection = el("section", { class: "drawer-section", id: "dd-sec-services" });
  const filterKey = serviceFilter || "all";
  const countMap = {
    all: services.length,
    running: services.filter((s) => s.state === "running").length,
    idle: services.filter((s) => s.state === "idle").length,
    completed: services.filter((s) => s.state === "completed").length,
    stopped: services.filter((s) => s.state === "stopped").length,
    anomaly: services.filter((s) => isServiceFailed(s)).length,
    untested: services.filter(isServiceUntested).length,
    stale: services.filter(isServiceStale).length,
    pinned: services.filter((s) => s.pinned).length,
  };

  const svcTitleText = !servicesCollected && services.length === 0
    ? "服务 · 未采集"
    : servicesCollected && services.length === 0
      ? "服务 · 已采集 0 项"
      : `服务清单（${services.length} 项）`;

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
                  text: "重新 SSH 采集 ↓",
                  onClick: () => scrollToSection(body, "dd-sec-ssh"),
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
                ? "可通过下方第二层 Linux SSH 只读采集获取宿主/容器服务，或手工登记服务。"
                : "当前尚未采集该设备服务，不显示虚假可用状态。",
          }),
          el("div", { class: "event-links" }, [
            canJumpSsh
              ? el("button", {
                  type: "button",
                  class: "btn-primary is-sm",
                  text: "前往 SSH 采集 ↓",
                  onClick: () => scrollToSection(body, "dd-sec-ssh"),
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
    const listWrap = el("div", { class: "dd-svc-list" });
    const countNote = el("div", { class: "dd-alias" });
    const searchValInit = _deviceServiceSearch.get(device.id) || "";

    function renderServiceRows(queryText) {
      clear(listWrap);
      const q = String(queryText || "").trim().toLowerCase();
      const filtered = services.filter((s) => {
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
        ? `匹配 ${filtered.length} / ${services.length} 项服务`
        : "";

      if (filtered.length === 0) {
        listWrap.append(
          el("div", { class: "dd-svc-empty" }, [
            el("div", { text: "当前搜索或筛选条件下无匹配服务。" }),
            el("div", { class: "event-links" }, [
              el("button", {
                type: "button",
                class: "link-btn",
                text: "清空搜索与筛选",
                onClick: () => {
                  _deviceServiceSearch.set(device.id, "");
                  searchInput.value = "";
                  if (filterKey !== "all") onServiceFilterChange("all");
                  else renderServiceRows("");
                },
              }),
            ]),
          ]),
        );
        return;
      }

      for (const svc of filtered) {
        const stBadge = getServiceStatusBadgeMeta(svc);
        const originMeta = getServiceOriginMeta(svc);
        const failed = isServiceFailed(svc);
        const stale = isServiceStale(svc);
        const isContainer = svc.environment === "容器";

        const itemCls = [
          "dd-svc-item",
          originMeta.cls,
          failed ? "is-err" : stale ? "is-warn" : "",
        ].filter(Boolean).join(" ");

        const checksRow = el("div", { class: "service-checks-mini" });
        for (const c of svc.checks || []) {
          const cm = checkStateInfo(c.state);
          const lat = typeof c.latencyMs === "number" ? ` ${Math.round(c.latencyMs)}ms` : "";
          checksRow.append(
            el("span", {
              class: `badge ${toneBadgeClass(cm.tone)}`,
              text: `${c.location}：${cm.label}${lat}`,
            }),
          );
        }

        const obsParts = [
          svc.source ? `来源：${svc.source}` : "来源未知",
          svc.at ? formatCompactTime(svc.at) : "时间未知",
        ];

        const itemEl = el("div", { class: itemCls }, [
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
              ]),
              el("div", { class: "dd-svc-side" }, [
                el("span", { class: `badge ${toneBadgeClass(stBadge.tone)}`, text: stBadge.label }),
                el("span", { class: "dd-alias", text: "详情 ›" }),
              ]),
            ],
          ),
          el("div", { class: "dd-svc-footer" }, [
            el("span", { text: obsParts.join(" · ") }),
            canWrite && (onEditService || onDeleteService)
              ? el("span", { class: "event-links" }, [
                  onEditService
                    ? el("button", { type: "button", class: "link-btn", text: "编辑", onClick: () => onEditService(device.id, svc.id) })
                    : null,
                  onDeleteService
                    ? el("button", { type: "button", class: "link-btn is-danger-link", text: "删除", onClick: () => onDeleteService(device.id, svc.id) })
                    : null,
                ])
              : null,
          ]),
        ]);
        listWrap.append(itemEl);
      }
    }

    const searchInput = el("input", {
      type: "search",
      id: searchInputId,
      class: "dd-svc-search",
      placeholder: "搜索服务名、入口、端口或来源…",
      autocomplete: "off",
      value: searchValInit,
      onInput: (e) => {
        _deviceServiceSearch.set(device.id, e.target.value);
        renderServiceRows(e.target.value);
      },
    });

    const filterDefs = [
      ["all", "全部"],
      ["anomaly", "异常"],
      ["running", "运行中"],
      ...(countMap.idle > 0 ? [["idle", "空闲"]] : []),
      ...(countMap.completed > 0 ? [["completed", "已完成"]] : []),
      ["stopped", "已停止"],
      ["untested", "未测访问"],
      ["stale", "上次/过期"],
      ...(countMap.pinned > 0 ? [["pinned", "置顶"]] : []),
    ];

    svcSection.append(
      el("div", { class: "dd-svc-toolbar" }, [
        el("div", { class: "dd-svc-search-row" }, [
          el("label", { class: "sr-only", for: searchInputId, text: "搜索当前设备服务" }),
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
      listWrap,
    );

    renderServiceRows(searchValInit);
  }
  body.append(svcSection);

  // 7. Layer-2 Linux SSH Formal Integration Slot (preserves window.LAN_LAYER2_HOOKS & custom event!)
  const layer2Slot = el("div", {
    class: "layer2-ssh-slot",
    dataset: { deviceId: device.id, layer2Slot: "linux-ssh" },
  });
  const registeredAddons = Array.isArray(window.LAN_LAYER2_HOOKS) ? window.LAN_LAYER2_HOOKS : [];
  const layer2BadgeText = registeredAddons.length === 0
    ? "未接入"
    : sshElig.status === "non_linux"
      ? "非 Linux"
      : !sshEnabled
        ? "默认禁用"
        : device.sshBinding?.status === "needs_reconfirm"
          ? "指纹待重确认"
          : device.sshBinding?.status === "active"
            ? "已绑定"
            : sshElig.status === "unknown"
              ? "待核实系统"
              : "待绑定指纹";
  const layer2Tone = device.sshBinding?.status === "needs_reconfirm"
    ? "is-warn"
    : (sshEnabled && sshElig.status !== "non_linux" && device.sshBinding?.status === "active" ? "is-ok" : "");

  const layer2Sec = el("section", { class: "drawer-section", id: "dd-sec-ssh" }, [
    sshElig.status === "non_linux"
      ? null
      : el("div", { class: "drawer-section-head" }, [
          el("h4", { class: "drawer-section-title dd-sec-title-with-icon" }, [
            createFlowUiIconEl("service-ssh", { sizeClass: "flow-ui-icon-section", allowLegacyFallback: false }),
            el("span", { text: "第二层 · Linux SSH 按需采集" }),
          ]),
          el("span", { class: `badge ${layer2Tone}`, text: layer2BadgeText }),
        ]),
    layer2Slot,
  ]);

  if (registeredAddons.length === 0) {
    layer2Slot.append(
      el("div", {
        class: "passive-note",
        text: "第二层 Linux SSH 模块尚未接入，当前仅展示第一层观测与手工服务。",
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
  body.append(layer2Sec);
  window.dispatchEvent(new CustomEvent("lan:device-detail-rendered", {
    detail: { device, container: layer2Slot, canWrite, isLive, sshEnabled, apiBase: "/api" },
  }));

  // 7.5 Current Access & Role/Proxy Integration Slot (minimal hook for #18 router/proxy relationships)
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
  const accessSection = el("section", { class: "dd-access-wrap", id: "dd-sec-access" }, [
    accessSlot,
    hasQuickAccessFacts
      ? el("div", { class: "dd-meta-line" }, [
          device.connection ? el("span", { text: `接入：${device.connection}` }) : null,
          device.gateway ? el("span", { class: "mono", text: `网关：${device.gateway}` }) : null,
          device.dns ? el("span", { class: "mono", text: `DNS：${device.dns}` }) : null,
        ])
      : null,
  ]);
  body.append(accessSection);
  window.dispatchEvent(new CustomEvent("lan:device-access-rendered", {
    detail: { device, overview, container: accessSlot, canWrite, isLive, onOpenDevice, onTracePath },
  }));

  // 8. Collapsible Secondary Sections (keeps drawer crisp & readable)
  if (selfLive) {
    const slBadgeTone = selfLive.applied ? "is-ok" : selfLiveAbnormal ? "is-warn" : "";
    const slBadgeLabel = selfLive.applied
      ? "有效"
      : selfLive.status === "stale"
        ? "已过期"
        : selfLive.status === "missing"
          ? "缺失"
          : selfLive.status === "manual_state_preserved"
            ? "保留手工"
            : selfLive.status === "managed_state_preserved"
              ? "保留第一层"
              : "未生效";
    body.append(
      buildFoldSection({
        deviceId: device.id,
        foldKey: "self-liveness",
        id: "dd-sec-self-liveness",
        title: "本机在线证据（宿主本地心跳）",
        summaryBadge: el("span", { class: `badge ${slBadgeTone}`, text: slBadgeLabel }),
        summaryRight: displayOrDash(selfLive.source, selfLive.status),
        defaultOpen: selfLiveAbnormal,
        children: [
          el("div", { class: "meta-row", text: displayOrDash(selfLive.message, "无说明") }),
          el("div", { class: "kv-grid" }, [
            kvItem("状态", displayOrDash(selfLive.status, "unknown"), true),
            kvItem("独立来源", displayOrDash(selfLive.source, "未读取"), true),
            kvItem("绑定本机地址", displayOrDash(selfLive.address, "未指定"), true),
            selfLive.interface ? kvItem("绑定接口", selfLive.interface, true) : null,
            kvItem("心跳时间", selfLive.observedAt ? formatDateTime(selfLive.observedAt) : "未知", true),
            kvItem("TTL", selfLive.ttlSeconds ? `${selfLive.ttlSeconds}s` : "未知", true),
            kvItem("与报告/邻居独立", "是（仅读取期投影，不改手工状态与服务清单）"),
          ]),
        ],
      }),
    );
  }

  if (disc?.tracked) {
    const macTexts = (disc.macs || []).map((m) =>
      `${m.mac}${m.randomized ? "（随机）" : ""}${m.interface ? ` @${m.interface}` : ""}`,
    );
    body.append(
      buildFoldSection({
        deviceId: device.id,
        foldKey: "discovery",
        id: "dd-sec-discovery",
        title: "第一层 · 发现证据",
        summaryBadge: disc.missingFromLatest
          ? el("span", { class: "badge", text: "最近未见" })
          : disc.confirmation === "confirmed"
            ? el("span", { class: "badge is-ok", text: "已确认" })
            : null,
        summaryRight: displayOrDash(disc.source, "未知来源"),
        defaultOpen: false,
        children: [
          el("div", { class: "kv-grid" }, [
            kvItem("采集来源", displayOrDash(disc.source, "未知"), true),
            kvItem("来源类型", DISCOVERY_SOURCE_KIND_LABELS[disc.sourceKind] || displayOrDash(disc.sourceKind, "未知")),
            kvItem("采集接口", displayOrDash(disc.interface, "未指定"), true),
            kvItem("证据等级", displayOrDash(disc.evidenceClass, "unknown"), true),
            kvItem("首次发现", disc.firstSeenAt ? formatDateTime(disc.firstSeenAt) : "未知", true),
            kvItem("最近出现", disc.lastSeenAt ? formatDateTime(disc.lastSeenAt) : "未知", true),
            kvItem("最近活跃", disc.lastActiveAt ? formatDateTime(disc.lastActiveAt) : "未知", true),
            kvItem("主机名线索", displayOrDash(disc.observedHostname, "无")),
            kvItem("观测 MAC", macTexts.length > 0 ? macTexts.join("；") : "无（仅来源 ID）", true, true),
            kvItem("来源可见范围", displayOrDash(disc.visibilityScope, "未声明"), false, true),
          ]),
        ],
      }),
    );
  }

  // OS & Hardware Evidence (foldable; auto-open only if OS has conflicts)
  const osChildren = [
    el("div", { class: "kv-grid" }, [
      kvItem("系统名称", displayOrDash(os.name, "未知")),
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
        ? kvItem("硬件标识（参考，不替代型号）", device.hardwareModel || os.hardwareModel, true, true)
        : null,
      kvItem("来源依据", displayOrDash(os.source, "未注明"), false, true),
      kvItem("采集时间", os.at ? formatDateTime(os.at) : "未知", true, true),
      typeof device.revision === "number" ? kvItem("记录版本", `rev ${device.revision}`, true) : null,
    ]),
  ];
  if ((os.confidence === "pending" || os.confidence === "unknown") && os.candidate) {
    osChildren.push(el("div", { class: "meta-row", text: `待确认候选：${os.candidate}` }));
  }
  const hasOsConflicts = Array.isArray(os.conflicts) && os.conflicts.length > 0;
  if (hasOsConflicts) {
    for (const c of os.conflicts) {
      osChildren.push(el("div", { class: "conflict-banner", text: typeof c === "string" ? c : c?.message || JSON.stringify(c) }));
    }
  }
  body.append(
    buildFoldSection({
      deviceId: device.id,
      foldKey: "os",
      id: "dd-sec-os",
      title: "操作系统与硬件证据",
      summaryBadge: el("span", { class: `badge ${toneBadgeClass(osConf.tone)}`, text: osConf.label }),
      summaryRight: (os.name || os.version) ? formatOsDisplayName(os) : "未识别",
      defaultOpen: hasOsConflicts,
      children: osChildren,
    }),
  );

  // Network & Access (foldable)
  const addrChips = addrs.length > 0
    ? el(
        "div",
        { class: "addr-list" },
        addrs.map((addr, idx) =>
          el("span", {
            class: `addr-chip${idx === 0 ? " is-primary" : ""}`,
            text: idx === 0 ? `${addr}（主）` : addr,
          }),
        ),
      )
    : el("span", { class: "kv-val", text: "未登记/未采集" });

  body.append(
    buildFoldSection({
      deviceId: device.id,
      foldKey: "net",
      id: "dd-sec-net",
      title: "网络与接入",
      summaryRight: `${addrs.length} 个地址${device.connection ? ` · ${device.connection}` : ""}`,
      defaultOpen: false,
      children: [
        el("div", { class: "kv-grid" }, [
          el("div", { class: "kv-item is-full" }, [
            el("div", { class: "kv-label", text: "地址清单" }),
            addrChips,
          ]),
          kvItem("接入方式", displayOrDash(device.connection, "未知")),
          kvItem("默认网关", displayOrDash(device.gateway, "未知"), true),
          kvItem("DNS", displayOrDash(device.dns, "未知"), true),
          kvItem("设备 ID", device.id, true),
          device.notes ? kvItem("备注", device.notes, false, true) : null,
        ]),
      ],
    }),
  );

  // Related links & paths (foldable)
  if (relLinks.length > 0 || relPaths.length > 0) {
    const linkChildren = [];
    if (relLinks.length > 0) {
      for (const l of relLinks) {
        const isOut = l.from === device.id;
        const peerId = isOut ? l.to : l.from;
        const peer = devMap.get(peerId);
        const ev = evidenceInfo(l.evidence);
        linkChildren.push(
          el("div", { class: "link-rel-row" }, [
            el("div", { class: "link-rel-main" }, [
              el("div", { class: "event-links" }, [
                el("span", { class: "badge", text: isOut ? "下游 →" : "← 上游" }),
                el("strong", { text: peer ? peer.name : peerId }),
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
    }
    if (relPaths.length > 0) {
      for (const p of relPaths) {
        const stMeta = checkStateInfo(p.state);
        linkChildren.push(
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
    }
    body.append(
      buildFoldSection({
        deviceId: device.id,
        foldKey: "links",
        id: "dd-sec-links",
        title: "接入关系与关联路径",
        summaryRight: `${relLinks.length} 关系 · ${relPaths.length} 路径`,
        defaultOpen: false,
        children: linkChildren,
      }),
    );
  }

  // History: Imported Host Reports + Device Events (foldable)
  if (isLive || relEvents.length > 0) {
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

    const totalHist = (Array.isArray(reports) ? reports.length : 0) + relEvents.length;
    body.append(
      buildFoldSection({
        deviceId: device.id,
        foldKey: "history",
        id: "dd-sec-history",
        title: "报告与变化历史",
        summaryRight: reportsLoading ? "读取中…" : `${totalHist} 条`,
        defaultOpen: false,
        children: historyChildren,
      }),
    );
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
              ? el("span", { class: "badge mono", text: formatLatency(c.latencyMs) })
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
