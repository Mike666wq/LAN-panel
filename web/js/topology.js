import { el, clear, svgEl } from "./dom.js";
import { getLocalPhoto, getLocalOsIcon } from "./assets.js";
import {
  checkStateInfo,
  deviceStateInfo,
  deviceAnomalyCount,
  deviceHasStale,
  evidenceInfo,
  formatDateTime,
  formatTime,
  getOverlayPeers,
  getPathFailureIndex,
  getPathFailureHop,
  TOPO_VIEW_LABELS,
  displayOrDash,
  isOverviewStale,
  resolveDeviceDisplayName,
  isDeviceTrulyOnline,
} from "./format.js";
import { computeLinkVisualStyle, isHiddenOfflineUnknown, countHiddenOfflineUnknown } from "./command-panel.js";
import { renderHopChain } from "./detail.js";

function toneColor(tone) {
  if (tone === "ok") return "#059669";
  if (tone === "err") return "#dc2626";
  if (tone === "warn") return "#d97706";
  return "#64748b";
}

function edgeStyle(evidence, state) {
  if (state === "failed") return { color: "#dc2626", dash: "", width: 2.5, marker: "err" };
  if (state === "stale") return { color: "#d97706", dash: "6 4", width: 2.0, marker: "warn" };
  const ev = evidenceInfo(evidence);
  const marker =
    evidence === "observed" ? "ok" :
    evidence === "probed" ? "accent" :
    evidence === "manual" ? "manual" : "muted";
  return { color: ev.color, dash: ev.dash, width: evidence === "observed" || evidence === "probed" ? 2.1 : 1.7, marker };
}

function appendMarkers(defs) {
  const specs = [
    ["ok", "#059669"],
    ["accent", "#2563eb"],
    ["err", "#dc2626"],
    ["warn", "#d97706"],
    ["manual", "#7c3aed"],
    ["muted", "#64748b"],
  ];
  for (const [id, color] of specs) {
    const marker = svgEl("marker", {
      id: `arrow-${id}`,
      viewBox: "0 0 10 10",
      refX: "9",
      refY: "5",
      markerWidth: "6",
      markerHeight: "6",
      orient: "auto-start-reverse",
    });
    marker.append(svgEl("path", { d: "M 0 1.5 L 10 5 L 0 8.5 z", fill: color }));
    defs.append(marker);
  }
}

function pathSegmentKey(a, b) {
  return `${a}->${b}`;
}

function resolvePathEdges(path, nodeIds, targetNodeIdMap) {
  // Build ordered transitions preserving exact hop index so tunnel hops stay green
  // even when a later reverse-proxy/application hop on the same host fails.
  const entries = [];
  if (path.from && nodeIds.has(path.from)) {
    entries.push({ nodeId: path.from, hopIndex: -1, hop: null });
  }
  const hops = Array.isArray(path.hops) ? path.hops : [];
  hops.forEach((hop, idx) => {
    if (hop.deviceId && nodeIds.has(hop.deviceId)) {
      const prev = entries[entries.length - 1];
      if (!prev || prev.nodeId !== hop.deviceId) {
        entries.push({ nodeId: hop.deviceId, hopIndex: idx, hop });
      } else {
        // Keep the latest hop info if the transition itself failed on this device
        if (hop.state === "failed" || hop.state === "stale") {
          prev.failAfter = hop;
          prev.failAfterIndex = idx;
        }
      }
    }
  });
  const virtId = targetNodeIdMap.get(path.id);
  const failIdx = getPathFailureIndex(path);
  const failHop = failIdx >= 0 ? hops[failIdx] : null;
  if (virtId && nodeIds.has(virtId)) {
    const prev = entries[entries.length - 1];
    if (!prev || prev.nodeId !== virtId) {
      entries.push({ nodeId: virtId, hopIndex: hops.length, hop: hops[hops.length - 1] || null, isTarget: true });
    }
  }

  const seq = entries.map((e) => e.nodeId);
  const segments = [];
  for (let i = 0; i < entries.length - 1; i++) {
    const cur = entries[i];
    const nxt = entries[i + 1];
    let segState = nxt.hop ? nxt.hop.state : path.state;
    let segEvidence = nxt.hop ? nxt.hop.evidence : "unknown";
    let segLabel = "";

    // If entering a virtual target, highlight failure strictly when failure happened at/after the last host hop
    if (nxt.isTarget && failHop) {
      if (cur.failAfter) {
        segState = cur.failAfter.state;
        segEvidence = cur.failAfter.evidence;
        segLabel = cur.failAfter.detail?.includes("502") ? "HTTP 502" : "故障";
      } else if (failIdx >= cur.hopIndex) {
        segState = failHop.state;
        segEvidence = failHop.evidence;
        segLabel = failHop.detail?.includes("502") ? "HTTP 502" : "故障";
      } else {
        segState = "unknown";
        segEvidence = "configured";
      }
    } else if (nxt.hop && nxt.hop.state === "failed") {
      segState = "failed";
      segEvidence = nxt.hop.evidence;
      segLabel = nxt.hop.detail?.includes("超时") ? "超时" : "故障";
    } else if (failIdx >= 0 && cur.hopIndex >= failIdx) {
      segState = "unknown";
      segEvidence = "configured";
    }

    const isRelay = Boolean(
      (nxt.hop?.label || "").includes("中转") ||
      (cur.hop?.label || "").includes("中转"),
    );

    segments.push({
      from: cur.nodeId,
      to: nxt.nodeId,
      state: segState,
      evidence: segEvidence,
      isRelay,
      segLabel,
    });
  }
  return { seq, segments };
}

function cubicPath(x1, y1, x2, y2, offsetY = 0) {
  const dx = Math.abs(x2 - x1);
  if (dx < 20) {
    // Vertical curve (same column)
    const bend = 54 + Math.abs(offsetY);
    const dir = offsetY >= 0 ? 1 : -1;
    return `M ${x1} ${y1} C ${x1 + bend * dir} ${y1}, ${x2 + bend * dir} ${y2}, ${x2} ${y2}`;
  }
  const cx = Math.max(46, dx * 0.42);
  const c1x = x1 <= x2 ? x1 + cx : x1 - cx;
  const c2x = x1 <= x2 ? x2 - cx : x2 + cx;
  return `M ${x1} ${y1} C ${c1x} ${y1 + offsetY}, ${c2x} ${y2 + offsetY}, ${x2} ${y2}`;
}

