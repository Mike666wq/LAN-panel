import { el, clear } from "./dom.js";
import {
  isSafeHttpEndpoint,
  formatLatencyMs,
  formatRelativeFreshness,
  isDevicePendingDiscovery,
  isDeviceTrulyOnline,
} from "./format.js";

// Remember fold state across periodic SSE refreshes so sections don't snap shut.
let _probesFoldOpen = false;
let _policyGroupsExpanded = false;

const PRIORITY_PROBE_PATTERNS = [
  /主路由/,
  /dns/i,
  /mihomo.*混合|混合端口/i,
  /lan\s*panel/i,
  /open\s*webui/i,
  /外网出口|出口探测/,
];

function isProbeAbnormalState(state) {
  return state === "failed" || state === "err" || state === "down" || state === "warn" || state === "degraded" || state === "stale";
}

function probePriorityRank(probe) {
  const s = String(probe?.state || "").toLowerCase();
  if (s === "failed" || s === "err" || s === "down") return -2;
  if (s === "warn" || s === "degraded" || s === "stale") return -1;
  const hay = [probe?.label, probe?.serviceName, probe?.id].filter(Boolean).join(" ");
  const idx = PRIORITY_PROBE_PATTERNS.findIndex((re) => re.test(hay));
  return idx >= 0 ? idx : PRIORITY_PROBE_PATTERNS.length;
}

/**
 * Pure helper: keep abnormal probes + top priority probes visible, and tuck extra healthy
 * probes into a collapsible fold so the Command Center stays compact above the fold.
 */
export function partitionProbesForPanel(probes, { limit = 6 } = {}) {
  const list = Array.isArray(probes) ? probes.filter((p) => p && typeof p === "object") : [];
  if (list.length === 0) return { primary: [], secondary: [], secondaryAllOk: true };
  const ranked = list
    .map((probe, idx) => ({ probe, idx, rank: probePriorityRank(probe), abnormal: isProbeAbnormalState(String(probe?.state || "").toLowerCase()) }))
    .sort((a, b) => (a.rank !== b.rank ? a.rank - b.rank : a.idx - b.idx));

  const primary = [];
  const secondary = [];
  for (const item of ranked) {
    if (item.abnormal || primary.length < Math.max(1, Number(limit) || 6)) {
      primary.push(item.probe);
    } else {
      secondary.push(item.probe);
    }
  }
  const secondaryAllOk = secondary.every((p) => p.state === "ok" || p.state === "up");
  return { primary, secondary, secondaryAllOk };
}

/**
 * Pure helper: cap visible Mihomo policy groups in the Command Center.
 */
export function partitionPolicyGroups(groups, { limit = 5 } = {}) {
  const list = Array.isArray(groups) ? groups.filter((g) => g && typeof g === "object") : [];
  const cap = Math.max(1, Number(limit) || 5);
  return {
    visible: list.slice(0, cap),
    hiddenCount: Math.max(0, list.length - cap),
    total: list.length,
  };
}

/**
 * Pure helper: normalize probe history into fixed-length heartbeat bars (oldest -> newest).
 * Safe to import in Node tests without DOM.
 */
