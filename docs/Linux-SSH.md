# Linux 主机只读 SSH 采集模块设计与对接契约

本文档定义第二层“点击已知 Linux 设备 → 单次只读 SSH 采集系统与服务 → 写入面板报告系统”的采集模块设计、安全边界、依赖版本与当前已落盘的接线契约。

> **权限与传输前提**：SSH 凭据与单次采集的完整角色权限矩阵、必须另行授权项与非 root 容器边界见 [权限与采集.md](权限与采集.md)。`LAN_SSH_ENABLED=0`（默认）时，`PUT /ssh-binding` 与 `POST /collect/linux-ssh` 返回 `403 ssh_collect_disabled`，而 `GET /ssh-binding` 与 `DELETE /ssh-binding` 仍可供持管理令牌的管理员审计与撤销旧绑定（`DELETE` 不检查传输协议，但仍执行 Bearer 鉴权与同源校验）。
>
> **默认 `includeContainers` 差异（注意）**：API 服务层（`lan/ssh_service.py` `SSHServiceConfig.include_containers_default`）与前端（`web/js/linux-ssh.js`）均默认 `includeContainers=false`（不要求 Docker）；而底层 Python 库 `lan/ssh_policy.py`（`SSHCollectRequest` / `parse_collect_request`）直接调用时默认 `include_containers=True`。
>
> **当前状态（镜像与面板已验，SSH 真机采集未验）**：第二层后端模块（`lan/linux_ssh.py`、`lan/ssh_policy.py`、`lan/ssh_parser.py`、`lan/ssh_transport.py`、`lan/ssh_binding.py`、`lan/ssh_service.py`）、共享入口（`lan/api.py`、`lan/asgi.py`、`lan/auth.py`、`lan/schema.py`、`lan/server.py`、`lan/store.py`）、依赖锁定（`requirements.in` / `requirements.lock`）以及前端组件（`web/js/linux-ssh.js`、`web/linux-ssh.css` 接入 `web/index.html`、`web/js/api.js`、`web/js/app.js`、`web/js/detail.js`）均已落盘，默认保持关闭（`LAN_SSH_ENABLED=0`）。`v0.2.4` 已按用户要求移除内置 `compose.ssh-tls.yaml`、证书挂载及证书健康检查，支持在回环/严格私有 LAN IP（含 Docker bridge 真实对端）直连 HTTP 使用，同时保留外部反向代理终止 TLS 的兼容能力。**历史已验证**：`v0.2.2` 已通过 GitHub Actions `53252663734` 完成 `linux/amd64` 与 `linux/arm64` 双架构镜像构建，并在发布后按摘要回拉完成 smoke 验收；`v0.2.1` 已在 `mint`（`linux/amd64`）完成生产面板验收；早期版本在 VMPal Docker（`linux/arm64`）已完成真实 `uvicorn lan.asgi:app` + 同进程回环 `AsyncSSH` 闭环验证。**未验证**：真实 Linux 主机（含 `mint`）上的真实 OpenSSH `sshd` SSH 主机采集。

## 一、模块职责划分

| 文件 | 依赖 | 职责 |
| --- | --- | --- |
| `lan/ssh_policy.py` | 仅标准库 | `SSHCollectError`、IP 字面量与私有网段白名单（`TargetPolicy`）、`bound_addresses` 绑定校验、用户名/端口/指纹校验、互斥内存鉴权对象 `SSHAuth`、并发限流 `ConcurrencyLimiter`、超时与字节上限 `CollectLimits`、ANSI/敏感文本脱敏、`parse_collect_request` |
| `lan/ssh_parser.py` | 仅标准库 + `lan.reports`/`lan.schema` | 零插值固定只读 POSIX 命令模板、严格单调分段解析、`os-release`/`uname`/`systemd`/OpenRC/SysVinit/`ss`/Docker 解析、稳定全局唯一服务 ID、报告构造并用 `parse_host_report` 校验 |
| `lan/ssh_transport.py` | 懒加载可选 `asyncssh` | 预建 IP 字面量 TCP socket、认证前强制主机公钥 SHA-256 指纹核对、禁用所有外部 SSH 配置/agent/转发/回退、内存私钥导入、有界 stdout/stderr 流式读取与墙钟超时、脱敏错误映射 |
| `lan/linux_ssh.py` | 汇总上述模块 | 对外最小调用入口：`collect_linux_host`（同步）、`collect_linux_host_async`（异步）、`parse_probe_result`、`LinuxSSHCollectResult`、`get_dependency_status` |

无 `asyncssh` 的纯标准库环境可直接 `import lan.linux_ssh` 执行策略校验、输出解析与 mock 测试；仅在实际调用默认传输层 `AsyncSSHReadOnlyTransport` 时才懒加载 `asyncssh`，缺失时返回 `SSHCollectError(code="dependency_missing", http_status=503)`。

## 二、安全边界与设计约束