function drawNodeBox(g, node, { isSelected, isDimmed, compact = false, onClick }) {
  const w = node.w;
  const h = node.h;
  const st = node.isVirtual ? { tone: node.tone || "muted", label: node.sub || "" } : deviceStateInfo(node.device.state);
  const anom = node.isVirtual ? 0 : deviceAnomalyCount(node.device);
  const stale = node.isVirtual ? node.tone === "warn" : deviceHasStale(node.device);

  const cls = [
    "topo-node",
    isSelected ? "is-selected" : "",
    anom > 0 || node.tone === "err" ? "is-err" : stale ? "is-stale" : "",
    isDimmed ? "is-dimmed" : "",
  ]
    .filter(Boolean)
    .join(" ");

  const group = svgEl("g", {
    class: cls,
    transform: `translate(${node.x}, ${node.y})`,
    role: "button",
    tabindex: "0",
    "aria-label": node.isVirtual ? node.label : `${node.device.name}（${st.label}）`,
    onClick: () => onClick && onClick(node),
  });
  group.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      if (onClick) onClick(node);
    }
  });

  group.append(
    svgEl("rect", {
      class: "node-box",
      width: String(w),
      height: String(h),
      rx: node.isVirtual ? "16" : "8",
      ry: node.isVirtual ? "16" : "8",
    }),
  );

  // Status indicator dot
  group.append(
    svgEl("circle", {
      cx: String(w - 11),
      cy: String(node.isVirtual ? h / 2 : 12),
      r: "4",
      fill: toneColor(anom > 0 ? "err" : stale ? "warn" : st.tone),
    }),
  );

  if (node.isVirtual) {
    group.append(
      svgEl("title", { text: node.label }),
      svgEl("text", {
        class: "topo-label-text",
        x: String(w / 2 - 4),
        y: String(h / 2 + 4),
        "text-anchor": "middle",
        "font-size": "11",
        "font-weight": "600",
        text: truncate(node.label, 19),
      }),
    );
  } else {
    const dev = node.device;
    const photo = getLocalPhoto(dev.photo, "sm");
    let textX = 10;
    if (photo && !compact) {
      group.append(
        svgEl("rect", {
          x: "7",
          y: "8",
          width: "34",
          height: String(h - 16),
          rx: "5",
          fill: "var(--surface-photo)",
          stroke: "var(--border)",
          "stroke-width": "0.8",
        }),
      );
      group.append(
        svgEl("image", {
          href: photo.src,
          x: "9",
          y: "10",
          width: "30",
          height: String(h - 20),
          preserveAspectRatio: "xMidYMid meet",
        }),
      );
      textX = 48;
    } else if (photo && compact) {
      group.append(
        svgEl("image", {
          href: photo.src,
          x: "6",
          y: "7",
          width: "26",
          height: String(h - 14),
          preserveAspectRatio: "xMidYMid meet",
        }),
      );
      textX = 36;
    }

    const osIcon = getLocalOsIcon(dev.os?.id, dev.os?.confidence);
    const maxNameChars = compact ? 11 : 12;
    group.append(
      svgEl("text", {
        class: "topo-label-text",
        x: String(textX),
        y: String(compact ? 21 : 22),
        "font-size": compact ? "11.5" : "12",
        "font-weight": "700",
        text: truncate(dev.name, maxNameChars),
      }),
    );

    const sub = anom > 0
      ? `异常 ${anom} 项`
      : dev.addresses && dev.addresses[0]
        ? dev.addresses[0]
        : st.label;

    group.append(
      svgEl("text", {
        class: "topo-sub-text",
        x: String(textX),
        y: String(compact ? 36 : 38),
        "font-size": "10",
        fill: anom > 0 ? "#dc2626" : undefined,
        text: truncate(sub, compact ? 14 : 17),
      }),
    );

    if (!compact && osIcon) {
      group.append(
        svgEl("image", {
          class: `topo-os-icon${osIcon.mono ? " is-mono" : ""}`,
          href: osIcon.src,
          x: String(w - 28),
          y: String(h - 18),
          width: osIcon.wide ? "22" : "12",
          height: "12",
          preserveAspectRatio: "xMidYMid meet",
          opacity: "0.78",
        }),
      );
    }
  }

  g.append(group);
}

function drawEdgeTag(parent, x, y, text, color) {
  const label = truncate(text, 10);
  const w = Math.max(30, label.length * 9 + 12);
  const h = 16;
  parent.append(
    svgEl("rect", {
      class: "topo-tag-bg",
      x: String(x - w / 2),
      y: String(y - h / 2),
      width: String(w),
      height: String(h),
      rx: "8",
      stroke: color,
    }),
    svgEl("text", {
      x: String(x),
      y: String(y + 3.5),
      "text-anchor": "middle",
      "font-size": "9.5",
      "font-weight": "700",
      fill: color,
      text: label,
    }),
  );
}

function truncate(str, max) {
  const s = String(str || "");
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}

function buildMobileMiniOverview(overview, { onSelectDevice, onSelectPath }) {
  const devices = overview?.devices || [];
  const paths = overview?.paths || [];
  const staleAll = isOverviewStale(overview);
  const peers = getOverlayPeers(overview);

  const router = devices.find((d) => (d.kind || "").includes("路由") || d.name.includes("主路由"));
  const mint = devices.find((d) => d.id === "mint") || devices.find((d) => d.group === "服务主机");
  const failedPaths = paths.filter((p) => p.state === "failed");

  const wrap = el("div", { class: "mini-topo-mobile" });

  // Row 1: Remote peers (explicit P2P vs Relay per client)
  if (peers.length > 0) {
    const peerRow = el("div", { class: "mob-topo-row" });
    for (const peer of peers) {
      const tone = staleAll || peer.state === "stale" || peer.mode === "中转" ? "is-warn" : peer.state === "failed" ? "is-err" : peer.state === "ok" ? "is-ok" : "";
      const sub = staleAll || peer.state === "stale"
        ? "过期"
        : peer.state === "ok"
          ? `${peer.mode}${typeof peer.latencyMs === "number" ? ` ${Math.round(peer.latencyMs)}ms` : ""}`
          : checkStateInfo(peer.state).label;
      peerRow.append(
        el("button", {
          type: "button",
          class: `mob-node ${tone}`,
          onClick: () => onSelectPath && onSelectPath(peer.path.id),
        }, [
          el("span", { class: "mob-node-name", text: peer.deviceName }),
          el("span", { class: "mob-node-sub", text: sub }),
        ]),
      );
    }
    wrap.append(
      el("div", { class: "mob-topo-layer-label", text: "远程接入" }),
      peerRow,
      el("div", { class: "mob-topo-arrow", "aria-hidden": "true", text: "↓" }),
    );
  }

  // Row 2: Core gateways
  const coreRow = el("div", { class: "mob-topo-row" });
  for (const d of [router, mint].filter(Boolean)) {
    const st = deviceStateInfo(d.state);
    const anom = deviceAnomalyCount(d);
    const tone = staleAll || d.inventory === "stale" ? "is-warn" : anom > 0 ? "is-err" : st.tone === "ok" ? "is-ok" : "";
    coreRow.append(
      el("button", {
        type: "button",
        class: `mob-node ${tone}`,
        onClick: () => onSelectDevice && onSelectDevice(d.id),
      }, [
        el("span", { class: "mob-node-name", text: d.name }),
        el("span", { class: "mob-node-sub", text: anom > 0 ? `异常 ${anom} 项` : staleAll ? "状态过期" : st.label }),
      ]),
    );
  }
  wrap.append(el("div", { class: "mob-topo-layer-label", text: "核心节点" }), coreRow);

  // Row 3: Active faults or exit target
  wrap.append(el("div", { class: "mob-topo-arrow", "aria-hidden": "true", text: "↓" }));
  const targetRow = el("div", { class: "mob-topo-row" });
  if (failedPaths.length > 0) {
    for (const fp of failedPaths.slice(0, 2)) {
      const fh = getPathFailureHop(fp);
      targetRow.append(
        el("button", {
          type: "button",
          class: "mob-node is-err",
          onClick: () => onSelectPath && onSelectPath(fp.id),
        }, [
          el("span", { class: "mob-node-name", text: fp.name }),
          el("span", { class: "mob-node-sub", text: fh?.detail ? truncate(fh.detail, 18) : "探测失败" }),
        ]),
      );
    }
    // Also surface local DNS 1053 contrast if DNS failed
    const localDns = paths.find((p) => p.id === "dns-local" && p.view === "dns");
    if (localDns && failedPaths.some((p) => p.view === "dns")) {
      const lm = checkStateInfo(localDns.state);
      targetRow.append(
        el("button", {
          type: "button",
          class: `mob-node ${lm.tone === "ok" ? "is-ok" : ""}`,
          onClick: () => onSelectPath && onSelectPath(localDns.id),
        }, [
          el("span", { class: "mob-node-name", text: localDns.name }),
          el("span", { class: "mob-node-sub", text: lm.label }),
        ]),
      );
    }
  } else {
    const exitPath = paths.find((p) => p.serviceId === "wan" || (p.hops || []).some((h) => h.label.includes("互联网")));
    const exTone = staleAll ? "is-warn" : exitPath?.state === "ok" ? "is-ok" : "";
    const exSub = staleAll ? "已过期" : exitPath ? checkStateInfo(exitPath.state).label : "未测";
    targetRow.append(
      el("button", {
        type: "button",
        class: `mob-node ${exTone}`,
        onClick: () => exitPath && onSelectPath && onSelectPath(exitPath.id),
      }, [
        el("span", { class: "mob-node-name", text: "互联网出口" }),
        el("span", { class: "mob-node-sub", text: exSub }),
      ]),
    );
  }
  wrap.append(el("div", { class: "mob-topo-layer-label", text: failedPaths.length > 0 ? "异常与对照" : "出口状态" }), targetRow);
  return wrap;
}

