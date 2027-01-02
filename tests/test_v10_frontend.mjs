import assert from "node:assert/strict";
import {
  PRESET_ROOMS,
  mapRoomToZone,
  buildRoomOptions,
  buildCollectorCommand,
} from "../web/js/detail.js";
import {
  resolveSseStatusMeta,
  formatExternalVantageLabel,
} from "../web/js/command-panel.js";

function testRoomToZoneMapping() {
  assert.deepEqual(PRESET_ROOMS, ["未分配", "客厅", "书房", "卧室", "玄关", "机柜"]);
  assert.equal(mapRoomToZone(""), "unassigned");
  assert.equal(mapRoomToZone("未分配"), "unassigned");
  assert.equal(mapRoomToZone("客厅"), "living");
  assert.equal(mapRoomToZone("机柜"), "living");
  assert.equal(mapRoomToZone("书房"), "study");
  assert.equal(mapRoomToZone("玄关"), "entry");
  assert.equal(mapRoomToZone("卧室"), "unassigned");
  assert.equal(mapRoomToZone("客厅 TV 柜"), "living");
  assert.equal(mapRoomToZone("弱电机柜"), "living");
  assert.equal(mapRoomToZone("异地节点"), "remote");

  const opts = buildRoomOptions(
    [
      { room: "客厅" },
      { room: "阳台" },
      { room: "工作室" },
      { room: "阳台" },
      { room: "" },
    ],
    "储物间",
  );
  assert.deepEqual(opts.slice(0, PRESET_ROOMS.length), [...PRESET_ROOMS]);
  assert.equal(opts.includes("阳台"), true);
  assert.equal(opts.includes("工作室"), true);
  assert.equal(opts.includes("储物间"), true);
  assert.equal(opts.filter((r) => r === "阳台").length, 1);
  assert.equal(opts.filter((r) => r === "客厅").length, 1);
}

function testSseStatusMeta() {
  const openLive = resolveSseStatusMeta("open", { mode: "live" });
  assert.equal(openLive.visible, true);
  assert.equal(openLive.isOpen, true);
  assert.equal(openLive.state, "open");
  assert.equal(openLive.label, "实时推送");

  const openDemo = resolveSseStatusMeta("open", { mode: "demo" });
  assert.equal(openDemo.visible, false);
  assert.equal(openDemo.isOpen, false);

  const disconnected = resolveSseStatusMeta("disconnected", { mode: "live" });
  assert.equal(disconnected.visible, false);
  assert.equal(disconnected.isOpen, false);
  assert.equal(disconnected.state, "polling");
  assert.match(disconnected.title, /轮询/);

  const unsupported = resolveSseStatusMeta("unsupported", { mode: "live" });
  assert.equal(unsupported.visible, false);
  assert.equal(unsupported.isOpen, false);
  assert.equal(unsupported.state, "unsupported");

  const connecting = resolveSseStatusMeta("connecting", { mode: "live" });
  assert.equal(connecting.visible, false);
  assert.equal(connecting.state, "connecting");

  const idle = resolveSseStatusMeta("idle", { mode: "live" });
  assert.equal(idle.visible, false);
  assert.equal(idle.state, "idle");
}

function testExternalVantageLabels() {
  assert.equal(formatExternalVantageLabel("lan"), "LAN 视角");
  assert.equal(formatExternalVantageLabel("LAN"), "LAN 视角");
  assert.equal(formatExternalVantageLabel("remote"), "远端视角");
  assert.equal(formatExternalVantageLabel("host"), "本机视角");
  assert.equal(formatExternalVantageLabel(""), "外部视角");
}

function testCollectorCommandWithLanProbe() {
  const origin = "http://192.168.31.60:8765";
  const tok = "lan_dev_v10_tok_abc";

  // Default stays clean (no LAN probe flag)
  const macDefault = buildCollectorCommand({ os: "macos", origin, deviceId: "mac-mini", token: tok });
  assert.doesNotMatch(macDefault, /--with-lan-probe/);

  const winDefault = buildCollectorCommand({ os: "windows", origin, deviceId: "win-pc", token: tok });
  assert.doesNotMatch(winDefault, /-WithLanProbe/);

  // With withLanProbe: true
  const macProbe = buildCollectorCommand({
    os: "macos",
    origin,
    deviceId: "mac-mini",
    token: tok,
    withLanProbe: true,
  });
  assert.match(macProbe, /--device 'mac-mini' --with-lan-probe;/);
  assert.equal(macProbe.match(/http[^'" ]*lan_dev_v10_tok_abc/), null, "token must never appear in URL");

  const winProbe = buildCollectorCommand({
    os: "windows",
    origin,
    deviceId: "win-pc",
    token: tok,
    withLanProbe: true,
  });
  assert.match(winProbe, /-DeviceId 'win-pc' -WithLanProbe }/);
  assert.equal(winProbe.match(/http[^'" ]*lan_dev_v10_tok_abc/), null, "token must never appear in URL");

  // Linux remains unchanged even if flag passed
  const linuxProbe = buildCollectorCommand({
    os: "linux",
    origin,
    deviceId: "mint-host",
    token: tok,
    withLanProbe: true,
  });
  assert.doesNotMatch(linuxProbe, /--with-lan-probe|-WithLanProbe/);
}

testRoomToZoneMapping();
testSseStatusMeta();
testExternalVantageLabels();
testCollectorCommandWithLanProbe();
console.log("test_v10_frontend: ALL PASSED");
