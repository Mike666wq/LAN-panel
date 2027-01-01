import { el, clear, svgEl } from "./dom.js";
import { getLocalPhoto, getLocalOsIcon } from "./assets.js";
import { getModelPngPath } from "./models.js";
import {
  GROUP_ORDER,
  deviceStateInfo,
  deviceAnomalyCount,
  deviceHasStale,
  servicePriorityScore,
  serviceSummaryBadge,
  formatCompactTime,
} from "./format.js";

function fallbackDeviceIcon(kind) {
  const k = (kind || "").toLowerCase();
  const icon = svgEl("svg", {
    viewBox: "0 0 24 24",
    width: "26",
    height: "26",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.6",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  });
  if (k.includes("路由") || k.includes("网关") || k.includes("ap") || k.includes("接入")) {
    icon.append(
      svgEl("rect", { x: "3", y: "12", width: "18", height: "7", rx: "2" }),
      svgEl("path", { d: "M7 12V7M17 12V7M7 15.5h.01M11 15.5h.01" }),
    );
  } else if (k.includes("手机") || k.includes("平板")) {
    icon.append(
      svgEl("rect", { x: "7", y: "2", width: "10", height: "20", rx: "2" }),
      svgEl("line", { x1: "12", y1: "18", x2: "12.01", y2: "18" }),
    );
  } else if (k.includes("nas") || k.includes("存储")) {
    icon.append(
      svgEl("rect", { x: "4", y: "3", width: "16", height: "18", rx: "2" }),
      svgEl("line", { x1: "4", y1: "12", x2: "20", y2: "12" }),
      svgEl("circle", { cx: "8", cy: "7.5", r: "1" }),
      svgEl("circle", { cx: "8", cy: "16.5", r: "1" }),
    );
  } else {
    icon.append(
      svgEl("rect", { x: "3", y: "4", width: "18", height: "12", rx: "2" }),
      svgEl("path", { d: "M8 20h8M12 16v4" }),
    );
  }
  return icon;
}

export function buildPhotoBox(device, size = "sm", extraClass = "card-photo-wrap") {
  // Prefer local Blender model render PNG from shared models.js manifest state;
  // fall back to offline Commons photo only when strictly whitelisted (never Nighthawk for xiaomi-be3600).
  const modelPng = getModelPngPath(device);
  const photo = modelPng ? null : getLocalPhoto(device.photo, size);
  const imgSrc = modelPng || (photo ? photo.src : null);
  const imgAlt = modelPng
    ? `${device.name} 3D 模型渲染图`
    : device.model
      ? `${device.name}（${device.model}）`
      : `${device.name} 外观图`;

  const wrap = el("div", { class: modelPng ? `${extraClass} is-model-render` : extraClass });
  if (imgSrc) {
    const img = el("img", {
      class: size === "lg" ? "drawer-photo" : "card-photo",
      src: imgSrc,
      alt: imgAlt,
      loading: size === "lg" ? "eager" : "lazy",
      decoding: "async",
    });
    img.addEventListener("error", () => {
      clear(wrap);
      wrap.append(
        el("div", { class: "photo-fallback" }, [
          fallbackDeviceIcon(device.kind),
          el("span", { text: "图片缺失" }),
        ]),
      );
    });
    wrap.append(img);
  } else {
    wrap.append(
      el("div", { class: "photo-fallback" }, [
        fallbackDeviceIcon(device.kind),
        el("span", { text: device.kind || "待补素材" }),
      ]),
    );
  }
  return wrap;
}

export function buildOsLine(device, { showPendingDetail = false } = {}) {
  const os = device.os || {};
  const conf = os.confidence || "unknown";
  const row = el("div", { class: "os-row" });

  const iconMeta = getLocalOsIcon(os.id, conf);
  const img = el("img", {
    class: `os-icon${iconMeta.mono ? " is-mono" : ""}`,
    src: iconMeta.src,
    alt: "",
    "aria-hidden": "true",
    decoding: "async",
  });
  row.append(img);

  if (conf === "confirmed" || conf === "manual") {
    const parts = [os.name || "已确认系统"];
    if (os.version) parts.push(os.version);
    row.append(el("span", { class: "os-text", text: parts.join(" ") }));
    if (conf === "manual") {
      row.append(el("span", { class: "badge is-accent", text: "手动" }));
    }
    if (os.stale) {
      row.append(el("span", { class: "badge is-warn", text: "已过期" }));
    }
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

function buildCardServiceSummary(device, matchedServiceIds, onOpenService) {
  const box = el("div", { class: "card-services" });
  const services = Array.isArray(device.services) ? device.services : [];
  const collected = typeof device.servicesCollected === "boolean"
    ? device.servicesCollected
    : device.inventory === "complete";

  if (!collected && services.length === 0) {
    box.append(
      el("div", { class: "card-svc-head" }, [
        el("span", { text: "服务未采集" }),
        el("span", { class: "badge", text: "无采集数据" }),
      ]),
    );
    return box;
  }

  const anomalyCount = deviceAnomalyCount(device);
  const head = el("div", { class: "card-svc-head" }, [
    el("span", { text: collected && services.length === 0 ? "已采集（0 项）" : `服务共 ${services.length} 项` }),
    el("div", { class: "card-svc-counts" }, [
      anomalyCount > 0 ? el("span", { class: "badge is-err", text: `异常 ${anomalyCount}` }) : null,
      device.inventory === "stale" ? el("span", { class: "badge is-warn", text: "过期" }) : null,
      device.inventory === "partial" ? el("span", { class: "badge is-warn", text: "部分采集" }) : null,
    ]),
  ]);
  box.append(head);

  if (services.length === 0) {
    box.append(el("div", { class: "meta-row", text: collected ? "已采集成功，当前清单为空（0 项）" : "暂无服务记录" }));
    return box;
  }

  const matchSet = new Set(matchedServiceIds || []);
  // Sort: abnormal first, search-matched second, stale third, pinned fourth — strictly max 3 shown!
  const indexed = services.map((s, idx) => ({
    s,
    idx,
    score: servicePriorityScore(s, matchSet.has(s.id)),
  }));
  indexed.sort((a, b) => (a.score !== b.score ? a.score - b.score : a.idx - b.idx));
  const shown = indexed.slice(0, 3).map((x) => x.s);

  const list = el("div", { class: "card-svc-list" });
  for (const svc of shown) {
    const summary = serviceSummaryBadge(svc);
    const isMatch = matchSet.has(svc.id);
    const rowCls = [
      "svc-mini-row",
      summary.tone === "err" ? "is-err" : summary.tone === "warn" ? "is-warn" : "",
      isMatch ? "is-match" : "",
    ]
      .filter(Boolean)
      .join(" ");

    const dotCls = `dot ${summary.tone === "err" ? "is-err" : summary.tone === "warn" ? "is-warn" : summary.tone === "ok" ? "is-ok" : "is-muted"}`;
    const stateCls = `svc-mini-state ${summary.tone === "err" ? "is-err" : summary.tone === "warn" ? "is-warn" : summary.tone === "ok" ? "is-ok" : ""}`;

    list.append(
      el(
        "button",
        {
          type: "button",
          class: rowCls,
          dataset: { serviceId: svc.id },
          "aria-label": `${device.name} · ${svc.name}（${summary.text}），点击直达服务详情`,
          onClick: () => onOpenService && onOpenService(device.id, svc.id),
        },
        [
          el("span", { class: "svc-mini-name" }, [
            el("i", { class: dotCls, "aria-hidden": "true" }),
            el("span", { text: svc.name }),
            isMatch ? el("span", { class: "badge is-accent", text: "命中" }) : null,
          ]),
          el("span", { class: stateCls, text: `${summary.text} ›` }),
        ],
      ),
    );
  }
  box.append(list);

  const hiddenCount = services.length - shown.length;
  if (hiddenCount > 0) {
    box.append(
      el("div", { class: "meta-row card-svc-more" }, [
        el("span", { text: `还有 ${hiddenCount} 项` }),
      ]),
    );
  }
  return box;
}

export function renderDeviceWall(container, {
  devices,
  matchMap,
  selectedDeviceId,
  onSelectDevice,
  onSelectService,
  isFiltered,
  hasData,
  emptyReason,
}) {
  clear(container);

  if (!hasData) {
    container.append(
      el("div", { class: "state-panel" }, [
        el("h3", { text: emptyReason || "暂无设备记录" }),
        el("p", { text: "当前服务端未返回任何设备。接入真实清单后将在此显示设备列表。" }),
      ]),
    );
    return;
  }

  if (devices.length === 0) {
    container.append(
      el("div", { class: "state-panel" }, [
        el("h3", { text: "没有符合条件的设备" }),
        el("p", { text: isFiltered ? "请尝试清空搜索词或调整筛选条件。" : "当前列表为空。" }),
      ]),
    );
    return;
  }

  // Group devices preserving stable order; each device appears exactly once
  const seen = new Set();
  const grouped = new Map();
  for (const g of GROUP_ORDER) grouped.set(g, []);

  for (const dev of devices) {
    if (seen.has(dev.id)) continue;
    seen.add(dev.id);
    const g = grouped.has(dev.group) ? dev.group : "智能设备";
    grouped.get(g).push(dev);
  }

  for (const [groupName, items] of grouped.entries()) {
    if (items.length === 0) continue;

    const section = el("div", { class: "wall-group" });
    section.append(
      el("div", { class: "wall-group-head" }, [
        el("h3", { class: "wall-group-title", text: groupName }),
        el("span", { class: "wall-group-count", text: `${items.length} 台` }),
      ]),
    );

    const grid = el("div", { class: "device-grid" });
    for (const dev of items) {
      const st = deviceStateInfo(dev.state);
      const anom = deviceAnomalyCount(dev);
      const stale = deviceHasStale(dev);
      const isSelected = dev.id === selectedDeviceId;

      const cardCls = [
        "device-card",
        isSelected ? "is-selected" : "",
        anom > 0 ? "has-error" : stale ? "is-stale-card" : "",
      ]
        .filter(Boolean)
        .join(" ");

      const statusBadgeTone = st.tone === "ok" ? "is-ok" : st.tone === "err" ? "is-err" : st.tone === "warn" ? "is-warn" : "";
      const primaryAddr = (dev.addresses && dev.addresses[0]) || null;

      const metaChildren = [];
      if (Array.isArray(dev.aliases) && dev.aliases.length > 0) metaChildren.push(el("span", { text: `别名 ${dev.aliases.join(" / ")}` }));
      if (primaryAddr) metaChildren.push(el("span", { class: "mono", text: primaryAddr }));
      if (dev.connection) metaChildren.push(el("span", { text: dev.connection }));
      if (dev.room) metaChildren.push(el("span", { text: dev.room }));
      else if (dev.placement?.zone) metaChildren.push(el("span", { text: dev.placement.zone }));
      if (Array.isArray(dev.conflicts) && dev.conflicts.length > 0) metaChildren.push(el("span", { class: "badge is-warn", text: `待核实冲突 ${dev.conflicts.length}` }));
      if ((dev.state !== "online" || dev.stale) && dev.seenAt) {
        metaChildren.push(el("span", { text: `最后出现 ${formatCompactTime(dev.seenAt)}` }));
      } else if (dev.state !== "online" && !dev.seenAt) {
        metaChildren.push(el("span", { text: "最后出现 未知" }));
      }

      const card = el(
        "article",
        {
          class: cardCls,
          dataset: { deviceId: dev.id },
        },
        [
          el(
            "button",
            {
              type: "button",
              class: "card-main-btn",
              "aria-pressed": isSelected ? "true" : "false",
              "aria-label": `查看 ${dev.name} 设备详情与全部服务`,
              onClick: () => onSelectDevice(dev.id),
            },
            [
              el("div", { class: "card-main" }, [
                buildPhotoBox(dev, "sm", "card-photo-wrap"),
                el("div", { class: "card-info" }, [
                  el("div", { class: "card-title-row" }, [
                    el("div", { class: "card-name-wrap" }, [
                      el("h4", { class: "card-name", text: dev.name }),
                      dev.model
                        ? el("div", { class: "card-model", text: dev.model, title: dev.model })
                        : dev.kind
                          ? el("div", { class: "card-model", text: dev.kind })
                          : null,
                    ]),
                    el("div", { class: "event-links" }, [
                      el("span", { class: `badge ${statusBadgeTone}`, text: st.label }),
                      dev.stale ? el("span", { class: "badge is-warn", text: "已过期" }) : null,
                    ]),
                  ]),
                  buildOsLine(dev),
                  metaChildren.length > 0 ? el("div", { class: "meta-row" }, metaChildren) : null,
                ]),
              ]),
            ],
          ),
          buildCardServiceSummary(dev, matchMap?.get(dev.id) || [], onSelectService),
          dev.services.length > 3
            ? el("button", {
                type: "button",
                class: "card-view-all-btn",
                text: `查看全部 ${dev.services.length} 项服务 →`,
                onClick: () => onSelectDevice(dev.id),
              })
            : null,
        ],
      );

      grid.append(card);
    }
    section.append(grid);
    container.append(section);
  }
}