export function renderMiniTopology(container, { overview, onSelectDevice, onSelectPath }) {
  clear(container);
  const devices = overview?.devices || [];
  const links = overview?.links || [];
  const paths = overview?.paths || [];

  if (devices.length === 0) {
    container.append(el("div", { class: "topo-empty-inline", text: "暂无拓扑数据" }));
    return;
  }

  // Mobile vertical summary (shown <= 640px; zero horizontal overflow)
  container.append(buildMobileMiniOverview(overview, { onSelectDevice, onSelectPath }));

  // Desktop SVG overview (shown > 640px; fits cleanly in 1055px without clipping)
  const scoreMap = new Map(devices.map((d) => [d.id, 0]));
  for (const p of paths) {
    const bump = p.state === "failed" ? 10 : p.state === "stale" ? 5 : 2;
    if (p.from && scoreMap.has(p.from)) scoreMap.set(p.from, scoreMap.get(p.from) + bump);
    for (const h of p.hops || []) {
      if (h.deviceId && scoreMap.has(h.deviceId)) scoreMap.set(h.deviceId, scoreMap.get(h.deviceId) + bump);
    }
  }
  for (const d of devices) {
    if (d.group === "网络设备") scoreMap.set(d.id, scoreMap.get(d.id) + 6);
    if (d.group === "远程节点") scoreMap.set(d.id, scoreMap.get(d.id) + 5);
    if (deviceAnomalyCount(d) > 0) scoreMap.set(d.id, scoreMap.get(d.id) + 12);
  }

  const pickByGroup = (groups, limit) =>
    devices
      .filter((d) => groups.includes(d.group))
      .sort((a, b) => (scoreMap.get(b.id) || 0) - (scoreMap.get(a.id) || 0))
      .slice(0, limit);

  const col0 = pickByGroup(["远程节点"], 2);
  const col1 = pickByGroup(["个人终端"], 1);
  const col2 = pickByGroup(["网络设备"], 3);
  const col3 = pickByGroup(["服务主机"], 2);

  const colDefs = [col0, col1, col2, col3].filter((c) => c.length > 0);
  const chosenIds = new Set(colDefs.flat().map((d) => d.id));

  const virtualExit = paths.some((p) => (p.view === "route" || p.view === "dns") && p.target);
  const maxRows = Math.max(1, ...colDefs.map((c) => c.length));
  const nodeW = 148;
  const nodeH = 46;
  const colGap = 44;
  const rowGap = 14;
  const padX = 12;
  const padY = 14;

  const totalCols = colDefs.length + (virtualExit ? 1 : 0);
  const width = padX * 2 + colDefs.length * nodeW + (virtualExit ? 114 : 0) + (totalCols - 1) * colGap;
  const height = Math.max(122, padY * 2 + maxRows * nodeH + (maxRows - 1) * rowGap);

  const nodes = [];
  const nodeMap = new Map();

  colDefs.forEach((list, ci) => {
    const colHeight = list.length * nodeH + (list.length - 1) * rowGap;
    const startY = (height - colHeight) / 2;
    const x = padX + ci * (nodeW + colGap);
    list.forEach((dev, ri) => {
      const n = { id: dev.id, device: dev, x, y: startY + ri * (nodeH + rowGap), w: nodeW, h: nodeH, isVirtual: false };
      nodes.push(n);
      nodeMap.set(n.id, n);
    });
  });

  let exitNodeId = null;
  if (virtualExit) {
    exitNodeId = "__virtual_exit__";
    const anyFail = paths.some((p) => (p.view === "route" || p.view === "dns") && p.state === "failed");
    const anyStale = paths.some((p) => (p.view === "route" || p.view === "dns") && p.state === "stale");
    const x = padX + colDefs.length * (nodeW + colGap);
    const vNode = {
      id: exitNodeId,
      label: "出口 / 解析目标",
      isVirtual: true,
      tone: anyFail ? "err" : anyStale ? "warn" : "ok",
      x,
      y: height / 2 - 18,
      w: 114,
      h: 36,
    };
    nodes.push(vNode);
    nodeMap.set(exitNodeId, vNode);
  }

  const svg = svgEl("svg", {
    class: "topo-svg topo-svg-mini mini-topo-desktop",
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": "核心网络概况简图",
  });
  const defs = svgEl("defs");
  appendMarkers(defs);
  svg.append(defs);

  const edgeLayer = svgEl("g");
  const nodeLayer = svgEl("g");
  svg.append(edgeLayer, nodeLayer);

  // Draw links between chosen nodes
  const drawn = new Set();
  for (const l of links) {
    const a = nodeMap.get(l.from);
    const b = nodeMap.get(l.to);
    if (!a || !b) continue;
    const key = pathSegmentKey(a.id, b.id);
    if (drawn.has(key)) continue;
    drawn.add(key);

    const st = edgeStyle(l.evidence, null);
    const ax = a.x <= b.x ? a.x + a.w : a.x;
    const ay = a.y + a.h / 2;
    const bx = a.x <= b.x ? b.x : b.x + b.w;
    const by = b.y + b.h / 2;
    edgeLayer.append(
      svgEl("path", {
        d: cubicPath(ax, ay, bx, by, 0),
        fill: "none",
        stroke: st.color,
        "stroke-width": String(st.width),
        "stroke-dasharray": st.dash || null,
        opacity: "0.72",
      }),
    );
  }

  // Highlight anomalous/stale or overlay paths (prioritize failed > stale > relay > direct for clean non-overlapping tags)
  const highlightPaths = paths
    .filter((p) => p.state === "failed" || p.state === "stale" || p.view === "overlay" || p.view === "dns")
    .sort((a, b) => {
      const rank = (x) => (x.state === "failed" ? 0 : x.state === "stale" ? 1 : x.name.includes("中转") ? 2 : 3);
      return rank(a) - rank(b);
    })
    .slice(0, 4);
  const drawnMiniLabels = new Set();
  highlightPaths.forEach((p, idx) => {
    const seq = [];
    if (p.from && chosenIds.has(p.from)) seq.push(p.from);
    for (const h of p.hops || []) {
      if (h.deviceId && chosenIds.has(h.deviceId) && seq[seq.length - 1] !== h.deviceId) seq.push(h.deviceId);
    }
    if (exitNodeId && (p.view === "route" || p.view === "dns")) seq.push(exitNodeId);
    if (seq.length < 2) return;

    const st = edgeStyle(p.state === "failed" || p.state === "ok" ? "probed" : "unknown", p.state);
    const g = svgEl("g", {
      class: "topo-edge",
      onClick: () => onSelectPath && onSelectPath(p.id),
    });

    for (let i = 0; i < seq.length - 1; i++) {
      const a = nodeMap.get(seq[i]);
      const b = nodeMap.get(seq[i + 1]);
      if (!a || !b) continue;
      const ax = a.x <= b.x ? a.x + a.w : a.x;
      const ay = a.y + a.h / 2 + (idx % 2 === 0 ? -4 : 4);
      const bx = a.x <= b.x ? b.x : b.x + b.w;
      const by = b.y + b.h / 2 + (idx % 2 === 0 ? -4 : 4);
      g.append(
        svgEl("path", {
          d: cubicPath(ax, ay, bx, by, (idx - 1) * 10),
          fill: "none",
          stroke: st.color,
          "stroke-width": String(p.state === "failed" ? 2.6 : 2.0),
          "stroke-dasharray": st.dash || null,
          "marker-end": `url(#arrow-${st.marker})`,
        }),
      );
      if (i === 0 && (p.state === "failed" || p.state === "stale" || p.view === "overlay")) {
        const tag = p.state === "failed"
          ? `${TOPO_VIEW_LABELS[p.view] || ""}异常`
          : p.state === "stale"
            ? "过期"
            : p.name.includes("中转")
              ? "中转"
              : "直连/组网";
        const mx = (ax + bx) / 2;
        const my = (ay + by) / 2 + (idx % 2 === 0 ? -10 : 12);
        const key = `${Math.round(mx / 52)}_${Math.round(my / 26)}`;
        if (!drawnMiniLabels.has(key)) {
          drawnMiniLabels.add(key);
          drawEdgeTag(g, mx, my, tag, st.color);
        }
      }
    }
    edgeLayer.append(g);
  });

  // Draw nodes
  for (const n of nodes) {
    drawNodeBox(nodeLayer, n, {
      isSelected: false,
      isDimmed: false,
      compact: true,
      onClick: (node) => {
        if (!node.isVirtual && onSelectDevice) {
          onSelectDevice(node.id);
        } else if (node.isVirtual && onSelectPath) {
          const targetPath = highlightPaths[0] || paths[0];
          if (targetPath) onSelectPath(targetPath.id);
        }
      },
    });
  }

  container.append(svg);
}

