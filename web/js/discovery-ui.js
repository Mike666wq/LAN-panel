import { el, clear } from "./dom.js";
import {
  DISCOVERY_REASON_LABELS,
  DISCOVERY_SOURCE_KIND_LABELS,
  formatCompactTime,
  displayOrDash,
} from "./format.js";

function copyFullText(text, btn) {
  const prev = btn.textContent;
  const done = () => {
    btn.textContent = "已复制";
    window.setTimeout(() => {
      if (btn.isConnected) btn.textContent = prev;
    }, 1500);
  };
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    navigator.clipboard.writeText(text).then(done).catch(() => {});
    return;
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    done();
  } catch {
    // ignore copy fallback failures
  }
}

function renderTargetPreviewBox(device) {
  if (!device) return null;
  const copyBtn = el("button", {
    type: "button",
    class: "link-btn",
    text: "复制全名",
    onClick: () => copyFullText(device.name || device.id, copyBtn),
  });
  return el("div", { class: "dd-link-preview" }, [
    el("div", { class: "dd-link-preview-head" }, [
      el("span", { class: "dd-alias", text: "已选目标全称（可选中复制）" }),
      copyBtn,
    ]),
    el("div", { class: "dd-link-preview-name", text: device.name || device.id }),
    el("div", {
      class: "dd-alias mono",
      text: [
        `ID: ${device.id}`,
        device.addresses?.length ? `IP: ${device.addresses.join(", ")}` : "无 IP",
        device.room ? `位置: ${device.room}` : null,
        device.os?.name ? `系统: ${device.os.name}` : null,
      ].filter(Boolean).join(" · "),
    }),
  ]);
}

