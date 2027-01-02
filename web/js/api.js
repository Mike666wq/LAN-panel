import { isTrustedTransport } from "./linux-ssh.js";

const VALID_SCENARIOS = new Set(["dns", "normal", "remote", "stale"]);

// Admin Bearer token is kept strictly in module memory (never localStorage,
// sessionStorage, cookies, URL, console logs, error messages, or diagnostics).
// Persistent browser auth uses the server-issued HttpOnly SameSite=Strict cookie.
let _adminToken = "";
let _hasActiveSession = false;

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

function assertTrustedAdminTransport(loc = globalThis.location) {
  const transport = isTrustedTransport(loc);
  if (!transport.trusted) {
    const msg = !loc || typeof loc.protocol !== "string"
      ? "无法确认当前页面传输协议，已阻止发送管理令牌；请改用本机回环、私有内网 IP（RFC 1918 / IPv6 ULA）或外部 HTTPS 反向代理访问。"
      : "当前页面通过非回环、非私有内网的明文 HTTP 访问。为防止管理令牌暴露于公网或非受信域名，已阻止发送管理令牌；请改用本机回环、私有内网 IP（RFC 1918 / IPv6 ULA）或外部 HTTPS 反向代理访问。";
    throw new ApiError(msg, { code: "insecure_transport" });
  }
}

export function setAdminToken(token) {
  const next = typeof token === "string" ? token.trim() : "";
  if (next) {
    try {
      assertTrustedAdminTransport();
    } catch (err) {
      _adminToken = "";
      throw err;
    }
  }
  _adminToken = next;
}

export function clearAdminToken() {
  _adminToken = "";
}

export function hasAdminToken() {
  return _adminToken.length > 0;
}

export function hasAdminSession() {
  return _hasActiveSession;
}

export function setAdminSessionActive(active) {
  _hasActiveSession = Boolean(active);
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
  const hasExplicitAuth = Boolean(
    extraHeaders && Object.keys(extraHeaders).some((k) => k.toLowerCase() === "authorization"),
  );
  const isSessionCreate = method === "POST" && path === "/api/auth/session";
  if (_adminToken || hasExplicitAuth || isSessionCreate) {
    assertTrustedAdminTransport();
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
    tier: s?.tier === "core" || s?.tier === "system" ? s.tier : null,
    state: typeof s?.state === "string" ? s.state : "unknown",
    expectedState: typeof s?.expectedState === "string" ? s.expectedState : null,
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
      stale: Boolean(c?.stale),
      latencyMs: typeof c?.latencyMs === "number" && Number.isFinite(c.latencyMs) ? c.latencyMs : null,
      detail: c?.detail ? String(c.detail) : null,
      at: c?.at ? String(c.at) : null,
      pathId: c?.pathId ? String(c.pathId) : null,
    })),
    probeHistory: normalizeArray(s?.probeHistory),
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
    serviceSummary: d?.serviceSummary && typeof d.serviceSummary === "object"
      ? {
          coreCount: typeof d.serviceSummary.coreCount === "number" ? d.serviceSummary.coreCount : 0,
          systemCount: typeof d.serviceSummary.systemCount === "number" ? d.serviceSummary.systemCount : 0,
          systemFailedCount: typeof d.serviceSummary.systemFailedCount === "number" ? d.serviceSummary.systemFailedCount : 0,
          systemRunningCount: typeof d.serviceSummary.systemRunningCount === "number" ? d.serviceSummary.systemRunningCount : 0,
          systemIdleCount: typeof d.serviceSummary.systemIdleCount === "number" ? d.serviceSummary.systemIdleCount : 0,
          systemCompletedCount: typeof d.serviceSummary.systemCompletedCount === "number" ? d.serviceSummary.systemCompletedCount : 0,
        }
      : null,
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
          vendor: d.discovery.vendor ? String(d.discovery.vendor) : null,
          macs: normalizeArray(d.discovery.macs),
          identitiesCount: typeof d.discovery.identitiesCount === "number" ? d.discovery.identitiesCount : 0,
          missingFromLatest: Boolean(d.discovery.missingFromLatest),
          ttlSeconds: typeof d.discovery.ttlSeconds === "number" ? d.discovery.ttlSeconds : 900,
          stale: Boolean(d.discovery.stale),
          visibilityScope: d.discovery.visibilityScope ? String(d.discovery.visibilityScope) : null,
          sshEligible: Boolean(d.discovery.sshEligible),
        }
      : null,
    isProjected: Boolean(d?.isProjected),
    easytierPeer: d?.easytierPeer && typeof d.easytierPeer === "object" ? d.easytierPeer : null,
    selfLiveness: d?.selfLiveness && typeof d.selfLiveness === "object"
      ? {
          active: Boolean(d.selfLiveness.active),
          applied: Boolean(d.selfLiveness.applied),
          status: typeof d.selfLiveness.status === "string" ? d.selfLiveness.status : "unknown",
          source: d.selfLiveness.source ? String(d.selfLiveness.source) : null,
          address: d.selfLiveness.address ? String(d.selfLiveness.address) : null,
          interface: d.selfLiveness.interface ? String(d.selfLiveness.interface) : null,
          observedAt: d.selfLiveness.observedAt ? String(d.selfLiveness.observedAt) : null,
          ttlSeconds: typeof d.selfLiveness.ttlSeconds === "number" ? d.selfLiveness.ttlSeconds : null,
          stale: Boolean(d.selfLiveness.stale),
          previousState: d.selfLiveness.previousState ? String(d.selfLiveness.previousState) : null,
          message: d.selfLiveness.message ? String(d.selfLiveness.message) : null,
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
    networkRoles: normalizeArray(d?.networkRoles).map((r) => normalizeNetworkRole(r)).filter(Boolean),
    networkRelations: normalizeArray(d?.networkRelations).map((r) => normalizeNetworkRelation(r)).filter(Boolean),
    createdAt: d?.createdAt ? String(d.createdAt) : null,
    updatedAt: d?.updatedAt ? String(d.updatedAt) : null,
  };
}