export function renderFullTopology(container, inspector, {
  overview,
  layer,
  selectedDeviceId,
  selectedPathId,
  onSelectDevice,
  onSelectPath,
  onOpenDeviceDetail,
  onOpenServiceDetail,
}) {
  clear(container);
  clear(inspector);

  const devices = overview?.devices || [];
  const links = overview?.links || [];
  const allPaths = overview?.paths || [];

  if (devices.length === 0) {
    container.append(el("div", { class: "state-panel state-panel-inset" }, [
      el("h3", { text: "暂无网络拓扑数据" }),
      el("p", { text: "接入设备清单与路径观测后，这里将展示分层交互拓扑图。" }),
    ]));
    inspector.append(el("h3", { class: "inspector-title", text: "路径与节点详情" }), el("div", { class: "meta-row", text: "当前无可用数据。" }));
    return;
  }

  // Filter paths by layer
  const visiblePaths = allPaths.filter((p) => {
    if (layer === "all") return true;
    if (layer === "access") return false;
    if (layer === "proxy") return p.view === "proxy" || p.view === "dns";
    return p.view === layer;
  });

  const showLinks = layer === "all" || layer === "access";

  // Group into clear architectural columns so upstream/downstream/relay are legible in one view
  const colSpecs = [
    { key: "remote", title: "远程节点", devices: devices.filter((d) => d.group === "远程节点") },
    { key: "client", title: "终端与智能设备", devices: devices.filter((d) => d.group === "个人终端" || d.group === "智能设备") },
    { key: "network", title: "网络设备 / 网关", devices: devices.filter((d) => d.group === "网络设备") },
    { key: "host", title: "服务主机 / 存储", devices: devices.filter((d) => d.group === "服务主机") },
  ].filter((c) => c.devices.length > 0);

  // Virtual target nodes for visible paths whose target does not match any device name/id
  const targetNodeIdMap = new Map();
  const virtualTargets = new Map();
  for (const p of visiblePaths) {
    if (!p.target) continue;
    const tKey = p.target;
    if (!virtualTargets.has(tKey)) {
      virtualTargets.set(tKey, {
        id: `__target__:${virtualTargets.size}`,
        label: tKey,
        state: p.state,
      });
    } else if (p.state === "failed") {
      virtualTargets.get(tKey).state = "failed";
    }
    targetNodeIdMap.set(p.id, virtualTargets.get(tKey).id);
  }
  const virtualList = Array.from(virtualTargets.values()).slice(0, 6);

  const nodeW = 148;
  const nodeH = 52;
  const colGap = 46;
  const rowGap = 16;
  const topPad = 40;
  const botPad = 20;
  const sidePad = 14;
  const targetW = 162;

  const maxRows = Math.max(1, ...colSpecs.map((c) => c.devices.length), virtualList.length);
  const width = sidePad * 2 + colSpecs.length * nodeW + (virtualList.length > 0 ? targetW : 0) + (colSpecs.length + (virtualList.length > 0 ? 1 : 0) - 1) * colGap;
  const height = Math.max(350, topPad + botPad + maxRows * nodeH + (maxRows - 1) * rowGap);

  const nodeMap = new Map();
  const nodes = [];
  const colHeaders = [];

  colSpecs.forEach((col, ci) => {
    const x = sidePad + ci * (nodeW + colGap);
    colHeaders.push({ x: x + nodeW / 2, title: col.title });
    const colH = col.devices.length * nodeH + (col.devices.length - 1) * rowGap;
    const startY = topPad + (height - topPad - botPad - colH) / 2;
    col.devices.forEach((dev, ri) => {
      const n = { id: dev.id, device: dev, x, y: startY + ri * (nodeH + rowGap), w: nodeW, h: nodeH, isVirtual: false };
      nodes.push(n);
      nodeMap.set(n.id, n);
    });
  });

  if (virtualList.length > 0) {
    const x = sidePad + colSpecs.length * (nodeW + colGap);
    colHeaders.push({ x: x + targetW / 2, title: "服务 / 出口目标" });
    const vh = 36;
    const vGap = 18;
    const colH = virtualList.length * vh + (virtualList.length - 1) * vGap;
    const startY = topPad + (height - topPad - botPad - colH) / 2;
    virtualList.forEach((vt, ri) => {
      const n = {
        id: vt.id,
        label: vt.label,
        isVirtual: true,
        tone: vt.state === "failed" ? "err" : vt.state === "stale" ? "warn" : vt.state === "ok" ? "ok" : "muted",
        x,
        y: startY + ri * (vh + vGap),
        w: targetW,
        h: vh,
      };
      nodes.push(n);
      nodeMap.set(n.id, n);
    });
  }

  const nodeIds = new Set(nodeMap.keys());
  const activePath = visiblePaths.find((p) => p.id === selectedPathId) || allPaths.find((p) => p.id === selectedPathId) || null;

  // Determine highlighted nodes & edges
  const highlightedNodeIds = new Set();
  const hasSelection = Boolean(selectedDeviceId || activePath);

  if (activePath) {
    const resolved = resolvePathEdges(activePath, nodeIds, targetNodeIdMap);
    for (const id of resolved.seq) highlightedNodeIds.add(id);
  } else if (selectedDeviceId) {
    highlightedNodeIds.add(selectedDeviceId);
    if (showLinks) {
      for (const l of links) {
        if (l.from === selectedDeviceId) highlightedNodeIds.add(l.to);
        if (l.to === selectedDeviceId) highlightedNodeIds.add(l.from);
      }
    }
    for (const p of visiblePaths) {
      const involved = p.from === selectedDeviceId || (p.hops || []).some((h) => h.deviceId === selectedDeviceId);
      if (involved) {
        const resolved = resolvePathEdges(p, nodeIds, targetNodeIdMap);
        for (const id of resolved.seq) highlightedNodeIds.add(id);
      }
    }
  }

  const svg = svgEl("svg", {
    class: "topo-svg topo-svg-full",
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": "分层交互式网络拓扑图",
  });
  const defs = svgEl("defs");
  appendMarkers(defs);
  svg.append(defs);

  // Column labels
  const headerLayer = svgEl("g");
  for (const ch of colHeaders) {
    headerLayer.append(
      svgEl("text", {
        x: String(ch.x),
        y: "22",
        "text-anchor": "middle",
        "font-size": "11.5",
        "font-weight": "700",
        fill: "var(--text-muted)",
        text: ch.title,
      }),
    );
  }
  svg.append(headerLayer);

  const linkLayer = svgEl("g");
  const pathLayer = svgEl("g");
  const nodeLayer = svgEl("g");
  svg.append(linkLayer, pathLayer, nodeLayer);

  // Access links
  if (showLinks) {
    for (const l of links) {
      const a = nodeMap.get(l.from);
      const b = nodeMap.get(l.to);
      if (!a || !b) continue;

      const isRelevant = !hasSelection || (
        activePath
          ? highlightedNodeIds.has(l.from) && highlightedNodeIds.has(l.to)
          : l.from === selectedDeviceId || l.to === selectedDeviceId
      );
      const st = edgeStyle(l.evidence, null);
      const ax = a.x <= b.x ? a.x + a.w : a.x;
      const ay = a.y + a.h / 2;
      const bx = a.x <= b.x ? b.x : b.x + b.w;
      const by = b.y + b.h / 2;

      const g = svgEl("g", {
        class: `topo-edge${hasSelection && !isRelevant ? " is-dimmed" : ""}`,
        onClick: () => onSelectDevice && onSelectDevice(l.from),
      });
      g.append(
        svgEl("title", {
          text: `${l.label || "接入"} · ${evidenceInfo(l.evidence).label} · ${displayOrDash(l.source, "未注明")} · ${l.at ? formatTime(l.at) : "时间未知"}`,
        }),
      );
      g.append(
        svgEl("path", {
          d: cubicPath(ax, ay, bx, by, 0),
          fill: "none",
          stroke: st.color,
          "stroke-width": String(isRelevant && hasSelection ? 2.4 : 1.5),
          "stroke-dasharray": st.dash || null,
          opacity: isRelevant ? "0.75" : "0.25",
        }),
      );
      linkLayer.append(g);
    }
  }

  // Logical paths (route / proxy / dns / overlay)
  const drawnFullLabels = new Set();
  visiblePaths.forEach((p, idx) => {
    const resolved = resolvePathEdges(p, nodeIds, targetNodeIdMap);
    if (resolved.segments.length === 0) return;

    const isSelectedPath = activePath && activePath.id === p.id;
    const touchesDevice = selectedDeviceId && (p.from === selectedDeviceId || (p.hops || []).some((h) => h.deviceId === selectedDeviceId));
    const isRelevant = !hasSelection || isSelectedPath || (!activePath && touchesDevice);
    const curveOffset = ((idx % 5) - 2) * 14;

    const g = svgEl("g", {
      class: `topo-edge${hasSelection && !isRelevant ? " is-dimmed" : ""}`,
      onClick: () => onSelectPath && onSelectPath(p.id),
    });
    g.append(svgEl("title", { text: `${p.name}（${checkStateInfo(p.state).label}）` }));

    resolved.segments.forEach((seg, si) => {
      const a = nodeMap.get(seg.from);
      const b = nodeMap.get(seg.to);
      if (!a || !b) return;
      const st = edgeStyle(seg.evidence, seg.state);
      const ax = a.x <= b.x ? a.x + a.w : a.x;
      const ay = a.y + a.h / 2 + curveOffset * 0.25;
      const bx = a.x <= b.x ? b.x : b.x + b.w;
      const by = b.y + b.h / 2 + curveOffset * 0.25;
      const d = cubicPath(ax, ay, bx, by, curveOffset);

      g.append(
        svgEl("path", {
          d,
          fill: "none",
          stroke: st.color,
          "stroke-width": String(isSelectedPath ? 3.2 : seg.state === "failed" ? 2.6 : 2.0),
          "stroke-dasharray": st.dash || null,
          "marker-end": `url(#arrow-${st.marker})`,
        }),
      );

      // Show short label for failed/stale/relay/selected paths
      if (isSelectedPath || seg.state === "failed" || seg.isRelay || (layer !== "all" && si === 0)) {
        const mx = (ax + bx) / 2;
        const my = (ay + by) / 2 + curveOffset * 0.45 - 6;
        const tag = seg.segLabel
          ? seg.segLabel
          : seg.state === "failed"
            ? "故障"
            : seg.state === "stale"
              ? "过期"
              : seg.isRelay
                ? "中转"
                : p.view === "overlay"
                  ? "直连/P2P"
                  : p.protocol || TOPO_VIEW_LABELS[p.view] || "";
        if (tag) {
          const lKey = `${Math.round(mx / 52)}_${Math.round(my / 24)}`;
          if (isSelectedPath || !drawnFullLabels.has(lKey)) {
            drawnFullLabels.add(lKey);
            drawEdgeTag(g, mx, my, tag, st.color);
          }
        }
      }
    });

    pathLayer.append(g);
  });

  // Draw all nodes
  for (const n of nodes) {
    const isSel = (!n.isVirtual && n.id === selectedDeviceId) || (activePath && highlightedNodeIds.has(n.id));
    const isDim = hasSelection && !highlightedNodeIds.has(n.id);
    drawNodeBox(nodeLayer, n, {
      isSelected: Boolean(isSel),
      isDimmed: Boolean(isDim),
      compact: false,
      onClick: (node) => {
        if (!node.isVirtual && onSelectDevice) {
          onSelectDevice(node.id);
        }
      },
    });
  }

  container.append(svg);

  // Scroll canvas so selected target / fault endpoint is immediately visible on narrow viewports
  if (hasSelection && container.scrollWidth > container.clientWidth) {
    let focusX = null;
    if (activePath) {
      const vtId = targetNodeIdMap.get(activePath.id);
      const focusNode = (vtId && nodeMap.get(vtId)) || nodeMap.get("mint") || Array.from(highlightedNodeIds).map((i) => nodeMap.get(i)).filter(Boolean).pop();
      if (focusNode) focusX = focusNode.x + focusNode.w;
    } else if (selectedDeviceId && nodeMap.has(selectedDeviceId)) {
      const fn = nodeMap.get(selectedDeviceId);
      focusX = fn.x + fn.w / 2;
    }
    if (focusX !== null) {
      const scale = svg.getBoundingClientRect().width / width || 1;
      const targetScroll = Math.max(0, focusX * scale - container.clientWidth + 32);
      container.scrollLeft = targetScroll;
    }
  }

  // Render inspector panel
  renderTopologyInspector(inspector, {
    overview,
    visiblePaths,
    activePath,
    selectedDeviceId,
    onSelectPath,
    onSelectDevice,
    onOpenDeviceDetail,
    onOpenServiceDetail,
  });
}

