const VALID_SCENARIOS = new Set(["dns", "normal", "remote", "stale"]);

// Admin Bearer token is kept strictly in module memory (never localStorage,
// sessionStorage, cookies, URL, console logs, error messages, or diagnostics).
let _adminToken = "";

export function setAdminToken(token) {
  _adminToken = typeof token === "string" ? token.trim() : "";
}

export function clearAdminToken() {
  _adminToken = "";
}

export function hasAdminToken() {
  return _adminToken.length > 0;
}

export class ApiError extends Error {
  constructor(message, { status = 0, code = null, details = null, wwwAuthenticate = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.wwwAuthenticate = wwwAuthenticate;
  }
}

function buildHeaders({ json = false, extra = null } = {}) {
  const headers = { Accept: "application/json" };
  if (json) headers["Content-Type"] = "application/json; charset=utf-8";
  if (_adminToken) headers.Authorization = `Bearer ${_adminToken}`;
  if (extra) Object.assign(headers, extra);
  return headers;
}

async function parseErrorResponse(resp) {
  const wwwAuth = resp.headers.get("WWW-Authenticate");
  let payload = null;
  try {
    const txt = await resp.text();
    if (txt) payload = JSON.parse(txt);
  } catch {
    payload = null;
  }
  const msg =
    (payload && typeof payload.error === "string" && payload.error) ||
    (resp.status === 401
      ? "需要有效的管理令牌（401 未授权）"
      : resp.status === 403
        ? "当前模式只读或请求来源被拒绝（403）"
        : resp.status === 409
          ? "数据版本冲突，请先读取最新版本再确认（409）"
          : resp.status === 422
            ? "提交字段校验未通过（422）"
            : resp.status === 413
              ? "请求内容超过 256 KiB 上限（413）"
              : `服务返回 HTTP ${resp.status}`);
  return new ApiError(msg, {
    status: resp.status,
    code: payload?.code ? String(payload.code) : null,
    details: payload?.details ?? null,
    wwwAuthenticate: wwwAuth,
  });
}

async function apiRequest(path, { method = "GET", body = undefined, signal, headers: extraHeaders = null } = {}) {
  // Always use same-origin relative /api/* path; never send credentials to external origins.
  if (typeof path !== "string" || !path.startsWith("/api/")) {
    throw new Error("非法的接口路径");
  }
  const hasBody = body !== undefined;
  const resp = await fetch(path, {
    method,
    headers: buildHeaders({ json: hasBody, extra: extraHeaders }),
    body: hasBody ? JSON.stringify(body) : undefined,
    cache: "no-store",
    credentials: "same-origin",
    signal,
  });
  if (!resp.ok) {
    throw await parseErrorResponse(resp);
  }
  const text = await resp.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    throw new Error("无法解析服务端返回的 JSON");
  }
}

function normalizeArray(v) {
  return Array.isArray(v) ? v : [];
}

