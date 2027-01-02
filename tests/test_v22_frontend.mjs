import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import {
  MODEL_CATALOG,
  GROUP_ROLE_PILLS,
  GROUP_KIND_SUGGESTIONS,
  filterModelsByCategory,
} from "../web/js/catalog.js";
import {
  normalizeClassificationRule,
  fetchClassificationRules,
  saveClassificationRules,
  applyClassificationRules,
} from "../web/js/api.js";
import {
  CLASSIFICATION_PRESETS,
  formatRuleRangeSummary,
} from "../web/js/classification-ui.js";

function assertPartitionOfCatalog(result, label) {
  const recKeys = result.recommended.map((m) => m.key);
  const otherKeys = result.others.map((m) => m.key);
  const combined = [...recKeys, ...otherKeys];
  assert.equal(
    combined.length,
    MODEL_CATALOG.length,
    `${label}: recommended + others must equal full catalog (${MODEL_CATALOG.length})`,
  );
  assert.equal(
    new Set(combined).size,
    MODEL_CATALOG.length,
    `${label}: recommended + others must contain zero duplicate models`,
  );
}

test("MODEL_CATALOG v2.2 metadata covers all 19 models", () => {
  assert.equal(MODEL_CATALOG.length, 19);
  for (const model of MODEL_CATALOG) {
    assert.ok(Array.isArray(model.groups) && model.groups.length >= 1, `${model.key} missing groups`);
    assert.ok(Array.isArray(model.kinds) && model.kinds.length >= 1, `${model.key} missing kinds`);
    assert.ok(model.groups.includes(model.group), `${model.key} groups should include primary group ${model.group}`);
  }
  assert.equal(GROUP_ROLE_PILLS.length, 5);
  for (const pill of GROUP_ROLE_PILLS) {
    assert.ok(Array.isArray(GROUP_KIND_SUGGESTIONS[pill.value]), `missing kind suggestions for ${pill.value}`);
  }
});

test("filterModelsByCategory surfaces phones immediately when kind=手机", () => {
  const res = filterModelsByCategory("个人终端", "手机");
  assertPartitionOfCatalog(res, "个人终端/手机");
  assert.deepEqual(
    res.recommended.map((m) => m.key),
    ["galaxy-s24-ultra", "iphone-15-pro"],
  );
  assert.equal(res.others.length, 17);
});

test("filterModelsByCategory surfaces routers, switches, and APs accurately", () => {
  const routers = filterModelsByCategory("网络设备", "路由器");
  assertPartitionOfCatalog(routers, "网络设备/路由器");
  assert.deepEqual(routers.recommended.map((m) => m.key), ["xiaomi-be3600", "nighthawk-ac1900"]);

  const switches = filterModelsByCategory("网络设备", "交换机");
  assertPartitionOfCatalog(switches, "网络设备/交换机");
  assert.deepEqual(switches.recommended.map((m) => m.key), ["gs105"]);

  const aps = filterModelsByCategory("网络设备", "无线 AP");
  assertPartitionOfCatalog(aps, "网络设备/无线 AP");
  assert.equal(aps.recommended[0].key, "unifi-ac");
});

test("filterModelsByCategory surfaces relay and remote-capable devices for 远程节点", () => {
  const remoteGroup = filterModelsByCategory("远程节点", "");
  assertPartitionOfCatalog(remoteGroup, "远程节点");
  assert.equal(remoteGroup.recommended[0].key, "relay");
  const remoteKeys = new Set(remoteGroup.recommended.map((m) => m.key));
  for (const expected of ["relay", "galaxy-s24-ultra", "iphone-15-pro", "macbook-m1", "mac-mini-m4", "server"]) {
    assert.ok(remoteKeys.has(expected), `远程节点 should recommend ${expected}`);
  }

  const relayKind = filterModelsByCategory("远程节点", "中转节点");
  assertPartitionOfCatalog(relayKind, "远程节点/中转节点");
  assert.equal(relayKind.recommended[0].key, "relay");
});

test("filterModelsByCategory handles service hosts, smart devices, and unknown custom input", () => {
  const nas = filterModelsByCategory("服务主机", "NAS 存储");
  assertPartitionOfCatalog(nas, "服务主机/NAS 存储");
  assert.equal(nas.recommended[0].key, "qnap-ts-251");

  const smart = filterModelsByCategory("智能设备", "");
  assertPartitionOfCatalog(smart, "智能设备");
  const smartKeys = new Set(smart.recommended.map((m) => m.key));
  for (const expected of ["homepod-mini", "tapo-c100", "galaxy-s24-ultra", "iphone-15-pro", "unknown"]) {
    assert.ok(smartKeys.has(expected), `智能设备 should recommend ${expected}`);
  }

  const fallback = filterModelsByCategory("不存在的分组", "自定义设备");
  assertPartitionOfCatalog(fallback, "fallback");
  assert.equal(fallback.recommended.length, MODEL_CATALOG.length);
  assert.equal(fallback.others.length, 0);
});

