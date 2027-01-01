# LAN 面板数据接口约定

本文件是 LAN 面板前后端与本地联调的唯一接口契约。变更字段、状态码或鉴权规则时，先更新本文件再同步实现与调用方。

## 运行模式与配置

服务端支持三种互斥模式，优先级从高到低：

| 模式 | 触发条件 | `/api/overview` | `/api/devices*` 读取 | 写入与报告导入 | `/api/*` 鉴权 |
| --- | --- | --- | --- | --- | --- |
| 演示只读 (`demo`) | `LAN_DEMO=1` 或 CLI `--demo` | `mode="demo"`，支持 `?scenario=dns\|normal\|remote\|stale` | 允许读取演示清单（`history`/`reports` 为 `404`） | 禁用（返回 `403`） | 不需要 |
| 已配置普通模式 (`live`) | 非演示，且同时配置 `LAN_DATA_DIR` 与 `LAN_ADMIN_TOKEN` | `mode="live"`，`scenario=null`，读取 SQLite | 允许（需 Bearer 令牌） | 开放（`capabilities.inventoryWrite=true`、`reportImport=true`） | **强制 Bearer 令牌** |
| 未配置普通模式 (`live`) | 非演示，未同时配置 `LAN_DATA_DIR` 与 `LAN_ADMIN_TOKEN` | `mode="live"`，`scenario=null`，**不打开真实库，返回空清单** | **拒绝（返回 `403`，`code="inventory_not_configured"`）** | 禁用（返回 `403`，禁止匿名写入） | 若已配置 `LAN_ADMIN_TOKEN`，仍强制 Bearer 令牌（先返回 `401`） |

> **漏配令牌保护**：若生产重启时保留了 `LAN_DATA_DIR` 但遗漏了 `LAN_ADMIN_TOKEN`，服务端**不会打开、读取、清空或修改**已有 `lan.db`；`/api/overview` 返回空清单与 `capabilities={inventoryWrite:false, reportImport:false}`，`/api/devices`、`/api/devices/{id}`、`/api/devices/{id}/history`、`/api/devices/{id}/reports` 均返回 `403`。恢复正确的 `LAN_DATA_DIR` 与 `LAN_ADMIN_TOKEN` 后重启，原数据完整回读。

配置环境变量：

- `LAN_DEMO`：`1` 启用演示模式（默认 `0`）。
- `LAN_DATA_DIR`：SQLite 数据目录（容器常用 `/data`，本机常用 `./data` 或自定义目录）。数据库文件为 `<LAN_DATA_DIR>/lan.db`。首次初始化为空清单，不创建模拟库存或默认用户数据。
- `LAN_ADMIN_TOKEN`：管理接口 Bearer 令牌。非空时要求至少 16 个字符，且不得包含空白或控制字符。若配置不符合要求，服务端启动失败且错误输出**绝不打印令牌值**。
- `LAN_ALLOWED_ORIGINS`（可选）：逗号分隔的显式外部同源列表，用于 HTTPS 反向代理终止场景（例如 `https://lan.example` 或 `https://lan.example:8443`）。每项必须是完整 `http(s)://host[:port]`，禁止通配符 `*`、路径、查询串、片段或内嵌凭据。
- 凭据禁令：禁止将令牌放入 URL 查询参数、响应 JSON、静态资源、镜像或日志。检测到查询参数包含 `token`、`access_token`、`admin_token`、`authorization`、`api_key`、`key` 时直接返回 `400`。

## 鉴权与同源保护

1. **`GET /healthz` 独立于鉴权与数据库状态**，始终返回 `200 {"status":"ok"}`。
2. 静态页面与资源（`/`、`/styles.css`、`/js/*`、`/assets/*`、`/vendor/*`）无需鉴权，浏览器加载页面后将用户输入的令牌**仅保存在内存中**（不写入 `localStorage`、`sessionStorage`、Cookie 或 URL）。
3. 已启用鉴权时，所有 `/api/*` 请求必须携带请求头：
   ```http
   Authorization: Bearer <LAN_ADMIN_TOKEN>
   ```
   缺少或错误时返回 `401 Unauthorized`，并附带 `WWW-Authenticate: Bearer realm="lan-panel"`。
