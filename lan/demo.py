"""四个场景共用一份虚构清单。每次请求独立构造，所有观测均为演示数据。"""

from datetime import UTC, datetime, timedelta

from .network_relations import (
    NETWORK_ROLE_LABELS,
    build_network_summary,
    compute_relation_freshness,
    reconstruct_relation_path,
)

SCENARIOS = ("dns", "normal", "remote", "stale")


def overview(scenario="dns"):
    if scenario not in SCENARIOS:
        raise ValueError("未知演示场景")

    now = datetime.now(UTC).replace(microsecond=0)
    stale = scenario == "stale"
    observed = now - timedelta(minutes=15) if stale else now
    at = observed.isoformat()
    devices = {}
    services = {}
    links = []
    paths = []
    events = []

    def device(id, name, kind, group, addresses, connection, *, model=None, photo=None,
               room=None, system=None, build=None, kernel=None, arch=None, cpu=None,
               gateway=None, dns=None, inventory="uncollected", state="online", seen=None):
        icon, os_name, version = system or (None, None, None)
        os = dict(id=icon, name=os_name, version=version, build=build, kernel=kernel,
                  arch=arch, cpuArch=cpu, source="演示 · 系统报告" if system else None,
                  at=at if system else None, confidence="confirmed" if system else "unknown")
        devices[id] = dict(
            id=id, revision=1, name=name, kind=kind, group=group, aliases=[],
            addresses=addresses, connection=connection,
            model=model, photo=photo, room=room, placement={"zone": None, "slot": None},
            gateway=gateway, dns=dns, os=os, services=[],
            seenAt=seen or at, state="unknown" if stale else state,
            inventory="stale" if stale and inventory != "uncollected" else inventory,
            servicesCollected=inventory != "uncollected",
            networkRoles=[],
            networkRelations=[],
        )

    router = "192.168.1.1"
    mint = "192.168.1.60"
    device("router", "主路由", "路由器", "网络设备", [router], "有线与 Wi-Fi",
           model="Xiaomi 路由器 BE3600", photo="xiaomi-be3600", room="客厅",
           inventory="partial")
    device("switch", "书房交换机", "交换机", "网络设备", ["192.168.1.2"], "有线",
           model="NETGEAR GS105", photo="gs105", room="书房")
    device("ap", "客厅 AP", "无线接入点", "网络设备", ["192.168.1.3"], "有线",
           model="UniFi AC", photo="unifi-ac", room="客厅")
    device("mint", "mint 网关", "服务器", "服务主机", [mint, "10.42.0.60"],
           "局域网与 EasyTier", model="华硕无畏二合一", photo="asus-vivobook-2in1",
           room="书房", system=("linuxmint", "Linux Mint", None),
           gateway=router, dns="127.0.0.1", inventory="complete")
    device("mini", "Mac mini", "迷你主机", "服务主机", ["192.168.1.21"], "有线",
           model="Mac mini M4", photo="mac-mini-m4", room="书房", gateway=router, dns=mint,
           system=("macos", "macOS", "15.4.1"), build="24E263", kernel="Darwin 24.4.0",
           arch="arm64", cpu="arm64", inventory="partial")
    device("desktop", "台式机", "台式机", "个人终端", ["192.168.1.30"], "有线",
           model="Fractal Design Focus G", photo="focus-g", room="书房", gateway=router,
           dns=mint, system=("windows-11", "Windows 11 Pro", "24H2"), build="26100",
           arch="x64", cpu="x86_64", inventory="partial")
    device("laptop", "华硕天选 5 Pro", "笔记本", "个人终端", ["192.168.1.31"], "Wi-Fi",
           model="华硕天选 5 Pro", photo="asus-tianxuan-5-pro",
           gateway=mint, dns=mint)
    device("iphone", "iPhone", "手机", "个人终端", ["192.168.1.40"], "Wi-Fi",
           model="iPhone 15 Pro", photo="iphone-15-pro", gateway=router, dns=router,
           system=("ios", "iOS", "18.4"))
    device("nas", "家庭存储", "NAS", "服务主机", ["192.168.1.50"], "有线",
           model="QNAP TS-251", photo="qnap-ts-251", gateway=router, dns=router,
           system=(None, "QTS", "5.2"), inventory="partial")
    device("speaker", "客厅音箱", "音箱", "智能设备", ["192.168.1.70"], "Wi-Fi",
           model="HomePod mini", photo="homepod-mini", room="客厅")
    device("camera", "门口摄像头", "摄像头", "智能设备", ["192.168.1.71"], "Wi-Fi",
           model="Tapo C100", photo="tapo-c100", room="玄关")
    device("unknown", "待确认设备", "未知设备", "智能设备", ["192.168.1.88"], "Wi-Fi",
           state="unknown", seen=(observed - timedelta(minutes=24)).isoformat())
    device("phone", "Android 手机", "手机", "远程节点", ["10.42.0.8"], "外部网络 · EasyTier",
           model="Galaxy S24 Ultra", photo="galaxy-s24-ultra", system=("android", "Android", "15"),
           inventory="partial")
    device("remote", "远程 Mac mini", "迷你主机", "远程节点", ["10.42.0.9"], "外部网络 · EasyTier",
           model="Mac mini 2018", photo="mac-mini-2018", system=("macos", "macOS", "14.7"),
           arch="x86_64", cpu="x86_64")
    device("relay", "中转节点", "中转服务器", "远程节点", ["192.0.2.10"], "EasyTier 中转")

    def link(parent, child, label, evidence="observed"):
        links.append({"id": f"{parent}-{child}", "from": parent, "to": child, "label": label,
                      "evidence": evidence, "source": "演示 · 接入记录", "at": devices[child]["seenAt"]})

    link("router", "switch", "有线 · 192.168.1.0/24")
    link("router", "ap", "有线 · 192.168.1.0/24")
    for child in ("mint", "mini", "desktop", "nas"):
        link("switch", child, "以太网 · 192.168.1.0/24")
    for child in ("laptop", "iphone", "speaker", "camera", "unknown"):
        link("ap", child, "Wi-Fi · 192.168.1.0/24")
    link("remote", "mint", "EasyTier P2P")
    link("phone", "relay", "EasyTier 中转")
    link("relay", "mint", "EasyTier 中转")

    def service(owner, id, name, type, endpoint, *, environment="宿主", version=None, pinned=False):
        item = dict(id=id, name=name, type=type, endpoint=endpoint, environment=environment,
                    version=version, pinned=pinned, state="unknown" if stale else "running",
                    source="演示 · 服务清单", at=at, checks=[])
        devices[owner]["services"].append(item)
        services[id] = item

    service("router", "dhcp", "DHCP", "网络功能", "UDP 67")
    service("router", "wan", "互联网出口", "网络功能", "默认网关 192.168.1.1", pinned=True)
    service("mini", "files", "文件共享", "系统服务", "192.168.1.21:445")
    service("desktop", "rdp", "远程桌面", "系统服务", "192.168.1.30:3389")
    service("nas", "storage", "存储管理", "应用", "https://192.168.1.50:443")
    service("phone", "home-agent", "Home Agent", "应用", "Android 本地 mapdns 与 SOCKS5")
    service("mint", "mihomo", "Mihomo", "网络功能", "混合端口 192.168.1.60:7897", pinned=True)
    service("mint", "pac", "PAC", "网络功能", "http://192.168.1.60:8080/proxy.pac", pinned=True)
    service("mint", "easytier", "EasyTier", "网络功能", "et0 · 10.42.0.60", pinned=True)
    service("mint", "tun", "Meta TUN", "网络功能", "策略路由表 2022")
    service("mint", "guard", "转发守卫", "系统服务", "转发链")
    service("mint", "subnet", "子网路由", "网络功能", "et0 → wlo1 · 192.168.1.0/24")
    service("mint", "ssh", "SSH", "系统服务", "192.168.1.60:22")
    service("mint", "docker", "Docker", "系统服务", "宿主机端口映射")
    service("mint", "dashboard", "容器看板", "容器", "192.168.1.60:3000 → 容器 3000",
            environment="容器", version="1.2.0")
    service("mint", "metrics", "指标服务", "应用", "127.0.0.1:9090")
    service("mint", "dns-core", "Mihomo DNS", "网络功能", "127.0.0.1:1053")
    service("mint", "dns-entry", "DNS 入口 · dnsmasq", "网络功能", "192.168.1.60:53")

    def path(id, name, view, origin, target, protocol, service_id, steps, *,
             latency=12, detail="访问成功", failed_at=None):
        # 只有探测结果之前的链路有观测记录，失败后的跳点来自配置。
        state = "stale" if stale else "failed" if failed_at is not None else "ok"
        result_index = failed_at if failed_at is not None else len(steps) - 1
        hops = []
        for index, (node, label) in enumerate(steps):
            if index == result_index:
                hop_state, evidence, source, result = state, "probed", "访问检查", detail
            elif index > result_index:
                hop_state, evidence, source, result = "unknown", "configured", "路径配置", "待确认"
            else:
                hop_state = "stale" if stale else "ok"
                evidence, source, result = "observed", "链路记录", label
            hops.append(dict(label=label, deviceId=node, state=hop_state, evidence=evidence,
                             source="演示 · " + source, at=at, detail=result))
        paths.append({"id": id, "name": name, "view": view, "from": origin, "target": target,
                      "serviceId": service_id, "protocol": protocol, "state": state, "at": at, "hops": hops})
        if service_id:
            services[service_id]["checks"].append(dict(
                location=devices[origin]["name"], target=target, protocol=protocol, state=state,
                latencyMs=latency, detail="上次结果 · " + detail if stale else detail, at=at, pathId=id,
            ))

    internet = (None, "互联网 · www.example.org")
    gateway = ("router", "主路由 192.168.1.1")
    proxy = ("mint", "Mihomo 混合端口 7897")
    upstream = (None, "代理节点 · 示例出口")
    tun = ("mint", "Meta TUN")
    direct = [("desktop", "台式机 · 默认路由"), gateway, internet]
    path("direct", "主路由直连", "route", "desktop", "www.example.org", "HTTPS", "wan", direct)
    path("transparent", "透明转发", "proxy", "laptop", "www.example.org", "HTTPS", "mihomo", [
        ("laptop", "天选 5 Pro · 下一跳 192.168.1.60"), ("mint", "mint 192.168.1.60"),
        ("mint", "策略路由表 2022"), ("mint", "转发守卫"), tun, ("mint", "Mihomo · DIRECT"),
        gateway, internet,
    ])
    pac = "http://192.168.1.60:8080/proxy.pac"
    path("pac-download", "PAC 下载", "proxy", "desktop", pac, "HTTP", "pac", [
        ("desktop", "台式机 · 浏览器"), ("mint", "PAC 8080"),
    ], detail="HTTP 200 · 已取得规则")
    path("pac-direct", "PAC · DIRECT", "proxy", "desktop", "www.example.org", "HTTPS", "wan",
         [("desktop", "PAC · DIRECT 交给系统路由"), gateway, internet])
    path("pac-proxy", "PAC · PROXY", "proxy", "desktop", "proxy.example.org", "HTTPS", "mihomo", [
        ("desktop", "PAC · PROXY"), proxy, gateway, upstream, (None, "proxy.example.org"),
    ])
    path("desktop-tun", "桌面 TUN", "proxy", "desktop", "tun.example.org", "SOCKS5/TCP", "mihomo", [
        ("desktop", "本地 TUN"), ("desktop", "SOCKS5"), proxy, gateway, upstream, (None, "tun.example.org"),
    ])
    path("explicit", "显式代理", "proxy", "mini", "app.example.org", "HTTP CONNECT", "mihomo", [
        ("mini", "Mac mini · 应用代理"), proxy, gateway, upstream, (None, "app.example.org"),
    ])
    query = "www.example.org A"
    dns_core = [("mint", "本机 127.0.0.1:1053"), ("mint", "Mihomo DNS"), (None, "解析上游")]
    answer = f"{query} · 应答 192.0.2.80"
    timeout = scenario == "dns"
    path("dns-lan", "局域网 DNS 53", "dns", "desktop", f"{mint}:53 · {query}", "DNS/UDP", "dns-entry", [
        ("desktop", "台式机 · DNS 查询"), ("mint", "DNS 入口 192.168.1.60:53"),
        ("mint", "dnsmasq"), *dns_core,
    ], failed_at=1 if timeout else None, latency=None if timeout else 8,
         detail=f"{query} · 查询超时，原因待确认" if timeout else answer)
    path("dns-local", "本机 DNS 1053", "dns", "mint", f"127.0.0.1:1053 · {query}", "DNS/UDP", "dns-core",
         dns_core, latency=3, detail=answer)

    peer = ("mint", "EasyTier · 10.42.0.60")
    p2p = [("remote", "远程 Mac mini · 10.42.0.9"), (None, "EasyTier P2P 直连"), peer]
    relay = [("phone", "Android · 10.42.0.8"), ("relay", "EasyTier 中转节点"), peer]
    path("p2p", "EasyTier 直连", "overlay", "remote", "10.42.0.60", "EasyTier", "easytier", p2p, latency=16)
    path("relay", "EasyTier 中转", "overlay", "phone", "10.42.0.60", "EasyTier", "easytier", relay, latency=38)
    path("exit", "EasyTier 全局出口", "overlay", "remote", "www.example.org", "HTTPS", "tun", [
        *p2p, ("mint", "et0 · 默认出口"), tun, ("mint", "Mihomo · DIRECT"), gateway, internet,
    ])
    path("subnet", "EasyTier 子网访问", "overlay", "remote", "192.168.1.21:445", "SMB", "files", [
        *p2p, ("mint", "子网路由 · et0 → wlo1"), ("mint", "SNAT · 192.168.1.60"),
        ("mini", "Mac mini · 文件共享 445"),
    ], detail="SMB 可用 · 回程已验证")
    path("home", "Home Agent · Android", "overlay", "phone", "home.example.org", "SOCKS5/TCP", "home-agent", [
        ("phone", "Android · mapdns 域名映射"), ("phone", "本地 SOCKS5"),
        ("phone", "EasyTier 端口转发"), *relay[1:], proxy, gateway, upstream, (None, "home.example.org"),
    ])
    forwarder = ("phone", "UU 转发设备 · Android")
    path("uu-proxy", "UU 代理映射", "proxy", "remote", "127.0.0.1:7898", "SOCKS5/TCP", "mihomo", [
        ("remote", "本机 7898"), forwarder, proxy, gateway, upstream, internet,
    ])
    path("uu-dns", "UU DNS 映射", "dns", "remote", "127.0.0.1:15353 · example.org A", "DNS/TCP", "dns-entry", [
        ("remote", "本机 15353"), forwarder, ("mint", "mint 53 · TCP"), ("mint", "dnsmasq"), *dns_core,
    ], detail="example.org A · TCP 应答")
    container = [("mint", "LAN 入口 192.168.1.60:3000"), ("mint", "Docker 宿主机端口映射"),
                 ("mint", "容器看板 · HTTP 3000")]
    path("docker-lan", "Docker · 局域网直连", "route", "mini", "http://192.168.1.60:3000/", "HTTP",
         "dashboard", [("mini", "Mac mini · 同网段直连"), *container], detail="HTTP 200 · 局域网可用")
    bad_gateway = scenario == "remote"
    path("docker-remote", "Docker · 远程代理", "overlay", "phone", "https://board.example.org/", "HTTPS",
         "dashboard", [*relay, ("mint", "反向代理 · board.example.org"), *container],
         failed_at=3 if bad_gateway else None, latency=51,
         detail="HTTP 502 · 反向代理未取得有效上游响应" if bad_gateway else "HTTP 200 · 远程可用")

    def event(id, text, device_id, service_id=None, path_id=None):
        events.append(dict(id=id, text="演示 · " + text, deviceId=device_id, serviceId=service_id,
                           pathId=path_id, at=now.isoformat()))

    if stale:
        event("expired", "采集已过期，当前状态未知。最后确认时间 " + at, "mint")
    elif timeout:
        event("dns-timeout", "局域网 DNS 53 查询超时，原因待确认", "mint", "dns-entry", "dns-lan")
        event("dns-answer", "本机 1053 对同一查询有应答", "mint", "dns-core", "dns-local")
    elif bad_gateway:
        event("remote-502", "容器看板远程返回 502，局域网可用", "mint", "dashboard", "docker-remote")
    else:
        event("dns-restored", "局域网 DNS 53 查询恢复", "mint", "dns-entry", "dns-lan")

    # 合成网络职责（与设备身份/型号分离）
    def add_role(device_id, role, *, confirmation="confirmed", evidence="observed", note=None):
        devices[device_id]["networkRoles"].append({
            "deviceId": device_id,
            "role": role,
            "label": NETWORK_ROLE_LABELS[role],
            "confirmation": confirmation,
            "evidence": evidence,
            "source": "演示 · 网络职责登记",
            "at": at,
            "note": note,
            "updatedAt": at,
        })

    add_role("router", "main_router", note="主出口与 DHCP")
    add_role("switch", "switch", note="有线接入交换机（不等同流量出口）")
    add_role("ap", "ap", note="无线接入点（不等同流量出口）")
    add_role("mint", "proxy_node", note="旁路由与 Mihomo 代理节点（独立于主路由）")
    add_role("mint", "dns_server", note="局域网 DNS 53 与回环 1053")
    add_role("mint", "overlay_node", note="EasyTier 回家节点")
    add_role("relay", "overlay_node", note="EasyTier 公网中转示例")
    for ep in ("mini", "desktop", "laptop", "iphone", "nas", "speaker", "camera", "phone", "remote"):
        add_role(ep, "endpoint", confirmation="manual", evidence="manual")

    # 合成网络转发/代理关系（覆盖 8 种模式中的 7 种有效模式 + unknown 无记录）
    all_relations = []
    observed_dt = observed

    def add_rel(id, device_id, purpose, target_category, mode, *,
                next_hop=None, next_hop_addr=None, upstream=None, proxy_ep=None,
                destination=None, configured="configured", observed="observed",
                evidence="observed", confirmation="confirmed", note=None):
        # stale 场景下 observed_dt 恰为 15 分钟前，为确保超过默认 900s TTL 投影为 stale，略早 1 秒。
        rel_at = (observed_dt - timedelta(seconds=1)).isoformat() if stale else at
        obs_at = rel_at if observed in ("observed", "failed") else None
        rel = {
            "id": id,
            "deviceId": device_id,
            "purpose": purpose,
            "targetCategory": target_category,
            "mode": mode,
            "nextHopDeviceId": next_hop,
            "nextHopAddress": next_hop_addr,
            "nextHopLabel": devices[next_hop]["name"] if next_hop in devices else None,
            "upstreamDeviceId": upstream,
            "upstreamLabel": devices[upstream]["name"] if upstream in devices else None,
            "accessPointDeviceId": None,
            "accessPointLabel": None,
            "proxyEndpoint": proxy_ep,
            "destination": destination,
            "configuredState": configured,
            "observedState": observed,
            "evidence": evidence,
            "confirmation": confirmation,
            "source": "演示 · 观测记录" if evidence == "observed" else "演示 · 配置登记",
            "at": rel_at,
            "observedAt": obs_at,
            "ttlSeconds": 900 if evidence == "observed" else 86400,
            "danglingReason": None,
            "note": note,
            "createdAt": rel_at,
            "updatedAt": rel_at,
        }
        freshness, is_stale, eff_obs = compute_relation_freshness(rel, now_dt=now)
        rel["freshness"] = freshness
        rel["stale"] = is_stale
        if is_stale and eff_obs != rel["observedState"]:
            rel["lastObservedState"] = rel["observedState"]
        rel["effectiveObservedState"] = eff_obs
        devices[device_id]["networkRelations"].append(rel)
        all_relations.append(rel)

    # Mac mini：多模式并存（显式 HTTP/SOCKS + 局域网直连 + DNS 经 mint）
    add_rel("nr-mini-explicit", "mini", "应用代理", "overseas", "explicit_proxy",
            next_hop="mint", next_hop_addr=mint, upstream="router",
            proxy_ep=f"{mint}:7897", destination="app.example.org")
    add_rel("nr-mini-lan", "mini", "局域网访问", "lan", "lan_direct",
            destination="192.168.1.0/24")
    add_rel("nr-mini-dns", "mini", "DNS 解析", "dns", "dns_only",
            next_hop="mint", next_hop_addr=mint, destination=f"{mint}:53",
            observed="untested", evidence="configured", confirmation="manual",
            note="仅 DNS 指向 mint，不据此推定未配置代理的流量走代理")

    # 台式机：多模式并存（主路由直出 + PAC/按规则 + 局域网 DNS）
    add_rel("nr-desktop-direct", "desktop", "默认外网", "internet", "router_direct",
            next_hop="router", next_hop_addr=router, destination="www.example.org")
    add_rel("nr-desktop-pac", "desktop", "浏览器 HTTPS", "overseas", "pac_rule",
            next_hop="mint", next_hop_addr=mint, upstream="router",
            proxy_ep=f"http://{mint}:8080/proxy.pac", destination="proxy.example.org")
    add_rel("nr-desktop-dns", "desktop", "DNS 解析", "dns", "dns_only",
            next_hop="mint", next_hop_addr=mint, destination=f"{mint}:53",
            observed="failed" if timeout else "observed",
            note="DNS 入口 53 查询超时（演示 dns 场景）" if timeout else "DNS 正常应答")

    # 天选 5 Pro：默认网关指向 mint（一条上游已确认 + 一条仅配置下一跳且上游未确认）
    add_rel("nr-laptop-gw", "laptop", "默认外网", "internet", "gateway_mint",
            next_hop="mint", next_hop_addr=mint, upstream="router",
            destination="www.example.org")
    add_rel("nr-laptop-gw-unconf", "laptop", "开发容器下载", "app", "gateway_mint",
            next_hop="mint", next_hop_addr=mint, upstream=None,
            observed="untested", evidence="configured", confirmation="manual",
            note="仅登记了下一跳为 mint，上游出口尚未独立确认，不画实线")

    # iPhone：主路由直出
    add_rel("nr-iphone-direct", "iphone", "默认外网", "internet", "router_direct",
            next_hop="router", next_hop_addr=router, destination="互联网目标")

    # NAS：局域网直连 + 主路由直出（未测）
    add_rel("nr-nas-lan", "nas", "局域网共享", "lan", "lan_direct",
            destination="192.168.1.0/24")
    add_rel("nr-nas-direct", "nas", "系统更新", "internet", "router_direct",
            next_hop="router", next_hop_addr=router,
            observed="untested", evidence="configured", confirmation="manual")

    # 客厅音箱：仅 DNS 经 mint（无任何代理流量记录，用于防误判验证）
    add_rel("nr-speaker-dns", "speaker", "DNS 解析", "dns", "dns_only",
            next_hop="mint", next_hop_addr=mint, destination=f"{mint}:53",
            observed="untested", evidence="configured", confirmation="manual",
            note="仅登记 DNS 经 mint，无任何代理/网关流量证据")

    # 门口摄像头：局域网直连
    add_rel("nr-camera-lan", "camera", "局域网录像", "lan", "lan_direct",
            destination="192.168.1.50")

    # 远程节点：设备内隧道 / 组网
    add_rel("nr-phone-tunnel", "phone", "远程回家", "overlay", "device_tunnel",
            next_hop="mint", next_hop_addr="10.42.0.60", upstream="router",
            proxy_ep="EasyTier 中转 · home-agent", destination="home.example.org")
    add_rel("nr-remote-tunnel", "remote", "远程回家", "overlay", "device_tunnel",
            next_hop="mint", next_hop_addr="10.42.0.60", upstream="router",
            proxy_ep="EasyTier P2P · et0", destination="192.168.1.21:445")

    # 待确认设备 unknown：无网络职责、无网络关系（归入“无可信记录”）

    devices_by_id = devices
    network_paths = [
        reconstruct_relation_path(rel, devices_by_id, links, now_dt=now)
        for rel in all_relations
    ]
    network_summary = build_network_summary(list(devices.values()), all_relations, network_paths)

    return dict(mode="demo", scenario=scenario, updatedAt=now.isoformat(),
                capabilities={"inventoryWrite": False, "reportImport": False, "sshCollect": False},
                networkSummary=network_summary, networkPaths=network_paths,
                devices=list(devices.values()), links=links, paths=paths, events=events)