export function normalizeDevice(d) {
  const osRaw = d?.os && typeof d.os === "object" ? d.os : {};
  const placementRaw = d?.placement && typeof d.placement === "object" ? d.placement : {};
  const services = normalizeArray(d?.services).map((s) => ({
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
    lastState: s?.lastState ? String(s.lastState) : null,
    origin: s?.origin === "report" ? "report" : s?.origin === "manual" ? "manual" : null,
    managedSource: s?.managedSource ? String(s.managedSource) : null,
    stale: Boolean(s?.stale),
    confirmation: typeof s?.confirmation === "string" ? s.confirmation : null,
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
  }));

  const addressRecords = normalizeArray(d?.addressRecords).map((r) => ({
    address: r?.address ? String(r.address) : "",
    kind: r?.kind ? String(r.kind) : null,
    interface: r?.interface ? String(r.interface) : null,
    source: r?.source ? String(r.source) : null,
    at: r?.at ? String(r.at) : null,
    confirmation: r?.confirmation ? String(r.confirmation) : null,
  })).filter((r) => r.address);

  const inventory = typeof d?.inventory === "string" ? d.inventory : "uncollected";
  const servicesCollected = typeof d?.servicesCollected === "boolean"
    ? d.servicesCollected
    : inventory === "complete";

  return {
    id: String(d?.id ?? ""),
    revision: typeof d?.revision === "number" && Number.isFinite(d.revision) ? d.revision : 1,
    name: String(d?.name ?? "未命名设备"),
    kind: d?.kind ? String(d.kind) : null,
    group: d?.group ? String(d.group) : "智能设备",
    aliases: normalizeArray(d?.aliases).map((a) => String(a)).filter(Boolean),
    model: d?.model ? String(d.model) : null,
    photo: d?.photo ? String(d.photo) : null,
    room: d?.room ? String(d.room) : null,
    placement: {
      zone: placementRaw.zone ? String(placementRaw.zone) : null,
      slot: placementRaw.slot ? String(placementRaw.slot) : null,
    },
    connection: d?.connection ? String(d.connection) : null,
    addresses: normalizeArray(d?.addresses).map((a) => String(a)).filter(Boolean),
    addressRecords,
    gateway: d?.gateway ? String(d.gateway) : null,
    dns: d?.dns ? String(d.dns) : null,
    state: typeof d?.state === "string" ? d.state : "unknown",
    seenAt: d?.seenAt ? String(d.seenAt) : null,
    freshness: typeof d?.freshness === "string" ? d.freshness : null,
    stale: Boolean(d?.stale),
    inventory,
    servicesCollected,
    servicesCollectedAt: d?.servicesCollectedAt ? String(d.servicesCollectedAt) : null,
    servicesSource: d?.servicesSource ? String(d.servicesSource) : null,
    hardwareModel: d?.hardwareModel ? String(d.hardwareModel) : null,
    notes: d?.notes ? String(d.notes) : null,
    os: {
      id: osRaw.id ? String(osRaw.id) : null,
      name: osRaw.name ? String(osRaw.name) : null,
      version: osRaw.version ? String(osRaw.version) : null,
      edition: osRaw.edition ? String(osRaw.edition) : null,
      release: osRaw.release ? String(osRaw.release) : null,
      build: osRaw.build ? String(osRaw.build) : null,
      kernel: osRaw.kernel ? String(osRaw.kernel) : null,
      arch: osRaw.arch ? String(osRaw.arch) : null,
      cpuArch: osRaw.cpuArch ? String(osRaw.cpuArch) : null,
      processArch: osRaw.processArch ? String(osRaw.processArch) : null,
      productType: osRaw.productType ?? null,
      hardwareModel: osRaw.hardwareModel ? String(osRaw.hardwareModel) : null,
      source: osRaw.source ? String(osRaw.source) : null,
      at: osRaw.at ? String(osRaw.at) : null,
      stale: Boolean(osRaw.stale),
      confidence: typeof osRaw.confidence === "string" ? osRaw.confidence : "unknown",
      candidate: osRaw.candidate ? String(osRaw.candidate) : null,
      conflicts: normalizeArray(osRaw.conflicts),
    },
    services,
    conflicts: normalizeArray(d?.conflicts),
    discovery: d?.discovery && typeof d.discovery === "object"
      ? {
          tracked: Boolean(d.discovery.tracked),
          managedState: Boolean(d.discovery.managedState),
          confirmation: typeof d.discovery.confirmation === "string" ? d.discovery.confirmation : "pending",
          presence: typeof d.discovery.presence === "string" ? d.discovery.presence : "unknown",
          evidenceClass: typeof d.discovery.evidenceClass === "string" ? d.discovery.evidenceClass : "unknown",
          source: d.discovery.source ? String(d.discovery.source) : null,
          sourceKind: d.discovery.sourceKind ? String(d.discovery.sourceKind) : null,
          interface: d.discovery.interface ? String(d.discovery.interface) : null,
          firstSeenAt: d.discovery.firstSeenAt ? String(d.discovery.firstSeenAt) : null,
          lastSeenAt: d.discovery.lastSeenAt ? String(d.discovery.lastSeenAt) : null,
          lastActiveAt: d.discovery.lastActiveAt ? String(d.discovery.lastActiveAt) : null,
          lastState: d.discovery.lastState ? String(d.discovery.lastState) : null,
          observedHostname: d.discovery.observedHostname ? String(d.discovery.observedHostname) : null,
          macs: normalizeArray(d.discovery.macs),
          identitiesCount: typeof d.discovery.identitiesCount === "number" ? d.discovery.identitiesCount : 0,
          missingFromLatest: Boolean(d.discovery.missingFromLatest),
          ttlSeconds: typeof d.discovery.ttlSeconds === "number" ? d.discovery.ttlSeconds : 900,
          stale: Boolean(d.discovery.stale),
          visibilityScope: d.discovery.visibilityScope ? String(d.discovery.visibilityScope) : null,
          sshEligible: Boolean(d.discovery.sshEligible),
        }
      : null,
    sshBinding: d?.sshBinding && typeof d.sshBinding === "object"
      ? {
          deviceId: String(d.sshBinding.deviceId ?? d?.id ?? ""),
          bindingVersion: typeof d.sshBinding.bindingVersion === "number" ? d.sshBinding.bindingVersion : 1,
          host: String(d.sshBinding.host ?? ""),
          port: typeof d.sshBinding.port === "number" ? d.sshBinding.port : 22,
          username: String(d.sshBinding.username ?? ""),
          expectedFingerprint: String(d.sshBinding.expectedFingerprint ?? ""),
          expectedHostKeyType: d.sshBinding.expectedHostKeyType ? String(d.sshBinding.expectedHostKeyType) : null,
          linuxVerified: Boolean(d.sshBinding.linuxVerified),
          status: typeof d.sshBinding.status === "string" ? d.sshBinding.status : "active",
          verifiedAt: d.sshBinding.verifiedAt ? String(d.sshBinding.verifiedAt) : null,
          verifiedBy: d.sshBinding.verifiedBy ? String(d.sshBinding.verifiedBy) : null,
          lastCollectAt: d.sshBinding.lastCollectAt ? String(d.sshBinding.lastCollectAt) : null,
          lastCollectStatus: d.sshBinding.lastCollectStatus ? String(d.sshBinding.lastCollectStatus) : null,
          lastCollectCode: d.sshBinding.lastCollectCode ? String(d.sshBinding.lastCollectCode) : null,
          lastCollectSummary: d.sshBinding.lastCollectSummary ? String(d.sshBinding.lastCollectSummary) : null,
        }
      : null,
    createdAt: d?.createdAt ? String(d.createdAt) : null,
    updatedAt: d?.updatedAt ? String(d.updatedAt) : null,
  };
}