export function normalizeNetworkRole(r) {
  if (!r || typeof r !== "object" || !r.role) return null;
  return {
    deviceId: r.deviceId ? String(r.deviceId) : null,
    role: String(r.role),
    label: r.label ? String(r.label) : String(r.role),
    confirmation: typeof r.confirmation === "string" ? r.confirmation : "unknown",
    evidence: typeof r.evidence === "string" ? r.evidence : "unknown",
    source: r.source ? String(r.source) : null,
    at: r.at ? String(r.at) : null,
    note: r.note ? String(r.note) : null,
    updatedAt: r.updatedAt ? String(r.updatedAt) : null,
  };
}

export function normalizeNetworkRelation(r) {
  if (!r || typeof r !== "object" || !r.id) return null;
  return {
    id: String(r.id),
    deviceId: r.deviceId ? String(r.deviceId) : "",
    purpose: r.purpose ? String(r.purpose) : "默认用途",
    targetCategory: typeof r.targetCategory === "string" ? r.targetCategory : "default",
    mode: typeof r.mode === "string" ? r.mode : "unverified",
    proxyProtocol: r.proxyProtocol ? String(r.proxyProtocol) : null,
    nextHopDeviceId: r.nextHopDeviceId ? String(r.nextHopDeviceId) : null,
    nextHopAddress: r.nextHopAddress ? String(r.nextHopAddress) : null,
    nextHopLabel: r.nextHopLabel ? String(r.nextHopLabel) : null,
    upstreamDeviceId: r.upstreamDeviceId ? String(r.upstreamDeviceId) : null,
    upstreamLabel: r.upstreamLabel ? String(r.upstreamLabel) : null,
    accessPointDeviceId: r.accessPointDeviceId ? String(r.accessPointDeviceId) : null,
    accessPointLabel: r.accessPointLabel ? String(r.accessPointLabel) : null,
    proxyEndpoint: r.proxyEndpoint ? String(r.proxyEndpoint) : null,
    destination: r.destination ? String(r.destination) : null,
    configuredState: typeof r.configuredState === "string" ? r.configuredState : "unknown",
    observedState: typeof r.observedState === "string" ? r.observedState : "unknown",
    effectiveObservedState: typeof r.effectiveObservedState === "string" ? r.effectiveObservedState : (typeof r.observedState === "string" ? r.observedState : "unknown"),
    lastObservedState: r.lastObservedState ? String(r.lastObservedState) : null,
    isTrustedObserved: Boolean(r.isTrustedObserved),
    evidence: typeof r.evidence === "string" ? r.evidence : "unknown",
    confirmation: typeof r.confirmation === "string" ? r.confirmation : "unknown",
    source: r.source ? String(r.source) : null,
    at: r.at ? String(r.at) : null,
    observedAt: r.observedAt ? String(r.observedAt) : null,
    ttlSeconds: typeof r.ttlSeconds === "number" ? r.ttlSeconds : null,
    freshness: typeof r.freshness === "string" ? r.freshness : null,
    stale: Boolean(r.stale),
    danglingReason: r.danglingReason ? String(r.danglingReason) : null,
    note: r.note ? String(r.note) : null,
    createdAt: r.createdAt ? String(r.createdAt) : null,
    updatedAt: r.updatedAt ? String(r.updatedAt) : null,
  };
}