test("classification rule formatting and normalization helpers work cleanly", () => {
  const r1 = normalizeClassificationRule({
    id: "et",
    name: "EasyTier 组网",
    subnet: "10.144.144.0/24",
    hostStart: "",
    hostEnd: null,
    group: "远程节点",
    kind: "远程终端",
    room: "远程区域",
    zone: "remote",
    enabled: true,
  });
  assert.equal(r1.hostStart, null);
  assert.equal(r1.hostEnd, null);
  assert.equal(formatRuleRangeSummary(r1), "10.144.144.0/24（整段）");

  const r2 = normalizeClassificationRule({
    name: "主路由",
    subnet: "192.168.31.0/24",
    hostStart: 1,
    hostEnd: 1,
    group: "网络设备",
  });
  assert.equal(formatRuleRangeSummary(r2), "192.168.31.1");

  const r3 = normalizeClassificationRule({
    name: "个人终端",
    subnet: "192.168.31.0/24",
    hostStart: "200",
    hostEnd: "254",
    group: "个人终端",
  });
  assert.equal(r3.hostStart, 200);
  assert.equal(r3.hostEnd, 254);
  assert.equal(formatRuleRangeSummary(r3), "192.168.31.200–.254");
  assert.ok(CLASSIFICATION_PRESETS.length >= 5);
});

test("api.js classification rule helpers call expected endpoints and normalize responses", async () => {
  const calls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, method: init.method || "GET", body: init.body ? JSON.parse(init.body) : null });
    if (url === "/api/classification/rules" && (init.method || "GET") === "GET") {
      return new Response(JSON.stringify({
        rules: [
          {
            id: "r1",
            name: "组网",
            subnet: "10.144.144.0/24",
            group: "远程节点",
            kind: "远程终端",
            room: "远程区域",
            zone: "remote",
            enabled: true,
          },
        ],
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url === "/api/classification/rules" && init.method === "PUT") {
      return new Response(JSON.stringify({ ok: true, rules: JSON.parse(init.body).rules }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (url === "/api/classification/apply" && init.method === "POST") {
      return new Response(JSON.stringify({ ok: true, updatedCount: 3, updatedDeviceIds: ["a", "b", "c"] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response("not found", { status: 404 });
  };

  try {
    const fetched = await fetchClassificationRules();
    assert.equal(fetched.rules.length, 1);
    assert.equal(fetched.rules[0].id, "r1");
    assert.equal(fetched.rules[0].hostStart, null);

    const saved = await saveClassificationRules([
      {
        id: "r2",
        name: "个人终端段",
        subnet: "192.168.31.0/24",
        hostStart: 200,
        hostEnd: 254,
        group: "个人终端",
        kind: "手机",
        room: "书房",
        zone: "study",
        enabled: true,
      },
    ]);
    assert.equal(saved.ok, true);
    assert.equal(saved.rules[0].hostStart, 200);
    assert.equal(saved.rules[0].hostEnd, 254);

    const applied = await applyClassificationRules({ onlyUnclassified: false });
    assert.equal(applied.ok, true);
    assert.equal(applied.updatedCount, 3);
    assert.deepEqual(applied.updatedDeviceIds, ["a", "b", "c"]);

    assert.equal(calls.length, 3);
    assert.equal(calls[0].method, "GET");
    assert.equal(calls[1].method, "PUT");
    assert.equal(calls[1].body.rules.length, 1);
    assert.equal(calls[2].method, "POST");
    assert.deepEqual(calls[2].body, { onlyUnclassified: false });
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("v2.2 frontend files stay CSP-clean with zero innerHTML and zero inline styles", () => {
  const root = path.resolve(import.meta.dirname, "..");
  const html = fs.readFileSync(path.join(root, "web/index.html"), "utf8");
  assert.ok(!/\sstyle\s*=/i.test(html), "web/index.html must not contain inline style attributes");

  const jsDir = path.join(root, "web/js");
  for (const name of fs.readdirSync(jsDir).filter((f) => f.endsWith(".js"))) {
    const src = fs.readFileSync(path.join(jsDir, name), "utf8");
    assert.ok(!/\.innerHTML\s*=/.test(src), `${name} must not assign innerHTML`);
    assert.ok(!/\.outerHTML\s*=/.test(src), `${name} must not assign outerHTML`);
    assert.ok(!/insertAdjacentHTML\s*\(/.test(src), `${name} must not call insertAdjacentHTML`);
  }

  const clsSrc = fs.readFileSync(path.join(jsDir, "classification-ui.js"), "utf8");
  assert.ok(!/\.style\./.test(clsSrc), "classification-ui.js must not assign inline element.style properties");
});
