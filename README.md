# LAN 本地面板（v1.0.0）

在项目根目录使用 Python 3.11 或更高版本。本机入口只用标准库，默认监听 `127.0.0.1`。页面、静态资源、实时事件流和数据接口共用一个端口。

## 版本概要

- **v1.0.0**：在 `v0.5.0` 基础上补齐实时 SSE 推送（`GET /api/events`）、外部局域网/远端终端视角探针上报与只读合并（`POST /api/probes/snapshots`）、采集脚本可选 `--with-lan-probe` / `-WithLanProbe`、在线 SQLite 备份与保留清理 CLI（`python3 -B -m lan.backup_runner`），以及抽屉一键分配房间/区域与外部探测展示。
- **v0.5.0**：新增 30 天 `HttpOnly; SameSite=Strict` 无状态会话 Cookie（`POST/DELETE /api/auth/session`）、设备级作用域采集令牌（`lan_dev_*`，SHA-256 存储与撤销）及 macOS / Windows / Linux 只读采集脚本。
- **v0.4.0**：新增 Mihomo / EasyTier / 活跃探针只读宿主采集与实时诊断指挥中心（Live Command Center）。
- **v0.3.0**：统一 3D 空间与 2D 拓扑联动、设备发现与关系建模、精简视图体验。

## 本机启动

```sh
# 1. 演示模式（只读，四种模拟场景）
python3 -B -m lan --demo --port 8765

# 2. 未配置普通模式（只读空清单，兼容旧行为）
python3 -B -m lan --port 0

# 3. 持久化普通模式（SQLite + 同源受保护管理接口）
export LAN_ADMIN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
python3 -B -m lan --data-dir ./data --port 18765
```

打开打印的回环地址访问。如果端口已占用，改用 `--port 0`。按 `Ctrl+C` 停止服务。

只有 `--demo` 会启用示例清单。设备、路径、检查结果和时间均为模拟数据，且演示模式禁止写入。普通模式未同时配置 `LAN_DATA_DIR`（或 `--data-dir`）与 `LAN_ADMIN_TOKEN` 时，**不会打开或泄露已有数据库，也不清库**：`/api/overview` 返回空清单与只读能力标记，`/api/devices`、详情、`history`、`reports` 及全部写入均返回 `403`；恢复正确配置后原数据完整回读。启用 `LAN_DATA_DIR` 与 `LAN_ADMIN_TOKEN` 后，首次初始化为 SQLite 空清单（无模拟库存），支持手动登记与维护设备、位置、服务、接入关系以及导入结构化只读主机报告。面板本身**不内置 TLS/证书配置**，支持在信任的内网直接通过回环或私有 LAN IP（RFC 1918 / IPv6 ULA）HTTP 访问；若前置于自行终止 TLS 的外部反向代理，请通过 `LAN_ALLOWED_ORIGINS` 显式列出可信外部源（如 `https://lan.example`），服务端不信任任意客户端伪造的 `X-Forwarded-*` 头。

`LAN_ADMIN_TOKEN` 只通过环境变量提供，禁止写入 URL、日志、静态文件、镜像或 Git。浏览器可通过 `POST /api/auth/session` 换取 30 天 `HttpOnly; SameSite=Strict` 会话 Cookie（不写入 `localStorage`），并支持向单台设备签发 `lan_dev_*` 作用域采集令牌用于提交自身报告与外部探测。当前管理员为单一管理令牌（无多用户/只读角色），完整权限模型、内网 HTTP 与外部反代边界、非 root 容器边界、`docker` 组高权限说明、必须另行授权的功能与最小权限矩阵见 [权限与采集](docs/权限与采集.md)。

## 联调与验收

演示模式下从首页切换场景，或在另一个终端运行以下命令。若使用动态端口，请替换命令中的 `8765`。

```sh
curl -i http://127.0.0.1:8765/api/overview
for scenario in dns normal remote stale; do
  curl -fsS "http://127.0.0.1:8765/api/overview?scenario=$scenario" | python3 -B -m json.tool
done
```

| 场景 | 验收内容 |
| --- | --- |
| `dns`（默认） | 搜索 `dnsmasq` 找到 `mint` 的第 12 项服务。台式机查询 `www.example.org A` 时，局域网 53 超时，本机 1053 有应答。两条检查分别关联 `dns-lan` 和 `dns-local`。 |
| `normal` | 所有已监测访问成功。未知设备保留待确认状态，未采集清单仍标记为未采集。 |
| `remote` | `mint` 的容器看板保持运行。局域网返回 HTTP 200，远程代理返回 HTTP 502。两条路径都指向 `dashboard`。 |
| `stale` | 设备和服务当前状态未知，访问结果过期。保留最后确认的系统版本、服务、路径和时间。演示时间距快照生成时间 15 分钟。 |

