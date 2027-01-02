import assert from "node:assert/strict";
import {
  buildNetworkSummary,
  chooseDefaultNetworkBucket,
  describeRelationEvidenceState,
  reconstructRelationPath,
} from "../web/js/network-relations.js";

const NOW = "2027-01-02T02:00:00Z";
const FRESH = "2027-01-02T01:58:00Z";
const STALE = "2027-01-01T20:00:00Z";

function makeBaseDevices8() {
  return [
    { id: "rtr", name: "主路由", kind: "路由器", addresses: ["192.0.2.1"], networkRoles: [{ role: "main_router", confirmation: "confirmed" }], networkRelations: [] },
    { id: "sw", name: "交换机", kind: "交换机", addresses: ["192.0.2.2"], networkRoles: [{ role: "switch", confirmation: "confirmed" }], networkRelations: [] },
    { id: "ap", name: "客厅 AP", kind: "无线接入点", addresses: ["192.0.2.3"], networkRoles: [{ role: "ap", confirmation: "confirmed" }], networkRelations: [] },
    { id: "mint-box", name: "mint-box", kind: "服务器", addresses: ["192.0.2.60"], networkRoles: [], networkRelations: [] },
    {
      id: "dev-cfg",
      name: "工作站 A",
      kind: "台式机",
      addresses: ["192.0.2.21"],
      gateway: "192.0.2.1",
      dns: "192.0.2.1",
      networkRoles: [],
      networkRelations: [
        {
          id: "nr-1",
          deviceId: "dev-cfg",
          purpose: "默认外网",
          targetCategory: "internet",
          mode: "router_direct",
          nextHopDeviceId: "rtr",
          configuredState: "configured",
          observedState: "untested",
          evidence: "configured",
          confirmation: "manual",
          source: "手动登记",
          at: FRESH,
        },
      ],
    },
    { id: "dev-gw-field", name: "笔记本 B", kind: "笔记本", addresses: ["192.0.2.22"], gateway: "192.0.2.60", dns: "192.0.2.60", networkRoles: [], networkRelations: [] },
    { id: "dev-dns-field", name: "音箱 C", kind: "音箱", addresses: ["192.0.2.23"], dns: "192.0.2.60", networkRoles: [], networkRelations: [] },
    { id: "dev-plain", name: "手机 D", kind: "手机", addresses: ["192.0.2.24"], networkRoles: [], networkRelations: [] },
  ];
}

function testSparse8Devices1ConfiguredRouterDirect() {
  const devices = makeBaseDevices8();
  const links = [
    { from: "ap", to: "dev-gw-field", label: "Wi-Fi", evidence: "observed", at: FRESH },
    { from: "sw", to: "dev-cfg", label: "以太网", evidence: "observed", at: FRESH },
  ];
  const byId = new Map(devices.map((d) => [d.id, d]));
  const paths = devices.flatMap((d) => d.networkRelations.map((r) => reconstructRelationPath(r, byId, links, { now: NOW })));
  const summary = buildNetworkSummary(devices, paths, { now: NOW });

  assert.equal(summary.counts.totalDevices, 8);
  assert.equal(summary.counts.totalRelations, 1);
  assert.equal(summary.counts.gatewayCount, 0);
  assert.equal(summary.counts.directCount, 1);
  assert.equal(summary.counts.noTrustedRecordCount, 7);

  // 设备名含 mint-box、gateway/dns 字段指向它、AP 接入链路，均不得被推测入代理/旁路由桶
  assert.ok(!summary.buckets.gateway.includes("mint-box"));
  assert.ok(!summary.buckets.gateway.includes("dev-gw-field"));
  assert.ok(!summary.buckets.dns_only.includes("dev-dns-field"));
  assert.ok(summary.buckets.no_trusted.includes("mint-box"));
  assert.ok(summary.buckets.no_trusted.includes("dev-gw-field"));
  assert.ok(summary.buckets.no_trusted.includes("dev-dns-field"));

  // 默认分类必须落在唯一非空的 direct，而非空 gateway
  const bucket = chooseDefaultNetworkBucket(summary, devices, paths, { links, now: NOW });
  assert.equal(bucket, "direct");

  // 关系状态必须精确标识为「已配置 · 未测」且虚线
  const ev = describeRelationEvidenceState(devices[4].networkRelations[0], paths[0], false);
  assert.equal(ev.status, "configured");
  assert.equal(ev.isObserved, false);
  assert.equal(ev.isConfiguredOnly, true);
  assert.equal(ev.dashed, true);
  assert.equal(ev.suffix, "已配置 · 未测");
}