function renderTopologyInspector(inspector, {
  overview,
  visiblePaths,
  activePath,
  selectedDeviceId,
  onSelectPath,
  onSelectDevice,
  onOpenDeviceDetail,
  onOpenServiceDetail,
}) {
  const deviceMap = new Map((overview.devices || []).map((d) => [d.id, d]));

  if (activePath) {
    const st = checkStateInfo(activePath.state);
    inspector.append(
      el("div", { class: "drawer-section-head" }, [
        el("h3", { class: "inspector-title", text: "路径追踪" }),
        el("button", { type: "button", class: "text-btn", text: "返回列表", onClick: () => onSelectPath(null) }),
      ]),
      el("div", { class: "kv-grid" }, [
        el("div", { class: "kv-item is-full" }, [
          el("div", { class: "kv-label", text: "路径名称" }),
          el("div", { class: "kv-val is-strong", text: activePath.name }),
        ]),
        el("div", { class: "kv-item" }, [
          el("div", { class: "kv-label", text: "状态" }),
          el("span", { class: `badge ${st.tone === "ok" ? "is-ok" : st.tone === "err" ? "is-err" : st.tone === "warn" ? "is-warn" : ""}`, text: st.label }),
        ]),
        el("div", { class: "kv-item" }, [
          el("div", { class: "kv-label", text: "视图 / 协议" }),
          el("div", { class: "kv-val mono", text: `${TOPO_VIEW_LABELS[activePath.view] || activePath.view} · ${displayOrDash(activePath.protocol, "—")}` }),
        ]),
        el("div", { class: "kv-item is-full" }, [
          el("div", { class: "kv-label", text: "目标" }),
          el("div", { class: "kv-val mono", text: displayOrDash(activePath.target, "未知") }),
        ]),
        el("div", { class: "kv-item is-full" }, [
          el("div", { class: "kv-label", text: "观测时间" }),
          el("div", { class: "kv-val mono", text: activePath.at ? formatDateTime(activePath.at) : "未知" }),
        ]),
      ]),
      el("h4", { class: "drawer-section-title", text: "逐跳证据" }),
      renderHopChain(activePath, {
        overview,
        onOpenDevice: onOpenDeviceDetail,
      }),
    );

    if (activePath.serviceId) {
      const owner = overview.devices.find((d) => (d.services || []).some((s) => s.id === activePath.serviceId));
      if (owner) {
        inspector.append(
          el("button", {
            type: "button",
            class: "alert-btn",
            text: "打开关联服务详情 →",
            onClick: () => onOpenServiceDetail(owner.id, activePath.serviceId),
          }),
        );
      }
    }
    return;
  }

  if (selectedDeviceId && deviceMap.has(selectedDeviceId)) {
    const dev = deviceMap.get(selectedDeviceId);
    const st = deviceStateInfo(dev.state);
    inspector.append(
      el("div", { class: "drawer-section-head" }, [
        el("h3", { class: "inspector-title", text: dev.name }),
        el("span", { class: `badge ${st.tone === "ok" ? "is-ok" : st.tone === "err" ? "is-err" : st.tone === "warn" ? "is-warn" : ""}`, text: st.label }),
      ]),
      el("div", { class: "meta-row" }, [
        dev.addresses[0] ? el("span", { class: "mono", text: dev.addresses[0] }) : null,
        dev.connection ? el("span", { text: `· ${dev.connection}` }) : null,
      ]),
      el("button", {
        type: "button",
        class: "alert-btn",
        text: `打开设备详情与服务 (${dev.services.length} 项) →`,
        onClick: () => onOpenDeviceDetail(dev.id),
      }),
    );

    const devLinks = (overview.links || []).filter((l) => l.from === dev.id || l.to === dev.id);
    if (devLinks.length > 0) {
      inspector.append(el("h4", { class: "drawer-section-title", text: `接入关系（${devLinks.length}）` }));
      for (const l of devLinks) {
        const otherId = l.from === dev.id ? l.to : l.from;
        const other = deviceMap.get(otherId);
        const ev = evidenceInfo(l.evidence);
        inspector.append(
          el("button", {
            type: "button",
            class: "path-card",
            onClick: () => onSelectDevice(otherId),
          }, [
            el("div", { class: "path-card-head" }, [
              el("span", { class: "path-card-name", text: `⇄ ${other ? other.name : otherId}` }),
              el("span", { class: "badge", text: ev.label }),
            ]),
            el("div", {
              class: "path-card-meta",
              text: `${l.label || "连接"} · ${displayOrDash(l.source, "未注明")} · ${l.at ? formatTime(l.at) : "时间未知"}`,
            }),
          ]),
        );
      }
    }

    const devPaths = (overview.paths || []).filter(
      (p) => p.from === dev.id || (p.hops || []).some((h) => h.deviceId === dev.id),
    );
    inspector.append(el("h4", { class: "drawer-section-title", text: `相关路径（${devPaths.length}）` }));
    if (devPaths.length === 0) {
      inspector.append(el("div", { class: "meta-row", text: "该设备暂无已登记的路由/代理/组网路径。" }));
    } else {
      for (const p of devPaths) {
        inspector.append(buildPathCard(p, onSelectPath));
      }
    }
    return;
  }

  // Default overview list in inspector (anomalous first!)
  inspector.append(
    el("h3", { class: "inspector-title", text: "路径列表" }),
    el("div", { class: "meta-row", text: "点击任意节点跟踪其接入与路径，或点选一条路径查看逐跳证据。" }),
  );
  const sorted = [...visiblePaths].sort((a, b) => {
    const rank = (s) => (s === "failed" ? 0 : s === "stale" ? 1 : s === "unknown" ? 2 : 3);
    return rank(a.state) - rank(b.state);
  });
  if (sorted.length === 0) {
    inspector.append(el("div", { class: "meta-row", text: "当前视图层无独立路径，点击节点查看接入关系。" }));
  } else {
    for (const p of sorted) {
      inspector.append(buildPathCard(p, onSelectPath));
    }
  }
}