export function buildHeartbeatBars(history, maxBars = 12) {
  const count = Math.max(1, Math.min(32, Number(maxBars) || 12));
  const raw = Array.isArray(history) ? history.filter((pt) => pt && typeof pt === "object") : [];
  const slice = raw.slice(-count);
  const pad = Math.max(0, count - slice.length);
  const bars = [];
  for (let i = 0; i < pad; i += 1) {
    bars.push({ ok: null, state: "empty", latencyMs: null, at: null, title: "无历史记录" });
  }
  for (const pt of slice) {
    const ok = typeof pt.ok === "boolean"
      ? pt.ok
      : pt.state === "ok"
        ? true
        : pt.state === "failed" || pt.state === "err"
          ? false
          : null;
    const latencyMs = typeof pt.latencyMs === "number" && Number.isFinite(pt.latencyMs)
      ? Math.round(pt.latencyMs)
      : null;
    const rawLatency = typeof pt.latencyMs === "number" && Number.isFinite(pt.latencyMs)
      ? pt.latencyMs
      : null;
    const at = pt.at ? String(pt.at) : null;
    const statusLabel = ok === true ? "正常" : ok === false ? "异常" : "未知";
    const title = [statusLabel, rawLatency !== null ? formatLatencyMs(rawLatency) : null, at ? at.replace("T", " ").slice(0, 19) : null]
      .filter(Boolean)
      .join(" · ");
    bars.push({
      ok,
      state: ok === true ? "ok" : ok === false ? "err" : "empty",
      latencyMs,
      at,
      title,
    });
  }
  return bars;
}

/**
 * Pure helper: match a live probe from overview.probes for a service or device.
 */
export function findMatchingProbe(overview, { deviceId = null, serviceName = null, serviceId = null } = {}) {
  const list = Array.isArray(overview?.probes?.probes) ? overview.probes.probes : [];
  if (list.length === 0) return null;
  const norm = (v) => String(v || "").trim().toLowerCase();
  const sName = norm(serviceName);
  const sId = norm(serviceId);
  const dId = norm(deviceId);

  if (sName || sId) {
    const exact = list.find((p) => {
      if (dId && p.targetDeviceId && norm(p.targetDeviceId) !== dId) return false;
      const pSvc = norm(p.serviceName);
      const pId = norm(p.id);
      const pLabel = norm(p.label);
      return (sName && (pSvc === sName || pLabel === sName)) || (sId && pId === sId);
    });
    if (exact) return exact;
    const fuzzy = list.find((p) => {
      if (dId && p.targetDeviceId && norm(p.targetDeviceId) !== dId) return false;
      const pSvc = norm(p.serviceName);
      return Boolean(sName && pSvc && (pSvc.includes(sName) || sName.includes(pSvc)));
    });
    if (fuzzy) return fuzzy;
  }
  return null;
}

/**
 * Pure helper: compact byte counter formatting for Mihomo upload/download totals.
 */