4. 所有写请求（`POST`、`PUT`、`DELETE`）执行同源校验：
   - 若请求头含 `Sec-Fetch-Site`：仅允许 `same-origin` 或 `none`；其他值（如 `cross-site`、`same-site`）返回 `403`。
   - 若请求头含 `Origin`：必须为合法 `http(s)://host[:port]`（不得为 `null`、不得含路径/查询/凭据），且匹配以下任一项，否则返回 `403`：
     - 与当前请求的 `(scheme, host, port)` 完全一致；或
     - 显式出现在服务端环境变量 `LAN_ALLOWED_ORIGINS` 中（用于容器保持 `--no-proxy-headers`、前置 HTTPS 反向代理终止场景）。
   - **绝不信任任意客户端提供的 `X-Forwarded-Proto`、`X-Forwarded-Host` 或 `Forwarded` 请求头。**
   - 服务端不返回任何 `Access-Control-Allow-Origin` 响应头。
   - 带 JSON 请求体的 `POST`、`PUT` 必须使用 `Content-Type: application/json`（允许 `; charset=utf-8`），否则返回 `415`。
   - 请求体上限为 `262144` 字节（256 KiB），超限返回 `413`。

## 通用约定

- 字符编码与响应头：所有 JSON 响应使用 `Content-Type: application/json; charset=utf-8`、`Cache-Control: no-store`、`X-Content-Type-Options: nosniff`。
- 路由精确匹配：不接受尾随斜杠、双斜杠或路径编码绕过。
- 时间格式：带时区的 ISO 8601 字符串（如 `2027-01-01T12:00:00+00:00` 或 `2027-01-01T20:00:00+08:00`）。未知单项使用 `null`，空集合使用 `[]`。
  - **观测时间 (`seenAt`、`os.at`、`service.at`、`link.at`、`addressRecords[].at`、`reportedAt`)** 仅在有实际观测或用户输入时间时记录；修改设备名称、别名、位置或备注**不会篡改观测时间**。
  - **记录时间 (`createdAt`、`updatedAt`、`receivedAt`、`events[].at`)** 表示服务端落盘时间。
- 状态分离：
  - 设备在线状态 `state`：`online`、`offline`、`sleeping`、`unknown`（手动登记默认 `unknown`，不会凭 IP 或修改推断为 `online`）。
  - 清单状态 `inventory`：`complete`、`partial`、`uncollected`、`stale`。
  - 服务采集区分：`servicesCollected=false` 且 `services=[]` 表示**未采集**；`servicesCollected=true` 且 `services=[]` 表示**已采集且当前 0 项服务**。
  - 服务来源隔离：每个服务包含只读 `origin`（`manual` 或 `report`）和 `managedSource`（报告来源名或 `null`）。导入报告**绝不删除或覆盖手工登记、其他来源或历史未归属服务**。
  - 过期判定（只读投影，不篡改原始记录与时间戳）：
    - 报告与动态服务默认 `900s`（15 分钟）为过期阈值，系统信息 `os.stale` 默认 `86400s`（24 小时）。
    - `device.freshness` 为 `fresh`、`stale` 或 `unknown`（缺 `seenAt`），附 `device.stale`；无时间或过期报告**绝不会**将 `device.state` 判为 `online`。
    - `origin="report"` 的服务在缺少 `at` 或已过期时返回 `state="unknown"`、`stale=true`（过期时同时提供 `lastState` 保留最后观测状态）；已采集清单过期时 `inventory` 投影为 `stale`。
    - `os.stale` 标明系统观测是否超过 24 小时，保留原 `os.version`/`os.build`/`os.at`。
  - 系统识别置信度 `os.confidence`：`confirmed`（直接采集且无歧义/冲突）、`manual`（手工确认或手工报告）、`pending`（待核对/信息不全/存在冲突）、`unknown`。
- 稳定设备身份：设备 `id` 与 IP、MAC、Wi-Fi、型号、别名、位置无关。变更上述字段不重建身份；**绝不按 IP 自动合并设备**。当多个设备使用同一地址时，接口返回 `warnings` 与 `conflicts`（`type="address_reuse"`），由用户显式修正归属。
- 系统图标白名单 `os.id`：仅允许以下值或 `null`（对应 `web/assets/icons/<id>.svg`）：
  `macos`、`windows-10`、`windows-11`、`linux`、`ubuntu`、`debian`、`fedora`、`archlinux`、`linuxmint`、`alpinelinux`、`android`、`ios`、`openwrt`、`truenas`、`unraid`、`openmediavault`、`server`、`hard-drive`、`monitor`、`proxmox`。

## 错误响应

HTTP 路由层错误（如方法不允许、未知路径）保持 `{"error": "<HTTP reason phrase>"}`；业务与校验错误返回：