function testEmptyAndAllNoTrusted() {
  // 0 台设备
  const emptySummary = buildNetworkSummary([], [], { now: NOW });
  assert.equal(chooseDefaultNetworkBucket(emptySummary, [], [], { now: NOW }), "no_trusted");

  // 8 台设备全部无关系
  const devs8 = makeBaseDevices8().map((d) => ({ ...d, networkRelations: [] }));
  const sum8 = buildNetworkSummary(devs8, [], { now: NOW });
  assert.equal(sum8.counts.noTrustedRecordCount, 8);
  assert.equal(chooseDefaultNetworkBucket(sum8, devs8, [], { now: NOW }), "no_trusted");

  // 仅有 unverified 关系
  const devsUnv = makeBaseDevices8().map((d) => ({
    ...d,
    networkRelations: d.id === "dev-plain"
      ? [{ id: "nr-u", deviceId: "dev-plain", purpose: "默认外网", mode: "unverified", configuredState: "unknown", observedState: "unknown", evidence: "unknown", confirmation: "unknown", at: FRESH }]
      : [],
  }));
  const byId = new Map(devsUnv.map((d) => [d.id, d]));
  const pathsUnv = devsUnv.flatMap((d) => d.networkRelations.map((r) => reconstructRelationPath(r, byId, [], { now: NOW })));
  const sumUnv = buildNetworkSummary(devsUnv, pathsUnv, { now: NOW });
  assert.equal(chooseDefaultNetworkBucket(sumUnv, devsUnv, pathsUnv, { now: NOW }), "no_trusted");
  const evUnv = describeRelationEvidenceState(devsUnv[7].networkRelations[0], pathsUnv[0], false);
  assert.equal(evUnv.status, "unknown");
  assert.equal(evUnv.suffix, "未核实");
}