export function normalizeNetworkPath(p) {
  if (!p || typeof p !== "object" || !p.id) return null;
  return {
    id: String(p.id),
    relationId: p.relationId ? String(p.relationId) : null,
    deviceId: p.deviceId ? String(p.deviceId) : null,
    purpose: p.purpose ? String(p.purpose) : "",
    targetCategory: typeof p.targetCategory === "string" ? p.targetCategory : "default",
    mode: typeof p.mode === "string" ? p.mode : "unverified",
    modeLabel: p.modeLabel ? String(p.modeLabel) : String(p.mode || "unverified"),
    proxyProtocol: p.proxyProtocol ? String(p.proxyProtocol) : null,
    proxyProtocolLabel: p.proxyProtocolLabel ? String(p.proxyProtocolLabel) : null,
    status: typeof p.status === "string" ? p.status : "unknown",
    freshness: typeof p.freshness === "string" ? p.freshness : null,
    stale: Boolean(p.stale),
    downgradeReason: p.downgradeReason ? String(p.downgradeReason) : null,
    configuredState: typeof p.configuredState === "string" ? p.configuredState : null,
    observedState: typeof p.observedState === "string" ? p.observedState : null,
    isTrustedObserved: Boolean(p.isTrustedObserved),
    provesProxySegment: Boolean(p.provesProxySegment),
    provesProxyTraffic: Boolean(p.provesProxyTraffic),
    configuredForProxy: Boolean(p.configuredForProxy),
    upstreamConfirmed: Boolean(p.upstreamConfirmed),
    flags: normalizeArray(p.flags).map((f) => String(f)),
    accessPointCandidates: normalizeArray(p.accessPointCandidates),
    accessPointAmbiguityReason: p.accessPointAmbiguityReason ? String(p.accessPointAmbiguityReason) : null,
    hops: normalizeArray(p.hops).map((h) => ({
      kind: typeof h?.kind === "string" ? h.kind : "node",
      deviceId: h?.deviceId ? String(h.deviceId) : null,
      label: h?.label ? String(h.label) : "节点",
      detail: h?.detail ? String(h.detail) : null,
      evidence: typeof h?.evidence === "string" ? h.evidence : "unknown",
      state: typeof h?.state === "string" ? h.state : "unknown",
      source: h?.source ? String(h.source) : null,
      at: h?.at ? String(h.at) : null,
      isTrafficExit: Boolean(h?.isTrafficExit),
      isProxyTraffic: Boolean(h?.isProxyTraffic),
      isObservedProxy: Boolean(h?.isObservedProxy),
      confirmed: Boolean(h?.confirmed),
      candidates: normalizeArray(h?.candidates),
      ambiguityReason: h?.ambiguityReason ? String(h.ambiguityReason) : null,
    })),
    edges: normalizeArray(p.edges).map((e) => ({
      from: typeof e?.from === "number" ? e.from : 0,
      to: typeof e?.to === "number" ? e.to : 0,
      style: e?.style === "solid" || e?.style === "dashed" ? e.style : "dotted",
      evidence: typeof e?.evidence === "string" ? e.evidence : "unknown",
      state: typeof e?.state === "string" ? e.state : "unknown",
      label: e?.label ? String(e.label) : "",
      confirmed: Boolean(e?.confirmed),
    })),
    source: p.source ? String(p.source) : null,
    at: p.at ? String(p.at) : null,
    observedAt: p.observedAt ? String(p.observedAt) : null,
    note: p.note ? String(p.note) : null,
  };
}