```json
{
  "error": "中文错误说明",
  "code": "revision_conflict",
  "details": {}
}
```

| HTTP 状态码 | 含义与常见场景 |
| --- | --- |
| `400` | 查询参数非法、JSON 格式错误、URL 含敏感凭据参数 |
| `401` | 缺少或无效的 `Authorization: Bearer <token>` |
| `403` | 当前模式只读/未配置写权限，或跨站请求被同源校验拒绝 |
| `404` | 路由或设备 ID 不存在 |
| `405` | 不支持的 HTTP 方法（响应头 `Allow` 列出允许方法） |
| `409` | `revision` 乐观锁冲突、显式设备 `id` 已存在、服务 `id` 已被其他设备占用 |
| `413` | 请求体超过 256 KiB |
| `415` | 写请求 `Content-Type` 不是 `application/json` |
| `422` | 字段校验失败（非法枚举、非法时间、未知 `os.id`、自环链路、悬空链路目标、报告包含禁止的命令类字段等） |

## 端点一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/healthz` | 进程存活检查，返回 `{"status":"ok"}` |
| `GET` | `/api/auth/check` | 验证当前 Bearer 令牌并返回 `capabilities` |
| `GET` | `/api/overview` | 总览快照（兼容既有前端结构并扩展能力与设备字段） |
| `GET` | `/api/devices` | 设备列表（含 `revision`、`aliases`、`placement`、`conflicts` 等） |
| `GET` | `/api/devices/{id}` | 单台设备详情、关联 `links`、最近 `history` 与 `reports` 摘要 |
| `GET` | `/api/devices/{id}/history` | 设备变更历史（`?limit=50`，范围 `1..200`） |
| `GET` | `/api/devices/{id}/reports` | 主机报告导入记录摘要（`?limit=50`，范围 `1..200`） |
| `POST` | `/api/devices` | 新建设备（`201 Created`） |
| `PUT` | `/api/devices/{id}` | 按需更新设备（**要求显式 `revision`**，未提交字段保持不变） |
| `DELETE` | `/api/devices/{id}` | 删除设备（要求 `If-Match: "<revision>"` 或 `?revision=<int>`） |
| `POST` | `/api/devices/{id}/reports` | 导入结构化只读主机报告（**要求显式 `revision`**） |

## 数据结构

### `GET /api/overview`

在原结构基础上新增顶层 `capabilities`，并在设备对象上新增可选/向后兼容字段：

```json
{
  "mode": "live",
  "scenario": null,
  "updatedAt": "2027-01-01T12:00:00+00:00",
  "capabilities": {
    "inventoryWrite": true,
    "reportImport": true
  },
  "devices": [
    {
      "id": "dev-a1b2c3d4e5f6",
      "revision": 2,
      "name": "合成主机 A",
      "kind": "迷你主机",
      "group": "服务主机",
      "aliases": ["lab-mini"],
      "model": null,
      "hardwareModel": null,
      "photo": null,
      "room": "书房",
      "placement": { "zone": "桌面", "slot": "A1" },
      "connection": "有线",
      "addresses": ["192.0.2.21"],
      "addressRecords": [
        {
          "address": "192.0.2.21",
          "kind": "ipv4",
          "interface": "en0",
          "source": "手动登记",
          "at": null,
          "confirmation": "manual"
        }
      ],
      "gateway": null,
      "dns": null,
      "state": "unknown",
      "seenAt": null,
      "inventory": "uncollected",
      "servicesCollected": false,
      "servicesCollectedAt": null,
      "servicesSource": null,
      "notes": null,
      "os": {
        "id": null,
        "name": null,
        "version": null,
        "edition": null,
        "release": null,
        "build": null,
        "kernel": null,
        "arch": null,
        "cpuArch": null,
        "processArch": null,
        "productType": null,
        "source": null,
        "at": null,
        "confidence": "unknown",
        "candidate": null,
        "conflicts": []
      },
      "services": [],
      "conflicts": [],
      "createdAt": "2027-01-01T12:00:00+00:00",
      "updatedAt": "2027-01-01T12:01:00+00:00"
    }
  ],
  "links": [
    {
      "id": "lnk-0123456789ab",
      "from": "dev-router",
      "to": "dev-a1b2c3d4e5f6",
      "label": "以太网",
      "evidence": "manual",
      "source": "手动登记",
      "at": null
    }
  ],
  "paths": [],
  "events": [
    {
      "id": "evt-0123456789ab",
      "at": "2027-01-01T12:01:00+00:00",
      "observedAt": null,
      "text": "更新设备「合成主机 A」的位置",
      "deviceId": "dev-a1b2c3d4e5f6",
      "serviceId": null,
      "pathId": null,
      "category": "placement",
      "field": "placement",
      "oldValue": { "room": null, "zone": null, "slot": null },
      "newValue": { "room": "书房", "zone": "桌面", "slot": "A1" },
      "source": "手动登记"
    }
  ]
}
```