所有 JSON 响应使用 UTF-8 和 `Cache-Control: no-store`。普通模式传入场景参数、场景未知或参数重复时返回 400。静态文件来自 `web/`，允许页面、脚本、样式、图片、字体、两份资源清单和 `assets/models/` 下符合命名规则的 GLB。目录、隐藏文件、符号链接和越界路径均拒绝访问。完整读写接口、鉴权、冲突与只读主机报告规则见 [API 约定](docs/API.md)。

## 容器部署

从对应版本的 Release 获取 `compose.yaml` 并在部署机上运行 `docker compose up -d`。镜像支持 `linux/amd64` 和 `linux/arm64`，默认绑定 `127.0.0.1:8765` 并保持未配置只读空清单。通过 `/healthz` 检查启动状态，通过 `LAN_DEMO=1` 启用模拟数据，通过 `LAN_DATA_DIR=/data` 与 `LAN_ADMIN_TOKEN` 启用 SQLite 持久化与受保护管理。内网直连 HTTP（如 `mint` 示例 `192.168.31.60:8765`，仅面向信任的 LAN，勿绑定 WAN）、外部反代兼容、备份恢复与版本升级（含从旧版移除 TLS 覆盖与证书挂载）见 [部署说明](docs/部署.md)。

## 自动测试

```sh
python3 -B -m unittest discover -s tests -v
```

测试使用回环地址、系统分配的端口和临时目录，退出时自动清理。测试覆盖四个演示场景、空清单、SQLite 持久化与重启回读、事务回滚、并发冲突、备份恢复、只读主机报告（macOS / Linux / Windows 26100）、鉴权与同源保护、静态文件访问边界，以及第一层动态在线终端发现（授权范围、离线 `ip neigh` 解析、IP 复用冲突隔离、过期/重复/时间异常、关联已有设备保留系统/服务/房间）。

## 文档导航

- [权限与采集](docs/权限与采集.md)：单一管理令牌、内网 HTTP 与外部反代边界、非 root 容器 UID、`systemd` 账号与 `docker` 组高权限边界、故障与时效、必须另行授权的功能、最小权限矩阵与本地验收
- [API 约定](docs/API.md)：接口端点、鉴权、同源保护、冲突与只读主机报告契约
- [设备发现](docs/设备发现.md)：第一层只读邻居快照采集、目录权限与授权流程
- [Linux-SSH](docs/Linux-SSH.md)：第二层 Linux 主机单次只读 SSH 采集（默认禁用）安全边界与接线
- [路由与代理](docs/路由与代理.md)：主路由、旁路由/代理层职责、证据等级与路径复原规则
- [部署说明](docs/部署.md)：容器部署、内网 HTTP 直连、外部反代兼容、备份恢复与版本升级

## 第一层轻量只读发现与每日备份（可选）

宿主可通过 `python3 -m lan.discovery_collector` 生成只读邻居缓存快照（不扫描网段、不需 Docker socket/host networking/root），经 `LAN_DISCOVERY_DIR` 只读挂载或同源 Bearer API 导入。详细协议、授权步骤与 `systemd` timer 示例见 [设备发现](docs/设备发现.md)、[API 约定](docs/API.md) 与 [权限与采集](docs/权限与采集.md)。

实时观测与采集扩展：
- **SSE 实时推送**：`GET /api/events`（需管理员会话 Cookie 或 Bearer 令牌），当 SQLite 清单、发现快照、网关/探针快照或外部探测文件变更时即时推送 `event: refresh`，每约 15 秒发送 `: keepalive`。
- **外部终端视角探测**：管理员或对应 `lan_dev_*` 设备令牌可 `POST /api/probes/snapshots` 上报 `lan` / `remote` 视角探测结果（最多 32 项，严格校验与设备作用域绑定，原子写入 `<data_dir>/external-probes.json`）。`scripts/report-macos.sh --with-lan-probe` 与 `scripts/report-windows.ps1 -WithLanProbe` 可顺带探测 DNS `:53` 与面板 `/healthz`。
- **在线 SQLite 备份与保留清理**：`python3 -B -m lan.backup_runner --data-dir /opt/lan-panel/data --backup-dir /opt/lan-panel/backups/daily --keep 14`（生成 `0600` 备份、执行 `PRAGMA integrity_check` 并清理旧文件）。
