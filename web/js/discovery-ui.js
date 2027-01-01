import { el, clear } from "./dom.js";
import {
  DISCOVERY_REASON_LABELS,
  DISCOVERY_SOURCE_KIND_LABELS,
  formatDateTime,
  displayOrDash,
} from "./format.js";

export function renderDiscoveryDrawer(body, {
  status,
  pending,
  devices = [],
  canWrite = false,
  busy = false,
  error = null,
  resultBanner = null,
  draft,
  onRerender,
  onSyncNow,
  onSaveSource,
  onDeleteSource,
  onResolvePending,
  onOpenDevice,
}) {
  clear(body);

  if (resultBanner) {
    body.append(
      el("div", {
        class: `form-alert ${resultBanner.tone === "err" ? "is-err" : resultBanner.tone === "warn" ? "is-warn" : "is-ok"}`,
        role: "status",
        text: resultBanner.text,
      }),
    );
  }
  if (error) {
    body.append(el("div", { class: "form-alert is-err", role: "alert", text: error }));
  }

  // Overview summary
  const counts = status?.counts || {};
  const dirConfigured = Boolean(status?.directoryConfigured);
  const sources = Array.isArray(status?.sources) ? status.sources : [];

  body.append(
    el("section", { class: "drawer-section" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: "第一层发现总览" }),
        canWrite && dirConfigured && onSyncNow
          ? el("button", {
              type: "button",
              class: "alert-btn",
              text: busy ? "同步中…" : "立即同步目录快照",
              disabled: busy,
              onClick: () => onSyncNow(),
            })
          : null,
      ]),
      el("div", { class: "kv-grid" }, [
        kv("在线设备（真实活跃）", String(counts.online ?? 0)),
        kv("待确认项", String((status?.pendingCount || 0) + (status?.pendingDeviceCount || 0))),
        kv("快照目录挂载", dirConfigured ? "已配置（只读）" : "未配置（仅 API 推送）"),
        kv("自动同步间隔", status?.intervalSeconds > 0 ? `${status.intervalSeconds}s` : "已关闭（手动/外部）"),
        kv("最近同步时间", status?.lastSyncedAt ? formatDateTime(status.lastSyncedAt) : "尚未同步", true, true),
      ]),
      status?.lastError
        ? el("div", { class: "conflict-banner", text: `采集异常：${status.lastError}` })
        : null,
      el("div", {
        class: "passive-note",
        text: "只读采集仅限显式授权的单一接口邻居缓存或路由器客户端快照。缺失观测不视为离线，旧租约与 STALE 缓存不计入在线数，绝不主动扫描网段或端口。",
      }),
    ]),
  );

  // Pending candidates queue (IP reuse, collisions, cached-only, lease-only)
  const pSec = el("section", { class: "drawer-section" }, [
    el("div", { class: "drawer-section-head" }, [
      el("h4", { class: "drawer-section-title", text: `待确认候选与冲突（${pending.length} 项）` }),
      pending.length > 0 ? el("span", { class: "badge is-warn", text: "未自动覆盖旧主机" }) : null,
    ]),
  ]);

  if (pending.length === 0) {
    pSec.append(el("div", { class: "meta-row", text: "当前没有待确认的碰撞、IP 复用或仅缓存候选。" }));
  } else {
    const devMap = new Map(devices.map((d) => [d.id, d]));
    const list = el("div", { class: "discovery-pending-list" });
    for (const item of pending) {
      const reasonLabel = DISCOVERY_REASON_LABELS[item.reason] || item.reason;
      const conflictNames = (item.conflictDeviceIds || []).map((id) => devMap.get(id)?.name || id);
      const card = el("div", { class: "report-history-item is-warn" }, [
        el("div", { class: "event-links" }, [
          el("span", { class: "badge is-warn", text: reasonLabel }),
          el("span", { class: "badge mono", text: item.source }),
          item.isRandomized ? el("span", { class: "badge", text: "随机 MAC" }) : null,
        ]),
        el("div", { class: "report-history-summary", text: item.message }),
        el("div", { class: "hop-meta mono" }, [
          el("span", {
            text: [
              item.mac ? `MAC ${item.mac}` : "无 MAC",
              (item.addresses || []).length > 0 ? `IP ${item.addresses.join(", ")}` : "无 IP",
              item.observedHostname ? `线索 ${item.observedHostname}` : null,
              `最近 ${item.lastSeenAt ? formatDateTime(item.lastSeenAt) : "未知"}`,
            ].filter(Boolean).join(" · "),
          }),
        ]),
        conflictNames.length > 0
          ? el("div", { class: "hop-meta", text: `涉及已有设备：${conflictNames.join("、")}` })
          : null,
      ]);
      if (canWrite && onResolvePending) {
        const selectEl = el("select", {
          class: "select-compact",
          "aria-label": "选择要关联的已有设备",
        }, [
          el("option", { value: "", text: "关联至已有设备…" }),
          ...devices.map((d) => el("option", { value: d.id, text: `${d.name} (${d.id})` })),
        ]);
        card.append(
          el("div", { class: "drawer-action-bar" }, [
            el("button", {
              type: "button",
              class: "btn-primary is-sm",
              disabled: busy,
              text: "登记为独立新设备",
              onClick: () => onResolvePending(item.id, { action: "create_new" }),
            }),
            selectEl,
            el("button", {
              type: "button",
              class: "alert-btn",
              disabled: busy,
              text: "确认关联",
              onClick: () => {
                if (!selectEl.value) return;
                onResolvePending(item.id, { action: "link", targetDeviceId: selectEl.value });
              },
            }),
            el("button", {
              type: "button",
              class: "icon-btn is-compact-btn",
              disabled: busy,
              text: "忽略",
              onClick: () => onResolvePending(item.id, { action: "dismiss" }),
            }),
          ]),
        );
      }
      list.append(card);
    }
    pSec.append(list);
  }
  body.append(pSec);

  // Also show unconfirmed devices already visible in space
  const pendingDevs = devices.filter((d) => d.discovery?.tracked && d.discovery.confirmation === "pending");
  if (pendingDevs.length > 0) {
    const uSec = el("section", { class: "drawer-section" }, [
      el("h4", { class: "drawer-section-title", text: `空间中待确认的在线终端（${pendingDevs.length} 台）` }),
    ]);
    for (const d of pendingDevs) {
      uSec.append(
        el("div", { class: "link-rel-row" }, [
          el("div", { class: "link-rel-main" }, [
            el("div", { class: "event-links" }, [
              el("strong", { text: d.name }),
              el("span", { class: "badge is-warn", text: "待确认" }),
              d.addresses[0] ? el("span", { class: "badge mono", text: d.addresses[0] }) : null,
            ]),
            el("div", {
              class: "hop-meta",
              text: `来源：${displayOrDash(d.discovery?.source, "未知")} · ${d.discovery?.lastSeenAt ? formatDateTime(d.discovery.lastSeenAt) : "时间未知"}`,
            }),
          ]),
          el("button", {
            type: "button",
            class: "link-btn",
            text: "查看/确认 →",
            onClick: () => onOpenDevice && onOpenDevice(d.id),
          }),
        ]),
      );
    }
    body.append(uSec);
  }

  // Authorized sources list
  const sSec = el("section", { class: "drawer-section" }, [
    el("h4", { class: "drawer-section-title", text: `已授权采集源（${sources.length} 个）` }),
  ]);
  if (sources.length === 0) {
    sSec.append(el("div", { class: "meta-row", text: "尚未授权任何采集源。未显式授权前不会自动开始采集或接纳快照。" }));
  } else {
    for (const s of sources) {
      sSec.append(
        el("div", { class: `report-history-item${s.lastError ? " is-warn" : ""}` }, [
          el("div", { class: "event-links" }, [
            el("strong", { class: "mono", text: s.source }),
            el("span", { class: `badge ${s.enabled ? "is-ok" : ""}`, text: s.enabled ? "已启用" : "已禁用" }),
            s.stale ? el("span", { class: "badge is-warn", text: "快照已过期" }) : null,
            el("span", { class: "badge", text: DISCOVERY_SOURCE_KIND_LABELS[s.sourceKind] || s.sourceKind }),
          ]),
          el("div", {
            class: "hop-meta",
            text: [
              s.allowedInterfaces?.length ? `允许接口：${s.allowedInterfaces.join(", ")}` : null,
              `TTL ${s.ttlSeconds}s`,
              `最近采集：${s.lastCollectedAt ? formatDateTime(s.lastCollectedAt) : "无"}`,
              s.lastStatus ? `状态：${s.lastStatus}` : null,
            ].filter(Boolean).join(" · "),
          }),
          el("div", { class: "meta-row", text: `可见范围：${s.visibilityScope}` }),
          s.lastError ? el("div", { class: "conflict-banner", text: s.lastError }) : null,
          canWrite && onDeleteSource
            ? el("div", { class: "drawer-action-bar" }, [
                el("button", {
                  type: "button",
                  class: "link-btn is-danger-link",
                  text: "撤销授权",
                  onClick: () => onDeleteSource(s.source),
                }),
              ])
            : null,
        ]),
      );
    }
  }
  body.append(sSec);

  // Explicit authorization form
  if (canWrite && draft && onSaveSource) {
    const form = el("form", {
      class: "panel-form",
      onSubmit: (e) => {
        e.preventDefault();
        onSaveSource();
      },
    }, [
      el("h4", { class: "drawer-section-title", text: "授权 / 更新采集源" }),
      el("div", { class: "form-grid-2" }, [
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", text: "采集源 ID *" }),
          el("input", {
            type: "text",
            class: "form-input mono",
            required: true,
            placeholder: "如 mint-neigh-eth0",
            value: draft.source,
            onInput: (e) => { draft.source = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", text: "来源类型" }),
          el("select", {
            class: "form-input",
            onChange: (e) => {
              draft.sourceKind = e.target.value;
              if (onRerender) onRerender();
            },
          }, [
            el("option", { value: "host_neighbor", text: "宿主接口邻居缓存", selected: draft.sourceKind === "host_neighbor" }),
            el("option", { value: "router_clients", text: "路由器客户端列表", selected: draft.sourceKind === "router_clients" }),
            el("option", { value: "configured_reachability", text: "已配置可达性观测", selected: draft.sourceKind === "configured_reachability" }),
          ]),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", text: "允许接口（逗号分隔）" }),
          el("input", {
            type: "text",
            class: "form-input mono",
            placeholder: draft.sourceKind === "host_neighbor" ? "必填，如 eth0" : "可选",
            value: draft.allowedInterfacesText,
            onInput: (e) => { draft.allowedInterfacesText = e.target.value; },
          }),
        ]),
        el("div", { class: "form-field" }, [
          el("label", { class: "form-label", text: "快照有效期（秒）" }),
          el("input", {
            type: "number",
            class: "form-input mono",
            min: "30",
            max: "86400",
            value: String(draft.ttlSeconds ?? 900),
            onInput: (e) => { draft.ttlSeconds = Number(e.target.value) || 900; },
          }),
        ]),
        el("div", { class: "form-field is-full" }, [
          el("label", { class: "form-label", text: "可见范围说明" }),
          el("input", {
            type: "text",
            class: "form-input",
            placeholder: "留空使用系统默认保守范围说明",
            value: draft.visibilityScope,
            onInput: (e) => { draft.visibilityScope = e.target.value; },
          }),
        ]),
      ]),
      el("div", { class: "form-actions" }, [
        el("button", { type: "submit", class: "btn-primary is-sm", disabled: busy, text: busy ? "保存中…" : "保存并授权" }),
      ]),
    ]);
    body.append(form);
  }
}