字段说明：

- `group`：必须为 `"网络设备"`、`"服务主机"`、`"个人终端"`、`"智能设备"`、`"远程节点"` 之一。
- `placement`：`{"zone": string|null, "slot": string|null}`；`room`、`zone`、`slot` 均为空时进入未分配区，仍可按 `id` 定位。
- `links[]`：`from`、`to` 必须指向已存在的设备 `id`，禁止自环（`from == to`）。`evidence` 为 `observed`、`configured`、`manual`、`unknown`。
- `services[]`：`id` 全局唯一（缺省由服务端生成）。`state` 为 `running`、`stopped`、`completed`、`registered`、`unknown`。`confirmation` 为 `confirmed`、`manual`、`pending`、`unknown`。`origin`（只读）为 `manual` 或 `report`，`managedSource`（只读）记录管理该服务的报告来源名。`stale`（只读）与可选 `lastState` 标明过期状态。`checks` 为访问检查数组（真实模式默认 `[]`，不虚构结果）。
- `paths[]`：真实模式默认 `[]`，不虚构链路探测结果。
- 演示模式也返回 `capabilities: {"inventoryWrite": false, "reportImport": false}`、`revision: 1`、`aliases: []`、`placement: {"zone": null, "slot": null}`、`servicesCollected`。

### `POST /api/devices`

请求字段（未知字段返回 `422`）：

- 必填：`name`（非空字符串，≤ 120 字符）。
- 可选：`id`（`[a-z0-9][a-z0-9_-]{0,63}`，省略时服务端生成独立稳定 ID）、`kind`、`group`（默认 `"智能设备"`）、`aliases`、`model`、`photo`、`room`、`placement`、`connection`、`addresses`、`addressRecords`、`gateway`、`dns`、`state`（默认 `"unknown"`）、`seenAt`、`inventory`（默认 `"uncollected"`）、`servicesCollected`（默认 `false`）、`servicesCollectedAt`、`servicesSource`、`notes`、`os`、`services`、`links`。
- 若同时传 `addresses` 与 `addressRecords`，以 `addressRecords` 为准并要求两者不矛盾；只传 `addresses` 时记录为 `confirmation="manual"`、`source="手动登记"`。
- `links` 中每条记录须满足 `from == 新设备 id` 或 `to == 新设备 id`、禁止自环、另一端设备必须已存在。

响应：`201 Created`，返回 `{"device": {...}, "links": [...], "warnings": [...], "conflicts": [...]}`。

### `PUT /api/devices/{id}`

请求字段（未知字段返回 `422`）：

- 必填：`revision`（整数，必须等于当前设备 `revision`，否则返回 `409`，`code="revision_conflict"` 并附带 `details.currentRevision`）。
- 其余字段同新建，**全部可选**：**未出现在 JSON 中的字段保持原值不变**。
- `placement` 与 `os` 支持嵌套局部更新：只提交 `{zone: "机柜"}` 不会清空 `slot`；显式提交 `null` 才清空对应字段。
- `services` 一旦出现，即按提交列表完整同步该设备的服务（未传 `services` 时原服务不动；传入其他设备已占用的 `service.id` 返回 `409`）。若同时未传 `servicesCollected`，保持原 `servicesCollected` 标记不变。
- `links` 一旦出现，即同步与该设备相连（`from == id` 或 `to == id`）的接入关系（未传 `links` 时原关系不动；禁止自环或指向不存在的设备，返回 `422`）。
- `addressRecords` 或 `addresses` 变更时记录旧值、新值、来源与观测时间到历史；不会更改设备 `id`。若与他机地址重复，不合并、返回 `warnings` 与 `address_reuse` 冲突记录。

响应：`200 OK`，返回 `{"device": {...}, "links": [...], "warnings": [...], "conflicts": [...]}`。

### `POST /api/devices/{id}/reports`

