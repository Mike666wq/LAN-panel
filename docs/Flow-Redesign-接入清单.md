# Flow 项目图标集清单（45 / 45 已启用）

- 图标目录为 `web/assets/icons/flow-ui/<key>.png`。
- `web/js/flow-ui-icons.js` 登记全部 **45 项**。
- 项目标识使用全彩图，其余 43 项使用 CSS `mask-image` 按页面主题着色。
- 项目标识（全彩）：裁切自蓝底 ivory RJ45 Ethernet 接口原图（原始草稿未随仓库发布，去透明空白后 `152×152` 导出为 `brand-mark.png?v=0e4f9dc4f1de`，页头 28–30px；并直接导出 `64×64` 全彩 `brand-favicon.png?v=bf0969eadf7c` 供标签页 favicon 使用）。
- 导航/操作/搜索/图层/区域图标：继承 `currentColor`，自动适配浅深主题与激活态。
- 状态图标：`healthy-link` 使用 `var(--ok)`、`alert` 使用 `var(--warn)`，目标信标继承语义色。
- 两款华硕机型图标（`asus-tianxuan-5-pro`、`asus-vivobook-2in1`）：Alpha `MaxFilter 3` 适度加粗，兼顾 16/24/48px 清晰度与镂空间隙。

## 分类汇总（45 / 45）

- **品牌与入口（2）**：`brand-mark`、`brand-favicon`
- **主导航（3）**：`nav-spatial`、`nav-list`、`nav-events`
- **常用操作（7）**：`action-refresh`、`action-assets`、`action-theme-light`、`action-theme-dark`、`action-search`、`action-filter`、`action-reset`
- **网络与宿主服务（6）**：`service-ssh`、`service-docker`、`service-pac`、`service-mihomo`、`service-easytier`、`service-dns`
- **专属机型键（2）**：`asus-vivobook-2in1`、`asus-tianxuan-5-pro`
- **设备/网络/场景/状态基础键（25）**：`router`、`gateway`、`switch`、`access-point`、`desktop`、`laptop`、`phone`、`tablet`、`nas`、`relay`、`camera`、`speaker`、`cloud`、`ethernet`、`dns`、`unknown`、`core-hub`、`proxy-route`、`dns-lookup`、`mesh-vpn`、`remote-site`、`client-cluster`、`wireless-path`、`healthy-link`、`alert`

## 统一接线范围

- `web/index.html`：品牌头标、3 主导航、刷新/素材/主题/搜索/筛选/复位、3 空间图层按钮。
- `web/js/wall.js`：设备卡片回退图（保留 `resolveFlowIconKey` / `getFlowIconPath` 兼容导出）。
- `web/js/network-relations.js`：角色胶囊、分组卡片、设备行、路径跳点与状态图标（保持零外部导入边界）。
- `web/js/detail.js`：服务清单（SSH/Docker/PAC/Mihomo/EasyTier/DNS）与 `#dd-sec-ssh` 标题图标。
- `web/js/spatial.js` / `web/js/spatial-scene.js`：区域标签、外部目标信标与 2D SVG 兜底均统一走 `resolveUnifiedFlowIcon` / `createFlowUiIconEl`（零硬编码旧路径）。
- `web/js/app.js`：启动加载、主题切换与「素材与许可」抽屉展示（`已启用 45 / 45`）。