function testObservedWinsOverConfiguredOnlyAndDnsOnlyFallback() {
  const devs = [
    { id: "rtr", name: "主路由", networkRoles: [{ role: "main_router", confirmation: "confirmed" }], networkRelations: [] },
    { id: "proxy", name: "代理节点", networkRoles: [{ role: "proxy_node", confirmation: "confirmed" }], networkRelations: [] },
    {
      id: "d-gw-cfg",
      name: "仅配置网关",
      networkRelations: [{
        id: "nr-gw-cfg", deviceId: "d-gw-cfg", purpose: "默认外网", targetCategory: "internet",
        mode: "gateway_mint", nextHopDeviceId: "proxy", upstreamDeviceId: "rtr",
        configuredState: "configured", observedState: "untested", evidence: "configured", confirmation: "manual", source: "手动登记", at: FRESH,
      }],
    },
    {
      id: "d-dir-obs",
      name: "已观测直出",
      networkRelations: [{
        id: "nr-dir-obs", deviceId: "d-dir-obs", purpose: "默认外网", targetCategory: "internet",
        mode: "router_direct", nextHopDeviceId: "rtr",
        configuredState: "configured", observedState: "observed", evidence: "observed", confirmation: "confirmed", source: "合成路由观测", at: FRESH, observedAt: FRESH,
      }],
    },
  ];
  const byId = new Map(devs.map((d) => [d.id, d]));
  const paths = devs.flatMap((d) => d.networkRelations.map((r) => reconstructRelationPath(r, byId, [], { now: NOW })));
  const sum = buildNetworkSummary(devs, paths, { now: NOW });
  // gateway 仅配置，direct 为真观测 -> 默认优先 direct
  assert.equal(chooseDefaultNetworkBucket(sum, devs, paths, { now: NOW }), "direct");

  // 仅有 dns_only -> 默认落入 dns_only，不误判为代理
  const dnsOnlyDevs = [
    { id: "proxy", name: "代理节点", networkRoles: [{ role: "proxy_node", confirmation: "confirmed" }], networkRelations: [] },
    {
      id: "spk",
      name: "音箱",
      networkRelations: [{
        id: "nr-dns", deviceId: "spk", purpose: "DNS 解析", targetCategory: "dns",
        mode: "dns_only", nextHopDeviceId: "proxy",
        configuredState: "configured", observedState: "observed", evidence: "observed", confirmation: "confirmed", source: "合成DNS日志", at: FRESH, observedAt: FRESH,
      }],
    },
  ];
  const dById = new Map(dnsOnlyDevs.map((d) => [d.id, d]));
  const dPaths = [reconstructRelationPath(dnsOnlyDevs[1].networkRelations[0], dById, [], { now: NOW })];
  const dSum = buildNetworkSummary(dnsOnlyDevs, dPaths, { now: NOW });
  assert.equal(chooseDefaultNetworkBucket(dSum, dnsOnlyDevs, dPaths, { now: NOW }), "dns_only");
  const dEv = describeRelationEvidenceState(dnsOnlyDevs[1].networkRelations[0], dPaths[0], false);
  assert.equal(dEv.status, "observed_dns");
  assert.equal(dEv.tone, "warn");
  assert.equal(dEv.suffix, "已观测 DNS");
}

function testEvidenceStateDowngradeAndPartialAndStale() {
  const devs = new Map([
    ["rtr", { id: "rtr", name: "主路由", networkRoles: [{ role: "main_router", confirmation: "confirmed" }] }],
    ["proxy", { id: "proxy", name: "代理节点", networkRoles: [{ role: "proxy_node", confirmation: "confirmed" }] }],
    ["h", { id: "h", name: "终端" }],
  ]);

  // 1) 原始 observedState=observed 但来源不可追溯 -> 降级，不得显示「已观测」
  const fakeObsRel = {
    id: "nr-fake", deviceId: "h", purpose: "外网", mode: "gateway_mint", nextHopDeviceId: "proxy", upstreamDeviceId: "rtr",
    configuredState: "configured", observedState: "observed", evidence: "observed", confirmation: "confirmed",
    source: "手动登记", at: FRESH, observedAt: FRESH,
  };
  const fakePath = reconstructRelationPath(fakeObsRel, devs, [], { now: NOW });
  const fakeEv = describeRelationEvidenceState(fakeObsRel, fakePath, false);
  assert.equal(fakeEv.isObserved, false);
  assert.equal(fakeEv.status, "configured_downgraded");
  assert.equal(fakeEv.suffix, "仅配置 · 观测未采信");
  assert.equal(fakeEv.dashed, true);

  // 2) 上游未确认但本段已观测：不得计入完全已观测，独立归为 observed_partial
  const partialRel = {
    id: "nr-part", deviceId: "h", purpose: "外网", mode: "gateway_mint", nextHopDeviceId: "proxy", upstreamDeviceId: null,
    configuredState: "configured", observedState: "observed", evidence: "observed", confirmation: "confirmed",
    source: "合成代理日志", at: FRESH, observedAt: FRESH,
  };
  const partialPath = reconstructRelationPath(partialRel, devs, [], { now: NOW });
  assert.equal(partialPath.provesProxySegment, true);
  assert.equal(partialPath.provesProxyTraffic, false);
  const partialEv = describeRelationEvidenceState(partialRel, partialPath, false);
  assert.equal(partialEv.status, "observed_partial");
  assert.equal(partialEv.tone, "warn");
  assert.equal(partialEv.suffix, "本段已观测 · 上游未确认");

  // 3) 过期
  const staleRel = {
    id: "nr-stale", deviceId: "h", purpose: "外网", mode: "router_direct", nextHopDeviceId: "rtr",
    configuredState: "configured", observedState: "observed", evidence: "observed", confirmation: "confirmed",
    source: "合成观测", at: STALE, observedAt: STALE, ttlSeconds: 900,
  };
  const stalePath = reconstructRelationPath(staleRel, devs, [], { now: NOW });
  const staleEv = describeRelationEvidenceState(staleRel, stalePath, false);
  assert.equal(staleEv.status, "stale");
  assert.equal(staleEv.suffix, "已过期");
  assert.equal(staleEv.dashed, true);

  // 4) 失败
  const failRel = {
    id: "nr-fail", deviceId: "h", purpose: "DNS 解析", mode: "dns_only", nextHopDeviceId: "proxy",
    configuredState: "configured", observedState: "failed", evidence: "observed", confirmation: "confirmed",
    source: "合成DNS探针", at: FRESH, observedAt: FRESH,
  };
  const failPath = reconstructRelationPath(failRel, devs, [], { now: NOW });
  const failEv = describeRelationEvidenceState(failRel, failPath, false);
  assert.equal(failEv.status, "failed");
  assert.equal(failEv.suffix, "观测失败");

  // 5) 冲突
  const confEv = describeRelationEvidenceState(fakeObsRel, { ...partialPath, status: "conflict", flags: ["conflict"] }, true);
  assert.equal(confEv.status, "conflict");
  assert.equal(confEv.suffix, "冲突待核实");
}