function normalizeLink(l, idx = 0) {
  return {
    id: String(l?.id ?? `link-${idx}`),
    from: String(l?.from ?? ""),
    to: String(l?.to ?? ""),
    label: l?.label ? String(l.label) : "",
    evidence: typeof l?.evidence === "string" ? l.evidence : "unknown",
    source: l?.source ? String(l.source) : null,
    at: l?.at ? String(l.at) : null,
  };
}

function normalizeOverview(raw) {
  if (!raw || typeof raw !== "object") {
    throw new Error("接口返回的数据格式无效（不是 JSON 对象）");
  }
  const mode = raw.mode === "live" ? "live" : raw.mode === "demo" ? "demo" : "unknown";
  const scenario = typeof raw.scenario === "string" ? raw.scenario : null;
  const capsRaw = raw.capabilities && typeof raw.capabilities === "object" ? raw.capabilities : {};
  const capabilities = {
    inventoryWrite: mode === "live" && Boolean(capsRaw.inventoryWrite),
    reportImport: mode === "live" && Boolean(capsRaw.reportImport),
    sshCollect: mode === "live" && Boolean(capsRaw.sshCollect),
  };

  const devices = normalizeArray(raw.devices)
    .map((d) => normalizeDevice(d))
    .filter((d) => d.id.length > 0);

  const links = normalizeArray(raw.links)
    .map((l, idx) => normalizeLink(l, idx))
    .filter((l) => l.from && l.to);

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
    observedAt: e?.observedAt ? String(e.observedAt) : null,
    text: String(e?.text ?? ""),
    deviceId: e?.deviceId ? String(e.deviceId) : null,
    serviceId: e?.serviceId ? String(e.serviceId) : null,
    pathId: e?.pathId ? String(e.pathId) : null,
    category: e?.category ? String(e.category) : null,
    field: e?.field ? String(e.field) : null,
    source: e?.source ? String(e.source) : null,
  }));

  return {
    mode,
    scenario,
    updatedAt: raw.updatedAt ? String(raw.updatedAt) : null,
    capabilities,
    discoverySummary: raw.discoverySummary && typeof raw.discoverySummary === "object" ? raw.discoverySummary : null,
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
  const json = await apiRequest(url, { signal });
  return normalizeOverview(json);
}

export async function checkAuth({ signal } = {}) {
  return apiRequest("/api/auth/check", { signal });
}