导入结构化**只读**主机报告。服务端不执行任何提交的命令；请求或 `report` 内包含 `command`、`cmd`、`exec`、`shell`、`script`、`run` 等字段时直接返回 `422`。

请求体：

```json
{
  "revision": 1,
  "provenance": "collected",
  "source": "synthetic-host-report",
  "reportedAt": "2027-01-01T12:00:00+00:00",
  "report": {
    "platform": "macos",
    "hostname": "mini-lab",
    "hardwareModel": "Mac16,10",
    "addresses": [
      { "address": "192.0.2.21", "interface": "en0", "kind": "ipv4" }
    ],
    "os": {
      "productName": "macOS",
      "productVersion": "15.4.1",
      "buildVersion": "24E263",
      "kernel": "Darwin 24.4.0",
      "cpuArch": "arm64",
      "processArch": "x86_64"
    },
    "servicesCollected": true,
    "services": [
      {
        "id": "svc-mini-ssh",
        "name": "SSH",
        "type": "系统服务",
        "environment": "宿主",
        "endpoint": "192.0.2.21:22",
        "state": "running"
      }
    ]
  }
}
```

关键规则：

1. **来源与确认分级**：
   - `provenance="collected"`：证据完整且无冲突时，写入字段 `confidence="confirmed"`。
   - `provenance="manual"`：手工粘贴/录入报告，写入字段 `confidence="manual"`（不会自动显示为“已确认”）。
   - `provenance="pending"`：待核对报告，写入字段 `confidence="pending"`，若当前已有 `"confirmed"` 数据则保留原值并记录冲突。
2. **平台识别规则（不把系统猜成硬件，不修改 `model`/`photo`/`kind`）**：
   - **macOS**：分开保存 `version`（`productVersion`）、`build`（`buildVersion`）、`kernel`（Darwin 版本）、`cpuArch`（主机硬件架构）与 `processArch`（如 Rosetta 进程架构）。`hardwareModel`（如 `Mac16,10`）作为只读证据在 `device.hardwareModel` 与报告摘要 `reports[].hardwareModel` 中公开，**不自动修改商品型号 `model` 或图片 `photo`**。
   - **Linux**：从 `os-release` 字段（`ID`、`VERSION_ID`、`PRETTY_NAME`、`BUILD_ID`、`ID_LIKE`）识别发行版，与 `kernel`（`uname -r`）分开保存。`ID_LIKE` 仅作家族参考，不覆盖明确 `ID`。图标映射白名单：已知 `debian`、`ubuntu`、`fedora`、`arch`→`archlinux`、`linuxmint`、`alpine`→`alpinelinux`、`openwrt`、`proxmox`/`pve`→`proxmox`、`truenas`、`unraid`、`openmediavault`；其余已证实 Linux 使用 `linux`。
   - **Windows**：分开保存 `caption`、`productType`（`1`=工作站，`2`/`3`=Server）、`displayVersion`/`version`、`buildNumber`、`osArchitecture`/`cpuArch`。**构建号 `26100` 同时对应 Windows 11 24H2 与 Windows Server 2025**：
     - 缺少 `productType` 且 `caption` 无法明确区分桌面/Server 时：不猜测，保持 `os.id=null`、`os.version=null`、`os.confidence="pending"`，并写入 `os.candidate` 提示待确认。
     - `productType` 与 `caption` 矛盾时：保持 `os.id=null`、`os.confidence="pending"`，记录 `os_conflict`。
     - 确认桌面版时：`Windows 11` → `windows-11`，`Windows 10` → `windows-10`。确认 Server（`productType` 为 `2`/`3`）时：`os.id="server"`（项目白名单中无独立 Windows Server 图标）。
3. **`servicesCollected` 与 `services` 语义约束及按来源隔离同步**：
   - `servicesCollected=false` 与任意 `services`（含 `[]` 或非空数组）同传 → `422`（`code="services_collection_conflict"`）。
   - `servicesCollected=true` 但未提供 `services` → `422`（`code="services_collection_missing"`）。
   - 未提供 `servicesCollected` 但传入空数组 `services: []` → `422`（`code="services_collection_ambiguous"`），避免误清空既有服务。
   - **按来源隔离（保护手工登记与其他来源）**：
     - 完整清单（`servicesCollected=true`）：仅更新或清理**同一 `source` 已管理**（`origin="report"` 且 `managedSource==report.source`）的服务；**显式空清单 `services: []` 仅清理该来源自身的服务，绝不删除手工登记（如 Home Assistant）、其他来源或旧数据未归属服务**。
     - 部分清单（未传 `servicesCollected`）：仅新增或更新同来源服务，**绝不删除任何现有服务**。
     - 同名或同入口但不同 `id`：不按名称或入口盲合并，独立保留并返回告警 `warnings`。
     - 跨来源或与手工服务发生同 `id` 冲突：保留已有服务不被覆盖，记录 `service_id_conflict` 于 `conflicts`、`warnings` 与变更历史，`status="conflict"`。
     - 缺 `reportedAt` 的报告中若服务标为 `running`，服务端自动降为 `unknown` 并记录告警，避免误显示为当前运行中。
   - 用户可通过 `PUT /api/devices/{id}` 显式更改或删除任意已有服务。