function buildPathCard(p, onSelectPath) {
  const pm = checkStateInfo(p.state);
  return el(
    "button",
    {
      type: "button",
      class: `path-card${pm.tone === "err" ? " is-err" : ""}`,
      onClick: () => onSelectPath(p.id),
    },
    [
      el("div", { class: "path-card-head" }, [
        el("span", { class: "path-card-name", text: p.name }),
        el("span", { class: `badge ${pm.tone === "ok" ? "is-ok" : pm.tone === "err" ? "is-err" : pm.tone === "warn" ? "is-warn" : ""}`, text: pm.label }),
      ]),
      el("div", {
        class: "path-card-meta",
        text: `${TOPO_VIEW_LABELS[p.view] || p.view} · ${p.protocol || "—"} → ${displayOrDash(p.target, "未知")}`,
      }),
    ],
  );
}

// ================= v0.5.0 INTERACTIVE 2D LAYERED TOPOLOGY VIEW =================

export const TOPOLOGY_2D_LAYERS = Object.freeze([
  { key: "all", label: "全部" },
  { key: "access", label: "接入" },
  { key: "route", label: "路由" },
  { key: "proxy", label: "代理·DNS" },
  { key: "overlay", label: "远端组网" },
]);

const TOPO_CORE_ROLES = new Set(["main_router", "proxy_node", "dns_server", "switch", "ap"]);

function classify2DZone(device, overview) {
  if (!device || typeof device !== "object") return "lan";
  const roles = Array.isArray(device.networkRoles) ? device.networkRoles : [];
  const hasRole = (set) => roles.some((r) => r && set.has(r.role) && r.confirmation !== "rejected");
  const kind = String(device.kind || "");

  if (hasRole(TOPO_CORE_ROLES)) return "core";
  if (device.group === "核心网络" || device.group === "网络设备") return "core";
  if (/主路由|旁路由|路由|网关|交换机|access.?point|\bap\b/i.test(kind)) return "core";

  // Remote projected nodes or EasyTier overlay peers go to the left column
  if (device.isProjected || device.easytierPeer || device.group === "远程节点") return "remote";
  if (hasRole(new Set(["overlay_node"]))) return "remote";

  // Any host acting as proxy/overlay/route hub with multiple overlay/proxy links belongs in core
  const links = Array.isArray(overview?.links) ? overview.links : [];
  const hubHits = links.filter(
    (l) => (l.from === device.id || l.to === device.id) && (l.layer === "proxy" || l.layer === "overlay"),
  );
  if (hubHits.length >= 2) return "core";

  return "lan";
}

function edgeMatchesLayer(edge, layer) {
  if (!layer || layer === "all") return true;
  if (layer === "proxy") return edge.kind === "proxy" || edge.kind === "dns";
  if (layer === "access") return edge.kind === "access" || edge.kind === "manual";
  return edge.kind === layer;
}

function shortenLabel(text, maxLen = 20) {
  const s = String(text || "").trim();
  if (s.length <= maxLen) return s;
  return `${s.slice(0, maxLen - 1)}…`;
}

/**
 * Pure DOM-free layout engine for the v0.5.0 2D troubleshooting topology tab.
 * Semantic columns: 远端节点 (left) ↔ 核心网络 / 旁路网关 (center) ↔ 局域网终端 (right).
 */
export function compute2DTopologyLayout(overview, { layer = "all", hideOfflineUnknown = true } = {}) {
  const allDevices = Array.isArray(overview?.devices) ? overview.devices : [];
  const rawLinks = Array.isArray(overview?.links) ? overview.links : [];
  const hiddenOfflineCount = hideOfflineUnknown ? countHiddenOfflineUnknown(overview) : 0;

  const visibleDevices = allDevices.filter(
    (d) => d && d.id && !isHiddenOfflineUnknown(d, overview, hideOfflineUnknown),
  );

  const buckets = { remote: [], core: [], lan: [] };
  for (const dev of visibleDevices) {
    const z = classify2DZone(dev, overview);
    buckets[z].push(dev);
  }

  // Sort online devices first, then by anomaly count desc, then display name
  const sortDevices = (list) => {
    list.sort((a, b) => {
      const aOn = isDeviceTrulyOnline(a, overview) ? 0 : 1;
      const bOn = isDeviceTrulyOnline(b, overview) ? 0 : 1;
      if (aOn !== bOn) return aOn - bOn;
      const aErr = deviceAnomalyCount(a);
      const bErr = deviceAnomalyCount(b);
      if (aErr !== bErr) return bErr - aErr;
      return resolveDeviceDisplayName(a).localeCompare(resolveDeviceDisplayName(b), "zh-CN");
    });
  };
  sortDevices(buckets.remote);
  sortDevices(buckets.core);
  sortDevices(buckets.lan);

  const NODE_H = 68;
  const NODE_GAP = 16;
  const ZONE_PAD_TOP = 64;
  const ZONE_PAD_BOTTOM = 28;
  const TOP_MARGIN = 24;
  const BOTTOM_MARGIN = 24;

  const maxRows = Math.max(1, buckets.remote.length, buckets.core.length, buckets.lan.length);
  const contentH = maxRows * NODE_H + Math.max(0, maxRows - 1) * NODE_GAP;
  const zoneH = Math.max(360, ZONE_PAD_TOP + contentH + ZONE_PAD_BOTTOM);
  const width = 1160;
  const height = TOP_MARGIN + zoneH + BOTTOM_MARGIN;

  const zoneSpecs = [
    { key: "remote", title: "远端节点", subtitle: "组网对端 / 中继节点", x: 32, w: 260, nodeW: 224 },
    { key: "core", title: "核心网络 / 旁路网关", subtitle: "主路由 · 代理 · DNS", x: 432, w: 296, nodeW: 256 },
    { key: "lan", title: "局域网终端", subtitle: "主机 · 终端 · 智能设备", x: 868, w: 260, nodeW: 224 },
  ];

  const nodes = [];
  const nodeMap = new Map();
  const zones = zoneSpecs.map((spec) => {
    const items = buckets[spec.key];
    const totalItemsH = items.length * NODE_H + Math.max(0, items.length - 1) * NODE_GAP;
    const startY = TOP_MARGIN + ZONE_PAD_TOP + Math.max(0, (contentH - totalItemsH) / 2);
    const nodeX = spec.x + Math.round((spec.w - spec.nodeW) / 2);

    items.forEach((dev, idx) => {
      const y = Math.round(startY + idx * (NODE_H + NODE_GAP));
      const online = isDeviceTrulyOnline(dev, overview);
      const anom = deviceAnomalyCount(dev);
      const stale = deviceHasStale(dev);
      const ip = dev.easytierPeer?.ipv4
        ? String(dev.easytierPeer.ipv4)
        : Array.isArray(dev.addresses) && dev.addresses[0]
          ? String(dev.addresses[0])
          : "无地址";
      const roleLabel = dev.isProjected
        ? (dev.easytierPeer?.isP2p ? "组网 P2P" : "组网对端")
        : dev.kind || dev.group || "终端";
      const tone = anom > 0 ? "err" : stale ? "warn" : online ? "ok" : "muted";
      const node = {
        id: dev.id,
        device: dev,
        zone: spec.key,
        x: nodeX,
        y,
        w: spec.nodeW,
        h: NODE_H,
        cx: nodeX + spec.nodeW / 2,
        cy: y + NODE_H / 2,
        online,
        tone,
        anomCount: anom,
        stale,
        displayName: resolveDeviceDisplayName(dev),
        roleLabel,
        ip,
      };
      nodes.push(node);
      nodeMap.set(node.id, node);
    });

    return {
      key: spec.key,
      title: spec.title,
      subtitle: spec.subtitle,
      x: spec.x,
      y: TOP_MARGIN,
      w: spec.w,
      h: zoneH,
      count: items.length,
    };
  });

  // Track parallel edge pairs to separate curves & pill labels cleanly
  const pairCounts = new Map();
  const edges = [];
  rawLinks.forEach((link, idx) => {
    const src = nodeMap.get(link.from);
    const dst = nodeMap.get(link.to);
    if (!src || !dst || src.id === dst.id) return;
    const style = computeLinkVisualStyle(link);
    const isError = link.state === "failed" || link.evidence === "failed";
    const edge = {
      id: link.id || `edge-${idx}`,
      from: src.id,
      to: dst.id,
      layer: style.layer,
      kind: style.kind,
      labelText: style.labelText || (style.kind === "route" ? "默认出口" : ""),
      cssColor: isError ? "#dc2626" : style.cssColor,
      dashed: isError ? false : style.dashed,
      isRelay: style.isRelay,
      isError,
      evidence: link.evidence || "unknown",
      latencyMs: typeof link.latencyMs === "number" ? link.latencyMs : null,
      raw: link,
    };
    if (!edgeMatchesLayer(edge, layer)) return;
    const pKey = [edge.from, edge.to].sort().join("::");
    const pIdx = pairCounts.get(pKey) || 0;
    pairCounts.set(pKey, pIdx + 1);
    edge.pairIndex = pIdx;
    edges.push(edge);
  });

  return { width, height, zones, nodes, edges, hiddenOfflineCount };
}

