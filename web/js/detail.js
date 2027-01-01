import { el, clear } from "./dom.js";
import { classifyDeviceOsEligibility } from "./linux-ssh.js";
import { buildPhotoBox, buildOsLine } from "./wall.js";
import { getModelPngPath, resolveModelKey } from "./models.js";
import {
  deviceStateInfo,
  inventoryInfo,
  osConfidenceInfo,
  discoveryPresenceMeta,
  DISCOVERY_SOURCE_KIND_LABELS,
  serviceStateInfo,
  checkStateInfo,
  evidenceInfo,
  formatDateTime,
  formatLatency,
  formatPlacement,
  displayOrDash,
  isServiceFailed,
  isServiceStale,
  findSameQueryDnsComparisons,
  getPathFailureHop,
  TOPO_VIEW_LABELS,
} from "./format.js";
import { ZONE_LABEL_MAP } from "./catalog.js";

function toneBadgeClass(tone) {
  if (tone === "ok") return "is-ok";
  if (tone === "err") return "is-err";
  if (tone === "warn") return "is-warn";
  if (tone === "accent") return "is-accent";
  return "";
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

  const st = deviceStateInfo(device.state);
  const inv = inventoryInfo(device.inventory);
  const os = device.os || {};
  const osConf = osConfidenceInfo(os.confidence);
  const servicesCollected = typeof device.servicesCollected === "boolean"
    ? device.servicesCollected
    : device.inventory === "complete";

  // Prefer self-owned Blender model render PNG; preserve original Commons photo attribution in collapsible note.
  const modelPng = getModelPngPath(device);
  const modelKey = resolveModelKey(device);
  const heroMedia = modelPng
    ? el("div", { class: "drawer-photo-wrap is-model-render" }, [
        el("img", {
          class: "drawer-photo",
          src: modelPng,
          alt: `${device.name} 3D 模型渲染图`,
          loading: "eager",
        }),
      ])
    : buildPhotoBox(device, "lg", "drawer-photo-wrap");

  // Hero
  body.append(
    el("div", { class: "drawer-hero" }, [
      heroMedia,
      el("div", { class: "drawer-hero-info" }, [
        el("h3", { class: "drawer-device-name", text: device.name }),
        Array.isArray(device.aliases) && device.aliases.length > 0
          ? el("div", { class: "meta-row", text: `别名：${device.aliases.join("、")}` })
          : null,
        el("div", { class: "meta-row" }, [
          el("span", { class: `badge ${toneBadgeClass(st.tone)}`, text: st.label }),
          device.freshness === "fresh"
            ? el("span", { class: "badge is-ok", text: "观测新鲜" })
            : device.freshness === "stale" || device.stale
              ? el("span", { class: "badge is-warn", text: "观测已过期" })
              : device.freshness === "unknown" && isLive
                ? el("span", { class: "badge", text: "时间未知" })
                : null,
          el("span", { class: `badge ${toneBadgeClass(inv.tone)}`, text: inv.label }),
          device.group ? el("span", { class: "badge", text: device.group }) : null,
          el("span", { class: "badge mono", text: modelPng ? `模型 ${modelKey}` : `通用示意 ${modelKey}` }),
          typeof device.revision === "number" ? el("span", { class: "badge mono", text: `rev ${device.revision}` }) : null,
        ]),
        buildOsLine(device, { showPendingDetail: true }),
        el("div", { class: "meta-row" }, [
          device.model ? el("span", { text: `型号：${device.model}` }) : el("span", { text: "型号：未登记（通用示意）" }),
          el("span", { text: `位置：${formatPlacement(device, ZONE_LABEL_MAP)}` }),
        ]),
        el("div", { class: "meta-row" }, [
          el("span", { text: `最后观测：${device.seenAt ? formatDateTime(device.seenAt) : "未知"}` }),
          onInspectModel
            ? el("button", {
                type: "button",
                class: "link-btn",
                text: "3D 近看外观",
                onClick: (ev) => onInspectModel(device.id, ev.currentTarget),
              })
            : null,
          el("button", {
            type: "button",
            class: "link-btn",
            text: "在空间中聚焦 →",
            onClick: () => onOpenTopology(device.id),
          }),
        ]),
      ]),
    ]),
  );

  // Management action bar ONLY in live writable mode (zero misleading writes in demo mode!)
  if (canWrite || canImport) {
    body.append(
      el("div", { class: "drawer-action-bar" }, [
        canWrite && onEditDevice
          ? el("button", {
              type: "button",
              class: "btn-primary is-sm",
              text: "编辑设备 / 摆位 / 关系",
              onClick: () => onEditDevice(device.id),
            })
          : null,
        canImport && onImportReport
          ? el("button", {
              type: "button",
              class: "alert-btn",
              text: "导入主机报告",
              onClick: () => onImportReport(device.id),
            })
          : null,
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
      el("div", { class: "passive-note", text: "当前普通模式未启用写入或管理权限，详情为只读。如需登记或导入报告，请先配置服务端数据目录与管理令牌。" }),
    );
  }

  // Layer-1 Discovery Evidence & Confirmation section
  const disc = device.discovery;
  if (disc?.tracked) {
    const pMeta = discoveryPresenceMeta(device, false);
    const macTexts = (disc.macs || []).map((m) =>
      `${m.mac}${m.randomized ? "（随机/本地管理地址）" : ""}${m.interface ? ` @${m.interface}` : ""}`,
    );
    const dSec = el("section", { class: "drawer-section" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: "第一层 · 在线发现证据" }),
        el("div", { class: "event-links" }, [
          el("span", { class: `badge ${toneBadgeClass(pMeta.tone)}`, text: pMeta.label }),
          disc.confirmation === "pending"
            ? el("span", { class: "badge is-warn", text: "待确认终端" })
            : disc.confirmation === "confirmed"
              ? el("span", { class: "badge is-ok", text: "身份已确认" })
              : null,
          disc.missingFromLatest
            ? el("span", { class: "badge", text: "最近快照未见（非离线证据）" })
            : null,
        ]),
      ]),
      el("div", { class: "kv-grid" }, [
        kvItem("采集来源", displayOrDash(disc.source, "未知"), true),
        kvItem("来源类型", DISCOVERY_SOURCE_KIND_LABELS[disc.sourceKind] || displayOrDash(disc.sourceKind, "未知")),
        kvItem("采集接口", displayOrDash(disc.interface, "未指定"), true),
        kvItem("证据等级", displayOrDash(disc.evidenceClass, "unknown"), true),
        kvItem("首次发现", disc.firstSeenAt ? formatDateTime(disc.firstSeenAt) : "未知", true),
        kvItem("最近出现", disc.lastSeenAt ? formatDateTime(disc.lastSeenAt) : "未知", true),
        kvItem("最近活跃", disc.lastActiveAt ? formatDateTime(disc.lastActiveAt) : "未知", true),
        kvItem("主机名线索（不猜型号）", displayOrDash(disc.observedHostname, "无")),
        kvItem("观测 MAC", macTexts.length > 0 ? macTexts.join("；") : "无（仅来源 ID）", true, true),
        kvItem("来源可见范围", displayOrDash(disc.visibilityScope, "未声明"), false, true),
      ]),
    ]);
    if (canWrite && disc.confirmation === "pending") {
      dSec.append(
        el("div", { class: "drawer-action-bar" }, [
          onConfirmDevice
            ? el("button", {
                type: "button",
                class: "btn-primary is-sm",
                text: "确认此终端",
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
      );
    }
    body.append(dSec);
  }

  // Layer-2 SSH Formal Integration Slot (NO fake success; decoupled for parallel web/js/linux-ssh.js)
  const layer2Slot = el("div", {
    class: "layer2-ssh-slot",
    dataset: { deviceId: device.id, layer2Slot: "linux-ssh" },
  });
  const registeredAddons = Array.isArray(window.LAN_LAYER2_HOOKS) ? window.LAN_LAYER2_HOOKS : [];
  const sshElig = classifyDeviceOsEligibility(device);
  const layer2BadgeText = registeredAddons.length === 0
    ? "未配置 / 未接入"
    : sshElig.status === "non_linux"
      ? "非 Linux 无需 SSH"
      : !sshEnabled
        ? "默认未启用"
        : device.sshBinding?.status === "needs_reconfirm"
          ? "指纹待重确认"
          : device.sshBinding?.status === "active"
            ? "已绑定指纹"
            : sshElig.status === "unknown"
              ? "待核实 Linux"
              : "待绑定指纹";
  const layer2Sec = el("section", { class: "drawer-section" }, [
    el("div", { class: "drawer-section-head" }, [
      el("h4", { class: "drawer-section-title", text: "第二层 · Linux SSH 深入采集" }),
      el("span", { class: `badge${device.sshBinding?.status === "needs_reconfirm" ? " is-warn" : (sshEnabled && sshElig.status !== "non_linux" && device.sshBinding?.status === "active" ? " is-ok" : "")}`, text: layer2BadgeText }),
    ]),
    layer2Slot,
  ]);
  if (registeredAddons.length === 0) {
    layer2Slot.append(
      el("div", {
        class: "passive-note",
        text: "第一层发现无需 SSH 即可展示在线状态。若需深入采集该设备的 Linux 系统服务、容器与端口，请在第二层 Linux SSH 模块接入后配置（当前尚未接入，不显示虚假成功状态）。",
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

  // Device conflicts (address_reuse, os_conflict, etc.)
  const devConflicts = Array.isArray(device.conflicts) ? device.conflicts : [];
  if (devConflicts.length > 0) {
    const cSec = el("section", { class: "drawer-section" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: `待核实与冲突（${devConflicts.length} 项）` }),
        el("span", { class: "badge is-warn", text: "未自动合并/覆盖" }),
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

  // OS Identity section
  const osSection = el("section", { class: "drawer-section" }, [
    el("div", { class: "drawer-section-head" }, [
      el("h4", { class: "drawer-section-title", text: "操作系统与硬件证据" }),
      el("div", { class: "event-links" }, [
        el("span", { class: `badge ${toneBadgeClass(osConf.tone)}`, text: `识别状态：${osConf.label}` }),
        os.stale ? el("span", { class: "badge is-warn", text: "已过期（超过 24h）" }) : null,
      ]),
    ]),
    el("div", { class: "kv-grid" }, [
      kvItem("系统名称", displayOrDash(os.name, "未知")),
      kvItem("发行版本", displayOrDash(os.version, "未采集/未知")),
      os.edition ? kvItem("版本分支/Edition", os.edition) : null,
      os.release ? kvItem("Release", os.release) : null,
      kvItem("构建号", displayOrDash(os.build, "未知"), true),
      kvItem("内核版本", displayOrDash(os.kernel, "未知"), true),
      kvItem("操作系统架构", displayOrDash(os.arch, "未知"), true),
      kvItem("CPU 架构", displayOrDash(os.cpuArch, "未知"), true),
      os.processArch ? kvItem("当前进程架构", os.processArch, true) : null,
      os.productType !== null && os.productType !== undefined ? kvItem("产品类型(ProductType)", String(os.productType), true) : null,
      (device.hardwareModel || os.hardwareModel) ? kvItem("硬件标识（参考，不替代型号）", device.hardwareModel || os.hardwareModel, true) : null,
      kvItem("采集依据 / 来源", displayOrDash(os.source, "未注明"), false, true),
      kvItem("采集时间", os.at ? formatDateTime(os.at) : "未知", true, true),
    ]),
  ]);
  if ((os.confidence === "pending" || os.confidence === "unknown") && os.candidate) {
    osSection.append(
      el("div", { class: "meta-row", text: `待确认候选信息（不作首页展示）：${os.candidate}` }),
    );
  }
  if (Array.isArray(os.conflicts) && os.conflicts.length > 0) {
    for (const c of os.conflicts) {
      osSection.append(el("div", { class: "conflict-banner", text: typeof c === "string" ? c : c?.message || JSON.stringify(c) }));
    }
  }
  body.append(osSection);

  // Network section
  const addrChips = (device.addresses || []).length > 0
    ? el(
        "div",
        { class: "addr-list" },
        device.addresses.map((addr, idx) =>
          el("span", {
            class: `addr-chip${idx === 0 ? " is-primary" : ""}`,
            text: idx === 0 ? `${addr}（主）` : addr,
          }),
        ),
      )
    : el("span", { class: "kv-val", text: "未登记/未采集" });

  body.append(
    el("section", { class: "drawer-section" }, [
      el("h4", { class: "drawer-section-title", text: "网络与接入" }),
      el("div", { class: "kv-grid" }, [
        el("div", { class: "kv-item is-full" }, [
          el("div", { class: "kv-label", text: "地址清单" }),
          addrChips,
        ]),
        kvItem("接入方式", displayOrDash(device.connection, "未知")),
        kvItem("默认网关", displayOrDash(device.gateway, "未知"), true),
        kvItem("DNS", displayOrDash(device.dns, "未知"), true),
        kvItem("设备标识", device.id, true),
        device.notes ? kvItem("备注", device.notes, false, true) : null,
      ]),
    ]),
  );

  // Services section (ALL services)
  const services = Array.isArray(device.services) ? device.services : [];
  const svcSection = el("section", { class: "drawer-section" });
  const filterKey = serviceFilter || "all";

  const svcTitleText = !servicesCollected && services.length === 0
    ? "服务清单（未采集）"
    : servicesCollected && services.length === 0
      ? "服务清单（已采集为空 · 0 项）"
      : `全部服务（${services.length} 项）`;

  svcSection.append(
    el("div", { class: "drawer-section-head" }, [
      el("div", { class: "event-links" }, [
        el("h4", { class: "drawer-section-title", text: svcTitleText }),
        canWrite && onAddService
          ? el("button", {
              type: "button",
              class: "alert-btn",
              text: "+ 登记服务",
              onClick: () => onAddService(device.id),
            })
          : null,
      ]),
      services.length > 0
        ? el(
            "div",
            { class: "chip-group" },
            [
              ["all", "全部"],
              ["anomaly", "异常"],
              ["running", "运行中"],
              ["stopped", "已停止"],
              ["pinned", "置顶"],
            ].map(([val, label]) =>
              el("button", {
                type: "button",
                class: `chip${filterKey === val ? " is-active" : ""}`,
                text: label,
                onClick: () => onServiceFilterChange(val),
              }),
            ),
          )
        : null,
    ]),
  );

  if (services.length === 0) {
    const metaParts = [];
    if (servicesCollected) {
      metaParts.push("已确认采集成功，当前清单为空（0 项）。");
      if (device.servicesSource) metaParts.push(`来源：${device.servicesSource}`);
      if (device.servicesCollectedAt) metaParts.push(`时间：${formatDateTime(device.servicesCollectedAt)}`);
    } else {
      metaParts.push("该设备服务尚未采集或无权限读取。");
    }
    svcSection.append(el("div", { class: "meta-row", text: metaParts.join(" · ") }));
  } else {
    const filtered = services.filter((s) => {
      if (filterKey === "anomaly") return isServiceFailed(s) || isServiceStale(s);
      if (filterKey === "running") return s.state === "running";
      if (filterKey === "stopped") return s.state === "stopped";
      if (filterKey === "pinned") return s.pinned;
      return true;
    });

    if (filtered.length === 0) {
      svcSection.append(el("div", { class: "meta-row", text: "当前筛选条件下无匹配服务。" }));
    } else {
      const list = el("div", { class: "service-list" });
      for (const svc of filtered) {
        const stMeta = serviceStateInfo(svc.state);
        const failed = isServiceFailed(svc);
        const stale = isServiceStale(svc);
        const rowCls = ["service-row", failed ? "is-err" : stale ? "is-warn" : ""].filter(Boolean).join(" ");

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

        const rowWrap = el("div", { class: "service-row-wrap" });
        rowWrap.append(
          el(
            "button",
            {
              type: "button",
              class: rowCls,
              onClick: () => onOpenService(device.id, svc.id),
            },
            [
              el("div", { class: "service-row-main" }, [
                el("div", { class: "service-row-title" }, [
                  el("span", { text: svc.name }),
                  svc.pinned ? el("span", { class: "badge is-accent", text: "置顶" }) : null,
                  svc.environment ? el("span", { class: "badge", text: svc.environment }) : null,
                  svc.origin === "report"
                    ? el("span", { class: "badge", text: svc.managedSource ? `报告 · ${svc.managedSource}` : "报告采集" })
                    : svc.origin === "manual"
                      ? el("span", { class: "badge is-accent", text: "手工" })
                      : null,
                  svc.stale ? el("span", { class: "badge is-warn", text: svc.lastState ? `已过期（曾${serviceStateInfo(svc.lastState).label}）` : "已过期" }) : null,
                ]),
                el("div", {
                  class: "service-row-sub",
                  text: [
                    svc.type,
                    svc.version ? `v${svc.version}` : null,
                    svc.endpoint,
                    svc.source ? `来源：${svc.source}` : null,
                    svc.at ? `时间：${formatDateTime(svc.at)}` : null,
                  ].filter(Boolean).join(" · ") || "无入口信息",
                }),
                (svc.checks || []).length > 0 ? checksRow : null,
              ]),
              el("span", { class: `badge ${toneBadgeClass(stMeta.tone)}`, text: stMeta.label }),
            ],
          ),
        );
        if (canWrite && (onEditService || onDeleteService)) {
          rowWrap.append(
            el("div", { class: "service-row-actions" }, [
              onEditService
                ? el("button", { type: "button", class: "link-btn", text: "编辑", onClick: () => onEditService(device.id, svc.id) })
                : null,
              onDeleteService
                ? el("button", { type: "button", class: "link-btn is-danger-link", text: "删除", onClick: () => onDeleteService(device.id, svc.id) })
                : null,
            ]),
          );
        }
        list.append(rowWrap);
      }
      svcSection.append(list);
    }
  }
  body.append(svcSection);

  // Access links (observed / configured / manual)
  const devMap = new Map((overview?.devices || []).map((d) => [d.id, d]));
  const relLinks = (overview?.links || []).filter((l) => l.from === device.id || l.to === device.id);
  if (relLinks.length > 0) {
    const lSec = el("section", { class: "drawer-section" }, [
      el("h4", { class: "drawer-section-title", text: `接入与上下游关系（${relLinks.length} 条）` }),
    ]);
    for (const l of relLinks) {
      const isOut = l.from === device.id;
      const peerId = isOut ? l.to : l.from;
      const peer = devMap.get(peerId);
      const ev = evidenceInfo(l.evidence);
      lSec.append(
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
          peer
            ? el("button", { type: "button", class: "link-btn", text: "查看 →", onClick: () => onOpenDevice(peer.id) })
            : null,
        ]),
      );
    }
    body.append(lSec);
  }

  // Related paths
  const relPaths = (overview?.paths || []).filter(
    (p) => p.from === device.id || (p.hops || []).some((h) => h.deviceId === device.id),
  );
  if (relPaths.length > 0) {
    const pSec = el("section", { class: "drawer-section" }, [
      el("h4", { class: "drawer-section-title", text: `关联路径（${relPaths.length} 条）` }),
    ]);
    for (const p of relPaths) {
      const stMeta = checkStateInfo(p.state);
      pSec.append(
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
    body.append(pSec);
  }

  // Imported host report history (live mode)
  if (isLive) {
    const rSec = el("section", { class: "drawer-section" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: `已导入报告历史${Array.isArray(reports) ? `（${reports.length} 条）` : ""}` }),
        canImport && onImportReport
          ? el("button", { type: "button", class: "link-btn", text: "+ 导入报告", onClick: () => onImportReport(device.id) })
          : null,
      ]),
    ]);
    if (reportsLoading) {
      rSec.append(el("div", { class: "meta-row", text: "正在读取报告历史…" }));
    } else if (reportsError) {
      rSec.append(el("div", { class: "meta-row", text: `读取报告历史失败：${reportsError}` }));
    } else if (!Array.isArray(reports) || reports.length === 0) {
      rSec.append(el("div", { class: "meta-row", text: "暂无已导入的主机报告记录。" }));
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
        const pLabel = provLabelMap[r.provenance] || r.provenance || "未知来源分级";
        const card = el("div", { class: `report-history-item${r.status === "conflict" ? " is-warn" : ""}` }, [
          el("div", { class: "event-links" }, [
            el("span", { class: `badge ${toneBadgeClass(sm.tone)}`, text: sm.label }),
            el("span", { class: `badge ${r.provenance === "manual" ? "is-accent" : r.provenance === "pending" ? "is-warn" : ""}`, text: pLabel }),
            r.confirmationStatus ? el("span", { class: "badge", text: `确认：${r.confirmationStatus}` }) : null,
          ]),
          r.summary ? el("div", { class: "report-history-summary", text: r.summary }) : null,
          r.hardwareModel ? el("div", { class: "hop-meta mono", text: `硬件标识（参考）：${r.hardwareModel}` }) : null,
          el("div", {
            class: "hop-meta",
            text: [
              `来源：${displayOrDash(r.source, "未注明")}`,
              `观测：${r.reportedAt ? formatDateTime(r.reportedAt) : "未知"}`,
              `接收：${r.receivedAt ? formatDateTime(r.receivedAt) : "未知"}`,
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
      rSec.append(list);
    }
    body.append(rSec);
  }

  // Related events
  const relEvents = (overview?.events || []).filter((e) => e.deviceId === device.id);
  if (relEvents.length > 0) {
    const eSec = el("section", { class: "drawer-section" }, [
      el("h4", { class: "drawer-section-title", text: "设备最近变化" }),
    ]);
    for (const ev of relEvents) {
      eSec.append(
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
    body.append(eSec);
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
              text: "在拓扑中定位 →",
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

  const stMeta = serviceStateInfo(service.state);
  const pathMap = new Map((overview?.paths || []).map((p) => [p.id, p]));

  body.append(
    el("div", { class: "drawer-hero-info" }, [
      el("div", { class: "meta-row" }, [
        el("span", { class: "badge", text: `所属设备：${device.name}` }),
        service.environment ? el("span", { class: "badge", text: `运行环境：${service.environment}` }) : null,
        service.pinned ? el("span", { class: "badge is-accent", text: "置顶" }) : null,
        service.confirmation ? el("span", { class: "badge", text: `确认：${service.confirmation}` }) : null,
      ]),
      el("h3", { class: "drawer-device-name", text: service.name }),
      el("div", { class: "meta-row" }, [
        el("span", { class: `badge ${toneBadgeClass(stMeta.tone)}`, text: `运行状态：${stMeta.label}` }),
        service.stale ? el("span", { class: "badge is-warn", text: service.lastState ? `已过期 · 上次：${serviceStateInfo(service.lastState).label}` : "已过期" }) : null,
        service.origin === "report"
          ? el("span", { class: "badge", text: service.managedSource ? `报告归属：${service.managedSource}` : "报告采集" })
          : service.origin === "manual"
            ? el("span", { class: "badge is-accent", text: "手工登记" })
            : null,
        service.type ? el("span", { text: `类型：${service.type}` }) : null,
        service.version ? el("span", { class: "mono", text: `版本：${service.version}` }) : null,
      ]),
      canWrite && (onEditService || onDeleteService)
        ? el("div", { class: "drawer-action-bar" }, [
            onEditService
              ? el("button", { type: "button", class: "alert-btn", text: "编辑服务", onClick: () => onEditService(device.id, service.id) })
              : null,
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
        kvItem("采集时间", service.at ? formatDateTime(service.at) : "未知", true),
      ]),
    ]),
  );

  // Independent access checks
  const checks = Array.isArray(service.checks) ? service.checks : [];
  const checkSec = el("section", { class: "drawer-section" }, [
    el("h4", { class: "drawer-section-title", text: `各位置独立访问结果（${checks.length} 项）` }),
  ]);

  if (checks.length === 0) {
    checkSec.append(el("div", { class: "meta-row", text: "尚无任何位置的独立探测记录。" }));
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
            c.latencyMs !== null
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
              text: "在拓扑图中定位 →",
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

  // If this service participates in a DNS path with another independent same-query probe, show explicit comparison!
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

  // Additional paths linked via serviceId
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