4. **重复、较旧与冲突报告**：
   - 相同 `(provenance, source, reportedAt, normalized_report)` 重复提交：返回 `200 {"status": "duplicate", "applied": false, ...}`，不改快照、不改 `revision`、不改观测时间。**去重指纹按 UTC 时刻规范化**（例如 `2027-01-01T12:00:00+00:00` 与 `2027-01-01T20:00:00+08:00` 视作同一瞬时），对外仍保留原始来源时区写法；同时兼容历史已落盘的旧指纹记录。
   - `reportedAt` 早于现有已应用报告时间：返回 `200 {"status": "stale_ignored", "applied": false, ...}`，记录审计历史但不覆盖新快照。
   - 未提供 `reportedAt`（`null`）：不伪造观测时间，将 `confidence` 降为 `"pending"`，并在报告上保留服务端接收时间 `receivedAt`。
   - 存在证据冲突（包括：已确认系统后收到**较新 `collected` 但 `Caption` 与 `ProductType` 矛盾**的报告、未确认的跨平台覆盖、与已确认同时间戳记录矛盾）：返回 `200 {"status": "conflict", "applied": false, ...}`，**保留已确认系统快照、原观测时间、此前全部冲突、`device.state`、`seenAt` 与独立服务信息**，并在 `os.conflicts` / 报告 `conflicts` / 变更历史中同时记录双方证据（`oldValue`、`newValue`、`oldSource`、`oldAt`、`newSource`、`newAt`）。
   - 报告中的地址如已在其他设备登记：绝不合并，记录 `address_reuse` 冲突并返回 `warnings`。

## 可运行示例

以下示例假设服务运行在 `http://127.0.0.1:18765` 且已配置 `LAN_DATA_DIR` 与环境变量 `LAN_ADMIN_TOKEN`（请勿将真实令牌写入脚本历史或共享文档）。

```sh
# 1. 健康检查（无需鉴权）
curl -fsS http://127.0.0.1:18765/healthz

# 2. 验证令牌
curl -fsS -H "Authorization: Bearer $LAN_ADMIN_TOKEN" \
  http://127.0.0.1:18765/api/auth/check

# 3. 读取空清单总览
curl -fsS -H "Authorization: Bearer $LAN_ADMIN_TOKEN" \
  http://127.0.0.1:18765/api/overview

# 4. 新建合成设备
curl -fsS -X POST http://127.0.0.1:18765/api/devices \
  -H "Authorization: Bearer $LAN_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "id": "dev-demo-win",
    "name": "合成主机 W",
    "group": "服务主机",
    "aliases": ["win-lab"],
    "placement": { "zone": "机柜", "slot": "U2" },
    "addresses": ["192.0.2.30"]
  }'

# 5. 更新位置与别名（携带 revision=1，未提交字段保持不变）
curl -fsS -X PUT http://127.0.0.1:18765/api/devices/dev-demo-win \
  -H "Authorization: Bearer $LAN_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "revision": 1,
    "room": "书房",
    "aliases": ["win-lab", "win-01"]
  }'

# 6. 导入 Windows 构建号 26100 但缺少 productType 的合成报告（保持 pending，不猜桌面/Server）
curl -fsS -X POST http://127.0.0.1:18765/api/devices/dev-demo-win/reports \
  -H "Authorization: Bearer $LAN_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "revision": 2,
    "provenance": "collected",
    "source": "synthetic-windows-report",
    "reportedAt": "2027-01-01T12:00:00+00:00",
    "report": {
      "platform": "windows",
      "os": {
        "caption": "Microsoft Windows",
        "buildNumber": "26100",
        "osArchitecture": "64-bit"
      },
      "servicesCollected": true,
      "services": []
    }
  }'
```