### 1. 目标限制与防 SSRF / 防任意跳转
- **必须绑定已选设备**：请求必须包含合法 `deviceId`（匹配 `lan.schema.ID_PATTERN`）与明确的 IP 字面量 `host`。
- **禁止域名解析**：仅接受 IPv4/IPv6 字面量（拒绝域名、`localhost`、接口区域索引 `%eth0`、前后空白），直接通过 `socket.socket` 按字面量建连，彻底避免 DNS 重绑定、可变外域及额外 DNS 网络访问。
- **默认私有单播白名单**：`DEFAULT_ALLOWED_CIDRS` 仅允许 `10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`fc00::/7`（不依赖随 Python 版本变化的 `ip.is_private`）。
- **永久拒绝网段**（即使调用方覆盖 `allowed_cidrs` 也不放行）：`0.0.0.0/8`、`100.100.100.200/32`（阿里云元数据）、`169.254.0.0/16`（链路本地及 AWS/GCP/Azure 元数据）、`224.0.0.0/4`（组播）、`240.0.0.0/4`（保留与广播）及显式 `255.255.255.255`、`::/128`、`fe80::/10`、`ff00::/8`；IPv4-mapped IPv6（如 `::ffff:127.0.0.1`、`::ffff:8.8.8.8`）会先解包再校验底层 IPv4。
- **回环保护**：默认禁止 `127.0.0.0/8` 与 `::1`；`TargetPolicy(allow_loopback=True)` 仅作为内部/单元测试构造参数存在，**`parse_collect_request` 禁止外部请求传入 `allow_loopback`**。
- **设备地址绑定**：调用方传入数据库中的 `bound_addresses=device["addresses"]` 时，`host` 必须出现在该设备已登记地址内，否则返回 `403 target_not_bound`。

### 2. 主机身份核验（杜绝静默信任）
- **强制固定指纹**：`expectedFingerprint` 必填且必须为标准 OpenSSH SHA-256 格式（`^SHA256:[A-Za-z0-9+/]{43}$`）。拒绝空值、通配符 `*` 和弱指纹 `MD5:...`。
- **可选密钥算法锁定**：支持 `expectedHostKeyType`（白名单：`ssh-ed25519`、`ecdsa-sha2-nistp256/384/521`、`rsa-sha2-256`、`rsa-sha2-512`、`ssh-rsa`），防算法降级。
- **认证前硬中断**：在 `SSHClient.validate_host_public_key` 中使用 `hmac.compare_digest` 比对指纹；未知、不匹配或密钥轮换时立即终止握手，**服务端收到 0 次认证尝试**，返回 `409 host_key_mismatch`（可选携带 `details.observedFingerprint` 与 `details.observedHostKeyType` 仅供管理员**通过独立渠道核对后**在面板显式登记，绝不自动信任）。

### 3. 禁止隐式凭据、配置与转发
`AsyncSSHReadOnlyTransport` 显式关闭所有可能泄漏或越权的选项：
- `config=()`、`known_hosts=()`、`canonical=False`（不读写 `~/.ssh/config` 或 `known_hosts`）
- `agent_path=None`、`agent_identities=()`、`agent_forwarding=False`
- `x11_forwarding=False`、`tunnel=None`、`proxy_command=None`、`pkcs11_provider=None`、`pkcs11_pin=None`
- `x509_trusted_certs=()`、`x509_trusted_cert_paths=()`、`client_certs=[]`、`client_host_keys=[]`、`client_host_certs=[]`
- `gss_auth=False`、`gss_kex=False`、`gss_delegate_creds=False`、`host_based_auth=False`、`kbdint_auth=False`、`disable_trivial_auth=True`
- `request_pty=False`、`env=None`、`send_env=()`、`keepalive_interval=0`（`keepalive_count_max=1`）
- **密码模式关键防坑**：AsyncSSH 在 `client_keys=[]` 或 `client_keys=()` 时仍会自动加载本机默认密钥，实测必须显式传入 `client_keys=None` 才会彻底禁用默认密钥发现；本模块已在密码模式下固定传入 `client_keys=None` 并配合 `public_key_auth=False`、`preferred_auth=["password"]`。
- **密钥模式**：`password_auth=False`、`preferred_auth=["publickey"]`、`client_keys=[parsed_key]`、`password=None`，绝不回退到密码或其他密钥。

### 4. 单次内存鉴权材料
- `SSHAuth` 严格限制 `method` 为 `"password"` 或 `"private_key"` 二选一，互斥字段同传直接 `422`。
- 私钥仅接受内存 PEM/OpenSSH 文本块（拒绝本机文件路径如 `/home/user/.ssh/id_ed25519`），支持 Ed25519、RSA、ECDSA 及带临时口令的加密 OpenSSH 私钥。
- 解密私钥时使用 `bytearray` 并在 `finally` 中原地清零；私钥解析在 `run_in_executor` 中执行，避免 bcrypt-pbkdf 计算阻塞事件循环。
- `SSHAuth` 与 `SSHCollectRequest` 自定义 `__repr__`/`__str__`，永不输出凭据；`collect_linux_host_async` 在 `finally` 中调用 `request.clear_secrets()` 清除引用。
- **已知限制**：CPython 中 `str` 不可原地覆写，只能尽快解除引用等待回收；本模块保证不将密码、私钥或口令写入数据库、文件、URL、日志、异常或返回值。

### 5. 固定只读命令与输出解析安全
- 仅允许执行两个纯常量零插值 POSIX 命令：`READ_ONLY_LINUX_PROBE_COMMAND` 与 `READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND`。
- 不含 `sudo`、`su`、文件写入、软件安装、后台驻留、`/etc/shadow`、`/proc/*/environ`、`systemctl show-environment` 或外部网络访问。
- 协议段（`META` → `UNAME` → `OS_RELEASE` → `SYSTEMD` → `FALLBACK` → `LISTENERS` → `CONTAINERS`）按**严格单调顺序**解析，防止恶意单位描述伪造前序段标记覆盖 `OS_RELEASE` 或 `UNAME`。
- 所有解析文本经过 ANSI/控制字符剥离与常见敏感模式脱敏（PEM 私钥块、URL 内嵌凭据、`Bearer` 令牌、`PASSWORD=`/`SECRET=`/`TOKEN=`/`API_KEY=` 等）。
- 仅采纳 `uname -s` 为 `Linux` 的主机；其他 OS 返回 `422 unsupported_os`（符合“其他 OS 只需第一层在线观测”）。

### 6. 超时、输出上限与并发边界
默认值（`CollectLimits`）：
- `connect_timeout=5.0s`、`auth_timeout=5.0s`、`command_timeout=10.0s`、`total_timeout=15.0s`（覆盖建连、握手、认证、执行与读取的墙钟硬上限）
- `max_stdout_bytes=262144`（256 KiB，与 `MAX_BODY_BYTES` 对齐）、`max_stderr_bytes=16384`（16 KiB）；超限立即中止并返回 `502 output_limit_exceeded`，绝不静默截断后冒充完整报告
- `max_services=200`（与 `lan/schema.py` 一致）
- `ConcurrencyLimiter`：全局上限 `4`、单设备上限 `1`；超限立即返回 `429 concurrency_limited`

### 7. 稳定 ID、服务归属与“不误标为 0 项”
- **稳定服务 ID**：`stable_service_id(device_id, scope, identifier)` 生成 `svc-{sys|rc|init|ctr}-{sha256[:16]}`，满足 `ID_PATTERN`，跨重试稳定、跨设备全局唯一、同名 systemd 与容器服务 ID 分离。
- **容器与系统分离**：系统服务 `environment="宿主"`、`type="系统服务"`；Docker 容器 `environment="容器"`、`type="容器服务"`。
- **systemd 与 Docker 状态映射**：不按服务/容器名称猜测状态。
  - **systemd**：`active/sub=failed` → `failed`（运行失败）；`active=inactive`（如 `inactive/dead`）或 `load=masked` → `idle`（正常空闲/停用，不计故障）；`active/exited` → `completed`；`active/waiting|listening` → `registered`；`active/running` → `running`；其余过渡态为 `unknown`。
  - **Docker 容器**：`running` → `running`；`State=exited` 且 `Status` 行首明确匹配 `Exited (0)`（去 ANSI/控制字符后接空白或行尾）→ `completed`；`Exited (N)`（`N>=1`）与 Docker `dead`（运行/移除失败语义，区别于 systemd `inactive/dead`）→ `failed`；`exited` 退出码缺失/前导零/畸形 → `stopped`（无明确失败或成功证据）；`created` → `registered`；`paused`/`restarting`/未知状态 → `unknown`。
  - **旧库与人工期望**：旧库已落盘且无 `expectedState`/非置顶/无失败探测的报告类 `stopped` 记为“停止（待核实）”，既不计故障也不推断正常；手工登记服务、`pinned=true` 或显式 `expectedState="running"` 停用/未运行时仍报异常；报告更新省略 `expectedState` 时保留既有人工期望。（限制：`docker ps -a` 无法仅凭退出码 `0` 区分“一次性任务正常结束”与“人工 `docker stop` 返回 `0`”的常驻容器。）
- **Docker 无权限降级**：绝不要求 sudo 或 Docker socket 作为前提。无 Docker 标记 `not_installed`；无权限标记 `permission_denied`、不创建假服务、不伪造容器列表。
- **无 systemd 降级**：支持 OpenRC（`rc-status`）与 SysVinit（`service --status-all`）只读降级并标记 `systemServicesStatus="partial"`；无任何可用管理器时标记 `unavailable`。
- **绝不把失败/部分结果标为已采集 0 项**：
  - `services_complete=True`（systemd 成功且未截断，容器为 `complete`/`not_installed`/`skipped`）→ 写入 `servicesCollected=True` + `services=[...]`（此时允许真实空清单 `[]`）。
  - 部分采集且非空 → **省略 `servicesCollected`**，触发 `store.import_report` 的 `source_merge`（只增改，绝不删除任何现有服务）。
  - 无法获取且无服务 → 写入 `servicesCollected=False` 并**省略 `services`**，绝不发射 `servicesCollected=True, services=[]`。
- **省略 `addresses`**：报告中刻意不包含 `addresses` 字段，避免 `store.import_report` 用 SSH 目标 IP 覆盖设备原有的多网卡/Overlay 地址列表。
- **服务入口（endpoint）**：仅在 `ss -lntupH` 明确返回匹配进程名或 `docker ps` 返回端口映射时填入，绝不猜测端口。

## 三、依赖选型与已锁版本

本模块选择 **`asyncssh`** 而非 `paramiko`，原因：依赖树更小、原生支持现代 OpenSSH 密钥与加密格式、异步 API 与项目 `lan/asgi.py`（FastAPI/Uvicorn）一致、且提供清晰的 `validate_host_public_key` 与 `SSHClientConnectionOptions` 隔离选项。

已写入 `requirements.in` / `requirements.lock` 并在 VMPal `python:3.12-slim-bookworm`（`linux/arm64`）通过 `--only-binary=:all: --require-hashes` 安装与 `pip check` 核验的核心依赖版本：

| 包名 | 已锁版本 | 说明 |
| --- | --- | --- |
| `asyncssh` | `2.26.0` | 核心 SSH 客户端库（已写入 `requirements.in`） |
| `cryptography` | `51.0.1` | 必需依赖（密码学原语） |
| `bcrypt` | `5.1.0` | 解析 OpenSSH 加密私钥（bcrypt-pbkdf）所需（已写入 `requirements.in`） |
| `cffi` | `2.1.1` | `cryptography` 间接依赖 |
| `pycparser` | `3.13` | `cffi` 间接依赖 |
| `typing_extensions` | `4.16.0` | 已在 `requirements.lock` 中锁定 |

> **跨架构说明**：`linux/amd64` 与 `linux/arm64` 的 Python 3.12 二进制 wheel 哈希已通过 `pip download` 核验；`v0.2.2` 已通过 GitHub Actions `53252663734` 完成双架构镜像构建及发布后按摘要回拉 smoke 验收。

## 四、最小调用示例

```python
from lan.linux_ssh import collect_linux_host, parse_collect_request

# 1. 从上层读取已选设备的绑定地址与当前 revision（禁止从 URL 查询参数接收凭据）
device = store.get_device_detail(device_id)["device"]

# 2. 校验请求（仅允许绑定到该设备的私有 IP；指纹必须来自管理员独立核对登记）
req = parse_collect_request(
    {
        "deviceId": device["id"],
        "host": "192.168.10.20",
        "port": 22,
        "username": "readonly_user",
        "expectedFingerprint": "SHA256:...",  # 来自已核实登记值
        "auth": {"method": "password", "password": "..."},  # 仅本次内存，勿落盘
        "revision": device["revision"],
        "source": "linux-ssh",
    },
    bound_addresses=device["addresses"],
)

# 3. 执行单次只读采集（异步入口使用 await collect_linux_host_async(...)）
result = collect_linux_host(req, bound_addresses=device["addresses"])

# 4. 交给现有报告系统持久化（自动执行去重、乐观锁、来源隔离与历史记录）
outcome = store.import_report(device["id"], result.report_payload)
```

## 五、错误码与建议 HTTP 状态码

| `code` | 建议 HTTP | 含义 |
| --- | --- | --- |
| `invalid_request` / `unknown_field` / `forbidden_field` / `invalid_limits` | `422` | 参数非法、未知字段、含禁止字段（命令/代理/agent/loopback 等） |
| `hostname_not_allowed` / `invalid_target` | `422` | 非 IP 字面量或试图触发域名解析 |
| `fingerprint_required` / `invalid_fingerprint` | `422` | 缺少预期指纹或非 canonical SHA-256 格式 |
| `target_not_allowed` / `target_not_bound` | `403` | 非授权私有网段、禁连地址或未绑定到所选设备 |
| `unsupported_os` | `422` | 目标系统非 Linux（无需第二层 SSH 采集） |
| `invalid_credential` | `422` / `401` | 鉴权材料互斥冲突/格式非法（422），或加密私钥口令错误/缺失（401） |
| `auth_failed` | `401` | SSH 认证被拒绝（未尝试其他凭据） |
| `host_key_mismatch` / `host_key_type_mismatch` / `host_key_unknown` | `409` | 主机指纹/密钥类型不匹配，已在认证前中断 |
| `concurrency_limited` | `429` | 超过单设备或全局并发上限 |
| `timeout` | `504` | 建连/握手/认证/执行超过时限 |
| `connect_failed` / `protocol_error` / `output_limit_exceeded` / `malformed_output` / `unexpected_error` | `502` | 连接失败、会话被拒、协议错误、输出超限或异常输出 |
| `dependency_missing` | `503` | 未安装可选依赖 `asyncssh` / `cryptography` |

## 六、已落盘的系统对接契约

当前后端与前端已完成接线（对外端点与部署配置以 [API.md](API.md) 和 [部署.md](部署.md) 为准）：

1. **已接入 API 端点**：
   - `GET /api/devices/{id}/ssh-binding`、`PUT /api/devices/{id}/ssh-binding`、`DELETE /api/devices/{id}/ssh-binding`、`POST /api/devices/{id}/collect/linux-ssh`：复用 `lan/auth.py` 现有 Bearer 鉴权、`verify_same_origin`、`verify_json_content_type`、`check_no_query_credentials`（拦截 `password`/`passphrase`/`private_key`/`privatekey` 等查询参数）与 `MAX_BODY_BYTES`。
   - `lan/asgi.py` 通过 `await asyncio.to_thread(dispatcher.handle, ...)` 调度请求，避免在 Uvicorn 事件循环线程上调用同步包装触发 `invalid_context`。
   - **禁止**在 URL 查询参数、响应体、SQLite、审计历史、报告摘要或服务日志中保存密码、私钥或口令。
2. **指纹登记存储**：
   - 在现有 `lan.db` 中通过 `ssh_bindings` 表保存非敏感 SSH 绑定元数据（首次写入时懒创建，不递增 `SCHEMA_VERSION=3`；`device_id` 外键 `ON DELETE CASCADE`；`verified_by` 因单一管理令牌固定写入 `"admin"`），由管理员通过独立渠道核对指纹后显式提交 `PUT /api/devices/{id}/ssh-binding` 登记。
   - **首次连接或指纹变更**时仅返回 `409` 及待核对的 `observedFingerprint`，并把绑定置为 `needs_reconfirm`，**绝不自动写回或信任新指纹**。
   - 调用 `POST /api/devices/{id}/collect/linux-ssh` 时，客户端传入 `source` 返回 `403 source_override_forbidden`；覆盖 `deviceId`/`host`/`port`/`username` 返回 `403 binding_override_forbidden`；覆盖 `expectedFingerprint`/`expectedHostKeyType` 返回 `409 binding_override_forbidden`。
3. **报告持久化与字段对齐**：
   - 采集结果通过 `build_split_linux_host_reports` 拆分为 `linux-ssh-host` 与 `linux-ssh-docker` 两个独立 `source`，直接兼容 `lan/reports.py` 的 `parse_host_report` 与 `store.import_report`：
     - `provenance`: 固定 `"collected"`
     - `source`: 宿主服务 `"linux-ssh-host"`、容器服务 `"linux-ssh-docker"`（独立同步，不互相误删）
     - `reportedAt`: 采集端带时区 UTC ISO 8601 字符串（主机时钟偏差 >300s 时记入 `warnings`）
     - `report.platform`: `"linux"`
     - `report.hostname`: 来自 `uname -n`
     - `report.os`: `ID`、`VERSION_ID`、`PRETTY_NAME`、`ID_LIKE`、`BUILD_ID`、`kernel`、`cpuArch`、`arch`（`lan/reports.py` 按白名单映射 `os.id` 并设为 `confidence="confirmed"`）
     - `report.addresses`: **刻意省略**，避免覆盖已有设备多地址
     - `report.servicesCollected` / `report.services`: 遵循第二节第 7 条规则
4. **乐观锁与并发保护**：
   - 网络等待期间不持有 SQLite 写锁；采集前后复核 `bindingTuple`、`addresses`、`osIdentity`（变更则 `409` 丢弃）；仅第一层 `seen_at`/`state` 推进 `devices.revision` 时安全采用最新 `revision`。
   - 系统服务不可用（`unavailable`）时省略 `servicesCollected` 与 `services`，避免重置既有 `services_collected`。
5. **响应返回契约**：
   - 返回 `{ "collection": result.to_summary(), "serviceDetails": result.service_details, "import": outcome, "dockerImport": docker_outcome }`（均不含任何凭据、原始命令行或原始环境变量）。
6. **日志安全**：
   - `lan.linux_ssh` 仅输出 `device_id`、`host`、`port`、`auth`、`manager`、`sys_status`、`ctr_status`、`services`、`complete`、`code`、`elapsed_ms`。建议部署层同样关闭 `asyncssh` 的 `DEBUG` 日志，防止第三方库打印调试细节。

## 七、已验证范围与未验证范围

- **已验证**（合成数据 + mock 传输 + 隔离临时 SQLite + 隔离回环 `asyncssh.create_server` 一次性测试 SSH 服务，临时凭据全部内存生成且未落盘）：
  - 目标白名单、禁连网段、DNS 禁止、IPv4-mapped IPv6 解包、设备地址绑定防跳转
  - 禁用字段、互斥凭据、文件路径拒绝、指纹缺失/弱指纹/通配符拒绝、并发限流、日志与异常脱敏
  - `os-release`/`uname`/systemd/OpenRC/无管理器/Docker 无权限/真实空清单/输出截断/伪造段标记/非 Linux 拒绝/主机时钟偏差
  - 与真实 `lan/store.py` `InventoryStore` 对接：多地址保留、手工服务保留、重复报告去重、部分报告不误删、完整空报告仅清理同来源、乐观锁冲突、SQLite 文件零凭据残留
  - 真实回环 SSH 协议验证：已知指纹密码认证、Ed25519 公钥、带口令加密 OpenSSH Ed25519/RSA 私钥、错误/缺失口令、未知与轮换指纹（认证尝试为 0）、密钥类型不匹配、错误密码/错误私钥（各 1 次无回退）、超时、stdout/stderr 超限、异常输出、默认策略拦截回环、无 PTY 且仅执行固定只读命令
  - 无 `asyncssh` 的纯标准库环境导入与现有仓库测试无回归
  - `v0.2.2`（GitHub Actions `53252663734`）已完成 `linux/amd64` 与 `linux/arm64` 双架构镜像构建与发布后按摘要回拉 smoke 验收；`v0.2.1` 已在 `mint`（`linux/amd64`）完成生产 HTTPS 面板验收
- **未验证（留待真机授权测试）**：
  - 真实 Linux 物理机/虚拟机（含 `mint` 及 Debian/Ubuntu/Alpine/Proxmox/OpenWrt 等）上的实际 `systemctl`、`rc-status`、`service`、`ss`、`docker ps` 输出差异与权限表现
  - 真实 OpenSSH `sshd`（非 AsyncSSH server）与本模块的端到端互操作测试（含 `sshd_config` 默认算法协商）

## 八、前端表单组件与接线说明

以下两个前端文件已落盘并接入 `web/index.html`、`web/js/api.js`、`web/js/app.js` 与 `web/js/detail.js`：

- `web/js/linux-ssh.js`：无全局副作用、无直接网络请求（无 `fetch` / `XMLHttpRequest` / `WebSocket` / `sendBeacon`）、无存储与日志（无 `localStorage` / `sessionStorage` / `Cookie` / `IndexedDB` / `console.*` / `innerHTML` / `history.*`）的纯 ES module。
- `web/linux-ssh.css`：复用 `web/styles.css` 主题变量（同时兼容亮色与 `:root[data-theme="dark"]`）的独立样式表（`.lssh-*` 命名空间）。

### 1. 与既有挂载点对齐（只读核查结果）

`web/js/detail.js` 已预留正式第二层挂载槽位：
- DOM 槽位：`div.layer2-ssh-slot[data-device-id][data-layer2-slot="linux-ssh"]`
- 挂载数组：`window.LAN_LAYER2_HOOKS`（每项调用 `addon.render({ container, device, canWrite, isLive, apiBase })`）
- 事件通知：`lan:device-detail-rendered`（`CustomEvent`）

`web/js/linux-ssh.js` 提供 `createLayer2Hook(...)` 与底层 `createLinuxSshController(...)`，**导入时不自动注册全局对象**，由宿主在正式接入时显式挂载。

### 2. 安全约束与表单行为

- **传输保护**：`isTrustedTransport(location)` 允许 `https:`（如外部反代）、本机回环 `http:`（`127.0.0.1`、`localhost`、`[::1]`）以及严格私有 LAN IP `http:`（RFC 1918 / IPv6 ULA，如 `http://192.168.31.60:8765`）；公网 IP、非私有域名、`169.254.0.0/16`、`100.64.0.0/10`、`fe80::/10` 等非受信 HTTP 页面均直接阻止。详见 [权限与采集.md](权限与采集.md)。
- **按 OS 分流**：
  - 已知非 Linux（`macos`、`windows-10`、`windows-11`、`android`、`ios` 或 `os.name` 明确标识 Windows/macOS/Android/iOS/FreeBSD 等）：**不渲染任何采集表单或按钮**，仅提示第一层在线观测即可。
  - 未知/待确认系统：锁定表单，必须勾选“我已核实此设备为 Linux 主机”后解锁。
  - 已知 Linux：直接解锁绑定与单次采集表单（演示模式或 `canWrite=false` 时仍只显示只读说明）。
- **无任意主机输入、无命令输入**：地址为只读 `<select>`，仅列出当前设备 `device.addresses` 中通过私有单播校验（RFC 1918 / IPv6 ULA）的 IP；不含任何自定义命令、脚本、代理、隧道、agent 或路径字段。
- **主机指纹核对与登记**：强制填写 canonical `SHA256:<43位无填充Base64>` 并勾选“已通过独立渠道核对”；修改指纹输入框会**自动重置核对勾选状态**；远端返回 `host_key_mismatch` / `host_key_type_mismatch` / `host_key_unknown` 时仅将 `observedFingerprint` 作为**未信任候选**展示，必须人工勾选独立确认后才允许填入指纹框（绝不自动登记或自动信任）。
- **凭据互斥与零残留**：
  - 密码与私钥严格二选一；私钥支持粘贴（带 `lssh-key-mask` 遮蔽与 `autocomplete="off"`）或本地文件读取（校验 `<= 32768` 字节与 PEM/OpenSSH 头尾，读完立即清零 `fileInput.value = ""`，**绝不回显私钥内容**），加密私钥支持独立临时口令输入。
  - 无 `action` 属性表单阻止意外 GET 提交到 URL。
  - 在以下所有时机立即清空闭包凭据变量、DOM 输入值（含重绘前即将卸载的节点）及待发对象引用：提交前/完成/失败/取消、点击“清空凭据”、切换密码↔私钥、切换绑定地址、取消 Linux 核实、`401` 鉴权失效、`pagehide` / `beforeunload`、`destroy()`。
- **防重复点击与防跨设备串台**：`busyAction` 阻止重复提交；每次异步操作携带递增 `requestSeq`、`deviceId` 与 `AbortController`，切换设备或销毁后延迟返回的结果会被静默丢弃。
- **状态机与授权异常区分**：
  - 覆盖状态：`success`（完整成功）、`partial`（部分采集 / Docker 无权限）、`uncollected`（无管理器或不可用，未误标为 0 项）、`conflict`（报告冲突保留旧数据）、`duplicate`（重复跳过）、`host_key_changed`、`auth_failed`（SSH 登录/口令失败，可重试）、`auth_required`（面板 Bearer `401`，触发 `onAuthRequired` 交由 `app.js` 既有令牌弹窗处理，**不会**与目标 SSH `401` 混淆）、`rejected`（403 / 非 Linux / 策略拒绝）、`retry_needed`（409 版本冲突 / 429 并发限流）、`connection_failed`（504/502）、`aborted`。

### 3. 已落盘的最小接线说明

1. 在 `web/index.html` `<head>` 引入 `<link rel="stylesheet" href="linux-ssh.css" />`。
2. 在 `web/js/api.js` 新增两个同源相对路径方法（沿用现有内存 Bearer 令牌与 `credentials: "same-origin"`）：
   - `saveDeviceSshBinding(deviceId, payload, { signal })` → `PUT /api/devices/${encodeURIComponent(deviceId)}/ssh-binding`（仅传非敏感 `{ revision, host, port, username, expectedFingerprint, expectedHostKeyType? }`）
   - `collectDeviceLinuxSsh(deviceId, payload, { signal })` → `POST /api/devices/${encodeURIComponent(deviceId)}/collect/linux-ssh`（含本次内存 `auth`，调用方不得缓存或打印）
3. 在 `web/js/app.js` 显式注册钩子并复用既有 401 与详情刷新逻辑：

```js
import { createLayer2Hook } from "./linux-ssh.js";
import { saveDeviceSshBinding, collectDeviceLinuxSsh } from "./api.js";

const linuxSshHook = createLayer2Hook({
  onSaveBinding: (deviceId, payload, { signal }) =>
    saveDeviceSshBinding(deviceId, payload, { signal }),
  onCollect: (deviceId, payload, { signal }) =>
    collectDeviceLinuxSsh(deviceId, payload, { signal }),
  onAuthRequired: ({ message }) => {
    openAuthDrawer({ message: message || "管理令牌已失效，请重新验证。" });
  },
  onResult: (deviceId) => {
    // 刷新该设备详情与总览（不缓存 SSH 凭据）
    refreshDeviceDetail(deviceId);
  },
});

window.LAN_LAYER2_HOOKS = [linuxSshHook];
// 在关闭/切换抽屉时调用 linuxSshHook.destroy() 以立刻中断请求并清空内存凭据
```

4. 后端路由对齐：确认 `PUT /api/devices/{id}/ssh-binding` 严格拒绝任何含 `password`/`privateKey`/`passphrase` 字段的请求体；`POST /api/devices/{id}/collect/linux-ssh` 返回 `{ collection: result.to_summary(), serviceDetails, import: outcome }`，且在 401 时用 `code="unauthorized"` 区分面板令牌失效与 `code="auth_failed"` / `"invalid_credential"` 的 SSH 认证失败。

### 4. 前端模块验证成效与未验证项

- **已验证**（`node v26.13.1`，临时隔离目录 `.tmp-ssh-ui-test` 运行后已清理，未影响 8765 与其他会话）：
  - `node --check web/js/linux-ssh.js` 通过。
  - `node --test .tmp-ssh-ui-test/test_linux_ssh_ui.mjs` → **8/8 通过**：静态源码禁用模式检查（无网络/存储/日志/`innerHTML`/`eval`/`history`）、HTTPS 与回环传输限制、OS 分流隐藏与门控、IP 与绑定地址过滤、非敏感绑定与互斥鉴权载荷构建、全状态分类与错误脱敏、非 Linux/非受信 HTTP/演示模式隐藏控件、未知 OS 解锁、改指纹自动重置确认框、本地私钥文件载入不回显且清零 `file.value`、重复点击拦截、销毁后异步返回防串台、指纹变更待确认流、面板 `401` 触发 `onAuthRequired` 并清零密钥与卸载监听。
## 九、后端绑定存储与业务服务模块

以下后端模块及依赖锁定均已落盘并接入共享入口（`lan/api.py`、`lan/asgi.py`、`lan/auth.py`、`lan/schema.py`、`lan/server.py`、`lan/store.py`、`docs/API.md`、`docs/部署.md`、`compose.yaml`；`v0.2.4` 已移除旧 `compose.ssh-tls.yaml`）：

- `lan/ssh_binding.py`：在现有 `lan.db` 中幂等创建 `ssh_bindings` 表（`device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE`，**无独立第二数据库**，删除设备自动级联清理）。仅存非敏感元数据（`binding_version`、`host`、`port`、`username`、`expected_fingerprint`、`expected_host_key_type`、`linux_verified`、`status`、`verified_at`、`last_collect_*`），拒收任何密码/私钥/口令/命令/来源字段。
- `lan/ssh_service.py`：`SSHServiceConfig`（默认 `enabled=False`，需显式 `LAN_SSH_ENABLED=1`；可选 `LAN_SSH_ALLOWED_CIDRS`；默认 `include_containers_default=False` 不要求 Docker）、`SSHServiceManager`、`match_ssh_route`、`dispatch_ssh_route`、`verify_ssh_secure_transport`（允许 `https:`、真实回环或严格私有 LAN / Docker bridge 对端 + 回环/私有 LAN IP `Host`，或 `trusted_proxy_https=True` 且**严格限制真实 TCP 回环对端** + `LAN_ALLOWED_ORIGINS` 中的 `https://` 源；拒信客户端伪造 `X-Forwarded-*`/`Forwarded`）。
- `lan/ssh_parser.py`：新增 `build_split_linux_host_reports`，将宿主系统服务（`linux-ssh-host`）与 Docker 容器服务（`linux-ssh-docker`）彻底拆分：
  - 系统服务不可用（`unavailable`）时**同时省略 `servicesCollected` 与 `services`**，仅更新 OS 证据，不把错误当空清单、不重置既有 `services_collected`。
  - Docker 无权限/未安装/不可用时**不生成容器报告**，保留之前已采集容器列表与历史。
  - 手工与其他来源服务始终隔离不受影响。
- `tests/test_ssh_service.py`：覆盖默认禁用、传输安全、URL 凭据拦截、单库级联删除、IP 复用拒绝、客户端覆盖拒绝、网络等待不持锁 + 第一层 `seen_at`/`state` 并发推进不误报 `409`、宿主/容器分离、主机指纹异动置为 `needs_reconfirm`、SSH `401`（`auth_failed`）与缺依赖 `503`、并发 OS 变更安全中断 `409`、跨设备并发与同设备 `429`、以及回环真实 SSH 服务端到端集成。
- `web/js/linux-ssh.js`：同步将 `includeContainers` 默认改为 `false`（默认不要求 Docker），并在 `buildSshBindingPayload` 中透传 `fingerprintVerified`、`linuxVerified` 与可选 `bindingVersion`。

### 1. 第一层定时更新与 SSH 乐观锁对齐

核查 `lan/discovery_store.py` 确认：第一层定时同步更新设备 `seen_at`/`state` 时会递增 `devices.revision`。为避免 SSH 采集期间被定时发现打断产生无意义 `409`，`SSHServiceManager.collect_async` 采用两阶段校验且**网络等待期间不持有 SQLite 写锁**：
1. **Phase A（短读事务）**：校验设备存在、绑定存在且 `status='active'`、IP 绑定且无复用、OS 合法、客户端未覆盖 `deviceId`/`host`/`port`/`username`/`expectedFingerprint`/`expectedHostKeyType`/`source`；记录 `(deviceRevision, bindingTuple, addresses, osIdentity)`。
2. **Phase B（零 DB 锁 SSH 采集）**：使用服务器端绑定参数执行单次只读探测；指纹异动时把 `ssh_bindings.status` 置为 `needs_reconfirm` 并阻断后续盲重试。
3. **Phase C（短写事务复核与持久化）**：重读并要求 `bindingTuple`、`addresses`、`osIdentity` 完全未变（若变则 `409` 丢弃）；若仅第一层 `seen_at`/`state` 推进了 `devices.revision`，则安全采用最新 `current_rev` 写入拆分报告（`linux-ssh-host` / `linux-ssh-docker`）。

### 2. 依赖锁定与 Python 3.12 双架构核验

已更新 `requirements.in` 与 `requirements.lock`（保留全部原有包及哈希不变），新增：
- `asyncssh==2.26.0`（1 wheel hash）
- `bcrypt==5.1.0`（43 wheel hashes，含 Python 3.12 `cp39-abi3` 的 `manylinux_2_28` `x86_64` 与 `aarch64`）
- `cryptography==51.0.1`（61 wheel hashes，含 `cp311-abi3` 双架构）
- `cffi==2.1.1`（99 wheel hashes，含 `cp312` `manylinux_2_17` 双架构）
- `pycparser==3.13`（1 wheel hash）

实测通过：
- `pip download --python-version 3.12 --implementation cp --abi cp312 --platform manylinux_2_28_x86_64 --platform manylinux_2_17_x86_64 --only-binary=:all: --require-hashes -r requirements.lock` → **OK**
- `pip download --python-version 3.12 --implementation cp --abi cp312 --platform manylinux_2_28_aarch64 --platform manylinux_2_17_aarch64 --only-binary=:all: --require-hashes -r requirements.lock` → **OK**
- 临时 venv `pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.lock` → **19 包全部安装成功**
- 全量 SSH 测试 `test_linux_ssh.py` + `test_ssh_transport.py` + `test_ssh_service.py` → **26/26 OK**
- `node --check web/js/linux-ssh.js` → **OK**

### 3. 已完成的共享文件接线

1. `lan/auth.py`：`RuntimeConfig` 已增加 `ssh_enabled`（`LAN_SSH_ENABLED=1`）、`ssh_allowed_cidrs` 与 `ssh_trusted_proxy_https`。
2. `lan/schema.py`：`SENSITIVE_QUERY_KEYS` 已增补 `password`、`passwd`、`passphrase`、`private_key`、`privatekey`、`secret`。
3. `lan/api.py`：在 `APIDispatcher.__init__` 实例化 `SSHServiceManager`，并在 `match_api_route` / `handle` 中复用 `match_ssh_route` 与 `dispatch_ssh_route`（在 `verify_bearer` 与 `verify_same_origin` 之后调用）。
4. `lan/asgi.py`：通过 `await asyncio.to_thread(dispatcher.handle, ...)` 调度 API 请求，避免事件循环线程冲突。
5. `lan/store.py`：在 `_hydrate_devices` 中附带非敏感 `sshBinding` 字段（读取 `lan.db` 内 `ssh_bindings` 表）。
6. `web/index.html`、`web/js/api.js`、`web/js/app.js`、`web/js/detail.js`：已挂载 `linux-ssh.css` 与 `createLayer2Hook`。
7. `docs/API.md`、`docs/部署.md`、`compose.yaml`：已补充 `LAN_SSH_ENABLED`、内网 HTTP 与 Docker bridge 对端边界及 4 个端点契约（`v0.2.4` 已移除 `compose.ssh-tls.yaml` 与内置证书配置）。

### 4. 容器与隔离验证结果（仍未测试真机）
- **历史已验证**（`v0.2.3` 及更早，VMPal `python:3.12-slim-bookworm` `linux/arm64` 隔离容器 + 冻结源码快照，测试后已清理全部临时容器与镜像）：
  - 真实 `uvicorn lan.asgi:app` + 同进程回环 `AsyncSSH` 闭环通过（第一层自动发现→登记指纹→ASGI 采集持久化 Debian 12 及服务→错指纹认证前拦截并锁 `needs_reconfirm`→SQLite 零凭据残留）；
  - 容器内 `pip check`、`unittest discover -s tests`、`tests/deployment` 与 `smoke_image.py` 全部通过；
  - `v0.2.2`（GitHub Actions `53252663734`）已完成 `linux/amd64` 与 `linux/arm64` 双架构镜像构建与发布后按摘要回拉 smoke 验收。
- **未验证**：真实 Linux 主机（含 `mint`）上的真实 OpenSSH `sshd` SSH 主机采集。
