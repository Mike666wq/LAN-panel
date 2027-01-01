const VALID_SCENARIOS = new Set(["dns", "normal", "remote", "stale"]);

function normalizeArray(v) {
  return Array.isArray(v) ? v : [];
}

function normalizeOverview(raw) {
  if (!raw || typeof raw !== "object") {
    throw new Error("接口返回的数据格式无效（不是 JSON 对象）");
  }
  const mode = raw.mode === "live" ? "live" : raw.mode === "demo" ? "demo" : "unknown";
  const scenario = typeof raw.scenario === "string" ? raw.scenario : null;

  const devices = normalizeArray(raw.devices).map((d) => ({
    id: String(d?.id ?? ""),
    name: String(d?.name ?? "未命名设备"),
    kind: d?.kind ? String(d.kind) : null,
    group: d?.group ? String(d.group) : "智能设备",
    model: d?.model ? String(d.model) : null,
    photo: d?.photo ? String(d.photo) : null,
    room: d?.room ? String(d.room) : null,
    connection: d?.connection ? String(d.connection) : null,
    addresses: normalizeArray(d?.addresses).map((a) => String(a)),
    gateway: d?.gateway ? String(d.gateway) : null,
    dns: d?.dns ? String(d.dns) : null,
    state: typeof d?.state === "string" ? d.state : "unknown",
    seenAt: d?.seenAt ? String(d.seenAt) : null,
    inventory: typeof d?.inventory === "string" ? d.inventory : "uncollected",
    os: d?.os && typeof d.os === "object"
      ? {
          id: d.os.id ? String(d.os.id) : null,
          name: d.os.name ? String(d.os.name) : null,
          version: d.os.version ? String(d.os.version) : null,
          build: d.os.build ? String(d.os.build) : null,
          kernel: d.os.kernel ? String(d.os.kernel) : null,
          arch: d.os.arch ? String(d.os.arch) : null,
          cpuArch: d.os.cpuArch ? String(d.os.cpuArch) : null,
          source: d.os.source ? String(d.os.source) : null,
          at: d.os.at ? String(d.os.at) : null,
          confidence: typeof d.os.confidence === "string" ? d.os.confidence : "unknown",
          candidate: d.os.candidate ? String(d.os.candidate) : null,
        }
      : {
          id: null,
          name: null,
          version: null,
          build: null,
          kernel: null,
          arch: null,
          cpuArch: null,
          source: null,
          at: null,
          confidence: "unknown",
          candidate: null,
        },
    services: normalizeArray(d?.services).map((s) => ({
      id: String(s?.id ?? ""),
      name: String(s?.name ?? "未命名服务"),
      type: s?.type ? String(s.type) : null,
      version: s?.version ? String(s.version) : null,
      environment: s?.environment ? String(s.environment) : null,
      endpoint: s?.endpoint ? String(s.endpoint) : null,
      source: s?.source ? String(s.source) : null,
      at: s?.at ? String(s.at) : null,
      pinned: Boolean(s?.pinned),
      state: typeof s?.state === "string" ? s.state : "unknown",
      checks: normalizeArray(s?.checks).map((c) => ({
        location: c?.location ? String(c.location) : "未知位置",
        target: c?.target ? String(c.target) : null,
        protocol: c?.protocol ? String(c.protocol) : null,
        state: typeof c?.state === "string" ? c.state : "unknown",
        latencyMs: typeof c?.latencyMs === "number" && Number.isFinite(c.latencyMs) ? c.latencyMs : null,
        detail: c?.detail ? String(c.detail) : null,
        at: c?.at ? String(c.at) : null,
        pathId: c?.pathId ? String(c.pathId) : null,
      })),
    })),
  })).filter((d) => d.id.length > 0);

  const links = normalizeArray(raw.links).map((l, idx) => ({
    id: String(l?.id ?? `link-${idx}`),
    from: String(l?.from ?? ""),
    to: String(l?.to ?? ""),
    label: l?.label ? String(l.label) : "",
    evidence: typeof l?.evidence === "string" ? l.evidence : "unknown",
    source: l?.source ? String(l.source) : null,
    at: l?.at ? String(l.at) : null,
  })).filter((l) => l.from && l.to);

  const paths = normalizeArray(raw.paths).map((p, idx) => ({
    id: String(p?.id ?? `path-${idx}`),
    name: String(p?.name ?? "未命名路径"),
    view: typeof p?.view === "string" ? p.view : "route",
    from: p?.from ? String(p.from) : null,
    target: p?.target ? String(p.target) : null,
    serviceId: p?.serviceId ? String(p.serviceId) : null,
    protocol: p?.protocol ? String(p.protocol) : null,
    state: typeof p?.state === "string" ? p.state : "unknown",
    at: p?.at ? String(p.at) : null,
    hops: normalizeArray(p?.hops).map((h) => ({
      label: String(h?.label ?? "节点"),
      deviceId: h?.deviceId ? String(h.deviceId) : null,
      state: typeof h?.state === "string" ? h.state : "unknown",
      evidence: typeof h?.evidence === "string" ? h.evidence : "unknown",
      source: h?.source ? String(h.source) : null,
      at: h?.at ? String(h.at) : null,
      detail: h?.detail ? String(h.detail) : null,
    })),
  }));

  const events = normalizeArray(raw.events).map((e, idx) => ({
    id: String(e?.id ?? `evt-${idx}`),
    at: e?.at ? String(e.at) : null,
    text: String(e?.text ?? ""),
    deviceId: e?.deviceId ? String(e.deviceId) : null,
    serviceId: e?.serviceId ? String(e.serviceId) : null,
    pathId: e?.pathId ? String(e.pathId) : null,
  }));

  return {
    mode,
    scenario,
    updatedAt: raw.updatedAt ? String(raw.updatedAt) : null,
    devices,
    links,
    paths,
    events,
  };
}

export async function fetchOverview({ scenario = null, signal } = {}) {
  let url = "/api/overview";
  if (scenario && VALID_SCENARIOS.has(scenario)) {
    url += `?scenario=${encodeURIComponent(scenario)}`;
  }
  const resp = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-store",
    credentials: "same-origin",
    signal,
  });
  if (!resp.ok) {
    throw new Error(`服务返回 HTTP ${resp.status}`);
  }
  const text = await resp.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    throw new Error("无法解析服务端返回的 JSON");
  }
  return normalizeOverview(json);
}

export async function fetchManifest() {
  const resp = await fetch("assets/manifest.json", {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-cache",
    credentials: "same-origin",
  });
  if (!resp.ok) {
    throw new Error(`无法读取本地素材清单 (HTTP ${resp.status})`);
  }
  return resp.json();
}
