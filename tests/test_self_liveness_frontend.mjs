import assert from "node:assert/strict";
import {
  classifyServiceHealth,
  deviceHasStale,
  discoveryPresenceMeta,
  getDeviceLastObservedAt,
  getLastObservedAt,
  isDeviceRecentlyDeparted,
  isDeviceTrulyOnline,
  isOverviewStale,
  isSelfLivenessApplied,
  selfLivenessInfo,
} from "../web/js/format.js";

const NOW_MS = Date.now();
const OLD_NEIGHBOR_AT = new Date(NOW_MS - 19 * 60 * 60 * 1000).toISOString();
const FRESH_HB_AT = new Date(NOW_MS - 60 * 1000).toISOString();
const FUTURE_ANOMALY_AT = new Date(NOW_MS + 4 * 60 * 60 * 1000).toISOString();

function makeAppliedWithStaleNonManagedDiscovery(overrides = {}) {
  return {
    id: "synth-host",
    name: "合成宿主",
    kind: "服务器",
    group: "服务主机",
    addresses: ["192.0.2.60"],
    state: "online",
    freshness: "fresh",
    stale: false,
    seenAt: OLD_NEIGHBOR_AT,
    inventory: "complete",
    os: { id: "linuxmint", name: "Linux Mint", version: "22.3", confidence: "confirmed", stale: false, at: FRESH_HB_AT },
    services: [
      { id: "svc-ok", name: "SSH", state: "running", stale: false, at: FRESH_HB_AT, checks: [{ location: "LAN", state: "ok", at: FRESH_HB_AT }] },
    ],
    discovery: {
      tracked: true,
      managedState: false,
      confirmation: "confirmed",
      presence: "stale",
      evidenceClass: "cached",
      source: "host-neighbor",
      sourceKind: "host_neighbor",
      interface: "wlo1",
      lastSeenAt: OLD_NEIGHBOR_AT,
      missingFromLatest: true,
      stale: true,
    },
    selfLiveness: {
      active: true,
      applied: true,
      status: "online",
      source: "host-self-heartbeat",
      address: "192.0.2.60",
      interface: "wlo1",
      observedAt: FRESH_HB_AT,
      ttlSeconds: 180,
      stale: false,
      previousState: "unknown",
      message: "宿主本地心跳有效",
    },
    ...overrides,
  };
}

function testAppliedSelfLivenessWithNonManagedStaleDiscovery() {
  for (const presence of ["stale", "offline", "unknown"]) {
    const dev = makeAppliedWithStaleNonManagedDiscovery({
      discovery: {
        ...makeAppliedWithStaleNonManagedDiscovery().discovery,
        presence,
      },
    });
    const ov = { mode: "live", devices: [dev], paths: [] };

    assert.equal(isOverviewStale(ov), false);
    assert.equal(isSelfLivenessApplied(dev), true);
    assert.equal(isDeviceTrulyOnline(dev, ov), true);
    assert.deepEqual(discoveryPresenceMeta(dev, false), { label: "在线", tone: "ok" });
    assert.equal(isDeviceRecentlyDeparted(dev), false);
    assert.equal(deviceHasStale(dev), false);
    assert.equal(getDeviceLastObservedAt(dev), FRESH_HB_AT);
    assert.equal(getLastObservedAt(ov), FRESH_HB_AT);

    const slMeta = selfLivenessInfo(dev.selfLiveness, dev);
    assert.equal(slMeta.label, "有效");
    assert.equal(slMeta.badgeLabel, "本机心跳");
    assert.equal(slMeta.quickLabel, "本机心跳有效");
    assert.equal(slMeta.tone, "ok");
    assert.equal(slMeta.isAbnormal, false);
  }
}

function testExplicitOfflineSleepingAndManagedPriorityPreserved() {
  const base = makeAppliedWithStaleNonManagedDiscovery();

  const explicitOffline = { ...base, state: "offline" };
  assert.equal(isSelfLivenessApplied(explicitOffline), false);
  assert.equal(isDeviceTrulyOnline(explicitOffline), false);
  assert.deepEqual(discoveryPresenceMeta(explicitOffline, false), { label: "离线", tone: "err" });
  assert.equal(isDeviceRecentlyDeparted(explicitOffline), true);
  assert.equal(selfLivenessInfo(explicitOffline.selfLiveness, explicitOffline).applied, false);
  assert.equal(selfLivenessInfo(explicitOffline.selfLiveness, explicitOffline).label, "保留手工状态");
  assert.equal(getDeviceLastObservedAt(explicitOffline), OLD_NEIGHBOR_AT);

  const explicitSleeping = { ...base, state: "sleeping" };
  assert.equal(isSelfLivenessApplied(explicitSleeping), false);
  assert.equal(isDeviceTrulyOnline(explicitSleeping), false);
  assert.deepEqual(discoveryPresenceMeta(explicitSleeping, false), { label: "休眠", tone: "warn" });
  assert.equal(selfLivenessInfo(explicitSleeping.selfLiveness, explicitSleeping).applied, false);

  const managedOffline = makeAppliedWithStaleNonManagedDiscovery({
    discovery: {
      ...base.discovery,
      managedState: true,
      presence: "offline",
      stale: false,
    },
  });
  assert.equal(isSelfLivenessApplied(managedOffline), false);
  assert.equal(isDeviceTrulyOnline(managedOffline), false);
  assert.deepEqual(discoveryPresenceMeta(managedOffline, false), { label: "已失联", tone: "err" });
  assert.equal(isDeviceRecentlyDeparted(managedOffline), true);
  assert.equal(selfLivenessInfo(managedOffline.selfLiveness, managedOffline).label, "保留第一层发现");

  const managedStale = makeAppliedWithStaleNonManagedDiscovery({
    discovery: {
      ...base.discovery,
      managedState: true,
      presence: "stale",
      stale: true,
    },
  });
  assert.equal(isDeviceTrulyOnline(managedStale), false);
  assert.deepEqual(discoveryPresenceMeta(managedStale, false), { label: "观测过期", tone: "warn" });
  assert.equal(deviceHasStale(managedStale), true);
  assert.equal(isDeviceRecentlyDeparted(managedStale), true);
}

