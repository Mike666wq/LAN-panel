# LAN 本地面板

在项目根目录使用 Python 3.11 或更高版本。本机入口只用标准库，监听 `127.0.0.1`。页面、静态资源和总览接口共用一个端口。

## 本机启动

```sh
python3 -B -m lan --demo --port 8765
```

打开 [本地面板](http://127.0.0.1:8765/) 或 [总览接口](http://127.0.0.1:8765/api/overview)。如果端口已占用，改用 `--port 0`，按终端打印的地址访问。按 `Ctrl+C` 停止服务。

只有 `--demo` 会启用示例清单。设备、路径、检查结果和时间均为模拟数据。省略 `--demo` 后，终端提示尚未接入真实数据，页面显示「暂无设备记录」，接口返回 `mode=live`、`scenario=null` 和四个空数组。

```sh
python3 -B -m lan --port 0
```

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

总览及错误响应使用 UTF-8 JSON 和 `Cache-Control: no-store`。普通模式传入场景参数、场景未知或参数重复时返回 400。只支持 GET，其他方法返回 405。静态文件来自 `web/`，允许页面、脚本、样式、图片、字体、两份资源清单和 `assets/models/` 下符合命名规则的 GLB。目录、隐藏文件、符号链接和越界路径均拒绝访问。字段说明见 [API 约定](docs/API.md)。

## 容器部署

从对应版本的 Release 获取 `compose.yaml` 并在部署机上运行 `docker compose up -d`。镜像支持 `linux/amd64` 和 `linux/arm64`，默认绑定 `127.0.0.1:8765` 并显示空清单。通过 `/healthz` 检查启动状态，通过 `LAN_DEMO=1` 启用模拟数据。局域网绑定、镜像登录与版本发布见 [部署说明](docs/部署.md)。

## 自动测试

```sh
python3 -B -m unittest discover -s tests -v
```

测试使用回环地址和系统分配的端口。静态文件样本在 `tests/` 下临时创建，退出时清理。测试覆盖四个场景、空清单、稳定标识、路径与服务归属、检查和事件关联、时间、错误响应及静态文件访问边界。