function appendTopo2DMarkers(defs) {
  const palette = [
    ["ok", "#059669"],
    ["route", "#2563eb"],
    ["proxy", "#7c3aed"],
    ["overlay", "#0d9488"],
    ["relay", "#d97706"],
    ["err", "#dc2626"],
    ["muted", "#64748b"],
  ];
  for (const [key, color] of palette) {
    const m = svgEl("marker", {
      id: `topo2d-arrow-${key}`,
      viewBox: "0 0 10 10",
      refX: "8.5",
      refY: "5",
      markerWidth: "6",
      markerHeight: "6",
      orient: "auto-start-reverse",
    });
    m.append(svgEl("path", { d: "M 0 1.5 L 10 5 L 0 8.5 z", fill: color }));
    defs.append(m);
  }
}

function markerKeyFor2DEdge(edge) {
  if (edge.isError) return "err";
  if (edge.isRelay) return "relay";
  if (edge.cssColor === "#7c3aed") return "proxy";
  if (edge.cssColor === "#0d9488") return "overlay";
  if (edge.cssColor === "#2563eb") return "route";
  if (edge.cssColor === "#059669") return "ok";
  return "muted";
}

function compute2DEdgeGeometry(src, dst, pairIndex = 0) {
  const offset = pairIndex === 0 ? 0 : (pairIndex % 2 === 1 ? 1 : -1) * Math.ceil(pairIndex / 2) * 26;
  if (src.zone === dst.zone) {
    // Same-column vertical arc to the right (or left for lan column)
    const side = src.zone === "lan" ? -1 : 1;
    const x1 = side > 0 ? src.x + src.w : src.x;
    const x2 = side > 0 ? dst.x + dst.w : dst.x;
    const y1 = src.cy + offset * 0.25;
    const y2 = dst.cy + offset * 0.25;
    const bend = (56 + Math.abs(offset)) * side;
    const d = `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 + bend} ${y2}, ${x2} ${y2}`;
    const mx = (x1 + x2) / 2 + bend * 0.76;
    const my = (y1 + y2) / 2;
    return { d, mx, my };
  }
  const goRight = src.cx < dst.cx;
  const x1 = goRight ? src.x + src.w : src.x;
  const x2 = goRight ? dst.x : dst.x + dst.w;
  const y1 = src.cy + offset * 0.2;
  const y2 = dst.cy + offset * 0.2;
  const dx = Math.abs(x2 - x1);
  const cx = Math.max(52, dx * 0.44);
  const c1x = goRight ? x1 + cx : x1 - cx;
  const c2x = goRight ? x2 - cx : x2 + cx;
  const d = `M ${x1} ${y1} C ${c1x} ${y1 + offset}, ${c2x} ${y2 + offset}, ${x2} ${y2}`;
  // Approximate cubic bezier midpoint at t=0.5
  const mx = 0.125 * x1 + 0.375 * c1x + 0.375 * c2x + 0.125 * x2;
  const my = 0.125 * y1 + 0.375 * (y1 + offset) + 0.375 * (y2 + offset) + 0.125 * y2;
  return { d, mx, my };
}

/**
 * Pure DOM/SVG renderer for the v0.5.0 interactive 2D layered topology view.
 * Uses el() and svgEl() exclusively.
 */