export async function fetchDeviceDetail(deviceId, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}`, { signal });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
    links: normalizeArray(json?.links).map((l, idx) => normalizeLink(l, idx)),
    history: normalizeArray(json?.history),
    reports: normalizeArray(json?.reports).map((r) => ({
      id: r?.id ? String(r.id) : "",
      deviceId: r?.deviceId ? String(r.deviceId) : deviceId,
      source: r?.source ? String(r.source) : null,
      provenance: r?.provenance ? String(r.provenance) : null,
      confirmationStatus: r?.confirmationStatus ? String(r.confirmationStatus) : null,
      reportedAt: r?.reportedAt ? String(r.reportedAt) : null,
      receivedAt: r?.receivedAt ? String(r.receivedAt) : null,
      applied: Boolean(r?.applied),
      status: r?.status ? String(r.status) : "unknown",
      summary: r?.summary ? String(r.summary) : null,
      hardwareModel: r?.hardwareModel ? String(r.hardwareModel) : null,
      conflicts: normalizeArray(r?.conflicts),
    })),
  };
}

export async function fetchDeviceReports(deviceId, { limit = 50, signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/reports?limit=${encodeURIComponent(String(limit))}`, { signal });
  return normalizeArray(json?.reports).map((r) => ({
    id: r?.id ? String(r.id) : "",
    deviceId: r?.deviceId ? String(r.deviceId) : deviceId,
    source: r?.source ? String(r.source) : null,
    provenance: r?.provenance ? String(r.provenance) : null,
    confirmationStatus: r?.confirmationStatus ? String(r.confirmationStatus) : null,
    reportedAt: r?.reportedAt ? String(r.reportedAt) : null,
    receivedAt: r?.receivedAt ? String(r.receivedAt) : null,
    applied: Boolean(r?.applied),
    status: r?.status ? String(r.status) : "unknown",
    summary: r?.summary ? String(r.summary) : null,
    hardwareModel: r?.hardwareModel ? String(r.hardwareModel) : null,
    conflicts: normalizeArray(r?.conflicts),
  }));
}

export async function createDevice(payload, { signal } = {}) {
  const json = await apiRequest("/api/devices", { method: "POST", body: payload, signal });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
    links: normalizeArray(json?.links).map((l, idx) => normalizeLink(l, idx)),
    warnings: normalizeArray(json?.warnings),
    conflicts: normalizeArray(json?.conflicts),
  };
}

export async function updateDevice(deviceId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}`, {
    method: "PUT",
    body: payload,
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
    links: normalizeArray(json?.links).map((l, idx) => normalizeLink(l, idx)),
    warnings: normalizeArray(json?.warnings),
    conflicts: normalizeArray(json?.conflicts),
  };
}

export async function deleteDevice(deviceId, revision, { signal } = {}) {
  return apiRequest(`/api/devices/${encodeURIComponent(deviceId)}?revision=${encodeURIComponent(String(revision))}`, {
    method: "DELETE",
    headers: { "If-Match": `"${revision}"` },
    signal,
  });
}

export async function importDeviceReport(deviceId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/reports`, {
    method: "POST",
    body: payload,
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
    warnings: normalizeArray(json?.warnings),
    conflicts: normalizeArray(json?.conflicts),
  };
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

export async function fetchDiscoveryStatus({ signal } = {}) {
  return apiRequest("/api/discovery/status", { signal });
}

export async function fetchDiscoveryPending({ status = "open", signal } = {}) {
  return apiRequest(`/api/discovery/pending?status=${encodeURIComponent(status)}`, { signal });
}

export async function configureDiscoverySource(sourceId, payload, { signal } = {}) {
  return apiRequest(`/api/discovery/sources/${encodeURIComponent(sourceId)}`, {
    method: "PUT",
    body: payload,
    signal,
  });
}

export async function deleteDiscoverySource(sourceId, { signal } = {}) {
  return apiRequest(`/api/discovery/sources/${encodeURIComponent(sourceId)}`, {
    method: "DELETE",
    signal,
  });
}

export async function syncDiscoveryNow({ signal } = {}) {
  return apiRequest("/api/discovery/sync", { method: "POST", body: {}, signal });
}

export async function confirmDiscoveredDevice(deviceId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/confirm`, {
    method: "POST",
    body: payload || {},
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
  };
}

export async function linkDiscoveredDevice(deviceId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/link`, {
    method: "POST",
    body: payload,
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
  };
}

export async function resolveDiscoveryPending(pendingId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/discovery/pending/${encodeURIComponent(pendingId)}/resolve`, {
    method: "POST",
    body: payload,
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
  };
}

export async function saveDeviceSshBinding(deviceId, payload, { signal } = {}) {
  return apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/ssh-binding`, {
    method: "PUT",
    body: payload,
    signal,
  });
}

export async function deleteDeviceSshBinding(deviceId, bindingVersion = null, { signal } = {}) {
  const suffix = Number.isInteger(bindingVersion) && bindingVersion >= 1
    ? `?bindingVersion=${encodeURIComponent(String(bindingVersion))}`
    : "";
  return apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/ssh-binding${suffix}`, {
    method: "DELETE",
    signal,
  });
}

export async function collectDeviceLinuxSsh(deviceId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/collect/linux-ssh`, {
    method: "POST",
    body: payload,
    signal,
  });
  return {
    ...json,
    import: json?.import
      ? {
          ...json.import,
          device: json.import.device ? normalizeDevice(json.import.device) : null,
        }
      : null,
    dockerImport: json?.dockerImport
      ? {
          ...json.dockerImport,
          device: json.dockerImport.device ? normalizeDevice(json.dockerImport.device) : null,
        }
      : null,
  };
}