export function renderLinkDeviceForm(body, {
  sourceDevice,
  targetDevices = [],
  busy = false,
  error = null,
  onSubmit,
  onCancel,
}) {
  clear(body);
  let targetId = targetDevices[0]?.id || "";
  const form = el("form", {
    class: "panel-form",
    onSubmit: (e) => {
      e.preventDefault();
      if (targetId && onSubmit) onSubmit(targetId);
    },
  }, [
    el("div", { class: "passive-note", text: `将「${sourceDevice.name}」的观测身份与地址关联至已有设备。目标设备的系统版本、服务清单、房间与摆位将完整保留，不被覆盖。` }),
    error ? el("div", { class: "form-alert is-err", role: "alert", text: error }) : null,
    targetDevices.length === 0
      ? el("div", { class: "meta-row", text: "当前没有其他可关联的已有设备。" })
      : el("div", { class: "form-field" }, [
          el("label", { class: "form-label", text: "选择目标已有设备 *" }),
          el("select", {
            class: "form-input",
            onChange: (e) => { targetId = e.target.value; },
          }, targetDevices.map((d) => el("option", { value: d.id, text: `${d.name} (${d.id}${d.addresses[0] ? ` · ${d.addresses[0]}` : ""})`, selected: d.id === targetId }))),
        ]),
    el("div", { class: "form-actions" }, [
      targetDevices.length > 0
        ? el("button", { type: "submit", class: "btn-primary is-sm", disabled: busy, text: busy ? "关联中…" : "确认关联并保留目标资料" })
        : null,
      el("button", { type: "button", class: "alert-btn", disabled: busy, text: "取消", onClick: () => onCancel && onCancel() }),
    ]),
  ]);
  body.append(form);
}

function kv(label, value, isMono = false, isFull = false) {
  return el("div", { class: `kv-item${isFull ? " is-full" : ""}` }, [
    el("div", { class: "kv-label", text: label }),
    el("div", { class: `kv-val${isMono ? " mono" : ""}`, text: value }),
  ]);
}
