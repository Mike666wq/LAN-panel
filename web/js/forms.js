import { el, clear } from "./dom.js";
import { getLocalOsIcon } from "./assets.js";
import {
  MODEL_CATALOG,
  MODEL_CATALOG_MAP,
  GROUP_ROLE_PILLS,
  GROUP_KIND_SUGGESTIONS,
  DEVICE_KINDS,
  ZONE_DEFS,
  ZONE_LABEL_MAP,
  OS_OPTIONS,
  SERVICE_ENV_OPTIONS,
  SERVICE_TYPE_OPTIONS,
  SERVICE_STATE_OPTIONS,
  CONNECTION_OPTIONS,
  filterModelsByCategory,
  resolveZoneKey,
} from "./catalog.js";
import { ZONE_SLOTS, getOccupiedSlotMap } from "./spatial.js";
import { formatDateTime, formatPlacement, inspectHostReportPayload } from "./format.js";
import { isTrustedTransport } from "./linux-ssh.js";

function renderErrorBox({ error, errorStatus, errorDetails, onUnlockAuth, conflictState, onRefreshConflict, onApplyConflictRevision, currentRevision, pendingChangedLabels }) {
  if (!error && !conflictState) return null;
  const wrap = el("div", { class: "form-feedback-stack" });

  if (error) {
    const isWarn = errorStatus === 409;
    const isAuth = errorStatus === 401;
    const box = el("div", { class: `form-alert ${isWarn ? "is-warn" : "is-err"}`, role: "alert" }, [
      el("div", { class: "form-alert-title", text: errorStatus ? `错误 (${errorStatus})` : "提交失败" }),
      el("div", { class: "form-alert-text", text: error }),
    ]);

    if (errorDetails && typeof errorDetails === "object" && Object.keys(errorDetails).length > 0) {
      const detailText = Object.entries(errorDetails)
        .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`)
        .join("；");
      box.append(el("div", { class: "form-alert-meta mono", text: detailText }));
    }

    const actions = el("div", { class: "event-links" });
    if (isAuth && onUnlockAuth) {
      actions.append(el("button", { type: "button", class: "alert-btn", text: "重新输入管理令牌（保留草稿）", onClick: onUnlockAuth }));
    }
    if (isWarn && onRefreshConflict) {
      actions.append(el("button", { type: "button", class: "alert-btn", text: "读取最新版本并核对", onClick: onRefreshConflict }));
    }
    if (actions.childNodes.length > 0) box.append(actions);
    wrap.append(box);
  }

  if (conflictState?.latestDevice) {
    const latest = conflictState.latestDevice;
    const fieldsMsg = Array.isArray(pendingChangedLabels) && pendingChangedLabels.length > 0
      ? `本次重提仅写入你修改的字段：${pendingChangedLabels.join("、")}；其余并发更新将原样保留。`
      : "本次重提仅写入你修改的字段，不会覆盖其他并发更新。";
    const panel = el("div", { class: "conflict-diff-box" }, [
      el("div", { class: "drawer-section-head" }, [
        el("strong", { text: `服务端最新版本（rev ${latest.revision}）` }),
        el("span", { class: "badge is-warn", text: `草稿基于 rev ${currentRevision ?? "?"}` }),
      ]),
      el("div", { class: "kv-grid" }, [
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "最新名称" }), el("div", { class: "kv-val", text: latest.name })]),
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "最新位置" }), el("div", { class: "kv-val", text: formatPlacement(latest, ZONE_LABEL_MAP) })]),
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "最新地址" }), el("div", { class: "kv-val mono", text: (latest.addresses || []).join(", ") || "无" })]),
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "最新系统" }), el("div", { class: "kv-val", text: [latest.os?.name, latest.os?.version].filter(Boolean).join(" ") || "未知" })]),
      ]),
      el("div", { class: "meta-row", text: fieldsMsg }),
      el("div", { class: "meta-row", text: `最后更新：${latest.updatedAt ? formatDateTime(latest.updatedAt) : "未知"}` }),
      el("div", { class: "event-links" }, [
        onApplyConflictRevision
          ? el("button", {
              type: "button",
              class: "btn-primary is-sm",
              text: `确认采用 rev ${latest.revision} 仅提交改动字段`,
              onClick: () => onApplyConflictRevision(latest),
            })
          : null,
      ]),
    ]);
    wrap.append(panel);
  }

  return wrap;
}

export function renderAuthPrompt(body, {
  title = "解锁管理权限",
  message = null,
  error = null,
  busy = false,
  onSubmit,
  onCancel,
  location = globalThis.location,
} = {}) {
  clear(body);
  const transport = isTrustedTransport(location);
  if (!transport.trusted) {
    const reason = !location || typeof location.protocol !== "string"
      ? "无法确认当前页面传输协议，已禁用管理令牌登录。请改用本机回环、私有内网 IP（RFC 1918 / IPv6 ULA）或外部 HTTPS 反向代理访问。"
      : "当前页面通过非回环、非私有内网的明文 HTTP 访问。为防止管理令牌暴露于公网或非受信域名，已禁用登录提交。请改用本机回环、私有内网 IP（RFC 1918 / IPv6 ULA）或外部 HTTPS 反向代理访问后再解锁管理权限。";
    const blocked = el("div", { class: "panel-form" }, [
      el("div", { class: "form-alert is-err", role: "alert" }, [
        el("div", { class: "form-alert-title", text: "来源不安全，已阻止管理令牌登录" }),
        el("div", { class: "form-alert-text", text: reason }),
      ]),
      onCancel
        ? el("div", { class: "form-actions" }, [
            el("button", { type: "button", class: "alert-btn", text: "取消", onClick: onCancel }),
          ])
        : null,
    ]);
    body.append(blocked);
    return;
  }

  let tokenValue = "";

  const input = el("input", {
    type: "password",
    id: "admin-token-input",
    class: "form-input mono",
    placeholder: "输入服务端配置的 LAN_ADMIN_TOKEN",
    autocomplete: "off",
    spellcheck: "false",
    required: true,
    disabled: busy,
    onInput: (e) => { tokenValue = e.target.value; },
  });

  const form = el("form", {
    class: "panel-form",
    onSubmit: (e) => {
      e.preventDefault();
      if (!isTrustedTransport(location).trusted) return;
      if (onSubmit) onSubmit(tokenValue);
    },
  }, [
    el("div", { class: "passive-note" }, [
      el("strong", { text: title }),
      el("p", {
        text: message || "首次验证后将在当前浏览器保持 30 天登录（HttpOnly Cookie），刷新无需重复输入；点击「退出管理」可随时注销。",
      }),
    ]),
    error ? el("div", { class: "form-alert is-err", role: "alert", text: error }) : null,
    el("div", { class: "form-field" }, [
      el("label", { class: "form-label", for: "admin-token-input", text: "管理令牌（Bearer Token）" }),
      input,
    ]),
    el("div", { class: "form-actions" }, [
      el("button", { type: "submit", class: "btn-primary", text: busy ? "验证中…" : "验证并解锁", disabled: busy }),
      onCancel ? el("button", { type: "button", class: "alert-btn", text: "取消", disabled: busy, onClick: onCancel }) : null,
    ]),
  ]);

  body.append(form);
  window.setTimeout(() => input.focus({ preventScroll: true }), 0);
}

function generateClientDeviceId() {
  const bytes = new Uint8Array(6);
  if (globalThis.crypto && typeof globalThis.crypto.getRandomValues === "function") {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < 6; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `dev-${hex}`;
}

function normStrOrNull(v) {
  const s = String(v ?? "").trim();
  return s || null;
}

function splitList(text) {
  return String(text || "")
    .split(/[,，\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function uniqueStrings(list) {
  const out = [];
  for (const item of list) {
    if (!out.includes(item)) out.push(item);
  }
  return out;
}

function inferAddressKind(addr) {
  if (addr.includes(":")) return "ipv6";
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(addr)) return "ipv4";
  return "unknown";
}

function arraysEqual(a, b) {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

function canonicalLinkObj(lnk, deviceId) {
  const from = lnk.direction === "upstream" ? lnk.peerId : deviceId;
  const to = lnk.direction === "upstream" ? deviceId : lnk.peerId;
  const out = {
    from,
    to,
    label: String(lnk.label || "").trim(),
    evidence: lnk.evidence || "manual",
    source: normStrOrNull(lnk.source) || "手动登记",
    at: lnk.at || null,
  };
  if (lnk.id) out.id = lnk.id;
  return out;
}

function linksEqual(origLinks, nextLinks) {
  if (origLinks.length !== nextLinks.length) return false;
  const sortKey = (l) => `${l.id || ""}|${l.from}|${l.to}|${l.label}|${l.evidence}|${l.source}|${l.at || ""}`;
  const a = origLinks.map(sortKey).sort();
  const b = nextLinks.map(sortKey).sort();
  return arraysEqual(a, b);
}

export function createDeviceDraft(device = null, allLinks = []) {
  if (!device) {
    return {
      mode: "create",
      deviceId: null,
      clientGeneratedId: null,
      revision: null,
      original: null,
      name: "",
      aliasesText: "",
      group: "服务主机",
      kind: "迷你主机",
      model: "",
      photo: "unknown",
      room: "",
      zone: "",
      slot: "",
      primaryAddress: "",
      otherAddressesText: "",
      connection: "有线",
      gateway: "",
      dns: "",
      notes: "",
      osEditEnabled: false,
      osId: "",
      osName: "",
      osVersion: "",
      osBuild: "",
      osKernel: "",
      osArch: "",
      osCpuArch: "",
      osSource: "手动登记",
      links: [],
    };
  }
  const addrs = Array.isArray(device.addresses) ? [...device.addresses] : [];
  const addrRecords = Array.isArray(device.addressRecords)
    ? device.addressRecords.map((r) => ({
        address: String(r.address || ""),
        kind: r.kind || inferAddressKind(String(r.address || "")),
        interface: r.interface || null,
        source: r.source || "手动登记",
        at: r.at || null,
        confirmation: r.confirmation || "manual",
      })).filter((r) => r.address)
    : addrs.map((a) => ({
        address: a,
        kind: inferAddressKind(a),
        interface: null,
        source: "手动登记",
        at: null,
        confirmation: "manual",
      }));

  const devLinks = (allLinks || [])
    .filter((l) => l.from === device.id || l.to === device.id)
    .map((l) => ({
      id: l.id || null,
      direction: l.to === device.id ? "upstream" : "downstream",
      peerId: l.to === device.id ? l.from : l.to,
      label: l.label || "",
      source: l.source || "手动登记",
      evidence: l.evidence || "manual",
      at: l.at || null,
      dirty: false,
    }));

  const rawZone = device.placement?.zone || "";
  const zone = Object.prototype.hasOwnProperty.call(ZONE_LABEL_MAP, rawZone) ? rawZone : rawZone;
  const os = device.os || {};

  const original = {
    name: normStrOrNull(device.name),
    aliases: uniqueStrings(Array.isArray(device.aliases) ? device.aliases.map((a) => String(a).trim()).filter(Boolean) : []),
    group: device.group || "智能设备",
    kind: normStrOrNull(device.kind),
    model: normStrOrNull(device.model),
    photo: normStrOrNull(device.photo),
    room: normStrOrNull(device.room),
    zone: normStrOrNull(rawZone),
    slot: normStrOrNull(device.placement?.slot),
    addresses: uniqueStrings(addrs),
    addressRecords: addrRecords.map((r) => ({ ...r })),
    connection: normStrOrNull(device.connection),
    gateway: normStrOrNull(device.gateway),
    dns: normStrOrNull(device.dns),
    notes: normStrOrNull(device.notes),
    os: {
      id: normStrOrNull(os.id),
      name: normStrOrNull(os.name),
      version: normStrOrNull(os.version),
      build: normStrOrNull(os.build),
      kernel: normStrOrNull(os.kernel),
      arch: normStrOrNull(os.arch),
      cpuArch: normStrOrNull(os.cpuArch),
      source: normStrOrNull(os.source),
      confidence: os.confidence || "unknown",
    },
    links: devLinks.map((l) => canonicalLinkObj(l, device.id)),
  };

  return {
    mode: "edit",
    deviceId: device.id,
    clientGeneratedId: null,
    revision: device.revision ?? 1,
    original,
    name: device.name || "",
    aliasesText: original.aliases.join(", "),
    group: original.group,
    kind: device.kind || "",
    model: device.model || "",
    photo: device.photo || "unknown",
    room: device.room || "",
    zone: zone || "",
    slot: device.placement?.slot || "",
    primaryAddress: addrs[0] || "",
    otherAddressesText: addrs.slice(1).join("\n"),
    connection: device.connection || "",
    gateway: device.gateway || "",
    dns: device.dns || "",
    notes: device.notes || "",
    // CRITICAL: NEVER auto-enable manual OS edit in edit mode — prevents polluting confirmed/pending OS!
    osEditEnabled: false,
    osId: os.id || "",
    osName: os.name || "",
    osVersion: os.version || "",
    osBuild: os.build || "",
    osKernel: os.kernel || "",
    osArch: os.arch || "",
    osCpuArch: os.cpuArch || "",
    osSource: os.source || "手动登记",
    links: devLinks,
  };
}

export function buildDevicePayloadFromDraft(draft, { isCreate = false } = {}) {
  const name = normStrOrNull(draft.name);
  const aliases = uniqueStrings(splitList(draft.aliasesText));
  const otherAddrs = splitList(draft.otherAddressesText);
  const primary = String(draft.primaryAddress || "").trim();
  const addresses = uniqueStrings([
    ...(primary ? [primary] : []),
    ...otherAddrs,
  ]);

  const photoVal = draft.photo && draft.photo !== "unknown" && MODEL_CATALOG_MAP[draft.photo]
    ? draft.photo
    : draft.photo === "unknown"
      ? "unknown"
      : null;
  const room = normStrOrNull(draft.room);
  const zoneVal = normStrOrNull(draft.zone);
  const slotVal = normStrOrNull(draft.slot);
  const kind = normStrOrNull(draft.kind);
  const model = normStrOrNull(draft.model);
  const connection = normStrOrNull(draft.connection);
  const gateway = normStrOrNull(draft.gateway);
  const dns = normStrOrNull(draft.dns);
  const notes = normStrOrNull(draft.notes);

  if (isCreate) {
    const validLinksInput = (draft.links || []).filter((l) => l.peerId);
    let explicitId = draft.clientGeneratedId;
    if (validLinksInput.length > 0 && !explicitId) {
      explicitId = generateClientDeviceId();
      draft.clientGeneratedId = explicitId;
    }

    const payload = {
      name: name || "",
      group: draft.group || "智能设备",
      kind,
      aliases,
      model,
      photo: photoVal,
      room,
      placement: { zone: zoneVal, slot: slotVal },
      connection,
      addresses,
      gateway,
      dns,
      notes,
    };
    if (explicitId) payload.id = explicitId;

    if (draft.osEditEnabled) {
      const hasAnyOs = Boolean(
        draft.osId || draft.osName.trim() || draft.osVersion.trim() || draft.osBuild.trim() || draft.osKernel.trim(),
      );
      if (hasAnyOs) {
        payload.os = {
          id: normStrOrNull(draft.osId),
          name: normStrOrNull(draft.osName),
          version: normStrOrNull(draft.osVersion),
          build: normStrOrNull(draft.osBuild),
          kernel: normStrOrNull(draft.osKernel),
          arch: normStrOrNull(draft.osArch),
          cpuArch: normStrOrNull(draft.osCpuArch),
          source: normStrOrNull(draft.osSource) || "手动登记",
          confidence: "manual",
        };
      }
    }

    if (validLinksInput.length > 0 && explicitId) {
      payload.links = validLinksInput
        .filter((l) => l.peerId !== explicitId)
        .map((l) => ({
          from: l.direction === "upstream" ? l.peerId : explicitId,
          to: l.direction === "upstream" ? explicitId : l.peerId,
          label: String(l.label || "").trim(),
          evidence: "manual",
          source: normStrOrNull(l.source) || "手动登记",
        }));
    }

    return { payload, changedLabels: ["新建设备"], noChanges: false };
  }

  // === EDIT MODE: TRUE FIELD-LEVEL DIFF ONLY ===
  const orig = draft.original || {};
  const payload = { revision: draft.revision };
  const changedLabels = [];

  if (name !== orig.name) { payload.name = name || ""; changedLabels.push("名称"); }
  if ((draft.group || "智能设备") !== orig.group) { payload.group = draft.group || "智能设备"; changedLabels.push("分组"); }
  if (kind !== orig.kind) { payload.kind = kind; changedLabels.push("类别"); }
  if (!arraysEqual(aliases, orig.aliases || [])) { payload.aliases = aliases; changedLabels.push("别名"); }
  if (model !== orig.model) { payload.model = model; changedLabels.push("型号"); }
  if (photoVal !== (orig.photo ?? "unknown") && photoVal !== orig.photo) { payload.photo = photoVal; changedLabels.push("外观模型"); }
  if (room !== orig.room) { payload.room = room; changedLabels.push("房间"); }

  const placePatch = {};
  if (zoneVal !== orig.zone) placePatch.zone = zoneVal;
  if (slotVal !== orig.slot) placePatch.slot = slotVal;
  if (Object.keys(placePatch).length > 0) {
    payload.placement = placePatch;
    changedLabels.push("摆位");
  }

  if (connection !== orig.connection) { payload.connection = connection; changedLabels.push("接入方式"); }
  if (gateway !== orig.gateway) { payload.gateway = gateway; changedLabels.push("默认网关"); }
  if (dns !== orig.dns) { payload.dns = dns; changedLabels.push("DNS"); }
  if (notes !== orig.notes) { payload.notes = notes; changedLabels.push("备注"); }

  // Address records: preserve existing observed/confirmed records untouched if unchanged!
  if (!arraysEqual(addresses, orig.addresses || [])) {
    const origByAddr = new Map();
    for (const r of orig.addressRecords || []) {
      if (!origByAddr.has(r.address)) origByAddr.set(r.address, []);
      origByAddr.get(r.address).push(r);
    }
    const nextRecords = [];
    for (const addr of addresses) {
      const kept = origByAddr.get(addr);
      if (kept && kept.length > 0) {
        for (const rec of kept) nextRecords.push({ ...rec });
      } else {
        nextRecords.push({
          address: addr,
          kind: inferAddressKind(addr),
          interface: null,
          source: "手动登记",
          at: null,
          confirmation: "manual",
        });
      }
    }
    payload.addressRecords = nextRecords;
    changedLabels.push("地址");
  }

  // OS: ONLY include if user explicitly opted into manual OS edit AND changed at least one field!
  if (draft.osEditEnabled) {
    const origOs = orig.os || {};
    const osPatch = {};
    const candidates = [
      ["id", normStrOrNull(draft.osId)],
      ["name", normStrOrNull(draft.osName)],
      ["version", normStrOrNull(draft.osVersion)],
      ["build", normStrOrNull(draft.osBuild)],
      ["kernel", normStrOrNull(draft.osKernel)],
      ["arch", normStrOrNull(draft.osArch)],
      ["cpuArch", normStrOrNull(draft.osCpuArch)],
      ["source", normStrOrNull(draft.osSource)],
    ];
    for (const [k, nextVal] of candidates) {
      if (nextVal !== (origOs[k] ?? null)) {
        osPatch[k] = nextVal;
      }
    }
    if (Object.keys(osPatch).length > 0) {
      osPatch.confidence = "manual";
      if (!("source" in osPatch) && !origOs.source) osPatch.source = "手动登记";
      payload.os = osPatch;
      changedLabels.push("系统信息");
    }
  }

  // Links: preserve exact id, evidence, source, and observed timestamp on untouched sibling links!
  const nextLinks = (draft.links || [])
    .filter((l) => l.peerId && l.peerId !== draft.deviceId)
    .map((l) => {
      if (!l.dirty && l.id) {
        return canonicalLinkObj(l, draft.deviceId);
      }
      return {
        from: l.direction === "upstream" ? l.peerId : draft.deviceId,
        to: l.direction === "upstream" ? draft.deviceId : l.peerId,
        label: String(l.label || "").trim(),
        evidence: "manual",
        source: normStrOrNull(l.source) || "手动登记",
        at: null,
      };
    });
  if (!linksEqual(orig.links || [], nextLinks)) {
    payload.links = nextLinks;
    changedLabels.push("上下游关系");
  }

  return {
    payload,
    changedLabels,
    noChanges: changedLabels.length === 0,
  };
}

export function renderDeviceForm(body, {
  draft,
  devices = [],
  onRerender,
  onSubmit,
  onCancel,
  onUnlockAuth,
  onRefreshConflict,
  onApplyConflictRevision,
  busy = false,
  error = null,
  errorStatus = 0,
  errorDetails = null,
  conflictState = null,
}) {
  clear(body);
  const isCreate = draft.mode === "create";
  const openFolds = (draft._openFolds instanceof Set) ? draft._openFolds : (draft._openFolds = new Set());
  const makeFold = (key, title, metaText, children, defaultOpen = false) => {
    const fold = el("details", {
      class: "frm-fold",
      open: openFolds.has(key) || defaultOpen ? true : undefined,
    }, [
      el("summary", {}, [
        el("span", { text: title }),
        metaText ? el("span", { class: "frm-fold-meta mono", text: metaText }) : null,
      ]),
      el("div", { class: "frm-fold-body" }, children),
    ]);
    fold.addEventListener("toggle", () => {
      if (fold.open) openFolds.add(key);
      else openFolds.delete(key);
    });
    return fold;
  };
  const otherDevices = devices.filter((d) => d.id !== draft.deviceId);
  const activeZone = draft.zone && ZONE_SLOTS[draft.zone]
    ? draft.zone
    : resolveZoneKey({ group: draft.group, room: draft.room, placement: { zone: draft.zone } });
  const occupiedMap = getOccupiedSlotMap(devices, activeZone, draft.deviceId);
  const presetSlots = ZONE_SLOTS[activeZone] || [];

  const pendingLabels = !isCreate
    ? buildDevicePayloadFromDraft(draft, { isCreate: false }).changedLabels
    : [];

  const feedback = renderErrorBox({
    error,
    errorStatus,
    errorDetails,
    onUnlockAuth,
    conflictState,
    onRefreshConflict,
    onApplyConflictRevision,
    currentRevision: draft.revision,
    pendingChangedLabels: pendingLabels,
  });

  const renderModelCard = (m) => {
    const selected = (draft.photo || "unknown") === m.key;
    return el("button", {
      type: "button",
      class: `model-picker-item${selected ? " is-selected" : ""}`,
      role: "radio",
      "aria-checked": selected ? "true" : "false",
      onClick: () => {
        draft.photo = m.key;
        if (!draft.kind && m.category && !m.generic) draft.kind = m.category;
        if (onRerender) onRerender();
      },
    }, [
      el("img", { src: m.png, alt: m.label, loading: "lazy", class: "model-picker-thumb" }),
      el("span", { class: "model-picker-label", text: m.label }),
      el("span", { class: "model-picker-sub", text: m.generic ? "通用示意" : m.category }),
    ]);
  };

  const modelPickerWrap = el("div", { class: "model-step-wrap" });
  const kindPillsWrap = el("div", { class: "cat-pill-row is-sub", role: "group", "aria-label": "设备类别快捷选择" });

  function renderKindPills() {
    clear(kindPillsWrap);
    const suggestions = GROUP_KIND_SUGGESTIONS[draft.group] || [];
    const curKindNorm = String(draft.kind || "").trim().toLowerCase();
    for (const k of suggestions) {
      const active = curKindNorm === k.toLowerCase();
      kindPillsWrap.append(
        el("button", {
          type: "button",
          class: `cat-pill is-kind${active ? " is-active" : ""}`,
          "aria-pressed": active ? "true" : "false",
          text: k,
          onClick: () => {
            draft.kind = active ? "" : k;
            draft._showAllModels = false;
            if (onRerender) onRerender();
          },
        }),
      );
    }
  }

  function renderModelPicker() {
    clear(modelPickerWrap);
    const { recommended, others } = filterModelsByCategory(draft.group, draft.kind);
    const curPhotoKey = draft.photo || "unknown";
    const curMeta = MODEL_CATALOG_MAP[curPhotoKey];
    const inOthers = others.some((m) => m.key === curPhotoKey);
    const showAll = Boolean(draft._showAllModels);

    const recHeader = el("div", { class: "model-step-head" }, [
      el("div", { class: "model-step-title-row" }, [
        el("span", { class: "step-badge", text: "2" }),
        el("span", { class: "step-title", text: "再精选外观" }),
        el("span", { class: "badge is-accent", text: `推荐 ${recommended.length} 款` }),
      ]),
      el("span", {
        class: "meta-row model-step-current",
        text: `当前：${curMeta?.label || curPhotoKey}${inOthers ? "（位于其余外观）" : ""}`,
      }),
    ]);

    const recGrid = el("div", { class: "model-picker-grid", role: "radiogroup", "aria-label": "推荐外观模型" });
    for (const m of recommended) recGrid.append(renderModelCard(m));

    modelPickerWrap.append(recHeader, recGrid);

    if (others.length > 0) {
      const toggleBtn = el("button", {
        type: "button",
        class: "model-expand-btn",
        "aria-expanded": showAll ? "true" : "false",
        text: showAll ? `收起其余 ${others.length} 款外观 ▴` : `展开其余 ${others.length} 款外观 ▾`,
        onClick: () => {
          draft._showAllModels = !draft._showAllModels;
          renderModelPicker();
        },
      });
      modelPickerWrap.append(toggleBtn);

      if (showAll) {
        const othersGrid = el("div", { class: "model-picker-grid model-picker-others", role: "radiogroup", "aria-label": "其余外观模型" });
        for (const m of others) othersGrid.append(renderModelCard(m));
        modelPickerWrap.append(othersGrid);
      }
    }
  }

  renderKindPills();
  renderModelPicker();

  const groupPillsWrap = el("div", { class: "cat-pill-row", role: "radiogroup", "aria-label": "分组角色" });
  for (const g of GROUP_ROLE_PILLS) {
    const active = draft.group === g.value;
    groupPillsWrap.append(
      el("button", {
        type: "button",
        class: `cat-pill${active ? " is-active" : ""}`,
        role: "radio",
        "aria-checked": active ? "true" : "false",
        text: g.label,
        onClick: () => {
          draft.group = g.value;
          draft._showAllModels = false;
          if (onRerender) onRerender();
        },
      }),
    );
  }

  const slotChips = el("div", { class: "slot-picker-grid" });
  slotChips.append(
    el("button", {
      type: "button",
      class: `chip${!draft.slot ? " is-active" : ""}`,
      text: "自动分配",
      onClick: () => {
        draft.slot = "";
        if (onRerender) onRerender();
      },
    }),
  );
  for (const s of presetSlots) {
    const occupant = occupiedMap.get(s.key);
    const active = draft.slot === s.key;
    slotChips.append(
      el("button", {
        type: "button",
        class: `chip${active ? " is-active" : ""}${occupant ? " is-occupied" : ""}`,
        text: occupant ? `${s.label}（${occupant.name}）` : s.label,
        title: occupant ? `当前由「${occupant.name}」占用` : `空闲摆位：${s.key}`,
        onClick: () => {
          draft.slot = s.key;
          if (onRerender) onRerender();
        },
      }),
    );
  }

  const osIconMeta = getLocalOsIcon(draft.osId || "monitor", draft.osId ? "manual" : "unknown");

  const linksContainer = el("div", { class: "form-links-list" });
  (draft.links || []).forEach((lnk, idx) => {
    linksContainer.append(
      el("div", { class: "form-link-row" }, [
        el("select", {
          class: "select-compact",
          "aria-label": "关系方向",
          onChange: (e) => {
            lnk.direction = e.target.value;
            lnk.dirty = true;
          },
        }, [
          el("option", { value: "upstream", text: "上游 → 本机", selected: lnk.direction === "upstream" }),
          el("option", { value: "downstream", text: "本机 → 下游", selected: lnk.direction === "downstream" }),
        ]),
        el("select", {
          class: "select-compact",
          "aria-label": "对端设备",
          onChange: (e) => {
            lnk.peerId = e.target.value;
            lnk.dirty = true;
          },
        }, [
          el("option", { value: "", text: "选择设备…", selected: !lnk.peerId }),
          ...otherDevices.map((d) =>
            el("option", { value: d.id, text: `${d.name} (${d.id})`, selected: lnk.peerId === d.id }),
          ),
        ]),
        el("input", {
          type: "text",
          class: "form-input",
          "aria-label": "关系说明",
          placeholder: "说明（如：有线千兆 / Wi-Fi）",
          value: lnk.label || "",
          onInput: (e) => {
            lnk.label = e.target.value;
            lnk.dirty = true;
          },
        }),
        el("button", {
          type: "button",
          class: "icon-btn is-compact-btn",
          text: "移除",
          onClick: () => {
            draft.links.splice(idx, 1);
            if (onRerender) onRerender();
          },
        }),
      ]),
    );
  });
  if (otherDevices.length > 0) {
    linksContainer.append(
      el("button", {
        type: "button",
        class: "alert-btn",
        text: "+ 添加上下游关系",
        onClick: () => {
          draft.links.push({ id: null, direction: "upstream", peerId: otherDevices[0].id, label: "", source: "手动登记", evidence: "manual", at: null, dirty: true });
          openFolds.add("links");
          if (onRerender) onRerender();
        },
      }),
    );
  } else {
    linksContainer.append(el("div", { class: "meta-row", text: "登记第二台设备后可添加上下游关系。" }));
  }

  const hasPrecisionData = Boolean(
    draft.aliasesText || draft.model || draft.slot || draft.otherAddressesText || draft.gateway || draft.dns,
  );
  const precisionMeta = [
    draft.model || null,
    draft.slot || null,
    draft.otherAddressesText ? "含多地址" : null,
  ].filter(Boolean).join(" · ") || "按需展开";

  const form = el("form", {
    class: "panel-form",
    onSubmit: (e) => {
      e.preventDefault();
      if (onSubmit) onSubmit();
    },
  }, [
    feedback,
    el("section", { class: "frm-primary-card" }, [
      el("div", { class: "form-field" }, [
        el("label", { class: "form-label", for: "df-name", text: "设备名称 *" }),
        el("input", {
          id: "df-name",
          type: "text",
          class: "form-input",
          required: true,
          maxlength: "120",
          placeholder: "例如：书房 Mac mini / Redmi K70 Pro",
          value: draft.name,
          onInput: (e) => { draft.name = e.target.value; },
        }),
      ]),

      el("div", { class: "cat-step-card" }, [
        el("div", { class: "model-step-title-row" }, [
          el("span", { class: "step-badge", text: "1" }),
          el("span", { class: "step-title", text: "先选分类" }),
          el("span", { class: "meta-row", text: "选中分组与类别后，下方自动精选外观" }),
        ]),
        groupPillsWrap,
        kindPillsWrap,
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "df-kind", text: "自定义设备类别（也可直接点上方胶囊）" }),
          el("input", {
            id: "df-kind",
            type: "text",
            class: "form-input",
            list: "device-kind-list",
            placeholder: "例如：手机 / 主路由 / 迷你主机",
            value: draft.kind,
            onInput: (e) => {
              draft.kind = e.target.value;
              draft._showAllModels = false;
              renderKindPills();
              renderModelPicker();
            },
          }),
          el("datalist", { id: "device-kind-list" }, DEVICE_KINDS.map((k) => el("option", { value: k }))),
        ]),
      ]),

      modelPickerWrap,

      el("div", { class: "form-grid-2" }, [
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "df-primary-addr", text: "主要地址（IP）" }),
          el("input", {
            id: "df-primary-addr",
            type: "text",
            class: "form-input mono",
            placeholder: "例如：192.168.31.201",
            value: draft.primaryAddress,
            onInput: (e) => { draft.primaryAddress = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "df-room", text: "房间 / 位置" }),
          el("input", {
            id: "df-room",
            type: "text",
            class: "form-input",
            placeholder: "例如：书房 / 客厅 / 远程区域",
            value: draft.room,
            onInput: (e) => { draft.room = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "form-label", for: "df-zone", text: "三维空间区域" }),
          el("select", {
            id: "df-zone",
            class: "form-input",
            onChange: (e) => {
              draft.zone = e.target.value;
              const def = ZONE_DEFS.find((z) => z.key === draft.zone);
              if (def && !draft.room) draft.room = def.defaultRoom;
              draft.slot = "";
              if (onRerender) onRerender();
            },
          }, [
            el("option", { value: "", text: "按房间/角色自动匹配", selected: !draft.zone }),
            ...ZONE_DEFS.map((z) => el("option", { value: z.key, text: z.label, selected: draft.zone === z.key })),
          ]),
        ]),
      ]),
    ]),

    makeFold("precision", "精确字段（型号、别名、槽位、网络参数）", precisionMeta, [
      el("div", { class: "form-grid-2" }, [
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "form-label", for: "df-model", text: "主机型号（手动确认）" }),
          el("input", {
            id: "df-model",
            type: "text",
            class: "form-input",
            placeholder: "例如：Mac mini M4 / 未知留空",
            value: draft.model,
            onInput: (e) => { draft.model = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "df-aliases", text: "别名（逗号分隔）" }),
          el("input", {
            id: "df-aliases",
            type: "text",
            class: "form-input",
            placeholder: "如：mini, lab-host",
            value: draft.aliasesText,
            onInput: (e) => { draft.aliasesText = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "df-conn", text: "接入方式" }),
          el("input", {
            id: "df-conn",
            type: "text",
            class: "form-input",
            list: "connection-list",
            placeholder: "如：有线 / Wi-Fi",
            value: draft.connection,
            onInput: (e) => { draft.connection = e.target.value; },
          }),
          el("datalist", { id: "connection-list" }, CONNECTION_OPTIONS.map((c) => el("option", { value: c }))),
        ]),
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "form-label", for: "df-slot", text: "摆位槽位（可点选预设或自定义）" }),
          slotChips,
          el("input", {
            id: "df-slot",
            type: "text",
            class: "form-input mono",
            placeholder: "留空自动分配，如 desk-center / U2",
            value: draft.slot,
            onInput: (e) => { draft.slot = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "form-label", for: "df-other-addrs", text: "其他地址（每行或逗号分隔）" }),
          el("textarea", {
            id: "df-other-addrs",
            class: "form-textarea mono",
            rows: "2",
            placeholder: "10.42.0.21\nfd00::21",
            value: draft.otherAddressesText,
            onInput: (e) => { draft.otherAddressesText = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "df-gw", text: "默认网关" }),
          el("input", {
            id: "df-gw",
            type: "text",
            class: "form-input mono",
            value: draft.gateway,
            onInput: (e) => { draft.gateway = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "df-dns", text: "DNS" }),
          el("input", {
            id: "df-dns",
            type: "text",
            class: "form-input mono",
            value: draft.dns,
            onInput: (e) => { draft.dns = e.target.value; },
          }),
        ]),
      ]),
    ], !isCreate && hasPrecisionData),

    makeFold("os", "系统手动确认（OS 与架构）", draft.osEditEnabled ? "将覆盖提交" : "默认保持不变", [
      el("label", { class: "checkbox-inline" }, [
        el("input", {
          type: "checkbox",
          checked: Boolean(draft.osEditEnabled),
          onChange: (e) => {
            draft.osEditEnabled = e.target.checked;
            openFolds.add("os");
            if (onRerender) onRerender();
          },
        }),
        el("span", { text: "提交系统信息（标记为手动确认）" }),
      ]),
      draft.osEditEnabled
        ? el("div", { class: "form-grid-2" }, [
            el("div", { class: "form-field is-full" }, [
              el("label", { class: "form-label", for: "df-os-id", text: "系统图标" }),
              el("div", { class: "os-select-row" }, [
                el("img", { src: osIconMeta.src, alt: "", class: `os-icon${osIconMeta.mono ? " is-mono" : ""}` }),
                el("select", {
                  id: "df-os-id",
                  class: "form-input",
                  onChange: (e) => {
                    draft.osId = e.target.value;
                    if (onRerender) onRerender();
                  },
                }, OS_OPTIONS.map((o) => el("option", { value: o.id, text: o.label, selected: draft.osId === o.id }))),
              ]),
            ]),
            el("div", { class: "form-field" }, [
              el("label", { class: "form-label", for: "df-os-name", text: "系统名称" }),
              el("input", { id: "df-os-name", type: "text", class: "form-input", placeholder: "如 macOS / Debian", value: draft.osName, onInput: (e) => { draft.osName = e.target.value; } }),
            ]),
            el("div", { class: "form-field" }, [
              el("label", { class: "form-label", for: "df-os-ver", text: "发行版本" }),
              el("input", { id: "df-os-ver", type: "text", class: "form-input", placeholder: "如 15.4.1 / 12", value: draft.osVersion, onInput: (e) => { draft.osVersion = e.target.value; } }),
            ]),
            el("div", { class: "form-field" }, [
              el("label", { class: "form-label", for: "df-os-build", text: "构建号" }),
              el("input", { id: "df-os-build", type: "text", class: "form-input mono", value: draft.osBuild, onInput: (e) => { draft.osBuild = e.target.value; } }),
            ]),
            el("div", { class: "form-field" }, [
              el("label", { class: "form-label", for: "df-os-kernel", text: "内核版本" }),
              el("input", { id: "df-os-kernel", type: "text", class: "form-input mono", value: draft.osKernel, onInput: (e) => { draft.osKernel = e.target.value; } }),
            ]),
            el("div", { class: "form-field" }, [
              el("label", { class: "form-label", for: "df-os-arch", text: "系统架构" }),
              el("input", { id: "df-os-arch", type: "text", class: "form-input mono", placeholder: "x86_64 / arm64", value: draft.osArch, onInput: (e) => { draft.osArch = e.target.value; } }),
            ]),
            el("div", { class: "form-field" }, [
              el("label", { class: "form-label", for: "df-os-cpu", text: "CPU 架构" }),
              el("input", { id: "df-os-cpu", type: "text", class: "form-input mono", placeholder: "arm64 / amd64", value: draft.osCpuArch, onInput: (e) => { draft.osCpuArch = e.target.value; } }),
            ]),
            el("div", { class: "form-field is-full" }, [
              el("label", { class: "form-label", for: "df-os-source", text: "来源说明" }),
              el("input", { id: "df-os-source", type: "text", class: "form-input", value: draft.osSource, onInput: (e) => { draft.osSource = e.target.value; } }),
            ]),
          ])
        : el("div", { class: "meta-row", text: "未勾选时保持设备原系统证据不变。" }),
    ], Boolean(draft.osEditEnabled)),

    makeFold("links", "上下游关系与备注", `${(draft.links || []).length} 条关系`, [
      linksContainer,
      el("div", { class: "form-field" }, [
        el("label", { class: "form-label", for: "df-notes", text: "备注" }),
        el("textarea", {
          id: "df-notes",
          class: "form-textarea",
          rows: "2",
          value: draft.notes,
          onInput: (e) => { draft.notes = e.target.value; },
        }),
      ]),
    ], Boolean((draft.links || []).length > 0 || draft.notes)),

    el("div", { class: "form-actions" }, [
      el("button", { type: "submit", class: "btn-primary", text: busy ? "保存中…" : (isCreate ? "创建并放入空间" : "保存修改"), disabled: busy }),
      el("button", { type: "button", class: "alert-btn", text: "取消", disabled: busy, onClick: onCancel }),
    ]),
  ]);

  body.append(form);
}

export function createServiceDraft(device, service = null) {
  if (!service) {
    return {
      mode: "create",
      deviceId: device.id,
      revision: device.revision ?? 1,
      serviceId: "",
      name: "",
      type: "应用",
      environment: "宿主",
      endpoint: "",
      version: "",
      state: "registered",
      source: "手动登记",
      pinned: false,
    };
  }
  return {
    mode: "edit",
    deviceId: device.id,
    revision: device.revision ?? 1,
    serviceId: service.id,
    name: service.name || "",
    type: service.type || "应用",
    environment: service.environment || "宿主",
    endpoint: service.endpoint || "",
    version: service.version || "",
    state: service.state || "unknown",
    lastState: service.lastState || null,
    origin: service.origin || null,
    managedSource: service.managedSource || null,
    stale: Boolean(service.stale),
    source: service.source || "手动登记",
    pinned: Boolean(service.pinned),
  };
}

export function renderServiceForm(body, {
  device,
  draft,
  onSubmit,
  onCancel,
  onUnlockAuth,
  onRefreshConflict,
  onApplyConflictRevision,
  busy = false,
  error = null,
  errorStatus = 0,
  errorDetails = null,
  conflictState = null,
}) {
  clear(body);
  const isCreate = draft.mode === "create";

  const feedback = renderErrorBox({
    error,
    errorStatus,
    errorDetails,
    onUnlockAuth,
    conflictState,
    onRefreshConflict,
    onApplyConflictRevision,
    currentRevision: draft.revision,
    pendingChangedLabels: isCreate ? ["新增服务"] : [`服务「${draft.name || draft.serviceId}」`],
  });

  body.append(
    el("form", {
      class: "panel-form",
      onSubmit: (e) => {
        e.preventDefault();
        if (onSubmit) onSubmit();
      },
    }, [
      el("div", { class: "passive-note" }, [
        el("div", { text: `目标设备：${device.name}（${device.id} · rev ${draft.revision}）` }),
        !isCreate && draft.origin === "report"
          ? el("div", {
              class: "meta-row",
              text: `原为报告采集服务${draft.managedSource ? `（${draft.managedSource}）` : ""}${draft.stale && draft.lastState ? `，已过期（上次：${draft.lastState}）` : ""}；保存修改后将转为手工维护。`,
            })
          : null,
      ]),
      feedback,
      el("div", { class: "form-grid-2" }, [
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "form-label", for: "sf-name", text: "服务名称 *" }),
          el("input", {
            id: "sf-name",
            type: "text",
            class: "form-input",
            required: true,
            placeholder: "例如：Home Assistant / SSH",
            value: draft.name,
            onInput: (e) => { draft.name = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "sf-type", text: "类别" }),
          el("select", { id: "sf-type", class: "form-input", onChange: (e) => { draft.type = e.target.value; } },
            SERVICE_TYPE_OPTIONS.map((t) => el("option", { value: t, text: t, selected: draft.type === t })),
          ),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "sf-env", text: "运行环境" }),
          el("select", { id: "sf-env", class: "form-input", onChange: (e) => { draft.environment = e.target.value; } },
            SERVICE_ENV_OPTIONS.map((env) => el("option", { value: env, text: env, selected: draft.environment === env })),
          ),
        ]),
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "form-label", for: "sf-endpoint", text: "入口（协议/地址/端口，仅作文本展示）" }),
          el("input", {
            id: "sf-endpoint",
            type: "text",
            class: "form-input mono",
            placeholder: "例如：http://192.168.10.20:8123 或 192.168.10.20:22",
            value: draft.endpoint,
            onInput: (e) => { draft.endpoint = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "sf-state", text: "运行状态" }),
          el("select", { id: "sf-state", class: "form-input", onChange: (e) => { draft.state = e.target.value; } },
            SERVICE_STATE_OPTIONS.map((o) => el("option", { value: o.value, text: o.label, selected: draft.state === o.value })),
          ),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "sf-version", text: "版本（可选）" }),
          el("input", {
            id: "sf-version",
            type: "text",
            class: "form-input mono",
            value: draft.version,
            onInput: (e) => { draft.version = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "form-label", for: "sf-source", text: "来源" }),
          el("input", {
            id: "sf-source",
            type: "text",
            class: "form-input",
            value: draft.source,
            onInput: (e) => { draft.source = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "checkbox-inline" }, [
            el("input", {
              type: "checkbox",
              checked: Boolean(draft.pinned),
              onChange: (e) => { draft.pinned = e.target.checked; },
            }),
            el("span", { text: "在设备摘要中置顶显示" }),
          ]),
        ]),
      ]),
      el("div", { class: "form-actions" }, [
        el("button", { type: "submit", class: "btn-primary", text: busy ? "保存中…" : (isCreate ? "登记服务" : "保存服务"), disabled: busy }),
        el("button", { type: "button", class: "alert-btn", text: "取消", disabled: busy, onClick: onCancel }),
      ]),
    ]),
  );
}

export function createReportDraft(device) {
  return {
    deviceId: device.id,
    revision: device.revision ?? 1,
    provenanceOverride: "", // "" = follow report envelope (defaults to manual when undeclared)
    source: "",
    reportedAt: "",
    rawText: "",
    fileName: "",
    fileError: null,
  };
}

export function resolveEffectiveReportMeta(draft, curPreview) {
  const declaredProv = curPreview?.ok ? (curPreview.envelopeProvenance || null) : null;
  const declaredSource = curPreview?.ok ? (curPreview.summary?.source || null) : null;
  const declaredAt = curPreview?.ok ? (curPreview.summary?.reportedAt || null) : null;
  const hasProvOverride = Boolean(draft.provenanceOverride);

  const effectiveProvenance = hasProvOverride
    ? draft.provenanceOverride
    : (declaredProv || "manual");
  const effectiveSource = draft.source.trim() || declaredSource || "manual-import";
  const effectiveReportedAt = draft.reportedAt.trim() || declaredAt || null;
  const isUpgradingToCollected =
    effectiveProvenance === "collected" &&
    hasProvOverride &&
    declaredProv !== "collected";

  return {
    declaredProv,
    declaredSource,
    declaredAt,
    hasProvOverride,
    effectiveProvenance,
    effectiveSource,
    effectiveReportedAt,
    isUpgradingToCollected,
  };
}

export function renderReportImportForm(body, {
  device,
  draft,
  onRerender,
  onSubmit,
  onCancel,
  onUnlockAuth,
  onRefreshConflict,
  onApplyConflictRevision,
  busy = false,
  error = null,
  errorStatus = 0,
  errorDetails = null,
  resultBanner = null,
  conflictState = null,
  onClearResult = null,
}) {
  clear(body);

  const preview = draft.rawText.trim() ? inspectHostReportPayload(draft.rawText, device) : null;
  const resultWrap = el("div", { class: "report-submit-result-wrap" });
  function renderResultWrap(banner) {
    clear(resultWrap);
    if (!banner) return;
    resultWrap.append(
      el("div", { class: `form-alert ${banner.tone === "ok" ? "is-ok" : "is-warn"}`, role: "status" }, [
        el("div", { class: "form-alert-title", text: "上次提交结果" }),
        el("div", { class: "form-alert-text", text: banner.text }),
      ]),
    );
  }
  renderResultWrap(resultBanner);

  const feedback = renderErrorBox({
    error,
    errorStatus,
    errorDetails,
    onUnlockAuth,
    conflictState,
    onRefreshConflict,
    onApplyConflictRevision,
    currentRevision: draft.revision,
    pendingChangedLabels: ["导入主机报告"],
  });

  const fileInput = el("input", {
    type: "file",
    accept: ".json,.txt,application/json,text/plain",
    class: "form-file-input",
    onChange: async (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      if (f.size > 262144) {
        draft.fileName = `${f.name}（超过 256 KiB 上限）`;
        draft.fileError = "所选文件超过服务端 256 KiB 请求体上限，请精简后再导入。";
        if (onRerender) onRerender();
        return;
      }
      try {
        const text = await f.text();
        draft.fileError = null;
        draft.rawText = text;
        draft.fileName = f.name;
        // Clear any stale previous submit result when a new file is selected
        if (onClearResult) onClearResult();
        renderResultWrap(null);
        // Same rule as paste: leave provenanceOverride/source/reportedAt empty so envelope values flow through symmetrically!
        if (onRerender) onRerender();
      } catch {
        draft.fileName = "读取失败";
        draft.fileError = "无法读取所选本地文件。";
        if (onRerender) onRerender();
      }
    },
  });

  const submitBtn = el("button", {
    type: "submit",
    class: "btn-primary",
    text: busy ? "导入中…" : "确认核对并导入报告",
    disabled: busy || !preview || !preview.ok,
  });

  const previewBox = el("div", { class: "report-preview-box" });

  function updatePreviewInPlace() {
    clear(previewBox);
    const curPreview = draft.rawText.trim() ? inspectHostReportPayload(draft.rawText, device) : null;
    const meta = resolveEffectiveReportMeta(draft, curPreview);
    submitBtn.disabled = busy || !curPreview || !curPreview.ok;

    if (!curPreview) {
      previewBox.append(el("div", { class: "meta-row", text: "粘贴 JSON 或选择本地 .json 文件后，将在此显示字段核对摘要、报告声明与生效来源、系统证据和冲突提示。" }));
      return;
    }
    if (!curPreview.ok) {
      previewBox.append(el("div", { class: "form-alert is-err", text: curPreview.error }));
      return;
    }
    const s = curPreview.summary;
    const badgeTone = meta.effectiveProvenance === "collected" && meta.effectiveReportedAt && meta.effectiveSource && !s.isStale
      ? "is-ok"
      : "is-warn";
    const badgeText = meta.effectiveProvenance === "collected"
      ? (meta.effectiveReportedAt && meta.effectiveSource
          ? (s.isStale ? "生效：采集证据（可能过期）" : "生效：采集证据")
          : "生效：采集证据（缺来源/时间）")
      : meta.effectiveProvenance === "manual"
        ? "生效：手工报告（不标为已确认）"
        : "生效：待核实（pending）";

    previewBox.append(
      el("div", { class: "drawer-section-head" }, [
        el("strong", { text: "导入前核对摘要（预览，尚未提交）" }),
        el("span", { class: `badge ${badgeTone}`, text: badgeText }),
      ]),
      el("div", { class: "kv-grid" }, [
        el("div", { class: "kv-item" }, [
          el("div", { class: "kv-label", text: "报告声明来源分级" }),
          el("div", { class: "kv-val mono", text: meta.declaredProv || "未声明（默认 manual）" }),
        ]),
        el("div", { class: "kv-item" }, [
          el("div", { class: "kv-label", text: "本次生效来源分级" }),
          el("div", {
            class: "kv-val mono",
            text: meta.hasProvOverride ? `${meta.effectiveProvenance}（手动覆盖）` : `${meta.effectiveProvenance}（跟随信封）`,
          }),
        ]),
        el("div", { class: "kv-item" }, [
          el("div", { class: "kv-label", text: "生效来源标识 (source)" }),
          el("div", { class: "kv-val mono", text: `${meta.effectiveSource}${!draft.source.trim() && meta.declaredSource ? "（信封）" : ""}` }),
        ]),
        el("div", { class: "kv-item" }, [
          el("div", { class: "kv-label", text: "生效观测时间 (reportedAt)" }),
          el("div", { class: "kv-val mono", text: meta.effectiveReportedAt || "未知（服务端仅记接收时间）" }),
        ]),
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "平台 / 硬件标识" }), el("div", { class: "kv-val mono", text: [s.platform || "未注明", s.hardwareModel].filter(Boolean).join(" · ") })]),
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "系统与版本" }), el("div", { class: "kv-val", text: [s.osName, s.osVersion].filter(Boolean).join(" ") || "未提供" })]),
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "构建号 / 内核" }), el("div", { class: "kv-val mono", text: [s.osBuild, s.osKernel].filter(Boolean).join(" / ") || "未提供" })]),
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "架构 (CPU / 进程)" }), el("div", { class: "kv-val mono", text: [s.osCpuArch, s.osProcessArch].filter(Boolean).join(" / ") || "未提供" })]),
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "服务清单" }), el("div", { class: "kv-val", text: s.servicesCollected === true && s.services.length === 0 ? "已采集为空（0 项）" : `${s.services.length} 项${s.servicesCollected === false ? "（未标记完整采集）" : ""}` })]),
        el("div", { class: "kv-item" }, [el("div", { class: "kv-label", text: "地址记录" }), el("div", { class: "kv-val mono", text: s.addresses.length > 0 ? s.addresses.join(", ") : "无" })]),
      ]),
    );
    if (meta.isUpgradingToCollected) {
      previewBox.append(
        el("div", {
          class: "form-alert is-warn",
          text: `报告原声明为「${meta.declaredProv || "未声明"}」，你已手动覆盖为「collected」，提交前请确认其来自真实只读采集器。`,
        }),
      );
    }
    if (s.missingOsFields.length > 0) {
      previewBox.append(el("div", { class: "meta-row", text: `缺失系统字段：${s.missingOsFields.join("、")}` }));
    }
    for (const c of s.osConflicts) {
      previewBox.append(el("div", { class: "conflict-banner", text: `预览冲突/待核实：${c}` }));
    }
    for (const w of s.warnings) {
      previewBox.append(el("div", { class: "form-alert is-warn", text: `预览提示：${w}` }));
    }
  }
  updatePreviewInPlace();

  body.append(
    el("form", {
      class: "panel-form",
      onSubmit: (e) => {
        e.preventDefault();
        const curPreview = draft.rawText.trim() ? inspectHostReportPayload(draft.rawText, device) : null;
        if (!curPreview || !curPreview.ok) {
          updatePreviewInPlace();
          return;
        }
        const meta = resolveEffectiveReportMeta(draft, curPreview);
        if (onSubmit) {
          onSubmit({
            revision: draft.revision,
            provenance: meta.effectiveProvenance,
            source: meta.effectiveSource,
            reportedAt: meta.effectiveReportedAt,
            report: curPreview.payload,
          });
        }
      },
    }, [
      el("div", { class: "passive-note" }, [
        el("strong", { text: `导入目标设备：${device.name}` }),
        el("div", { class: "meta-row mono", text: `ID: ${device.id} · rev ${draft.revision} · 位置: ${formatPlacement(device, ZONE_LABEL_MAP)}` }),
        el("div", { class: "meta-row", text: `当前系统：${[device.os?.name, device.os?.version].filter(Boolean).join(" ") || "未知"}（${device.os?.confidence || "unknown"}）` }),
        el("div", { class: "meta-row", text: "说明：粘贴与选择本地文件使用同一套来源解析规则。手工登记的服务不会被报告误删；硬件标识仅作参考，不覆盖已登记型号。" }),
      ]),
      resultWrap,
      draft.fileError
        ? el("div", { class: "form-alert is-err", role: "alert", text: draft.fileError })
        : null,
      feedback,
      el("div", { class: "form-grid-2" }, [
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "rf-prov", text: "来源分级覆盖（默认跟随信封）" }),
          el("select", {
            id: "rf-prov",
            class: "form-input",
            onChange: (e) => {
              draft.provenanceOverride = e.target.value;
              updatePreviewInPlace();
            },
          }, [
            el("option", { value: "", text: "跟随报告信封（未声明则默认 manual）", selected: !draft.provenanceOverride }),
            el("option", { value: "manual", text: "覆盖为 manual（手工粘贴/录入）", selected: draft.provenanceOverride === "manual" }),
            el("option", { value: "collected", text: "覆盖为 collected（只读采集器输出）", selected: draft.provenanceOverride === "collected" }),
            el("option", { value: "pending", text: "覆盖为 pending（待核对证据）", selected: draft.provenanceOverride === "pending" }),
          ]),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: "rf-source", text: "来源标识覆盖（留空跟随信封）" }),
          el("input", {
            id: "rf-source",
            type: "text",
            class: "form-input",
            placeholder: "留空跟随报告 source，否则 manual-import",
            value: draft.source,
            onInput: (e) => {
              draft.source = e.target.value;
              updatePreviewInPlace();
            },
          }),
        ]),
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "form-label", for: "rf-at", text: "观测时间覆盖（ISO 8601，留空跟随信封）" }),
          el("input", {
            id: "rf-at",
            type: "text",
            class: "form-input mono",
            placeholder: "留空跟随报告 reportedAt，无则视为未知",
            value: draft.reportedAt,
            onInput: (e) => {
              draft.reportedAt = e.target.value;
              updatePreviewInPlace();
            },
          }),
        ]),
      ]),
      el("div", { class: "form-field" }, [
        el("div", { class: "drawer-section-head" }, [
          el("label", { class: "form-label", for: "rf-raw", text: "粘贴结构化报告 JSON 或选择本地文件" }),
          el("span", { class: "meta-row", text: draft.fileName ? `已选：${draft.fileName}` : "禁止含 command/cmd/exec/shell/script/sudo/powershell" }),
        ]),
        fileInput,
        el("textarea", {
          id: "rf-raw",
          class: "form-textarea mono report-textarea",
          rows: "9",
          placeholder: '{\n  "provenance": "collected",\n  "source": "synthetic-host-report",\n  "reportedAt": "2027-01-01T12:00:00+00:00",\n  "report": { "platform": "macos", "os": { "productName": "macOS", "productVersion": "15.4.1" }, "servicesCollected": true, "services": [] }\n}',
          value: draft.rawText,
          onInput: (e) => {
            draft.rawText = e.target.value;
            if (onClearResult) onClearResult();
            renderResultWrap(null);
            updatePreviewInPlace();
          },
        }),
      ]),
      previewBox,
      el("div", { class: "form-actions" }, [
        submitBtn,
        el("button", { type: "button", class: "alert-btn", text: "关闭", disabled: busy, onClick: onCancel }),
      ]),
    ]),
  );
}
