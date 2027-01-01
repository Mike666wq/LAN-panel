# LAN 面板数据接口

本地开发入口为 `python3 -B -m lan --demo --port 8765`，访问 `http://127.0.0.1:8765/`。服务端提供 `web/` 下的页面和静态资源，页面与数据接口同源。首阶段采用示例数据，首页持续标明「演示数据」。从独立的真实清单读取数据时，空清单如实显示，连接失败保留上次结果并标出更新时间。

## 总览

`GET /api/overview` 返回 UTF-8 JSON。演示模式支持 `?scenario=dns`（默认）、`?scenario=normal`、`?scenario=remote`、`?scenario=stale`。四种场景分别表示 DNS 入口异常、已监测服务正常、远程访问异常、采集过期。当前普通模式返回空清单，`mode` 为 `live`。时间用带时区的 ISO 8601 字符串，缺失的单项用 `null`，数组为空用 `[]`。缺失信息显示为未知或未采集。

| 对象 | 字段和含义 |
|---|---|
| 总览 | `mode` 为 `demo` 或 `live`，`scenario` 为当前演示场景或 `null`，`updatedAt` 为快照时间。`devices`、`links`、`paths`、`events` 为数组。 |
| 设备 `devices[]` | `id` 稳定标识，`name` 显示名，`kind` 设备类型，`group` 为「网络设备」「服务主机」「个人终端」「智能设备」「远程节点」之一。`model`、`photo`、`room`、`connection` 为可空文本。`addresses` 为地址字符串数组，第一项为主要地址。`gateway`、`dns` 为可空文本。`state` 为 `online`、`offline`、`sleeping` 或 `unknown`，`seenAt` 为最后出现时间。`os`、`services` 见下。`inventory` 为 `complete`、`partial`、`uncollected` 或 `stale`。 |
| 系统 `os` | `id` 图标键，`name` 系统名，`version` 已确认版本，`build` 构建号，`kernel` 内核，`arch` 系统架构，`cpuArch` CPU 架构，`source` 依据，`at` 采集时间。`confidence` 为 `confirmed`、`manual`、`pending` 或 `unknown`。未确认的系统只在详情显示候选，未知字段用 `null`。 |
| 服务 `devices[].services[]` | `id` 全局唯一，`name`、`type`、`version`、`environment`（宿主、虚拟机或容器）、`endpoint`（已确认入口描述）、`source`、`at`、`pinned` 布尔值。`state` 为 `running`、`stopped`、`completed`、`registered` 或 `unknown`。`checks` 为各位置的独立访问结果。 |
| 访问结果 `checks[]` | `location` 探测位置，`target` 目标，`protocol` 协议，`state` 为 `ok`、`failed`、`untested`、`stale` 或 `unknown`，`latencyMs` 为数值或 `null`，`detail` 为简短结果，`at` 时间，`pathId` 对应路径或 `null`。 |
| 接入关系 `links[]` | `id`、`from`、`to` 设备 ID，`label` 为接入方式或网段，`evidence` 为 `observed`、`configured`、`manual` 或 `unknown`，`source`、`at` 为依据及时间。 |
| 路径 `paths[]` | `id`、`name`、`view` 为 `route`、`proxy`、`dns` 或 `overlay`，`from` 来源设备 ID，`target` 目标文字，`serviceId` 可空，`protocol`、`state`（同访问结果）、`at`、`hops`。`hops[]` 依次给出 `label`、`deviceId`（可空）、`state`、`evidence`（同接入关系，另有 `probed`）、`source`、`at`、`detail`。 |
| 最近变化 `events[]` | `id`、`at`、`text`、`deviceId`、`serviceId`、`pathId`。有关联时直接打开对应记录，关联字段允许为空。 |

设备 `photo` 使用素材键，例如主路由的 `xiaomi-be3600`、`mac-mini-m4` 和 `thinkpad-t460`。前端根据本地清单关联图片和模型，素材缺失时展示设备类别和待补提示。系统 `os.id` 对应本地图标文件名去掉扩展名。型号和固件各自依据已确认的资料显示。 [素材清单](设备素材清单.md#系统图标)

## 空间与本地模型

空间从同一份总览快照取得设备、位置、接入关系和路径。`room` 未登记时进入位置待确认区，远程节点按网络角色单独布置。沿用 `photo` 的素材键选择模型，具体匹配规则由前端本地维护。模型缺失时按已知设备类别降级，保持身份、系统和访问结果可查看。

浏览器从 `/assets/models/manifest.json` 的 `glbs` 和 `pngs` 字符串数组读取可用素材键。从 `/assets/models/<键>.glb` 加载本地设备模型，类型为 `model/gltf-binary`，从同目录加载 PNG 兼容渲染图。GLB 采用 glTF 2.0，Y 轴向上，模型底面中心为原点，面向正 Z。模型可独立加载，场景中的地面、灯光、标签与路径由网页生成。设备和路径的稳定 ID 决定选中状态，刷新时保持视角。

## 第一阶段联调

同一份示例清单覆盖主路由、mint、Mac mini、台式机、手机、存储与智能设备。至少一台主机包含 12 项服务，最后一项有异常。DNS 场景能从首页追到客户端查询 53 超时和本机 1053 应答两次独立观测。远程场景能从服务详情追到局域网可用、远程返回 502 的两条路径。过期场景应保留上次记录，明确标记当前状态未知。网络图可点选设备反查服务和访问路径。