function testSelfLivenessStatusesNeverExposeRawEnglishCodes() {
  const codes = [
    "stale",
    "missing",
    "invalid",
    "mismatch",
    "time_anomaly",
    "address_conflict",
    "address_not_registered",
    "managed_state_preserved",
    "manual_state_preserved",
    "unknown",
    "unexpected_future_code",
  ];
  for (const status of codes) {
    const sl = {
      active: false,
      applied: false,
      status,
      stale: status === "stale",
      observedAt: FUTURE_ANOMALY_AT,
    };
    const meta = selfLivenessInfo(sl);
    assert.ok(meta, `meta missing for ${status}`);
    assert.ok(!meta.label.includes(status), `label leaked raw code ${status}: ${meta.label}`);
    assert.ok(!meta.quickLabel.includes(status), `quickLabel leaked raw code ${status}: ${meta.quickLabel}`);
    assert.ok(!/[a-z_]{3,}/.test(meta.label), `label contains english token: ${meta.label}`);
    assert.ok(!/[a-z_]{3,}/.test(meta.quickLabel), `quickLabel contains english token: ${meta.quickLabel}`);

    // Unapplied heartbeat must never overwrite device last observed time
    const dev = makeAppliedWithStaleNonManagedDiscovery({
      state: "unknown",
      selfLiveness: sl,
    });
    assert.equal(getDeviceLastObservedAt(dev), OLD_NEIGHBOR_AT);
  }

  // Preserved state with stale heartbeat must keep both facts
  const preservedStale = selfLivenessInfo({
    active: false,
    applied: false,
    status: "manual_state_preserved",
    stale: true,
    observedAt: OLD_NEIGHBOR_AT,
  });
  assert.equal(preservedStale.badgeLabel, "本机心跳过期");
  assert.equal(preservedStale.tone, "warn");
  assert.equal(preservedStale.isAbnormal, true);
  assert.ok(preservedStale.label.includes("保留手工状态"));
  assert.ok(preservedStale.label.includes("过期"));
}

function testInventoryHeartbeatAndStalenessRemainIndependent() {
  // Valid heartbeat + stale inventory -> still online with valid heartbeat, inventory stale separately
  const onlineStaleInv = makeAppliedWithStaleNonManagedDiscovery({
    inventory: "stale",
  });
  assert.equal(isDeviceTrulyOnline(onlineStaleInv), true);
  assert.deepEqual(discoveryPresenceMeta(onlineStaleInv, false), { label: "在线", tone: "ok" });
  assert.equal(selfLivenessInfo(onlineStaleInv.selfLiveness, onlineStaleInv).tone, "ok");
  assert.equal(deviceHasStale(onlineStaleInv), true);
  assert.equal(classifyServiceHealth(onlineStaleInv.services[0], { nowMs: new Date(FRESH_HB_AT).getTime() }).kind, "available");

  // Stale heartbeat + complete fresh inventory + managed online -> stays online, inventory ok, heartbeat stale
  const managedOnlineStaleHb = {
    ...makeAppliedWithStaleNonManagedDiscovery({
      inventory: "complete",
      seenAt: FRESH_HB_AT,
      discovery: {
        tracked: true,
        managedState: true,
        confirmation: "confirmed",
        presence: "online",
        evidenceClass: "active",
        source: "router-clients",
        lastSeenAt: FRESH_HB_AT,
        missingFromLatest: false,
        stale: false,
      },
      selfLiveness: {
        active: false,
        applied: false,
        status: "stale",
        source: "host-self-heartbeat",
        observedAt: OLD_NEIGHBOR_AT,
        stale: true,
      },
    }),
  };
  assert.equal(isDeviceTrulyOnline(managedOnlineStaleHb), true);
  assert.deepEqual(discoveryPresenceMeta(managedOnlineStaleHb, false), { label: "在线", tone: "ok" });
  assert.equal(selfLivenessInfo(managedOnlineStaleHb.selfLiveness, managedOnlineStaleHb).badgeLabel, "本机心跳过期");
  assert.equal(deviceHasStale(managedOnlineStaleHb), false);
}

testAppliedSelfLivenessWithNonManagedStaleDiscovery();
testExplicitOfflineSleepingAndManagedPriorityPreserved();
testSelfLivenessStatusesNeverExposeRawEnglishCodes();
testInventoryHeartbeatAndStalenessRemainIndependent();
console.log("PASS: self_liveness frontend regression tests");