function formatShortOptionLabel(d) {
  const addr = d.addresses?.[0] || d.id;
  const name = String(d.name || d.id);
  const clipped = name.length > 28 ? `${name.slice(0, 27)}…` : name;
  return `${clipped} (${addr})`;
}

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

  const counts = status?.counts || {};
  const dirConfigured = Boolean(status?.directoryConfigured);
  const sources = Array.isArray(status?.sources) ? status.sources : [];
  const pendingDevs = devices.filter((d) => d.discovery?.tracked && d.discovery.confirmation === "pending");
  const totalPending = (status?.pendingCount ?? pending.length) + pendingDevs.length;
  const errSourcesCount = sources.filter((s) => Boolean(s.lastError) || Boolean(s.stale)).length;

  // 1. Compact KPI summary strip
  body.append(
    el("section", { class: "drawer-section" }, [
      el("div", { class: "drawer-section-head" }, [
        el("h4", { class: "drawer-section-title", text: "第一层发现总览" }),
        canWrite && dirConfigured && onSyncNow
          ? el("button", {
              type: "button",
              class: "alert-btn",
              text: busy ? "同步中…" : "立即同步",
              disabled: busy,
              onClick: () => onSyncNow(),
            })
          : null,
      ]),
      el("div", { class: "disc-kpi-grid" }, [
        kpiCard("在线活跃", String(counts.online ?? 0), (counts.online ?? 0) > 0 ? "is-ok" : ""),
        kpiCard("待确认", String(totalPending), totalPending > 0 ? "is-warn" : ""),
        kpiCard("已授权源", String(sources.length), errSourcesCount > 0 ? "is-warn" : ""),
        kpiCard("最近同步", status?.lastSyncedAt ? formatCompactTime(status.lastSyncedAt) : "未同步", ""),
      ]),
      el("div", { class: "dd-alias" }, [
        el("span", {
          text: [
            dirConfigured ? "快照目录：已挂载只读" : "快照目录：未挂载（仅 API 推送）",
            status?.intervalSeconds > 0 ? `自动同步：${status.intervalSeconds}s` : "自动同步：手动/外部触发",
          ].join(" · "),
        }),
      ]),
      status?.lastError
        ? el("div", { class: "conflict-banner" }, [
            el("div", { text: `采集异常：${status.lastError}` }),
            canWrite && dirConfigured && onSyncNow
              ? el("div", { class: "event-links" }, [
                  el("button", {
                    type: "button",
                    class: "link-btn",
                    disabled: busy,
                    text: "重试同步",
                    onClick: () => onSyncNow(),
                  }),
                ])
              : null,
          ])
        : null,
    ]),
  );

  // 2. Authorized sources list
  const formFoldId = "disc-source-form-fold";
  const sourceInputId = "disc-src-id";
  const openFormAndFocus = (prefillSource = null) => {
    if (prefillSource && draft) {
      draft.source = prefillSource.source || "";
      draft.sourceKind = prefillSource.sourceKind || "host_neighbor";
      draft.allowedInterfacesText = Array.isArray(prefillSource.allowedInterfaces)
        ? prefillSource.allowedInterfaces.join(", ")
        : "";
      draft.ttlSeconds = prefillSource.ttlSeconds || 900;
      draft.visibilityScope = prefillSource.visibilityScope || "";
      if (onRerender) onRerender();
    }
    window.setTimeout(() => {
      const fold = body.querySelector(`#${formFoldId}`);
      if (fold) fold.open = true;
      const inp = body.querySelector(`#${sourceInputId}`);
      if (inp) {
        inp.scrollIntoView({ behavior: "smooth", block: "center" });
        inp.focus({ preventScroll: true });
      }
    }, 0);
  };

  const sSec = el("section", { class: "drawer-section" }, [
    el("div", { class: "drawer-section-head" }, [
      el("h4", { class: "drawer-section-title", text: `采集源（${sources.length} 个）` }),
      canWrite && draft && onSaveSource && sources.length > 0
        ? el("button", {
            type: "button",
            class: "link-btn",
            text: "+ 新增/更新",
            onClick: () => openFormAndFocus(null),
          })
        : null,
    ]),
  ]);

  if (sources.length === 0) {
    sSec.append(
      el("div", { class: "disc-guide" }, [
        el("strong", { text: "尚未配置采集源" }),
        el("ol", {}, [
          el("li", { text: "在下方填写采集源 ID 与监听接口（如 eth0）并授权。" }),
          el("li", { text: "挂载只读快照目录或通过 API 推送邻居/路由器快照。" }),
        ]),
        canWrite && draft && onSaveSource
          ? el("div", { class: "event-links" }, [
              el("button", {
                type: "button",
                class: "btn-primary is-sm",
                text: "去配置第一个采集源 ↓",
                onClick: () => openFormAndFocus(null),
              }),
            ])
          : el("div", { class: "dd-alias", text: "解锁管理权限后可授权采集源。" }),
      ]),
    );
  } else {
    const srcList = el("div", { class: "disc-source-list" });
    for (const s of sources) {
      const hasProblem = Boolean(s.lastError) || Boolean(s.stale);
      const ifaces = Array.isArray(s.allowedInterfaces) && s.allowedInterfaces.length > 0
        ? s.allowedInterfaces.join(", ")
        : "未限定接口";
      const srcPendingCount = pending.filter((p) => p.source === s.source).length;

      srcList.append(
        el("div", { class: `disc-source-card${hasProblem ? " is-warn" : ""}` }, [
          el("div", { class: "drawer-section-head" }, [
            el("div", { class: "event-links" }, [
              el("strong", { class: "mono", text: s.source }),
              el("span", { class: `badge ${s.enabled ? "is-ok" : ""}`, text: s.enabled ? "已启用" : "已禁用" }),
              s.stale ? el("span", { class: "badge is-warn", text: "快照过期" }) : null,
              srcPendingCount > 0 ? el("span", { class: "badge is-warn", text: `待确认 ${srcPendingCount}` }) : null,
            ]),
            el("span", { class: "badge", text: DISCOVERY_SOURCE_KIND_LABELS[s.sourceKind] || s.sourceKind }),
          ]),
          el("div", { class: "disc-source-meta" }, [
            el("div", {}, [el("span", { class: "disc-source-meta-label", text: "接口" }), el("span", { class: "mono", text: ifaces })]),
            el("div", {}, [el("span", { class: "disc-source-meta-label", text: "上次同步" }), el("span", { class: "mono", text: s.lastCollectedAt ? formatCompactTime(s.lastCollectedAt) : "暂无" })]),
            el("div", {}, [el("span", { class: "disc-source-meta-label", text: "有效期" }), el("span", { class: "mono", text: `TTL ${s.ttlSeconds}s` })]),
            el("div", {}, [el("span", { class: "disc-source-meta-label", text: "状态" }), el("span", { text: displayOrDash(s.lastStatus, "待接收快照") })]),
          ]),
          s.visibilityScope
            ? el("div", { class: "dd-alias", text: `可见范围：${s.visibilityScope}` })
            : null,
          s.lastError ? el("div", { class: "conflict-banner", text: s.lastError }) : null,
          canWrite
            ? el("div", { class: "drawer-action-bar" }, [
                dirConfigured && onSyncNow && hasProblem
                  ? el("button", {
                      type: "button",
                      class: "alert-btn",
                      disabled: busy,
                      text: "重试同步",
                      onClick: () => onSyncNow(),
                    })
                  : null,
                draft && onSaveSource
                  ? el("button", {
                      type: "button",
                      class: "link-btn",
                      disabled: busy,
                      text: "编辑配置",
                      onClick: () => openFormAndFocus(s),
                    })
                  : null,
                onDeleteSource
                  ? el("button", {
                      type: "button",
                      class: "link-btn is-danger-link",
                      disabled: busy,
                      text: "撤销授权",
                      onClick: () => onDeleteSource(s.source),
                    })
                  : null,
              ])
            : null,
        ]),
      );
    }
    sSec.append(srcList);
  }
  body.append(sSec);

  // 3. Pending candidates & conflicts queue (separate unreachable FAILED-only entries)
  const activePending = pending.filter((item) => item?.evidenceClass !== "unreachable");
  const unreachablePending = pending.filter((item) => item?.evidenceClass === "unreachable");

  const pSec = el("section", { class: "drawer-section" }, [
    el("div", { class: "drawer-section-head" }, [
      el("h4", { class: "drawer-section-title", text: `待确认候选与冲突（${activePending.length} 项）` }),
      activePending.length > 0 ? el("span", { class: "badge is-warn", text: "未自动覆盖" }) : null,
    ]),
  ]);

  const devMap = new Map(devices.map((d) => [d.id, d]));
  const buildPendingCard = (item, idxKey) => {
    const reasonLabel = DISCOVERY_REASON_LABELS[item.reason] || item.reason;
    const conflictIds = Array.isArray(item.conflictDeviceIds) ? item.conflictDeviceIds : [];
    const selectId = `disc-pend-target-${idxKey}`;

    const card = el("div", { class: `report-history-item${item.evidenceClass === "unreachable" ? "" : " is-warn"}` }, [
      el("div", { class: "event-links" }, [
        el("span", { class: `badge${item.evidenceClass === "unreachable" ? "" : " is-warn"}`, text: reasonLabel }),
        el("span", { class: "badge mono", text: item.source }),
        item.evidenceClass === "unreachable" ? el("span", { class: "badge", text: "不可达历史" }) : null,
        item.isRandomized ? el("span", { class: "badge", text: "随机 MAC" }) : null,
      ]),
      el("div", { class: "report-history-summary", text: item.message }),
      el("div", { class: "hop-meta mono" }, [
        el("span", {
          text: [
            item.mac ? `MAC ${item.mac}` : "无 MAC",
            (item.addresses || []).length > 0 ? `IP ${item.addresses.join(", ")}` : "无 IP",
            item.observedHostname ? `线索 ${item.observedHostname}` : null,
            item.lastSeenAt ? formatCompactTime(item.lastSeenAt) : "时间未知",
          ].filter(Boolean).join(" · "),
        }),
      ]),
      conflictIds.length > 0
        ? el("div", { class: "event-links" }, [
            el("span", { class: "dd-alias", text: "涉及已有设备：" }),
            ...conflictIds.map((cid) => {
              const dev = devMap.get(cid);
              return onOpenDevice && dev
                ? el("button", {
                    type: "button",
                    class: "link-btn",
                    title: dev.name,
                    text: dev.name,
                    onClick: () => onOpenDevice(dev.id),
                  })
                : el("span", { class: "dd-alias mono", text: dev?.name || cid });
            }),
          ])
        : null,
    ]);

    if (canWrite && onResolvePending) {
      const previewHost = el("div", {});
      const confirmHost = el("div", {});
      const linkBtn = el("button", {
        type: "button",
        class: "alert-btn",
        disabled: true,
        text: "关联…",
        onClick: () => {
          const target = devMap.get(selectEl.value);
          if (!target) return;
          clear(confirmHost);
          confirmHost.append(
            el("div", { class: "dd-link-confirm", role: "region", "aria-label": "二次确认关联目标" }, [
              el("div", { class: "dd-link-confirm-title", text: "请二次确认：避免误绑已有设备" }),
              el("div", { class: "dd-link-confirm-pair" }, [
                el("div", {
                  text: `待关联线索：${[item.mac || "无 MAC", (item.addresses || []).join(", ") || "无 IP", item.observedHostname || null].filter(Boolean).join(" · ")}`,
                }),
                el("div", {
                  text: `将关联至：${target.name} (${target.id})`,
                }),
              ]),
              el("div", { class: "dd-alias", text: "关联后目标设备的系统版本、服务清单、房间与摆位保持不变。" }),
              el("div", { class: "drawer-action-bar" }, [
                el("button", {
                  type: "button",
                  class: "btn-primary is-sm",
                  disabled: busy,
                  text: "确认关联",
                  onClick: () => onResolvePending(item.id, { action: "link", targetDeviceId: target.id }),
                }),
                el("button", {
                  type: "button",
                  class: "icon-btn is-compact-btn",
                  disabled: busy,
                  text: "返回修改",
                  onClick: () => clear(confirmHost),
                }),
              ]),
            ]),
          );
        },
      });

      const selectEl = el("select", {
        id: selectId,
        class: "select-compact",
        onChange: () => {
          const target = devMap.get(selectEl.value) || null;
          linkBtn.disabled = busy || !target;
          clear(previewHost);
          clear(confirmHost);
          if (target) previewHost.append(renderTargetPreviewBox(target));
        },
      }, [
        el("option", { value: "", text: "关联至已有设备…" }),
        ...devices.map((d) =>
          el("option", {
            value: d.id,
            title: `${d.name} (${d.addresses?.[0] || d.id})`,
            text: formatShortOptionLabel(d),
          }),
        ),
      ]);

      card.append(
        el("div", { class: "dd-pending-link-row" }, [
          el("label", { class: "sr-only", for: selectId, text: "选择要关联的已有设备" }),
          selectEl,
          previewHost,
          el("div", { class: "drawer-action-bar" }, [
            el("button", {
              type: "button",
              class: "btn-primary is-sm",
              disabled: busy,
              text: "登记为新设备",
              onClick: () => onResolvePending(item.id, { action: "create_new" }),
            }),
            linkBtn,
            el("button", {
              type: "button",
              class: "icon-btn is-compact-btn",
              disabled: busy,
              text: "忽略",
              onClick: () => onResolvePending(item.id, { action: "dismiss" }),
            }),
          ]),
          confirmHost,
        ]),
      );
    }
    return card;
  };

  if (activePending.length === 0) {
    pSec.append(el("div", { class: "meta-row", text: "当前没有活跃的待处理地址冲突、IP 复用或候选记录。" }));
  } else {
    const list = el("div", { class: "discovery-pending-list" });
    activePending.forEach((item, idx) => list.append(buildPendingCard(item, `active-${idx}`)));
    pSec.append(list);
  }

  if (unreachablePending.length > 0) {
    const unreachList = el("div", { class: "discovery-pending-list" });
    unreachablePending.forEach((item, idx) => unreachList.append(buildPendingCard(item, `unreach-${idx}`)));
    pSec.append(
      el("details", { class: "disc-unreachable-fold" }, [
        el("summary", {}, [
          el("span", { text: `不可达历史 (${unreachablePending.length})` }),
          el("span", { class: "frm-fold-meta", text: "仅 FAILED 邻居缓存" }),
        ]),
        el("div", { class: "disc-unreachable-body" }, [unreachList]),
      ]),
    );
  }
  body.append(pSec);

  // 4. Unconfirmed devices already visible in space
  if (pendingDevs.length > 0) {
    const uSec = el("section", { class: "drawer-section" }, [
      el("h4", { class: "drawer-section-title", text: `空间中待确认终端（${pendingDevs.length} 台）` }),
    ]);
    for (const d of pendingDevs) {
      uSec.append(
        el("div", { class: "link-rel-row" }, [
          el("div", { class: "link-rel-main" }, [
            el("div", { class: "event-links" }, [
              el("strong", { text: d.name }),
              el("span", { class: "badge is-warn", text: "待确认" }),
              d.addresses?.[0] ? el("span", { class: "badge mono", text: d.addresses[0] }) : null,
            ]),
            el("div", {
              class: "hop-meta",
              text: `来源：${displayOrDash(d.discovery?.source, "未知")} · ${d.discovery?.lastSeenAt ? formatCompactTime(d.discovery.lastSeenAt) : "时间未知"}`,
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

  // 5. Collapsible authorization form
  if (canWrite && draft && onSaveSource) {
    const formOpenByDefault = sources.length === 0 || Boolean(draft.source);
    const kindId = "disc-src-kind";
    const ifacesId = "disc-src-ifaces";
    const ttlId = "disc-src-ttl";
    const scopeId = "disc-src-scope";

    const fold = el("details", {
      class: "frm-fold",
      id: formFoldId,
      open: formOpenByDefault ? true : undefined,
    }, [
      el("summary", {}, [
        el("span", { text: "授权 / 更新采集源" }),
        el("span", { class: "frm-fold-meta", text: sources.length === 0 ? "首次必配" : "只读白名单" }),
      ]),
      el("div", { class: "frm-fold-body" }, [
        el("form", {
          class: "panel-form",
          onSubmit: (e) => {
            e.preventDefault();
            onSaveSource();
          },
        }, [
          el("div", { class: "form-grid-2" }, [
            el("div", { class: "form-field" }, [
              el("label", { class: "form-label", for: sourceInputId, text: "采集源 ID *" }),
              el("input", {
                id: sourceInputId,
                type: "text",
                class: "form-input mono",
                required: true,
                placeholder: "如 neigh-eth0",
                value: draft.source,
                onInput: (e) => { draft.source = e.target.value; },
              }),
            ]),
            el("div", { class: "form-field" }, [
              el("label", { class: "form-label", for: kindId, text: "来源类型" }),
              el("select", {
                id: kindId,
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
              el("label", { class: "form-label", for: ifacesId, text: "允许接口（逗号分隔）" }),
              el("input", {
                id: ifacesId,
                type: "text",
                class: "form-input mono",
                placeholder: draft.sourceKind === "host_neighbor" ? "必填，如 eth0" : "可选",
                value: draft.allowedInterfacesText,
                onInput: (e) => { draft.allowedInterfacesText = e.target.value; },
              }),
            ]),
            el("div", { class: "form-field" }, [
              el("label", { class: "form-label", for: ttlId, text: "快照有效期（秒）" }),
              el("input", {
                id: ttlId,
                type: "number",
                class: "form-input mono",
                min: "30",
                max: "86400",
                value: String(draft.ttlSeconds ?? 900),
                onInput: (e) => { draft.ttlSeconds = Number(e.target.value) || 900; },
              }),
            ]),
            el("div", { class: "form-field is-full" }, [
              el("label", { class: "form-label", for: scopeId, text: "可见范围说明（可选）" }),
              el("input", {
                id: scopeId,
                type: "text",
                class: "form-input",
                placeholder: "留空使用默认保守范围说明",
                value: draft.visibilityScope,
                onInput: (e) => { draft.visibilityScope = e.target.value; },
              }),
            ]),
          ]),
          el("div", { class: "form-actions" }, [
            el("button", { type: "submit", class: "btn-primary is-sm", disabled: busy, text: busy ? "保存中…" : "保存并授权" }),
          ]),
        ]),
      ]),
    ]);
    body.append(fold);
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
  let confirming = false;
  const selectId = "link-target-device";
  const devMap = new Map(targetDevices.map((d) => [d.id, d]));

  const previewHost = el("div", {});
  const actionsHost = el("div", {});

  function updatePreview() {
    clear(previewHost);
    const target = devMap.get(targetId);
    if (target) previewHost.append(renderTargetPreviewBox(target));
  }

  function updateActions() {
    clear(actionsHost);
    const target = devMap.get(targetId);
    if (!target) {
      actionsHost.append(
        el("div", { class: "form-actions" }, [
          el("button", { type: "button", class: "alert-btn", disabled: busy, text: "取消", onClick: () => onCancel && onCancel() }),
        ]),
      );
      return;
    }

    if (!confirming) {
      actionsHost.append(
        el("div", { class: "form-actions" }, [
          el("button", {
            type: "button",
            class: "btn-primary is-sm",
            disabled: busy,
            text: "下一步：核对关联目标",
            onClick: () => {
              confirming = true;
              updateActions();
            },
          }),
          el("button", { type: "button", class: "alert-btn", disabled: busy, text: "取消", onClick: () => onCancel && onCancel() }),
        ]),
      );
      return;
    }

    const srcMacs = (sourceDevice?.discovery?.macs || []).map((m) => m.mac).filter(Boolean);
    actionsHost.append(
      el("div", { class: "dd-link-confirm", role: "region", "aria-label": "二次确认关联已有设备" }, [
        el("div", { class: "dd-link-confirm-title", text: "二次确认：核对源终端与目标设备" }),
        el("div", { class: "dd-link-confirm-pair" }, [
          el("div", {
            text: `源终端：${sourceDevice.name} (${[sourceDevice.addresses?.[0] || sourceDevice.id, srcMacs[0] || null].filter(Boolean).join(" · ")})`,
          }),
          el("div", {
            text: `目标设备：${target.name} (${[target.id, target.addresses?.[0] || null, target.room || null].filter(Boolean).join(" · ")})`,
          }),
        ]),
        el("div", { class: "dd-alias", text: "执行后将保留目标设备的系统版本、服务清单、房间与摆位；源终端的发现身份与地址将并入目标。" }),
        el("div", { class: "form-actions" }, [
          el("button", {
            type: "submit",
            class: "btn-primary is-sm",
            disabled: busy,
            text: busy ? "关联中…" : "确认关联并保留目标资料",
          }),
          el("button", {
            type: "button",
            class: "alert-btn",
            disabled: busy,
            text: "返回修改",
            onClick: () => {
              confirming = false;
              updateActions();
            },
          }),
        ]),
      ]),
    );
  }

  const form = el("form", {
    class: "panel-form",
    onSubmit: (e) => {
      e.preventDefault();
      if (!confirming) {
        confirming = true;
        updateActions();
        return;
      }
      if (targetId && onSubmit) onSubmit(targetId);
    },
  }, [
    el("div", { class: "passive-note", text: `将「${sourceDevice.name}」关联至已有设备。目标的系统版本、服务清单、房间与摆位均完整保留；提交前需二次确认，避免误绑。` }),
    error ? el("div", { class: "form-alert is-err", role: "alert", text: error }) : null,
    targetDevices.length === 0
      ? el("div", { class: "meta-row", text: "当前没有其他可关联的已有设备。" })
      : el("div", { class: "form-field" }, [
          el("label", { class: "form-label", for: selectId, text: "选择目标已有设备 *" }),
          el("select", {
            id: selectId,
            class: "form-input link-form-select",
            onChange: (e) => {
              targetId = e.target.value;
              confirming = false;
              updatePreview();
              updateActions();
            },
          }, targetDevices.map((d) =>
            el("option", {
              value: d.id,
              title: `${d.name} (${d.addresses?.[0] || d.id})`,
              text: formatShortOptionLabel(d),
              selected: d.id === targetId,
            }),
          )),
        ]),
    previewHost,
    actionsHost,
  ]);

  updatePreview();
  updateActions();
  body.append(form);
}

function kpiCard(label, value, toneCls = "") {
  return el("div", { class: "disc-kpi" }, [
    el("div", { class: `disc-kpi-val ${toneCls}`, text: value }),
    el("div", { class: "disc-kpi-label", text: label }),
  ]);
}