function testPurposeFilterSelection() {
  const devs = [
    { id: "rtr", name: "主路由", networkRoles: [{ role: "main_router", confirmation: "confirmed" }], networkRelations: [] },
    { id: "proxy", name: "代理节点", networkRoles: [{ role: "proxy_node", confirmation: "confirmed" }], networkRelations: [] },
    {
      id: "h1", name: "主机 1",
      networkRelations: [
        { id: "r1", deviceId: "h1", purpose: "默认外网", mode: "gateway_mint", nextHopDeviceId: "proxy", upstreamDeviceId: "rtr", configuredState: "configured", observedState: "observed", evidence: "observed", confirmation: "confirmed", source: "合成观测", at: FRESH, observedAt: FRESH },
        { id: "r2", deviceId: "h1", purpose: "DNS 解析", mode: "dns_only", nextHopDeviceId: "proxy", configuredState: "configured", observedState: "untested", evidence: "configured", confirmation: "manual", source: "手动登记", at: FRESH },
      ],
    },
  ];
  const byId = new Map(devs.map((d) => [d.id, d]));
  const paths = devs.flatMap((d) => d.networkRelations.map((r) => reconstructRelationPath(r, byId, [], { now: NOW })));
  const allSum = buildNetworkSummary(devs, paths, { now: NOW });
  assert.equal(chooseDefaultNetworkBucket(allSum, devs, paths, { now: NOW }), "gateway");

  const dnsSum = buildNetworkSummary(devs, paths, { purpose: "DNS 解析", now: NOW });
  assert.equal(chooseDefaultNetworkBucket(dnsSum, devs, paths, { purpose: "DNS 解析", now: NOW }), "dns_only");
}

testSparse8Devices1ConfiguredRouterDirect();
testEmptyAndAllNoTrusted();
testObservedWinsOverConfiguredOnlyAndDnsOnlyFallback();
testEvidenceStateDowngradeAndPartialAndStale();
testPurposeFilterSelection();

console.log("PASS: 5 frontend network-relations test suites succeeded.");