export function formatTrafficBytes(bytes) {
  if (bytes === null || bytes === undefined || bytes === "") return "—";
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return "—";
  if (n < 1024) return `${Math.round(n)} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

/**
 * Pure helper: concise 1-decimal byte formatting for stacked Up/Down KPI readouts.
 */
export function formatTrafficBytesCompact(bytes) {
  if (bytes === null || bytes === undefined || bytes === "") return "—";
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return "—";
  if (n < 1024) return `${Math.round(n)} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

/**
 * Pure helper: visual encoding for live overview.links in 3D & SVG fallback.
 */
export function computeLinkVisualStyle(link) {
  const layer = String(link?.layer || "").toLowerCase();
  const label = String(link?.label || "").trim();
  const labelLow = label.toLowerCase();
  const isRelay = Boolean(link?.isRelay) || labelLow.includes("relay") || labelLow.includes("中转");
  const isP2p = labelLow.includes("p2p") || labelLow.includes("直连");

  let colorHex = 0x64748b;
  let cssColor = "#64748b";
  let dashed = false;
  let isKeyLink = false;
  let kind = layer || "access";

  if (layer === "proxy" || labelLow.includes("mihomo") || labelLow.includes("代理")) {
    colorHex = 0x7c3aed;
    cssColor = "#7c3aed";
    dashed = link?.evidence === "configured";
    isKeyLink = true;
    kind = "proxy";
  } else if (layer === "overlay" || isRelay || isP2p || labelLow.includes("easytier")) {
    if (isRelay) {
      colorHex = 0xd97706;
      cssColor = "#d97706";
      dashed = true;
    } else {
      colorHex = 0x0d9488;
      cssColor = "#0d9488";
      dashed = false;
    }
    isKeyLink = true;
    kind = "overlay";
  } else if (layer === "route") {
    colorHex = 0x2563eb;
    cssColor = "#2563eb";
    dashed = link?.evidence === "configured";
    isKeyLink = true;
    kind = "route";
  } else if (link?.evidence === "manual") {
    colorHex = 0x7c3aed;
    cssColor = "#7c3aed";
    dashed = true;
    isKeyLink = true;
    kind = "manual";
  } else if (link?.evidence === "observed" || link?.evidence === "probed") {
    colorHex = 0x059669;
    cssColor = "#059669";
    dashed = false;
    kind = "access";
  } else {
    colorHex = 0x64748b;
    cssColor = "#64748b";
    dashed = true;
    kind = "access";
  }

  let labelText = label;
  if (!labelText && typeof link?.latencyMs === "number" && Number.isFinite(link.latencyMs)) {
    labelText = `${Math.round(link.latencyMs)}ms`;
  } else if (labelText && typeof link?.latencyMs === "number" && Number.isFinite(link.latencyMs) && !labelLow.includes("ms")) {
    labelText = `${labelText} ${Math.round(link.latencyMs)}ms`;
  }

  return {
    colorHex,
    cssColor,
    dashed,
    isKeyLink,
    isRelay,
    kind,
    labelText,
    layer: kind,
  };
}

/**
 * Pure helper: determine whether an unconfirmed offline/unknown device should be tucked
 * out of the main 3D island to prevent crowded black boxes.
 */
export function isHiddenOfflineUnknown(device, overview, hideOfflineUnknown = true) {
  if (!hideOfflineUnknown) return false;
  if (overview?.mode !== "live") return false;
  if (!device || device.isProjected) return false;
  if (!isDevicePendingDiscovery(device)) return false;
  return !isDeviceTrulyOnline(device, overview);
}

/**
 * Pure helper: count unconfirmed offline/unknown devices in an overview.
 */
export function countHiddenOfflineUnknown(overview) {
  if (overview?.mode !== "live") return 0;
  const devices = Array.isArray(overview?.devices) ? overview.devices : [];
  return devices.filter((d) => isHiddenOfflineUnknown(d, overview, true)).length;
}

/**
 * Safe DOM renderer for the mini 12-bar heartbeat strip.
 */
export function renderHeartbeatStrip(history, { maxBars = 12, label = "探测历史" } = {}) {
  const bars = buildHeartbeatBars(history, maxBars);
  const strip = el("span", {
    class: "hb-strip",
    role: "img",
    "aria-label": label,
  });
  for (const bar of bars) {
    strip.append(
      el("i", {
        class: `hb-bar is-${bar.state}`,
        title: bar.title,
      }),
    );
  }
  return strip;
}

function probeStateTone(state) {
  if (state === "ok" || state === "up") return { cls: "is-ok", kind: "is-online", label: "正常" };
  if (state === "failed" || state === "err" || state === "down") return { cls: "is-err", kind: "is-fault", label: "异常" };
  if (state === "warn" || state === "degraded" || state === "stale") return { cls: "is-warn", kind: "is-stale", label: "告警" };
  return { cls: "is-muted", kind: "is-unknown", label: "未知" };
}

function vantageLabel(vantage) {
  const v = String(vantage || "").toLowerCase();
  if (v === "host") return "本机探测";
  if (v === "lan") return "LAN 探测";
  if (v === "remote") return "远端探测";
  return v || "";
}

/**
 * Pure helper: truthful vantage badge label for external terminal probes (v1.0.0).
 */
export function formatExternalVantageLabel(vantage) {
  const v = String(vantage || "").trim().toLowerCase();
  if (v === "lan") return "LAN 视角";
  if (v === "remote") return "远端视角";
  if (v === "host") return "本机视角";
  return v ? `${v} 视角` : "外部视角";
}

/**
 * Pure helper: derive top-bar SSE live indicator state from EventSource status.
 * Safe to import in Node tests without DOM.
 */
export function resolveSseStatusMeta(sseState, { mode = "live" } = {}) {
  const s = String(sseState || "idle").toLowerCase();
  if (mode !== "live") {
    return { visible: false, state: "idle", label: "", title: "", isOpen: false };
  }
  if (s === "open") {
    return {
      visible: true,
      state: "open",
      label: "实时推送",
      title: "SSE 实时推送已连接",
      isOpen: true,
    };
  }
  if (s === "connecting") {
    return {
      visible: false,
      state: "connecting",
      label: "连接中",
      title: "正在建立 SSE 实时推送连接",
      isOpen: false,
    };
  }
  if (s === "unsupported") {
    return {
      visible: false,
      state: "unsupported",
      label: "轮询中",
      title: "浏览器不支持 SSE，使用 30s 轮询",
      isOpen: false,
    };
  }
  if (s === "disconnected") {
    return {
      visible: false,
      state: "polling",
      label: "轮询中",
      title: "实时推送暂未连接，已自动回退 30s 轮询",
      isOpen: false,
    };
  }
  return { visible: false, state: "idle", label: "", title: "", isOpen: false };
}

function findPeerDeviceId(overview, peer) {
  const devices = Array.isArray(overview?.devices) ? overview.devices : [];
  const ipv4 = String(peer?.ipv4 || "").split("/")[0].trim();
  const host = String(peer?.hostname || "").trim().toLowerCase();
  const match = devices.find((d) => {
    if (d.easytierPeer && ipv4 && String(d.easytierPeer.ipv4 || "").split("/")[0].trim() === ipv4) return true;
    if (ipv4 && Array.isArray(d.addresses) && d.addresses.some((a) => String(a).split("/")[0].trim() === ipv4)) return true;
    if (host && String(d.name || "").trim().toLowerCase() === host) return true;
    return false;
  });
  return match ? match.id : null;
}

function renderProbeRow(p, { onSelectDevice } = {}) {
  const tone = probeStateTone(p.state);
  const safeUrl = isSafeHttpEndpoint(p.url);
  const latText = typeof p.latencyMs === "number" && Number.isFinite(p.latencyMs) ? formatLatencyMs(p.latencyMs) : "—";
  return el("div", { class: `cmd-probe-row ${tone.cls}` }, [
    el(
      "button",
      {
        type: "button",
        class: "cmd-probe-main",
        title: [p.target, p.detail].filter(Boolean).join(" · ") || p.label,
        disabled: !p.targetDeviceId,
        onClick: () => {
          if (p.targetDeviceId && onSelectDevice) onSelectDevice(p.targetDeviceId);
        },
      },
      [
        el("i", { class: `state-mark ${tone.cls} ${tone.kind}`, "aria-hidden": "true" }),
        el("span", { class: "cmd-probe-name", text: p.label || p.serviceName || p.id }),
        p.kind ? el("span", { class: "cmd-kind-tag mono", text: String(p.kind).toUpperCase() }) : null,
      ],
    ),
    el("div", { class: "cmd-probe-right" }, [
      renderHeartbeatStrip(p.history, { maxBars: 10, label: `${p.label || p.id} 探测历史` }),
      el("span", { class: `cmd-probe-lat mono ${tone.cls}`, text: latText }),
      safeUrl
        ? el("a", {
            class: "cmd-open-link",
            href: safeUrl,
            target: "_blank",
            rel: "noopener noreferrer",
            title: `打开 ${safeUrl}`,
            text: "↗",
          })
        : null,
    ]),
  ]);
}

function renderProbesSection(overview, { onSelectDevice } = {}) {
  const probesObj = overview?.probes;
  const probes = Array.isArray(probesObj?.probes) ? probesObj.probes : [];
  const section = el("section", { class: "cmd-section", dataset: { cmdSection: "probes" } });

  const metaParts = [];
  if (probesObj?.vantage) metaParts.push(vantageLabel(probesObj.vantage));
  if (probesObj?.collectedAt) metaParts.push(formatRelativeFreshness(probesObj.collectedAt));
  if (probesObj?.stale) metaParts.push("已过期");

  section.append(
    el("div", { class: "cmd-section-head" }, [
      el("h3", { class: "cmd-section-title", text: "核心服务与探测" }),
      metaParts.length > 0
        ? el("span", { class: `cmd-section-meta${probesObj?.stale ? " is-warn" : ""}`, text: metaParts.join(" · ") })
        : null,
    ]),
  );

  if (probes.length === 0) {
    section.append(
      el("div", { class: "cmd-empty", text: "暂无主动探测快照（待主机探针上报）" }),
    );
    return section;
  }

  const { primary, secondary, secondaryAllOk } = partitionProbesForPanel(probes, { limit: 6 });
  const list = el("div", { class: "cmd-probe-list" });
  for (const p of primary) {
    list.append(renderProbeRow(p, { onSelectDevice }));
  }
  section.append(list);

  if (secondary.length > 0) {
    const fold = el("details", {
      class: "cmd-fold",
      open: _probesFoldOpen ? true : undefined,
    }, [
      el("summary", { class: `cmd-fold-summary${secondaryAllOk ? " is-ok" : ""}` }, [
        el("span", {
          text: secondaryAllOk
            ? `其余 ${secondary.length} 项均正常`
            : `展开其余 ${secondary.length} 项探测`,
        }),
        el("span", { class: "cmd-fold-caret", "aria-hidden": "true", text: "▾" }),
      ]),
      el("div", { class: "cmd-probe-list cmd-fold-body" }, secondary.map((p) => renderProbeRow(p, { onSelectDevice }))),
    ]);
    fold.addEventListener("toggle", () => {
      _probesFoldOpen = fold.open;
    });
    section.append(fold);
  }
  return section;
}

function renderMihomoSection(overview, { onSelectDevice, onCollapse = null } = {}) {
  const gw = overview?.gateway;
  const mh = gw?.mihomo;
  if (!mh || !mh.ok) return null;

  const section = el("section", { class: "cmd-section", dataset: { cmdSection: "mihomo" } });
  const modeText = mh.mode ? String(mh.mode).toUpperCase() : "RULE";
  section.append(
    el("div", { class: "cmd-section-head" }, [
      el("h3", { class: "cmd-section-title", text: "Mihomo 代理" }),
      el("div", { class: "cmd-badges" }, [
        el("span", { class: "badge is-accent", text: modeText }),
        gw?.stale ? el("span", { class: "badge is-warn", text: "过期" }) : null,
      ]),
    ]),
  );

  // KPI mini grid (stacked Up / Down so totals never clip with ellipsis)
  const kpis = el("div", { class: "cmd-kpi-row" }, [
    el("div", { class: "cmd-kpi-cell" }, [
      el("span", { class: "cmd-kpi-label", text: "活跃连接" }),
      el("strong", { class: "cmd-kpi-val mono", text: String(mh.activeConnections ?? 0) }),
    ]),
    el("div", { class: "cmd-kpi-cell" }, [
      el("span", { class: "cmd-kpi-label", text: "混合端口" }),
      el("strong", { class: "cmd-kpi-val mono", text: mh.mixedPort ? `:${mh.mixedPort}` : "—" }),
    ]),
    el("div", { class: "cmd-kpi-cell is-traffic" }, [
      el("span", { class: "cmd-kpi-label", text: "累计流量" }),
      el("div", { class: "cmd-traffic-stack mono" }, [
        el("span", {
          class: "cmd-traffic-line is-up",
          title: `上行 ${formatTrafficBytes(mh.uploadTotal)}`,
          text: `↑ ${formatTrafficBytesCompact(mh.uploadTotal)}`,
        }),
        el("span", {
          class: "cmd-traffic-line is-down",
          title: `下行 ${formatTrafficBytes(mh.downloadTotal)}`,
          text: `↓ ${formatTrafficBytesCompact(mh.downloadTotal)}`,
        }),
      ]),
    ]),
  ]);
  section.append(kpis);

  // Top 5 policy groups (collapsible toggle for remaining groups)
  const allGroups = Array.isArray(mh.policyGroups) ? mh.policyGroups : [];
  if (allGroups.length > 0) {
    const { visible, hiddenCount, total } = partitionPolicyGroups(allGroups, { limit: 5 });
    const shownGroups = _policyGroupsExpanded ? allGroups : visible;
    const groupWrap = el("div", { class: "cmd-subblock" }, [
      el("div", { class: "cmd-sub-head" }, [
        el("span", { class: "cmd-sub-title", text: "策略组当前节点" }),
        hiddenCount > 0
          ? el("button", {
              type: "button",
              class: "cmd-inline-toggle",
              "aria-expanded": _policyGroupsExpanded ? "true" : "false",
              text: _policyGroupsExpanded ? "收起" : `展开全部 ${total} 组`,
              onClick: () => {
                _policyGroupsExpanded = !_policyGroupsExpanded;
                const panel = section.closest(".command-panel");
                if (panel) {
                  renderCommandPanel(panel, { overview, onSelectDevice, onCollapse });
                }
              },
            })
          : null,
      ]),
    ]);
    for (const g of shownGroups) {
      const delayTxt = typeof g.delayMs === "number" && Number.isFinite(g.delayMs) ? formatLatencyMs(g.delayMs) : null;
      groupWrap.append(
        el("div", { class: "cmd-kv-row" }, [
          el("span", { class: "cmd-kv-key", text: g.name || "策略组" }),
          el("span", { class: "cmd-kv-val" }, [
            el("span", { class: "cmd-node-name", text: g.now || "—" }),
            delayTxt ? el("span", { class: "cmd-lat-pill mono", text: delayTxt }) : null,
          ]),
        ]),
      );
    }
    section.append(groupWrap);
  }

  // Top active client flows
  const flows = Array.isArray(mh.clientFlows) ? mh.clientFlows.slice(0, 5) : [];
  if (flows.length > 0) {
    const devices = Array.isArray(overview?.devices) ? overview.devices : [];
    const flowWrap = el("div", { class: "cmd-subblock" }, [
      el("div", { class: "cmd-sub-title", text: "活跃终端流量" }),
    ]);
    for (const f of flows) {
      const ip = String(f.sourceIp || "").trim();
      const dev = devices.find((d) => Array.isArray(d.addresses) && d.addresses.includes(ip));
      const label = dev ? `${dev.name}` : ip || "未知客户端";
      const chain = Array.isArray(f.topChains) && f.topChains.length > 0 ? String(f.topChains[0]) : "";
      const row = el(
        dev && onSelectDevice ? "button" : "div",
        dev && onSelectDevice
          ? { type: "button", class: "cmd-flow-row is-clickable", onClick: () => onSelectDevice(dev.id) }
          : { class: "cmd-flow-row" },
        [
          el("div", { class: "cmd-flow-left" }, [
            el("span", { class: "cmd-flow-host", text: label }),
            dev ? el("span", { class: "cmd-flow-ip mono", text: ip }) : null,
          ]),
          el("div", { class: "cmd-flow-right" }, [
            chain ? el("span", { class: "cmd-flow-chain", text: chain }) : null,
            el("span", { class: "badge is-accent mono", text: `${f.connCount ?? 0}连` }),
          ]),
        ],
      );
      flowWrap.append(row);
    }
    section.append(flowWrap);
  }

  return section;
}

function renderEasyTierSection(overview, { onSelectDevice } = {}) {
  const gw = overview?.gateway;
  const et = gw?.easytier;
  if (!et || !et.ok) return null;

  const local = et.local && typeof et.local === "object" ? et.local : et;
  const localHostname = local.hostname || et.hostname || null;
  const localVip = local.virtualIp || et.virtualIp || null;
  const localNat = local.natType || et.natType || null;

  const section = el("section", { class: "cmd-section", dataset: { cmdSection: "easytier" } });
  section.append(
    el("div", { class: "cmd-section-head" }, [
      el("h3", { class: "cmd-section-title", text: "EasyTier 远端组网" }),
      localNat ? el("span", { class: "badge mono", text: String(localNat) }) : null,
    ]),
  );

  if (localVip || localHostname) {
    section.append(
      el("div", { class: "cmd-et-local mono" }, [
        el("span", { text: `本机 ${localHostname || "node"}` }),
        localVip ? el("strong", { text: String(localVip) }) : null,
      ]),
    );
  }

  const peers = Array.isArray(et.peers) ? et.peers : [];
  if (peers.length === 0) {
    section.append(el("div", { class: "cmd-empty", text: "当前无已连接远端对端" }));
    return section;
  }

  const grid = el("div", { class: "cmd-peer-list" });
  for (const peer of peers) {
    const devId = findPeerDeviceId(overview, peer);
    const isRelay = Boolean(peer.isRelay) && !peer.isP2p;
    const modeLabel = peer.isP2p ? "P2P" : isRelay ? "Relay" : "组网";
    const modeTone = peer.isP2p ? "is-ok" : isRelay ? "is-warn" : "is-muted";
    const latText = typeof peer.latencyMs === "number" && Number.isFinite(peer.latencyMs) ? formatLatencyMs(peer.latencyMs) : "—";
    const lossText = typeof peer.lossPct === "number" && peer.lossPct > 0 ? `丢包 ${peer.lossPct.toFixed(1)}%` : "0% 丢包";
    const meta = [peer.ipv4 ? String(peer.ipv4).split("/")[0] : null, peer.tunnel || null, lossText].filter(Boolean).join(" · ");

    grid.append(
      el(
        "button",
        {
          type: "button",
          class: `cmd-peer-card ${modeTone}`,
          disabled: !devId,
          onClick: () => {
            if (devId && onSelectDevice) onSelectDevice(devId);
          },
        },
        [
          el("div", { class: "cmd-peer-top" }, [
            el("span", { class: "cmd-peer-name" }, [
              el("i", { class: `state-mark ${modeTone} ${peer.isP2p ? "is-online" : "is-stale"}`, "aria-hidden": "true" }),
              el("span", { text: peer.hostname || peer.ipv4 || "远端节点" }),
            ]),
            el("span", { class: `badge ${modeTone} mono`, text: `${modeLabel} · ${latText}` }),
          ]),
          el("div", { class: "cmd-peer-meta mono", text: meta }),
        ],
      ),
    );
  }
  section.append(grid);
  return section;
}

function renderExternalProbesSection(overview, { onSelectDevice } = {}) {
  const extProbes = Array.isArray(overview?.probes?.externalProbes)
    ? overview.probes.externalProbes
    : [];
  if (extProbes.length === 0) return null;

  const devices = Array.isArray(overview?.devices) ? overview.devices : [];
  const devNameById = new Map(devices.map((d) => [d.id, d.name || d.id]));

  const section = el("section", { class: "cmd-section", dataset: { cmdSection: "external-probes" } });
  section.append(
    el("div", { class: "cmd-section-head" }, [
      el("h3", { class: "cmd-section-title", text: "外部终端探测 (LAN / 远端)" }),
      el("span", { class: "cmd-section-meta mono", text: `${extProbes.length} 项` }),
    ]),
  );

  const list = el("div", { class: "cmd-probe-list" });
  const sorted = [...extProbes].sort((a, b) => {
    const rank = (s) => (s === "failed" || s === "err" || s === "down" ? 0 : s === "warn" || s === "degraded" || s === "stale" ? 1 : 2);
    return rank(a?.state) - rank(b?.state);
  });

  for (const p of sorted.slice(0, 12)) {
    const tone = probeStateTone(p?.state);
    const latText = typeof p?.latencyMs === "number" && Number.isFinite(p.latencyMs) ? formatLatencyMs(p.latencyMs) : "—";
    const vantageText = formatExternalVantageLabel(p?.vantage);
    const srcLabel = p?.sourceDeviceId ? (devNameById.get(p.sourceDeviceId) || p.sourceDeviceId) : null;
    const clickTargetId = p?.targetDeviceId || p?.sourceDeviceId || null;
    const titleText = [
      vantageText,
      srcLabel ? `来源 ${srcLabel}` : null,
      p?.target || null,
      p?.detail || null,
    ].filter(Boolean).join(" · ");

    list.append(
      el("div", { class: `cmd-probe-row cmd-ext-probe-row ${tone.cls}` }, [
        el(
          "button",
          {
            type: "button",
            class: "cmd-probe-main",
            title: titleText,
            disabled: !clickTargetId,
            onClick: () => {
              if (clickTargetId && onSelectDevice) onSelectDevice(clickTargetId);
            },
          },
          [
            el("i", { class: `state-mark ${tone.cls} ${tone.kind}`, "aria-hidden": "true" }),
            el("span", { class: "cmd-probe-name", text: p?.label || p?.serviceName || p?.id || "外部探测" }),
            el("span", {
              class: `cmd-vantage-tag ${p?.vantage === "remote" ? "is-remote" : "is-lan"}`,
              text: vantageText,
            }),
          ],
        ),
        el("div", { class: "cmd-probe-right" }, [
          el("span", { class: `cmd-probe-lat mono ${tone.cls}`, text: latText }),
        ]),
      ]),
    );
  }
  section.append(list);
  return section;
}

/**
 * Render the docked 360px Live Command Center side panel safely using el() helpers.
 */
export function renderCommandPanel(container, {
  overview = null,
  onSelectDevice = null,
  onCollapse = null,
} = {}) {
  if (!container) return;
  clear(container);

  const head = el("div", { class: "cmd-panel-head" }, [
    el("div", { class: "cmd-panel-title-wrap" }, [
      el("span", { class: "cmd-live-dot", "aria-hidden": "true" }),
      el("h2", { class: "cmd-panel-title", text: "实时指挥中心" }),
    ]),
    onCollapse
      ? el("button", {
          type: "button",
          class: "icon-btn is-compact-btn",
          "aria-label": "收起实时指挥中心",
          title: "收起面板（全屏 3D）",
          text: "收起",
          onClick: onCollapse,
        })
      : null,
  ]);
  container.append(head);

  const body = el("div", { class: "cmd-panel-body" });
  const probesSec = renderProbesSection(overview, { onSelectDevice });
  const extProbesSec = renderExternalProbesSection(overview, { onSelectDevice });
  const mhSec = renderMihomoSection(overview, { onSelectDevice, onCollapse });
  const etSec = renderEasyTierSection(overview, { onSelectDevice });

  if (probesSec) body.append(probesSec);
  if (extProbesSec) body.append(extProbesSec);
  if (mhSec) body.append(mhSec);
  if (etSec) body.append(etSec);

  const hasAnyProbe = Boolean(overview?.probes?.probes?.length) || Boolean(overview?.probes?.externalProbes?.length);
  if (!mhSec && !etSec && !hasAnyProbe) {
    body.append(
      el("div", { class: "cmd-hint-card" }, [
        el("strong", { text: "等待主机实时遥测" }),
        el("p", { text: "接入 Mihomo、EasyTier 与本机探针快照后，这里将实时显示服务心跳、策略组节点与远端 P2P/Relay 延迟。" }),
      ]),
    );
  }
  container.append(body);
}