export function render2DTopologyView(container, {
  overview,
  layer = "all",
  selectedDeviceId = null,
  hideOfflineUnknown = true,
  onLayerChange = null,
  onSelectDevice = null,
  onClearSelection = null,
  onToggleHideOfflineUnknown = null,
} = {}) {
  clear(container);

  if (!overview) {
    container.append(
      el("div", { class: "state-panel" }, [
        el("h3", { text: "暂无拓扑数据" }),
        el("p", { text: "正在等待服务端返回设备与链路观测结果。" }),
      ]),
    );
    return;
  }

  const layout = compute2DTopologyLayout(overview, { layer, hideOfflineUnknown });
  const nodeMap = new Map(layout.nodes.map((n) => [n.id, n]));

  // Toolbar with layer filter pills
  const layerPills = el(
    "div",
    { class: "chip-group topo2d-layer-pills", role: "tablist", "aria-label": "2D 拓扑图层筛选" },
    TOPOLOGY_2D_LAYERS.map((item) =>
      el("button", {
        type: "button",
        role: "tab",
        class: `chip${layer === item.key ? " is-active" : ""}`,
        "aria-selected": layer === item.key ? "true" : "false",
        text: item.label,
        onClick: () => {
          if (onLayerChange) onLayerChange(item.key);
        },
      }),
    ),
  );

  const rightTools = el("div", { class: "topo2d-tools" }, [
    el("span", { class: "badge", text: `${layout.nodes.length} 节点 · ${layout.edges.length} 连线` }),
    overview.mode === "live" && (layout.hiddenOfflineCount > 0 || !hideOfflineUnknown)
      ? el("button", {
          type: "button",
          class: `chip is-mini${hideOfflineUnknown ? " is-active" : ""}`,
          "aria-pressed": hideOfflineUnknown ? "true" : "false",
          text: hideOfflineUnknown
            ? `已隐藏离线未知 (${layout.hiddenOfflineCount})`
            : "隐藏离线未知",
          onClick: () => {
            if (onToggleHideOfflineUnknown) onToggleHideOfflineUnknown();
          },
        })
      : null,
    selectedDeviceId && nodeMap.has(selectedDeviceId)
      ? el("button", {
          type: "button",
          class: "text-btn",
          text: "取消高亮",
          onClick: () => {
            if (onClearSelection) onClearSelection();
          },
        })
      : null,
  ]);

  const toolbar = el("div", { class: "topo2d-toolbar" }, [
    el("div", { class: "topo2d-toolbar-left" }, [
      el("span", { class: "toolbar-prefix-label", text: "图层" }),
      layerPills,
    ]),
    rightTools,
  ]);

  // Determine highlighted neighborhood when a node is selected
  const activeId = selectedDeviceId && nodeMap.has(selectedDeviceId) ? selectedDeviceId : null;
  const connectedEdgeIds = new Set();
  const connectedNodeIds = new Set();
  if (activeId) {
    connectedNodeIds.add(activeId);
    for (const edge of layout.edges) {
      if (edge.from === activeId || edge.to === activeId) {
        connectedEdgeIds.add(edge.id);
        connectedNodeIds.add(edge.from);
        connectedNodeIds.add(edge.to);
      }
    }
  }

  const svg = svgEl("svg", {
    class: "topo2d-svg",
    viewBox: `0 0 ${layout.width} ${layout.height}`,
    role: "img",
    "aria-label": "局域网与远端节点 2D 分层拓扑排障图",
  });
  const defs = svgEl("defs");
  appendTopo2DMarkers(defs);
  svg.append(defs);

  // Clicking empty background clears selection highlight
  const bgRect = svgEl("rect", {
    x: "0",
    y: "0",
    width: String(layout.width),
    height: String(layout.height),
    fill: "transparent",
  });
  bgRect.addEventListener("click", () => {
    if (activeId && onClearSelection) onClearSelection();
  });
  svg.append(bgRect);

  // 1. Semantic column zone backgrounds
  const zonesLayer = svgEl("g", { class: "topo2d-zones" });
  for (const z of layout.zones) {
    const zg = svgEl("g", { class: `topo2d-zone is-${z.key}` });
    zg.append(
      svgEl("rect", {
        class: "topo2d-zone-rect",
        x: String(z.x),
        y: String(z.y),
        width: String(z.w),
        height: String(z.h),
        rx: "14",
      }),
      svgEl("text", {
        class: "topo2d-zone-title",
        x: String(z.x + 18),
        y: String(z.y + 28),
        text: `${z.title} (${z.count})`,
      }),
      svgEl("text", {
        class: "topo2d-zone-sub",
        x: String(z.x + 18),
        y: String(z.y + 46),
        text: z.subtitle,
      }),
    );
    zonesLayer.append(zg);
  }
  svg.append(zonesLayer);

  // Subtle bidirectional flow hints between zone headers
  const arrowsLayer = svgEl("g", { class: "topo2d-zone-arrows", "aria-hidden": "true" });
  arrowsLayer.append(
    svgEl("text", { class: "topo2d-between-arrow", x: "362", y: "58", "text-anchor": "middle", text: "↔" }),
    svgEl("text", { class: "topo2d-between-arrow", x: "798", y: "58", "text-anchor": "middle", text: "↔" }),
  );
  svg.append(arrowsLayer);

  // 2. Edges layer (below badges & nodes)
  const edgesLayer = svgEl("g", { class: "topo2d-edges" });
  const badgesLayer = svgEl("g", { class: "topo2d-edge-badges" });
  for (const edge of layout.edges) {
    const src = nodeMap.get(edge.from);
    const dst = nodeMap.get(edge.to);
    if (!src || !dst) continue;
    const isConnected = activeId ? connectedEdgeIds.has(edge.id) : false;
    const isDimmed = activeId ? !isConnected : false;
    const geo = compute2DEdgeGeometry(src, dst, edge.pairIndex);
    const mk = markerKeyFor2DEdge(edge);

    const pathCls = [
      "topo2d-edge",
      isConnected ? "is-highlighted" : "",
      isDimmed ? "is-dimmed" : "",
      edge.isError ? "is-err" : "",
    ].filter(Boolean).join(" ");

    edgesLayer.append(
      svgEl("path", {
        class: pathCls,
        d: geo.d,
        fill: "none",
        stroke: edge.cssColor,
        "stroke-width": isConnected ? "3" : edge.isError ? "2.6" : "2",
        "stroke-dasharray": edge.dashed ? "6 4" : undefined,
        "marker-end": `url(#topo2d-arrow-${mk})`,
      }),
    );

    if (edge.labelText) {
      const label = shortenLabel(edge.labelText, 18);
      const pillW = Math.max(46, label.length * 7.6 + 16);
      const pillH = 20;
      const bg = svgEl("g", {
        class: `topo2d-badge${isDimmed ? " is-dimmed" : ""}${isConnected ? " is-highlighted" : ""}`,
        transform: `translate(${Math.round(geo.mx - pillW / 2)}, ${Math.round(geo.my - pillH / 2)})`,
      });
      bg.append(
        svgEl("rect", {
          class: "topo2d-badge-rect",
          width: String(Math.round(pillW)),
          height: String(pillH),
          rx: "10",
          stroke: edge.cssColor,
        }),
        svgEl("text", {
          class: "topo2d-badge-text",
          x: String(Math.round(pillW / 2)),
          y: "13.5",
          "text-anchor": "middle",
          fill: edge.cssColor,
          text: label,
        }),
      );
      badgesLayer.append(bg);
    }
  }
  svg.append(edgesLayer);
  svg.append(badgesLayer);

  // 3. Nodes layer
  const nodesLayer = svgEl("g", { class: "topo2d-nodes" });
  for (const node of layout.nodes) {
    const isSelected = activeId === node.id;
    const isConnected = activeId ? connectedNodeIds.has(node.id) : false;
    const isDimmed = activeId ? !isConnected : false;
    const cls = [
      "topo2d-node",
      `is-${node.tone}`,
      isSelected ? "is-selected" : "",
      isConnected && !isSelected ? "is-neighbor" : "",
      isDimmed ? "is-dimmed" : "",
    ].filter(Boolean).join(" ");

    const ng = svgEl("g", {
      class: cls,
      transform: `translate(${node.x}, ${node.y})`,
      role: "button",
      tabindex: "0",
      "aria-label": `${node.displayName}（${node.online ? "在线" : "未在线"} · ${node.ip}）`,
      onClick: (ev) => {
        ev.stopPropagation();
        if (onSelectDevice) onSelectDevice(node.id);
      },
    });
    ng.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (onSelectDevice) onSelectDevice(node.id);
      }
    });

    ng.append(
      svgEl("rect", {
        class: "topo2d-node-rect",
        width: String(node.w),
        height: String(node.h),
        rx: "10",
      }),
      svgEl("circle", {
        class: "topo2d-node-dot",
        cx: "16",
        cy: "24",
        r: "4.5",
        fill: toneColor(node.tone),
      }),
      svgEl("text", {
        class: "topo2d-node-name",
        x: "28",
        y: "28",
        text: shortenLabel(node.displayName, node.zone === "core" ? 18 : 15),
      }),
      svgEl("text", {
        class: "topo2d-node-meta",
        x: "16",
        y: "49",
        text: shortenLabel(`${node.ip} · ${node.roleLabel}`, node.zone === "core" ? 28 : 24),
      }),
    );
    if (node.anomCount > 0) {
      ng.append(
        svgEl("rect", {
          x: String(node.w - 42),
          y: "10",
          width: "32",
          height: "18",
          rx: "9",
          fill: "#dc2626",
        }),
        svgEl("text", {
          x: String(node.w - 26),
          y: "22.5",
          "text-anchor": "middle",
          fill: "#ffffff",
          "font-size": "10",
          "font-weight": "700",
          text: `${node.anomCount}`,
        }),
      );
    }
    nodesLayer.append(ng);
  }
  svg.append(nodesLayer);

  const canvasWrap = el("div", { class: "topo2d-canvas-wrap" }, [svg]);
  if (layout.nodes.length === 0) {
    canvasWrap.append(
      el("div", { class: "topo2d-empty-hint", text: "当前筛选条件下没有可显示的节点。" }),
    );
  }

  const legend = el("div", { class: "topo2d-legend", "aria-label": "拓扑图例" }, [
    el("span", { class: "topo2d-legend-item" }, [el("i", { class: "topo2d-swatch is-access" }), el("span", { text: "接入" })]),
    el("span", { class: "topo2d-legend-item" }, [el("i", { class: "topo2d-swatch is-route" }), el("span", { text: "默认出口 / 路由" })]),
    el("span", { class: "topo2d-legend-item" }, [el("i", { class: "topo2d-swatch is-proxy" }), el("span", { text: "Mihomo 代理 / DNS" })]),
    el("span", { class: "topo2d-legend-item" }, [el("i", { class: "topo2d-swatch is-p2p" }), el("span", { text: "P2P 直连" })]),
    el("span", { class: "topo2d-legend-item" }, [el("i", { class: "topo2d-swatch is-relay" }), el("span", { text: "Relay 中转" })]),
    el("span", { class: "topo2d-legend-item" }, [el("i", { class: "topo2d-swatch is-err" }), el("span", { text: "故障" })]),
    el("span", { class: "topo2d-legend-tip", text: "点击节点高亮关联链路并打开右侧详情抽屉" }),
  ]);

  container.append(toolbar, canvasWrap, legend);
}
