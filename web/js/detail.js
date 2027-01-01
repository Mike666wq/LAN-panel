import { el, clear } from "./dom.js";
import { buildPhotoBox, buildOsLine } from "./wall.js";
import { getModelPngPath, resolveModelKey } from "./models.js";
import {
  deviceStateInfo,
  inventoryInfo,
  osConfidenceInfo,
  serviceStateInfo,
  checkStateInfo,
  evidenceInfo,
  formatDateTime,
  formatLatency,
  displayOrDash,
  isServiceFailed,
  isServiceStale,
  findSameQueryDnsComparisons,
  getPathFailureHop,
  TOPO_VIEW_LABELS,
} from "./format.js";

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
  onServiceFilterChange,
  onOpenService,
  onTracePath,
  onOpenDevice,
  onOpenTopology,
  onInspectModel,
}) {
  clear(body);

  const st = deviceStateInfo(device.state);
  const inv = inventoryInfo(device.inventory);
  const os = device.os || {};
  const osConf = osConfidenceInfo(os.confidence);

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
        el("div", { class: "meta-row" }, [
          el("span", { class: `badge ${toneBadgeClass(st.tone)}`, text: st.label }),
          el("span", { class: `badge ${toneBadgeClass(inv.tone)}`, text: inv.label }),
          device.group ? el("span", { class: "badge", text: device.group }) : null,
          el("span", { class: "badge mono", text: modelPng ? `模型 ${modelKey}` : `待接模型 ${modelKey}` }),
        ]),
        buildOsLine(device, { showPendingDetail: true }),
        el("div", { class: "meta-row" }, [
          device.model ? el("span", { text: `型号：${device.model}` }) : el("span", { text: "型号：待确认" }),
          device.room ? el("span", { text: `位置：${device.room}` }) : null,
        ]),
        el("div", { class: "meta-row" }, [
          el("span", { text: `最后出现：${device.seenAt ? formatDateTime(device.seenAt) : "未知"}` }),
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

  // OS Identity section
  const osSection = el("section", { class: "drawer-section" }, [
    el("div", { class: "drawer-section-head" }, [
      el("h4", { class: "drawer-section-title", text: "操作系统与硬件证据" }),
      el("span", { class: `badge ${toneBadgeClass(osConf.tone)}`, text: `识别状态：${osConf.label}` }),
    ]),
    el("div", { class: "kv-grid" }, [
      kvItem("系统名称", displayOrDash(os.name, "未知")),
      kvItem("发行版本", displayOrDash(os.version, "未采集/未知")),
      kvItem("构建号", displayOrDash(os.build, "未知"), true),
      kvItem("内核版本", displayOrDash(os.kernel, "未知"), true),
      kvItem("操作系统架构", displayOrDash(os.arch, "未知"), true),
      kvItem("CPU 架构", displayOrDash(os.cpuArch, "未知"), true),
      kvItem("采集依据", displayOrDash(os.source, "未注明"), false, true),
      kvItem("采集时间", os.at ? formatDateTime(os.at) : "未知", true, true),
    ]),
  ]);
  if ((os.confidence === "pending" || os.confidence === "unknown") && os.candidate) {
    osSection.append(
      el("div", { class: "meta-row", text: `待确认候选信息（不作首页展示）：${os.candidate}` }),
    );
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
    : el("span", { class: "kv-val", text: "未采集" });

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
      ]),
    ]),
  );

  // Services section (ALL services)
  const services = Array.isArray(device.services) ? device.services : [];
  const svcSection = el("section", { class: "drawer-section" });
  const filterKey = serviceFilter || "all";

  svcSection.append(
    el("div", { class: "drawer-section-head" }, [
      el("h4", {
        class: "drawer-section-title",
        text: device.inventory === "uncollected" && services.length === 0
          ? "服务清单（未采集）"
          : `全部服务（${services.length} 项）`,
      }),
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
    svcSection.append(
      el("div", {
        class: "meta-row",
        text: device.inventory === "complete"
          ? "采集成功，当前清单为空（0 项）。"
          : "该设备服务尚未采集或无权限读取。",
      }),
    );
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

        list.append(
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
                ]),
                el("div", {
                  class: "service-row-sub",
                  text: [svc.type, svc.version ? `v${svc.version}` : null, svc.endpoint].filter(Boolean).join(" · ") || "无入口信息",
                }),
                (svc.checks || []).length > 0 ? checksRow : null,
              ]),
              el("span", { class: `badge ${toneBadgeClass(stMeta.tone)}`, text: stMeta.label }),
            ],
          ),
        );
      }
      svcSection.append(list);
    }
  }
  body.append(svcSection);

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

  // Unused param safeguard
  void onOpenDevice;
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
  onToggleExpandPath,
  onTracePath,
  onOpenDevice,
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
      ]),
      el("h3", { class: "drawer-device-name", text: service.name }),
      el("div", { class: "meta-row" }, [
        el("span", { class: `badge ${toneBadgeClass(stMeta.tone)}`, text: `运行状态：${stMeta.label}` }),
        service.type ? el("span", { text: `类型：${service.type}` }) : null,
        service.version ? el("span", { class: "mono", text: `版本：${service.version}` }) : null,
      ]),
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