function normalizeLink(l, idx = 0) {
  return {
    id: String(l?.id ?? `link-${idx}`),
    from: String(l?.from ?? ""),
    to: String(l?.to ?? ""),
    label: l?.label ? String(l.label) : "",
    evidence: typeof l?.evidence === "string" ? l.evidence : "unknown",
    layer: typeof l?.layer === "string" ? l.layer : null,
    latencyMs: typeof l?.latencyMs === "number" && Number.isFinite(l.latencyMs) ? l.latencyMs : null,
    isRelay: Boolean(l?.isRelay),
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
    networkSummary: raw.networkSummary && typeof raw.networkSummary === "object" ? raw.networkSummary : null,
    networkPaths: normalizeArray(raw.networkPaths).map((p) => normalizeNetworkPath(p)).filter(Boolean),
    diagnostics: raw.diagnostics && typeof raw.diagnostics === "object" ? raw.diagnostics : null,
    gateway: raw.gateway && typeof raw.gateway === "object" ? raw.gateway : null,
    probes: raw.probes && typeof raw.probes === "object" ? raw.probes : null,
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

export async function createAdminSession(token, { signal } = {}) {
  const next = typeof token === "string" ? token.trim() : "";
  assertTrustedAdminTransport();
  if (!next) {
    throw new ApiError("请输入管理令牌", { status: 400, code: "missing_token" });
  }
  const json = await apiRequest("/api/auth/session", {
    method: "POST",
    body: { token: next },
    signal,
  });
  _adminToken = "";
  _hasActiveSession = Boolean(json?.authenticated ?? json?.ok);
  return json;
}

export async function destroyAdminSession({ signal } = {}) {
  try {
    return await apiRequest("/api/auth/session", { method: "DELETE", signal });
  } finally {
    _adminToken = "";
    _hasActiveSession = false;
  }
}

export async function listDeviceTokens(deviceId, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/tokens`, { signal });
  return normalizeArray(json?.tokens).map((t) => ({
    id: String(t?.id ?? ""),
    deviceId: String(t?.deviceId ?? deviceId),
    label: String(t?.label ?? ""),
    scope: String(t?.scope ?? "device:report"),
    createdAt: t?.createdAt ? String(t.createdAt) : null,
    lastUsedAt: t?.lastUsedAt ? String(t.lastUsedAt) : null,
    revokedAt: t?.revokedAt ? String(t.revokedAt) : null,
  })).filter((t) => t.id.length > 0);
}

export async function createDeviceToken(deviceId, { label = "" } = {}, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/tokens`, {
    method: "POST",
    body: { label: String(label ?? "").trim() },
    signal,
  });
  return {
    ok: Boolean(json?.ok),
    token: typeof json?.token === "string" ? json.token : "",
    record: json?.record && typeof json.record === "object"
      ? {
          id: String(json.record.id ?? ""),
          deviceId: String(json.record.deviceId ?? deviceId),
          label: String(json.record.label ?? ""),
          scope: String(json.record.scope ?? "device:report"),
          createdAt: json.record.createdAt ? String(json.record.createdAt) : null,
          lastUsedAt: json.record.lastUsedAt ? String(json.record.lastUsedAt) : null,
          revokedAt: json.record.revokedAt ? String(json.record.revokedAt) : null,
        }
      : null,
  };
}

export async function revokeDeviceToken(deviceId, tokenId, { signal } = {}) {
  return apiRequest(
    `/api/devices/${encodeURIComponent(deviceId)}/tokens/${encodeURIComponent(tokenId)}`,
    { method: "DELETE", signal },
  );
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

export async function mergeDevices(targetDeviceId, { sourceDeviceId }, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(targetDeviceId)}/merge`, {
    method: "POST",
    body: { sourceDeviceId },
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
  };
}

export async function undoDeviceMerge(mergeId, { signal } = {}) {
  return apiRequest(`/api/devices/merges/${encodeURIComponent(mergeId)}/undo`, {
    method: "POST",
    body: {},
    signal,
  });
}

export async function bindDeviceMac(deviceId, { mac, pendingId = null }, { signal } = {}) {
  const body = pendingId ? { mac, pendingId } : { mac };
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/bind-mac`, {
    method: "POST",
    body,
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

export async function collectDeviceSsh(deviceId, payload, { signal } = {}) {
  const encodedId = encodeURIComponent(deviceId);
  let json;
  try {
    json = await apiRequest(`/api/devices/${encodedId}/collect/ssh`, {
      method: "POST",
      body: payload,
      signal,
    });
  } catch (err) {
    // Graceful fallback to legacy route when talking to older backend versions
    if (err?.status === 404 || err?.status === 405) {
      json = await apiRequest(`/api/devices/${encodedId}/collect/linux-ssh`, {
        method: "POST",
        body: payload,
        signal,
      });
    } else {
      throw err;
    }
  }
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

export async function collectDeviceLinuxSsh(deviceId, payload, { signal } = {}) {
  return collectDeviceSsh(deviceId, payload, { signal });
}

export async function fetchNetworkRelations({ purpose = null, mode = null, deviceId = null, scenario = null, signal } = {}) {
  const params = new URLSearchParams();
  if (purpose) params.set("purpose", purpose);
  if (mode) params.set("mode", mode);
  if (deviceId) params.set("deviceId", deviceId);
  if (scenario && VALID_SCENARIOS.has(scenario)) params.set("scenario", scenario);
  const qs = params.toString();
  const json = await apiRequest(`/api/network-relations${qs ? `?${qs}` : ""}`, { signal });
  return {
    ...json,
    roles: normalizeArray(json?.roles).map((r) => normalizeNetworkRole(r)).filter(Boolean),
    relations: normalizeArray(json?.relations).map((r) => normalizeNetworkRelation(r)).filter(Boolean),
    networkPaths: normalizeArray(json?.networkPaths || json?.paths).map((p) => normalizeNetworkPath(p)).filter(Boolean),
    networkSummary: json?.networkSummary && typeof json.networkSummary === "object" ? json.networkSummary : null,
  };
}

export async function fetchDeviceNetworkRelations(deviceId, { scenario = null, signal } = {}) {
  const qs = scenario && VALID_SCENARIOS.has(scenario) ? `?scenario=${encodeURIComponent(scenario)}` : "";
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/network-relations${qs}`, { signal });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
    roles: normalizeArray(json?.roles).map((r) => normalizeNetworkRole(r)).filter(Boolean),
    relations: normalizeArray(json?.relations).map((r) => normalizeNetworkRelation(r)).filter(Boolean),
    paths: normalizeArray(json?.paths || json?.networkPaths).map((p) => normalizeNetworkPath(p)).filter(Boolean),
    conflicts: normalizeArray(json?.conflicts),
    suggestedRoles: normalizeArray(json?.suggestedRoles),
  };
}

export async function saveDeviceNetworkRoles(deviceId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/network-roles`, {
    method: "PUT",
    body: payload,
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
    roles: normalizeArray(json?.roles).map((r) => normalizeNetworkRole(r)).filter(Boolean),
  };
}

export async function createDeviceNetworkRelation(deviceId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/network-relations`, {
    method: "POST",
    body: payload,
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
    relation: json?.relation ? normalizeNetworkRelation(json.relation) : null,
    path: json?.path ? normalizeNetworkPath(json.path) : null,
  };
}

export async function replaceDeviceNetworkRelations(deviceId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/devices/${encodeURIComponent(deviceId)}/network-relations`, {
    method: "PUT",
    body: payload,
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
    relations: normalizeArray(json?.relations).map((r) => normalizeNetworkRelation(r)).filter(Boolean),
  };
}

export async function updateNetworkRelation(relationId, payload, { signal } = {}) {
  const json = await apiRequest(`/api/network-relations/${encodeURIComponent(relationId)}`, {
    method: "PUT",
    body: payload,
    signal,
  });
  return {
    ...json,
    device: json?.device ? normalizeDevice(json.device) : null,
    relation: json?.relation ? normalizeNetworkRelation(json.relation) : null,
    path: json?.path ? normalizeNetworkPath(json.path) : null,
  };
}

export async function deleteNetworkRelation(relationId, revision, { signal } = {}) {
  return apiRequest(`/api/network-relations/${encodeURIComponent(relationId)}?revision=${encodeURIComponent(String(revision))}`, {
    method: "DELETE",
    headers: { "If-Match": `"${revision}"` },
    signal,
  });
}

export function normalizeClassificationRule(r, idx = 0) {
  const parseOctet = (val) => {
    if (val === null || val === undefined || val === "") return null;
    const n = Number(val);
    return Number.isInteger(n) && n >= 0 && n <= 255 ? n : null;
  };
  return {
    id: String(r?.id ?? `rule-${idx + 1}`).trim() || `rule-${idx + 1}`,
    name: String(r?.name ?? "未命名规则").trim() || "未命名规则",
    subnet: String(r?.subnet ?? "").trim(),
    hostStart: parseOctet(r?.hostStart),
    hostEnd: parseOctet(r?.hostEnd),
    group: String(r?.group ?? "智能设备").trim() || "智能设备",
    kind: r?.kind ? String(r.kind).trim() : "",
    room: r?.room ? String(r.room).trim() : "",
    zone: r?.zone ? String(r.zone).trim() : "",
    enabled: r?.enabled !== false,
  };
}

export async function fetchClassificationRules({ signal } = {}) {
  const json = await apiRequest("/api/classification/rules", { signal });
  return {
    ...json,
    rules: normalizeArray(json?.rules).map((r, idx) => normalizeClassificationRule(r, idx)),
  };
}

export async function saveClassificationRules(rules, { signal } = {}) {
  const payloadRules = normalizeArray(rules).map((r, idx) => {
    const n = normalizeClassificationRule(r, idx);
    return {
      ...n,
      kind: n.kind || null,
      room: n.room || null,
      zone: n.zone || null,
    };
  });
  const json = await apiRequest("/api/classification/rules", {
    method: "PUT",
    body: { rules: payloadRules },
    signal,
  });
  return {
    ...json,
    ok: Boolean(json?.ok ?? true),
    rules: normalizeArray(json?.rules).map((r, idx) => normalizeClassificationRule(r, idx)),
  };
}

export async function applyClassificationRules({ onlyUnclassified = true } = {}, { signal } = {}) {
  const json = await apiRequest("/api/classification/apply", {
    method: "POST",
    body: { onlyUnclassified: Boolean(onlyUnclassified) },
    signal,
  });
  return {
    ...json,
    ok: Boolean(json?.ok ?? true),
    updatedCount: typeof json?.updatedCount === "number" && Number.isFinite(json.updatedCount) ? json.updatedCount : 0,
    updatedDeviceIds: normalizeArray(json?.updatedDeviceIds).map((id) => String(id)).filter(Boolean),
  };
}
