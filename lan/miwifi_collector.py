"""小米路由器（MiWiFi）只读客户端发现采集器（纯标准库，无 SSH、无扫描）。

特性：
- 仅调用只读 API：
  - `GET /cgi-bin/luci/api/xqsystem/init_info`
  - `POST /cgi-bin/luci/api/xqsystem/login`
  - `GET /cgi-bin/luci/;stok={token}/api/misystem/devicelist`
- 严格禁用环境变量代理（`ProxyHandler({})`）并拒绝 3xx 跳转，默认 5s 超时。
- 密码仅从 `--password-file` 常规文件（拒绝符号链接，`O_NOFOLLOW`）读取，
  绝不在错误信息、日志或输出 JSON 中暴露密码、哈希或 `stok` token。
- 支持 `--devicelist-fixture` 与 `--init-info-fixture` 离线调试与测试。
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import random
import re
import stat
import sys
import tempfile
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .discovery import (
    build_snapshot,
    is_usable_observation_ip,
    normalize_hostname_hint,
    normalize_mac,
)
from .discovery_collector import _validate_post_url
from .schema import APIError
from .ssh_policy import is_private_lan_ip

MIWIFI_PUBLIC_KEY = "a2ffa5c9be07488bbb04a3a47d3c5f6a"
DEFAULT_ROUTER_URL = "http://192.168.31.1"
DEFAULT_CLIENT_MAC = "00:00:00:00:00:00"
DEFAULT_TIMEOUT_SECONDS = 5.0
DEFAULT_TTL_SECONDS = 180
MAX_PASSWORD_FILE_BYTES = 1024
MAX_RESPONSE_BYTES = 1048576  # 1 MiB
MAX_WEB_PAGE_BYTES = 262144  # 256 KiB

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_MAC_LIKE_RE = re.compile(r"^(?:[0-9a-fA-F]{2}[:\-.]){5}[0-9a-fA-F]{2}$|^[0-9a-fA-F]{12}$")
_WEB_DEVICE_ID_RE = re.compile(r"var\s+deviceId\s*=\s*['\"]([0-9a-fA-F:]{17})['\"]")

MIWIFI_TYPE_INFO: dict[int, tuple[str, str, int]] = {
    # type_id -> (connection_hint, interface_name, merge_priority)
    0: ("有线", "lan-wired", 40),
    1: ("Wi-Fi 2.4GHz", "wifi-2.4g", 20),
    2: ("Wi-Fi 5GHz", "wifi-5g", 30),
    3: ("访客 Wi-Fi", "wifi-guest", 10),
    6: ("Wi-Fi 5GHz", "wifi-5g", 30),  # MLO / 5GHz band
}


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if fp is not None:
            fp.close()
        raise RuntimeError(f"拒绝 HTTP 跳转（{code}），避免凭据泄露或协议降级")


def _build_strict_opener():
    return build_opener(ProxyHandler({}), _NoRedirectHandler())


def _normalize_router_url(router_url: str) -> str:
    if not isinstance(router_url, str) or not router_url.strip() or any(ch.isspace() for ch in router_url):
        raise RuntimeError("router-url 必须是合法的 http(s) URL（不含空白或内嵌凭据）")
    cleaned = router_url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
        raise RuntimeError("router-url 必须是合法的 http(s) URL（不含内嵌凭据）")
    if parsed.query or parsed.fragment:
        raise RuntimeError("router-url 不允许携带查询参数或片段")
    if parsed.path not in ("", "/"):
        raise RuntimeError("router-url 不应包含路径前缀")
    try:
        _ = parsed.port
    except ValueError:
        raise RuntimeError("router-url 端口无效") from None
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise RuntimeError("router-url 缺少主机名")
    if scheme == "http" and hostname not in _LOOPBACK_HOSTS and not is_private_lan_ip(hostname):
        raise RuntimeError("拒绝向非回环、非私有内网地址使用明文 HTTP 访问路由器 API")
    return cleaned


def _redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    out = text or ""
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _read_password_file(path: Path) -> str:
    if path.is_symlink():
        raise ValueError("password-file 不能为符号链接")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("password-file 不是常规文件")
        if st.st_size > MAX_PASSWORD_FILE_BYTES:
            raise ValueError(f"password-file 超过大小上限（{MAX_PASSWORD_FILE_BYTES} 字节）")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            pw = fh.read(MAX_PASSWORD_FILE_BYTES + 1).rstrip("\r\n")
    finally:
        if fd >= 0:
            os.close(fd)
    if not pw:
        raise ValueError("password-file 内容为空")
    return pw


def _http_get_json(url: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS, secrets: tuple[str, ...] = ()) -> dict[str, Any]:
    opener = _build_strict_opener()
    req = Request(url, method="GET", headers={"Accept": "application/json"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RuntimeError("路由器 API 响应超过大小上限")
            data = json.loads(raw.decode("utf-8"))
    except HTTPError as err:
        raise RuntimeError(f"路由器 API 请求失败（HTTP {err.code}）") from None
    except URLError as err:
        reason = _redact(str(err.reason), secrets)[:200]
        raise RuntimeError(f"路由器 API 网络失败：{reason}") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as err:
        raise RuntimeError(f"路由器 API 返回非合法 JSON：{_redact(str(err), secrets)[:160]}") from None
    if not isinstance(data, dict):
        raise RuntimeError("路由器 API 响应必须是 JSON 对象")
    return data


def _http_post_form_json(
    url: str,
    form: dict[str, str],
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    opener = _build_strict_opener()
    body = urlencode(form).encode("utf-8")
    req = Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Accept": "application/json",
        },
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RuntimeError("路由器登录响应超过大小上限")
            data = json.loads(raw.decode("utf-8"))
    except HTTPError as err:
        raise RuntimeError(f"路由器登录请求失败（HTTP {err.code}）") from None
    except URLError as err:
        reason = _redact(str(err.reason), secrets)[:200]
        raise RuntimeError(f"路由器登录网络失败：{reason}") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as err:
        raise RuntimeError(f"路由器登录返回非合法 JSON：{_redact(str(err), secrets)[:160]}") from None
    if not isinstance(data, dict):
        raise RuntimeError("路由器登录响应必须是 JSON 对象")
    return data


def generate_miwifi_nonce(
    *,
    client_mac: str = DEFAULT_CLIENT_MAC,
    timestamp: int | None = None,
    rand_int: int | None = None,
) -> str:
    """生成 MiWiFi 登录所需的 nonce：`0_{client_mac}_{timestamp}_{rand4}`。"""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    rnd = random.randint(1000, 9999) if rand_int is None else int(rand_int)
    return f"0_{client_mac}_{ts}_{rnd}"


def compute_miwifi_password_hash(password: str, nonce: str, *, new_encrypt_mode: int = 1) -> str:
    """按 MiWiFi 协议计算登录密码摘要（仅返回小写十六进制）。"""
    if not isinstance(password, str) or not password:
        raise ValueError("password 不能为空")
    if not isinstance(nonce, str) or not nonce:
        raise ValueError("nonce 不能为空")
    algo = hashlib.sha256 if int(new_encrypt_mode) == 1 else hashlib.sha1
    inner = algo((password + MIWIFI_PUBLIC_KEY).encode("utf-8")).hexdigest()
    return algo((nonce + inner).encode("utf-8")).hexdigest()


def fetch_init_info(router_url: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """读取路由器公开基础信息（`/cgi-bin/luci/api/xqsystem/init_info`）。"""
    base = _normalize_router_url(router_url)
    data = _http_get_json(f"{base}/cgi-bin/luci/api/xqsystem/init_info", timeout=timeout)
    code = data.get("code", 0)
    if code != 0:
        raise RuntimeError(f"init_info 返回异常状态码：{code}")
    raw_mode = data.get("newEncryptMode", 0)
    try:
        encrypt_mode = int(raw_mode)
    except (TypeError, ValueError):
        encrypt_mode = 0
    return {
        "code": 0,
        "newEncryptMode": encrypt_mode,
        "displayName": data.get("displayName"),
        "romversion": data.get("romversion"),
        "hardware": data.get("hardware"),
        "routername": data.get("routername"),
        "model": data.get("model"),
    }


def fetch_web_device_id(router_url: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> str | None:
    """从 `/cgi-bin/luci/web` 页面提取路由器注入的 `var deviceId = '<mac>'`。"""
    base = _normalize_router_url(router_url)
    opener = _build_strict_opener()
    req = Request(f"{base}/cgi-bin/luci/web", method="GET", headers={"Accept": "text/html"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_WEB_PAGE_BYTES + 1)
    except HTTPError as err:
        err.close()
        return None
    except (URLError, OSError, RuntimeError):
        return None
    if len(raw) > MAX_WEB_PAGE_BYTES:
        return None
    text = raw.decode("utf-8", errors="replace")
    match = _WEB_DEVICE_ID_RE.search(text)
    if not match:
        return None
    try:
        mac, _ = normalize_mac(match.group(1))
    except APIError:
        return None
    return mac


def login_miwifi(
    router_url: str,
    password: str,
    *,
    new_encrypt_mode: int = 1,
    nonce: str | None = None,
    client_mac: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    """登录小米路由器并仅返回短期会话 `token`（`stok`）。绝不在异常中泄露密码或令牌。"""
    base = _normalize_router_url(router_url)
    if nonce is not None:
        used_nonce = nonce
    else:
        if client_mac is None or client_mac == DEFAULT_CLIENT_MAC:
            used_client_mac = fetch_web_device_id(base, timeout=timeout) or DEFAULT_CLIENT_MAC
        else:
            used_client_mac, _ = normalize_mac(client_mac)
        used_nonce = generate_miwifi_nonce(client_mac=used_client_mac)
    pw_hash = compute_miwifi_password_hash(password, used_nonce, new_encrypt_mode=new_encrypt_mode)
    secrets = (password, pw_hash)
    data = _http_post_form_json(
        f"{base}/cgi-bin/luci/api/xqsystem/login",
        {
            "username": "admin",
            "password": pw_hash,
            "logtype": "2",
            "nonce": used_nonce,
        },
        timeout=timeout,
        secrets=secrets,
    )
    code = data.get("code")
    token = data.get("token")
    if code != 0 or not isinstance(token, str) or not token.strip():
        raise RuntimeError(f"路由器登录失败（code={code}）")
    return token.strip()


def fetch_devicelist(
    router_url: str,
    token: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """调用只读 `/api/misystem/devicelist` 获取当前客户端列表。绝不在异常中泄露 `token`。"""
    base = _normalize_router_url(router_url)
    if not isinstance(token, str) or not token.strip():
        raise RuntimeError("缺少路由器会话令牌")
    tok = token.strip()
    url = f"{base}/cgi-bin/luci/;stok={quote(tok, safe='')}/api/misystem/devicelist"
    data = _http_get_json(url, timeout=timeout, secrets=(tok,))
    code = data.get("code", 0)
    if code != 0:
        raise RuntimeError(f"devicelist 返回异常状态码：{code}")
    return data


def _clean_miwifi_hostname(name: Any, oname: Any) -> str | None:
    for raw in (name, oname):
        hint = normalize_hostname_hint(raw)
        if not hint:
            continue
        if _MAC_LIKE_RE.fullmatch(hint):
            continue
        return hint
    return None


def _type_to_conn_info(raw_type: Any) -> tuple[str | None, str | None, int]:
    try:
        tid = int(raw_type)
    except (TypeError, ValueError):
        return None, None, 0
    return MIWIFI_TYPE_INFO.get(tid, (None, None, 0))


def _parse_int_or_zero(val: Any) -> int:
    if isinstance(val, bool) or val is None:
        return 0
    try:
        return max(0, int(str(val).strip()))
    except (TypeError, ValueError):
        return 0


def parse_devicelist_clients(devicelist_payload: dict[str, Any]) -> list[dict[str, Any]]:
    """解析 MiWiFi `devicelist` JSON 并按规范化 MAC 去重合并（例如双频/MLO 重复项）。"""
    if not isinstance(devicelist_payload, dict):
        raise ValueError("devicelist_payload 必须是 JSON 对象")
    raw_list = devicelist_payload.get("list")
    if not isinstance(raw_list, list):
        raise ValueError("devicelist_payload.list 必须是数组")

    merged_by_key: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []

    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        mac = None
        if entry.get("mac"):
            try:
                mac, _ = normalize_mac(str(entry["mac"]))
            except APIError:
                mac = None

        hostname = _clean_miwifi_hostname(entry.get("name"), entry.get("oname"))
        conn_label, iface_name, conn_prio = _type_to_conn_info(entry.get("type"))
        top_online = entry.get("online")

        addrs: list[str] = []
        any_online = False
        downspeed = 0
        upspeed = 0
        online_seconds = 0

        raw_ips = entry.get("ip")
        if isinstance(raw_ips, list):
            for ip_item in raw_ips:
                if not isinstance(ip_item, dict):
                    continue
                raw_ip = ip_item.get("ip")
                if raw_ip and is_usable_observation_ip(str(raw_ip)):
                    ip_str = str(raw_ip).strip()
                    if ip_str not in addrs:
                        addrs.append(ip_str)
                item_active = ip_item.get("active")
                item_online = ip_item.get("online")
                if item_active is not None:
                    if str(item_active).strip() in ("1", "true", "True") or item_active is True:
                        any_online = True
                elif item_online is not None:
                    if _parse_int_or_zero(item_online) > 0:
                        any_online = True
                elif top_online is not None and _parse_int_or_zero(top_online) > 0:
                    any_online = True
                downspeed = max(downspeed, _parse_int_or_zero(ip_item.get("downspeed")))
                upspeed = max(upspeed, _parse_int_or_zero(ip_item.get("upspeed")))
                online_seconds = max(online_seconds, _parse_int_or_zero(item_online))
        elif top_online is not None and _parse_int_or_zero(top_online) > 0:
            any_online = True

        if not mac and not addrs:
            continue

        dedup_key = f"mac:{mac}" if mac else f"ip:{','.join(sorted(addrs))}"
        if dedup_key not in merged_by_key:
            merged_by_key[dedup_key] = {
                "mac": mac,
                "hostname": hostname,
                "addresses": addrs,
                "online": any_online,
                "connection": conn_label,
                "interface": iface_name,
                "_connPrio": conn_prio,
                "downspeed": downspeed,
                "upspeed": upspeed,
                "onlineSeconds": online_seconds,
            }
            ordered_keys.append(dedup_key)
        else:
            cur = merged_by_key[dedup_key]
            for a in addrs:
                if a not in cur["addresses"]:
                    cur["addresses"].append(a)
            if any_online:
                cur["online"] = True
            if not cur["hostname"] and hostname:
                cur["hostname"] = hostname
            if conn_prio > cur["_connPrio"]:
                cur["connection"] = conn_label
                cur["interface"] = iface_name
                cur["_connPrio"] = conn_prio
            cur["downspeed"] = max(cur["downspeed"], downspeed)
            cur["upspeed"] = max(cur["upspeed"], upspeed)
            cur["onlineSeconds"] = max(cur["onlineSeconds"], online_seconds)

    clients: list[dict[str, Any]] = []
    for k in ordered_keys:
        item = merged_by_key[k]
        item.pop("_connPrio", None)
        clients.append(item)
    return clients


def _format_visibility_scope(init_info: dict[str, Any] | None) -> str:
    if isinstance(init_info, dict):
        label = init_info.get("displayName") or init_info.get("routername") or init_info.get("model")
        ver = init_info.get("romversion")
        if label and ver:
            return f"{label} ({ver}) 只读客户端列表快照，仅可见该路由器上报的已连接终端"
        if label:
            return f"{label} 只读客户端列表快照，仅可见该路由器上报的已连接终端"
    return "小米路由器只读客户端列表快照，仅可见该路由器上报的已连接终端"


def _build_router_meta(init_info: dict[str, Any] | None) -> dict[str, str] | None:
    if not isinstance(init_info, dict):
        return None
    meta: dict[str, str] = {}
    for key in ("displayName", "routername", "model", "hardware", "romversion"):
        val = init_info.get(key)
        if isinstance(val, str) and val.strip():
            meta[key] = val.strip()[:120]
    return meta or None


def build_miwifi_discovery_snapshot(
    devicelist_payload: dict[str, Any],
    *,
    init_info: dict[str, Any] | None = None,
    source: str = "miwifi-router",
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    collected_at: str | None = None,
) -> dict[str, Any]:
    """将 MiWiFi `devicelist` JSON 转换为符合 `parse_discovery_snapshot` 协议的 `router_clients` 快照。"""
    now_iso = collected_at or datetime.now(UTC).isoformat(timespec="seconds")
    clients = parse_devicelist_clients(devicelist_payload)
    observations: list[dict[str, Any]] = []
    for c in clients:
        state = "ONLINE" if c["online"] else "OFFLINE"
        ev_class = "active" if c["online"] else "unreachable"
        ob: dict[str, Any] = {
            "mac": c["mac"],
            "addresses": c["addresses"],
            "state": state,
            "evidenceClass": ev_class,
            "seenAt": now_iso,
        }
        if c["hostname"]:
            ob["hostname"] = c["hostname"]
        if c["interface"]:
            ob["interface"] = c["interface"]
        if c["connection"]:
            ob["connectionHint"] = c["connection"]
        observations.append(ob)

    return build_snapshot(
        source=source,
        source_kind="router_clients",
        interface=None,
        observations=observations,
        collected_at=now_iso,
        source_timestamp_present=True,
        ttl_seconds=ttl_seconds,
        completeness="partial",
        visibility_scope=_format_visibility_scope(init_info),
        errors=[],
        router_meta=_build_router_meta(init_info),
    )


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path = Path(path)
    if path.is_symlink():
        raise RuntimeError(f"拒绝写入符号链接路径：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".miwifi-", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, data)
        os.fsync(fd)
        os.close(fd)
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _post_snapshot(url: str, payload: dict[str, Any], *, token: str) -> dict[str, Any]:
    _validate_post_url(url)
    opener = _build_strict_opener()
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with opener.open(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        detail = _redact(err.read().decode("utf-8", errors="replace"), (token,))[:300]
        raise RuntimeError(f"推送快照失败（HTTP {err.code}）：{detail}") from None
    except URLError as err:
        raise RuntimeError(f"推送快照网络失败：{_redact(str(err.reason), (token,))[:200]}") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="小米路由器（MiWiFi）只读客户端发现采集器")
    parser.add_argument("--router-url", default=DEFAULT_ROUTER_URL, help="小米路由器管理地址（默认 http://192.168.31.1）")
    parser.add_argument("--client-mac", default=None, help="登录 nonce 使用的本机 MAC（默认自动从 /cgi-bin/luci/web 读取）")
    parser.add_argument("--password-file", default=None, help="只读管理密码文件路径（拒绝符号链接，禁止命令行传密码）")
    parser.add_argument("--source", default="miwifi-router", help="已授权的采集源 ID")
    parser.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS, help="快照有效期秒数")
    parser.add_argument("--collected-at", default=None, help="显式 ISO 8601 观测时间（默认当前 UTC）")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS, help="单次路由器 HTTP 请求超时秒数")
    parser.add_argument("--devicelist-fixture", default=None, help="离线 devicelist JSON 样本文件（不发起网络请求）")
    parser.add_argument("--init-info-fixture", default=None, help="离线 init_info JSON 样本文件（可选）")
    parser.add_argument("--out", default=None, help="原子写入 JSON 快照的文件路径")
    parser.add_argument("--post-url", default=None, help="推送快照的目标 API URL（路径固定 /api/discovery/snapshots）")
    parser.add_argument("--token-env", default="LAN_ADMIN_TOKEN", help="存放 Bearer 令牌的环境变量名")
    args = parser.parse_args(argv)

    if not args.out and not args.post_url:
        parser.error("请至少指定 --out 或 --post-url")
    if args.post_url:
        try:
            _validate_post_url(args.post_url)
        except RuntimeError as err:
            print(str(err), file=sys.stderr)
            return 2

    init_info: dict[str, Any] | None = None
    try:
        if args.devicelist_fixture:
            devicelist_payload = json.loads(Path(args.devicelist_fixture).read_text(encoding="utf-8"))
            if args.init_info_fixture:
                init_info = json.loads(Path(args.init_info_fixture).read_text(encoding="utf-8"))
        else:
            if not args.password_file:
                parser.error("在线采集模式必须指定 --password-file（或使用 --devicelist-fixture 离线测试）")
            password = _read_password_file(Path(args.password_file))
            try:
                init_info = fetch_init_info(args.router_url, timeout=args.timeout)
                enc_mode = int(init_info.get("newEncryptMode", 0))
                token = login_miwifi(
                    args.router_url,
                    password,
                    new_encrypt_mode=enc_mode,
                    client_mac=args.client_mac,
                    timeout=args.timeout,
                )
                devicelist_payload = fetch_devicelist(args.router_url, token, timeout=args.timeout)
            finally:
                password = ""
    except (OSError, ValueError, RuntimeError, APIError) as err:
        print(f"MiWiFi 采集失败：{err}", file=sys.stderr)
        return 1

    try:
        snapshot = build_miwifi_discovery_snapshot(
            devicelist_payload,
            init_info=init_info,
            source=args.source,
            ttl_seconds=args.ttl_seconds,
            collected_at=args.collected_at,
        )
    except (ValueError, APIError) as err:
        print(f"MiWiFi 快照校验失败：{err}", file=sys.stderr)
        return 2

    if args.out:
        try:
            _atomic_write_json(Path(args.out), snapshot)
        except (OSError, RuntimeError) as err:
            print(f"写入快照失败：{err}", file=sys.stderr)
            return 1

    if args.post_url:
        api_token = os.environ.get(args.token_env, "").strip()
        if not api_token:
            print(f"缺少环境变量 {args.token_env}，无法推送快照", file=sys.stderr)
            return 2
        try:
            res = _post_snapshot(args.post_url, snapshot, token=api_token)
            print(json.dumps({"ok": True, "status": res.get("status"), "applied": res.get("applied")}, ensure_ascii=False))
        except RuntimeError as err:
            print(str(err), file=sys.stderr)
            return 1
    else:
        print(json.dumps({
            "ok": True,
            "source": snapshot["source"],
            "observations": len(snapshot["observations"]),
            "errors": [],
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
