import { el, clear } from "./dom.js";
import { GROUP_ROLE_PILLS, DEVICE_KINDS, ZONE_DEFS } from "./catalog.js";

export const CLASSIFICATION_PRESETS = Object.freeze([
  Object.freeze({
    id: "preset-easytier",
    name: "EasyTier 组网节点",
    subnet: "10.144.144.0/24",
    hostStart: null,
    hostEnd: null,
    group: "远程节点",
    kind: "远程终端",
    room: "远程区域",
    zone: "remote",
    enabled: true,
  }),
  Object.freeze({
    id: "preset-gateway",
    name: "主路由与核心网关",
    subnet: "192.168.31.0/24",
    hostStart: 1,
    hostEnd: 1,
    group: "网络设备",
    kind: "路由器",
    room: "客厅",
    zone: "living",
    enabled: true,
  }),
  Object.freeze({
    id: "preset-servers",
    name: "服务主机段",
    subnet: "192.168.31.0/24",
    hostStart: 50,
    hostEnd: 99,
    group: "服务主机",
    kind: "服务器",
    room: "书房",
    zone: "study",
    enabled: true,
  }),
  Object.freeze({
    id: "preset-smart",
    name: "智能设备段",
    subnet: "192.168.31.0/24",
    hostStart: 100,
    hostEnd: 199,
    group: "智能设备",
    kind: "智能设备",
    room: "客厅",
    zone: "living",
    enabled: true,
  }),
  Object.freeze({
    id: "preset-personal",
    name: "个人终端段",
    subnet: "192.168.31.0/24",
    hostStart: 200,
    hostEnd: 254,
    group: "个人终端",
    kind: "手机",
    room: "书房",
    zone: "study",
    enabled: true,
  }),
]);

function generateRuleId() {
  const rand = Math.floor(Math.random() * 0xfffff).toString(16).padStart(5, "0");
  return `rule-${Date.now().toString(36)}-${rand}`;
}

export function formatRuleRangeSummary(rule) {
  const subnet = String(rule?.subnet || "").trim();
  if (!subnet) return "未填写网段";
  const hasStart = rule?.hostStart !== null && rule?.hostStart !== undefined && rule?.hostStart !== "";
  const hasEnd = rule?.hostEnd !== null && rule?.hostEnd !== undefined && rule?.hostEnd !== "";
  if (hasStart || hasEnd) {
    const start = hasStart ? Number(rule.hostStart) : Number(rule.hostEnd);
    const end = hasEnd ? Number(rule.hostEnd) : Number(rule.hostStart);
    const prefix = subnet.split("/")[0].split(".").slice(0, 3).join(".");
    if (prefix && /^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(prefix)) {
      return start === end ? `${prefix}.${start}` : `${prefix}.${start}–.${end}`;
    }
    return start === end ? `${subnet} (.${start})` : `${subnet} (.${start}–.${end})`;
  }
  return `${subnet}（整段）`;
}

function parseOptionalHostBit(raw) {
  const s = String(raw ?? "").trim();
  if (!s) return null;
  const n = Number(s);
  if (!Number.isInteger(n) || n < 0 || n > 255) return null;
  return n;
}

export function renderClassificationDrawer(body, {
  rules = [],
  onlyUnclassified = true,
  canWrite = false,
  loading = false,
  busy = false,
  dirty = false,
  error = null,
  resultBanner = null,
  onRerender,
  onToggleOnlyUnclassified,
  onMutateRules,
  onSave,
  onApply,
  onClose,
}) {
  clear(body);

  const list = Array.isArray(rules) ? rules : [];
  const disabled = !canWrite || busy || loading;

  const updateRules = (next) => {
    if (onMutateRules) onMutateRules(next);
    else if (onRerender) onRerender();
  };

  body.append(
    el("div", { class: "passive-note cls-intro-note" }, [
      el("strong", { text: "按 IP 主机位与组网网段自动分类" }),
      el("p", {
        text: "规则按从上到下顺序匹配，建议将 EasyTier 组网整段（如 10.144.144.0/24）与精确主机位（如 .1）放在宽泛分段之前。保存后新发现设备会自动预填分组、类别与区域（仍保持待确认）。",
      }),
    ]),
  );

  if (!canWrite) {
    body.append(
      el("div", { class: "form-alert is-warn", role: "status" }, [
        el("div", { class: "form-alert-text", text: "当前为只读模式，解锁管理权限后可编辑规则并一键分类现有设备。" }),
      ]),
    );
  }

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

  if (loading) {
    body.append(el("div", { class: "meta-row cls-loading-row", text: "正在读取分类规则…" }));
    return;
  }

  const ruleListWrap = el("div", { class: "cls-rule-list" });
  if (list.length === 0) {
    ruleListWrap.append(
      el("div", { class: "cls-empty-state" }, [
        el("div", { text: "当前还没有配置分类规则。" }),
        canWrite
          ? el("div", { class: "meta-row", text: "可点击下方快捷模板快速添加组网或主机位规则。" })
          : null,
      ]),
    );
  } else {
    list.forEach((rule, idx) => {
      const rangeSummary = formatRuleRangeSummary(rule);
      const summaryBadgeEl = el("span", {
        class: "badge cls-range-badge mono",
        text: rangeSummary,
      });

      const refreshSummaryBadge = () => {
        summaryBadgeEl.textContent = formatRuleRangeSummary(rule);
      };

      const card = el("article", {
        class: `cls-rule-card${rule.enabled === false ? " is-disabled" : ""}`,
      }, [
        el("div", { class: "cls-rule-head" }, [
          el("div", { class: "cls-rule-head-left" }, [
            el("span", { class: "badge cls-order-badge mono", text: `#${idx + 1}` }),
            summaryBadgeEl,
          ]),
          el("div", { class: "cls-rule-head-actions" }, [
            el("label", { class: "checkbox-inline cls-enable-toggle" }, [
              el("input", {
                type: "checkbox",
                checked: rule.enabled !== false,
                disabled,
                onChange: (e) => {
                  const next = list.map((item, i) => (i === idx ? { ...item, enabled: e.target.checked } : item));
                  updateRules(next);
                },
              }),
              el("span", { text: "启用" }),
            ]),
            canWrite
              ? el("button", {
                  type: "button",
                  class: "icon-btn is-compact-btn cls-icon-step",
                  text: "↑",
                  title: "上移优先级",
                  "aria-label": `上移规则 ${idx + 1}`,
                  disabled: disabled || idx === 0,
                  onClick: () => {
                    const next = [...list];
                    [next[idx - 1], next[idx]] = [next[idx], next[idx - 1]];
                    updateRules(next);
                  },
                })
              : null,
            canWrite
              ? el("button", {
                  type: "button",
                  class: "icon-btn is-compact-btn cls-icon-step",
                  text: "↓",
                  title: "下移优先级",
                  "aria-label": `下移规则 ${idx + 1}`,
                  disabled: disabled || idx === list.length - 1,
                  onClick: () => {
                    const next = [...list];
                    [next[idx], next[idx + 1]] = [next[idx + 1], next[idx]];
                    updateRules(next);
                  },
                })
              : null,
            canWrite
              ? el("button", {
                  type: "button",
                  class: "icon-btn is-compact-btn cls-delete-btn",
                  text: "删除",
                  disabled,
                  onClick: () => {
                    const next = list.filter((_, i) => i !== idx);
                    updateRules(next);
                  },
                })
              : null,
          ]),
        ]),

        el("div", { class: "form-grid-2 cls-rule-grid" }, [
          el("div", { class: "form-field" }, [
            el("label", { class: "form-label", text: "规则名称" }),
            el("input", {
              type: "text",
              class: "form-input",
              value: rule.name || "",
              placeholder: "例如：个人终端段",
              disabled,
              onInput: (e) => {
                rule.name = e.target.value;
                if (onMutateRules) onMutateRules(list, { silent: true });
              },
            }),
          ]),
          el("div", { class: "form-field" }, [
            el("label", { class: "form-label", text: "网段（CIDR）" }),
            el("input", {
              type: "text",
              class: "form-input mono",
              value: rule.subnet || "",
              placeholder: "如 192.168.31.0/24",
              disabled,
              onInput: (e) => {
                rule.subnet = e.target.value;
                refreshSummaryBadge();
                if (onMutateRules) onMutateRules(list, { silent: true });
              },
            }),
          ]),
          el("div", { class: "form-field" }, [
            el("label", { class: "form-label", text: "起始主机位（可选 0–255）" }),
            el("input", {
              type: "number",
              min: "0",
              max: "255",
              step: "1",
              class: "form-input mono",
              value: rule.hostStart === null || rule.hostStart === undefined ? "" : String(rule.hostStart),
              placeholder: "留空匹配整段",
              disabled,
              onInput: (e) => {
                rule.hostStart = parseOptionalHostBit(e.target.value);
                refreshSummaryBadge();
                if (onMutateRules) onMutateRules(list, { silent: true });
              },
            }),
          ]),
          el("div", { class: "form-field" }, [
            el("label", { class: "form-label", text: "结束主机位（可选 0–255）" }),
            el("input", {
              type: "number",
              min: "0",
              max: "255",
              step: "1",
              class: "form-input mono",
              value: rule.hostEnd === null || rule.hostEnd === undefined ? "" : String(rule.hostEnd),
              placeholder: "留空匹配整段",
              disabled,
              onInput: (e) => {
                rule.hostEnd = parseOptionalHostBit(e.target.value);
                refreshSummaryBadge();
                if (onMutateRules) onMutateRules(list, { silent: true });
              },
            }),
          ]),
          el("div", { class: "form-field" }, [
            el("label", { class: "form-label", text: "目标分组" }),
            el("select", {
              class: "form-input",
              disabled,
              onChange: (e) => {
                rule.group = e.target.value;
                if (onMutateRules) onMutateRules(list, { silent: true });
              },
            }, GROUP_ROLE_PILLS.map((g) => el("option", {
              value: g.value,
              text: g.label,
              selected: rule.group === g.value,
            }))),
          ]),
          el("div", { class: "form-field" }, [
            el("label", { class: "form-label", text: "默认类别" }),
            el("input", {
              type: "text",
              class: "form-input",
              list: "cls-kind-list",
              value: rule.kind || "",
              placeholder: "如 手机 / 路由器 / 服务器",
              disabled,
              onInput: (e) => {
                rule.kind = e.target.value;
                if (onMutateRules) onMutateRules(list, { silent: true });
              },
            }),
          ]),
          el("div", { class: "form-field" }, [
            el("label", { class: "form-label", text: "房间名称" }),
            el("input", {
              type: "text",
              class: "form-input",
              value: rule.room || "",
              placeholder: "如 书房 / 客厅 / 远程区域",
              disabled,
              onInput: (e) => {
                rule.room = e.target.value;
                if (onMutateRules) onMutateRules(list, { silent: true });
              },
            }),
          ]),
          el("div", { class: "form-field" }, [
            el("label", { class: "form-label", text: "空间区域" }),
            el("select", {
              class: "form-input",
              disabled,
              onChange: (e) => {
                rule.zone = e.target.value;
                if (onMutateRules) onMutateRules(list, { silent: true });
              },
            }, [
              el("option", { value: "", text: "按房间自动匹配", selected: !rule.zone }),
              ...ZONE_DEFS.map((z) => el("option", {
                value: z.key,
                text: z.label,
                selected: rule.zone === z.key,
              })),
              rule.zone && !ZONE_DEFS.some((z) => z.key === rule.zone)
                ? el("option", {
                    value: rule.zone,
                    text: rule.zone === "core" ? "核心网络 (core)" : rule.zone,
                    selected: true,
                  })
                : null,
            ]),
          ]),
        ]),
      ]);
      ruleListWrap.append(card);
    });
  }

  body.append(
    el("datalist", { id: "cls-kind-list" }, DEVICE_KINDS.map((k) => el("option", { value: k }))),
    ruleListWrap,
  );

  if (canWrite) {
    const addPresetRow = el("div", { class: "cls-add-bar" }, [
      el("button", {
        type: "button",
        class: "alert-btn",
        text: "+ 新增规则",
        disabled,
        onClick: () => {
          updateRules([
            ...list,
            {
              id: generateRuleId(),
              name: "新规则",
              subnet: "192.168.31.0/24",
              hostStart: null,
              hostEnd: null,
              group: "个人终端",
              kind: "",
              room: "",
              zone: "",
              enabled: true,
            },
          ]);
        },
      }),
      ...CLASSIFICATION_PRESETS.map((preset) => el("button", {
        type: "button",
        class: "chip is-mini",
        text: `+ ${preset.name}`,
        disabled,
        onClick: () => {
          updateRules([
            ...list,
            { ...preset, id: generateRuleId() },
          ]);
        },
      })),
    ]);
    body.append(addPresetRow);
  }

  const footer = el("div", { class: "cls-footer" }, [
    el("label", { class: "checkbox-inline cls-apply-scope" }, [
      el("input", {
        type: "checkbox",
        checked: Boolean(onlyUnclassified),
        disabled,
        onChange: (e) => {
          if (onToggleOnlyUnclassified) onToggleOnlyUnclassified(e.target.checked);
        },
      }),
      el("span", { text: "仅分类未归类或待确认设备（关闭则按规则重算所有匹配设备）" }),
    ]),
    el("div", { class: "form-actions cls-actions" }, [
      canWrite
        ? el("button", {
            type: "button",
            class: "alert-btn",
            text: busy ? "处理中…" : (dirty ? "保存规则 *" : "保存规则"),
            disabled,
            onClick: () => onSave && onSave(list),
          })
        : null,
      canWrite
        ? el("button", {
            type: "button",
            class: "btn-primary",
            text: busy ? "分类中…" : "一键按规则分类现有设备",
            disabled,
            onClick: () => onApply && onApply({ onlyUnclassified: Boolean(onlyUnclassified), rules: list, dirty }),
          })
        : null,
      onClose
        ? el("button", {
            type: "button",
            class: "alert-btn",
            text: "关闭",
            disabled: busy,
            onClick: onClose,
          })
        : null,
    ]),
  ]);

  body.append(footer);
}
