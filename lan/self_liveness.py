"""可选的本机宿主在线证据（独立于邻居缓存与主机报告，无网络探测）。

默认关闭。仅在真实模式显式同时配置：
  - LAN_SELF_HOST_DEVICE_ID
  - LAN_SELF_HOST_ADDRESS
  - LAN_SELF_HOST_HEARTBEAT_FILE
时启用。只做读取期投影，不修改 SQLite 设备状态、不推进 revision、不跨设备推断。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import errno
import ipaddress
import json
import os
from pathlib import Path
import stat
from typing import Any

from .discovery import clean_interface_name, is_usable_observation_ip
from .schema import (
    APIError,
    check_known_keys,
    clean_id,
    clean_int,
    clean_str,
    parse_iso_dt,
    parse_timestamp,
    reject_forbidden_report_keys,
)

HEARTBEAT_SCHEMA_VERSION = 1
MAX_HEARTBEAT_BYTES = 4096
DEFAULT_SELF_HOST_TTL_SECONDS = 180
MIN_SELF_HOST_TTL_SECONDS = 30
MAX_SELF_HOST_TTL_SECONDS = 900
SELF_HOST_FUTURE_SKEW_SECONDS = 60

HEARTBEAT_KEYS = frozenset({
    "schemaVersion",
    "source",
    "deviceId",
    "address",
    "interface",
    "state",
    "observedAt",
    "ttlSeconds",
    "hostname",
})


@dataclass(frozen=True)
class SelfHostLivenessConfig:
    device_id: str
    address: str
    heartbeat_file: Path
    ttl_seconds: int = DEFAULT_SELF_HOST_TTL_SECONDS
    interface: str | None = None


def _canonical_ip(raw: str) -> str | None:
    try:
        return str(ipaddress.ip_address(raw.split("%", 1)[0].strip()))
    except ValueError:
        return None


def parse_self_host_liveness_config(
    *,
    demo_enabled: bool,
    device_id: str | None = None,
    address: str | None = None,
    heartbeat_file: str | Path | None = None,
    ttl_seconds: int | str | None = None,
    interface: str | None = None,
) -> SelfHostLivenessConfig | None:
    """解析可选本机在线证据配置；未配置返回 None，仅部分配置时显式报错。"""
    if demo_enabled:
        return None
    raw_id = (os.environ.get("LAN_SELF_HOST_DEVICE_ID") if device_id is None else device_id) or ""
    raw_addr = (os.environ.get("LAN_SELF_HOST_ADDRESS") if address is None else address) or ""
    raw_file = (
        os.environ.get("LAN_SELF_HOST_HEARTBEAT_FILE")
        if heartbeat_file is None
        else str(heartbeat_file)
    ) or ""
    raw_id = raw_id.strip()
    raw_addr = raw_addr.strip()
    raw_file = raw_file.strip()

    present = [bool(raw_id), bool(raw_addr), bool(raw_file)]
    if not any(present):
        return None
    if not all(present):
        raise ValueError(
            "启用本机在线证据必须同时设置 LAN_SELF_HOST_DEVICE_ID、"
            "LAN_SELF_HOST_ADDRESS 与 LAN_SELF_HOST_HEARTBEAT_FILE"
        )

    try:
        valid_id = clean_id(raw_id, "LAN_SELF_HOST_DEVICE_ID", required=True)
    except APIError as err:
        raise ValueError(err.message) from None
    assert valid_id is not None

    canon_addr = _canonical_ip(raw_addr)
    if canon_addr is None or not is_usable_observation_ip(canon_addr):
        raise ValueError(
            f"LAN_SELF_HOST_ADDRESS 必须是合法且非回环/链路本地/多播的本机地址：{raw_addr}"
        )

    raw_ttl = os.environ.get("LAN_SELF_HOST_TTL_SECONDS") if ttl_seconds is None else ttl_seconds
    if raw_ttl is None or str(raw_ttl).strip() == "":
        eff_ttl = DEFAULT_SELF_HOST_TTL_SECONDS
    else:
        if isinstance(raw_ttl, bool):
            raise ValueError("LAN_SELF_HOST_TTL_SECONDS 必须是整数秒数")
        eff_ttl = int(str(raw_ttl).strip())
        if eff_ttl < MIN_SELF_HOST_TTL_SECONDS or eff_ttl > MAX_SELF_HOST_TTL_SECONDS:
            raise ValueError(
                f"LAN_SELF_HOST_TTL_SECONDS 必须在 {MIN_SELF_HOST_TTL_SECONDS}–{MAX_SELF_HOST_TTL_SECONDS} 秒之间"
            )

    raw_iface = (os.environ.get("LAN_SELF_HOST_INTERFACE") if interface is None else interface) or ""
    valid_iface: str | None = None
    if raw_iface.strip():
        try:
            valid_iface = clean_interface_name(raw_iface.strip(), "LAN_SELF_HOST_INTERFACE", required=True)
        except APIError as err:
            raise ValueError(err.message) from None

    return SelfHostLivenessConfig(
        device_id=valid_id,
        address=canon_addr,
        heartbeat_file=Path(raw_file).expanduser(),
        ttl_seconds=eff_ttl,
        interface=valid_iface,
    )


def _base_status(
    config: SelfHostLivenessConfig,
    *,
    status: str,
    message: str,
    source: str | None = None,
    observed_at: str | None = None,
    ttl_seconds: int | None = None,
    stale: bool = False,
) -> dict[str, Any]:
    return {
        "active": False,
        "applied": False,
        "status": status,
        "source": source,
        "address": config.address,
        "interface": config.interface,
        "observedAt": observed_at,
        "ttlSeconds": ttl_seconds if ttl_seconds is not None else config.ttl_seconds,
        "stale": stale,
        "message": message,
    }


def read_self_host_heartbeat(
    config: SelfHostLivenessConfig,
    *,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """安全只读解析并严格校验宿主本地心跳文件。任何异常均保守降级，不报错中断总览。"""
    ref_now = now_dt or datetime.now(UTC)
    path = config.heartbeat_file

    if path.is_symlink():
        return _base_status(config, status="invalid", message="本机心跳路径为符号链接，已拒绝读取")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = -1
    try:
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            return _base_status(config, status="missing", message="未找到宿主本地心跳文件，保持现有状态")
        except OSError as err:
            if err.errno == errno.ELOOP:
                return _base_status(config, status="invalid", message="本机心跳路径为符号链接，已拒绝读取")
            return _base_status(config, status="invalid", message=f"无法读取宿主本地心跳文件：{err.strerror or err}")

        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return _base_status(config, status="invalid", message="本机心跳路径不是常规文件，已拒绝读取")
        if st.st_size == 0:
            return _base_status(config, status="invalid", message="宿主本地心跳文件为空，未推断在线")
        if st.st_size > MAX_HEARTBEAT_BYTES:
            return _base_status(
                config,
                status="invalid",
                message=f"宿主本地心跳文件超过大小上限（{MAX_HEARTBEAT_BYTES} 字节），已拒绝读取",
            )
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            raw = fh.read(MAX_HEARTBEAT_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)

    if len(raw) > MAX_HEARTBEAT_BYTES:
        return _base_status(config, status="invalid", message="宿主本地心跳内容超过大小上限，已拒绝读取")

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _base_status(config, status="invalid", message="宿主本地心跳 JSON 格式无效，未推断在线")

    try:
        reject_forbidden_report_keys(payload, "heartbeat")
        obj = check_known_keys(payload, HEARTBEAT_KEYS, "heartbeat")
        ver = obj.get("schemaVersion")
        if isinstance(ver, bool) or ver != HEARTBEAT_SCHEMA_VERSION:
            return _base_status(config, status="invalid", message="宿主本地心跳 schemaVersion 不受支持，未推断在线")
        source = clean_str(obj.get("source"), "heartbeat.source", required=True, max_len=120)
        hb_dev_id = clean_id(obj.get("deviceId"), "heartbeat.deviceId", required=True)
        hb_addr_raw = clean_str(obj.get("address"), "heartbeat.address", required=True, max_len=128)
        hb_iface = clean_interface_name(obj.get("interface"), "heartbeat.interface", required=False)
        hb_state = clean_str(obj.get("state"), "heartbeat.state", required=True, max_len=32)
        observed_at = parse_timestamp(obj.get("observedAt"), "heartbeat.observedAt", required=True)
        if obj.get("hostname") is not None:
            clean_str(obj.get("hostname"), "heartbeat.hostname", max_len=120)
        raw_ttl = obj.get("ttlSeconds")
        if raw_ttl is None:
            eff_ttl = config.ttl_seconds
        else:
            file_ttl = clean_int(raw_ttl, "heartbeat.ttlSeconds", minimum=MIN_SELF_HOST_TTL_SECONDS)
            if file_ttl > MAX_SELF_HOST_TTL_SECONDS:
                return _base_status(config, status="invalid", source=source, message="宿主本地心跳 ttlSeconds 超出允许上限")
            # 不可由文件单方面放大服务端配置的严格 TTL。
            eff_ttl = min(file_ttl, config.ttl_seconds)
    except APIError as err:
        return _base_status(config, status="invalid", message=f"宿主本地心跳校验未通过：{err.message}")

    assert source is not None and hb_dev_id is not None and hb_addr_raw is not None and observed_at is not None

    if hb_dev_id != config.device_id:
        return _base_status(
            config,
            status="mismatch",
            source=source,
            observed_at=observed_at,
            ttl_seconds=eff_ttl,
            message=f"心跳文件 deviceId（{hb_dev_id}）与配置设备（{config.device_id}）不一致，已拒绝推断",
        )

    hb_addr = _canonical_ip(hb_addr_raw)
    if hb_addr is None or hb_addr != config.address:
        return _base_status(
            config,
            status="mismatch",
            source=source,
            observed_at=observed_at,
            ttl_seconds=eff_ttl,
            message=f"心跳文件地址（{hb_addr_raw}）与配置本机地址（{config.address}）不一致，已拒绝推断",
        )

    if config.interface is not None and hb_iface != config.interface:
        return _base_status(
            config,
            status="mismatch",
            source=source,
            observed_at=observed_at,
            ttl_seconds=eff_ttl,
            message=f"心跳文件接口（{hb_iface or '缺失'}）与配置接口（{config.interface}）不一致，已拒绝推断",
        )

    if hb_state != "online":
        return _base_status(
            config,
            status="invalid",
            source=source,
            observed_at=observed_at,
            ttl_seconds=eff_ttl,
            message=f"心跳状态为 {hb_state!r}（仅接受 'online'），未推断在线",
        )

    obs_dt = parse_iso_dt(observed_at)
    if obs_dt is None:
        return _base_status(config, status="invalid", source=source, message="心跳观测时间无法解析，未推断在线")

    skew_s = (obs_dt - ref_now).total_seconds()
    if skew_s > SELF_HOST_FUTURE_SKEW_SECONDS:
        return _base_status(
            config,
            status="time_anomaly",
            source=source,
            observed_at=observed_at,
            ttl_seconds=eff_ttl,
            message=f"心跳时间 {observed_at} 超前当前时间超过 {SELF_HOST_FUTURE_SKEW_SECONDS}s，已拒绝推断",
        )

    age_s = (ref_now - obs_dt).total_seconds()
    if age_s > eff_ttl:
        return _base_status(
            config,
            status="stale",
            source=source,
            observed_at=observed_at,
            ttl_seconds=eff_ttl,
            stale=True,
            message=f"宿主本地心跳已过期（观测于 {observed_at}，TTL {eff_ttl}s），未推断在线",
        )

    return {
        "active": True,
        "applied": False,
        "status": "online",
        "source": source,
        "address": config.address,
        "interface": hb_iface or config.interface,
        "observedAt": observed_at,
        "ttlSeconds": eff_ttl,
        "stale": False,
        "message": f"宿主本地心跳有效（来源 {source}，独立于邻居缓存与主机报告）",
    }


def _device_has_address(dev: dict[str, Any], target_ip: str) -> bool:
    for addr in dev.get("addresses") or []:
        if isinstance(addr, str) and _canonical_ip(addr) == target_ip:
            return True
    return False


def _device_has_address_conflict(dev: dict[str, Any], target_ip: str, all_devices: list[dict[str, Any]]) -> bool:
    for conflict in dev.get("conflicts") or []:
        if not isinstance(conflict, dict):
            continue
        if conflict.get("type") == "address_reuse":
            c_addr = conflict.get("address")
            if not c_addr or (isinstance(c_addr, str) and _canonical_ip(c_addr) == target_ip):
                return True
    if len(all_devices) > 1:
        for other in all_devices:
            if other.get("id") != dev.get("id") and _device_has_address(other, target_ip):
                return True
    return False


def apply_self_host_liveness_to_devices(
    devices: list[dict[str, Any]],
    config: SelfHostLivenessConfig | None,
    *,
    now_dt: datetime | None = None,
) -> dict[str, Any] | None:
    """仅对显式配置的单一本机设备执行读取期在线投影。返回投影摘要供 overview 同步计数。"""
    if config is None or not devices:
        return None
    target = next((d for d in devices if d.get("id") == config.device_id), None)
    if target is None:
        return None

    hb = read_self_host_heartbeat(config, now_dt=now_dt)

    if not _device_has_address(target, config.address):
        target["selfLiveness"] = {
            **hb,
            "active": False,
            "applied": False,
            "status": "address_not_registered",
            "message": f"设备 {config.device_id} 未登记配置地址 {config.address}，未应用本机心跳",
        }
        return {"deviceId": config.device_id, "applied": False}

    if _device_has_address_conflict(target, config.address, devices):
        target["selfLiveness"] = {
            **hb,
            "active": False,
            "applied": False,
            "status": "address_conflict",
            "message": f"地址 {config.address} 存在地址复用冲突，已拒绝应用本机心跳",
        }
        return {"deviceId": config.device_id, "applied": False}

    disc = target.get("discovery") or {}
    if disc.get("tracked") and disc.get("managedState"):
        target["selfLiveness"] = {
            **hb,
            "active": False,
            "applied": False,
            "status": "managed_state_preserved",
            "message": "设备当前由第一层发现托管在线状态，未覆盖为本机心跳",
        }
        return {"deviceId": config.device_id, "applied": False}

    raw_state = target.get("state") or "unknown"
    if raw_state in ("offline", "sleeping"):
        target["selfLiveness"] = {
            **hb,
            "active": False,
            "applied": False,
            "status": "manual_state_preserved",
            "message": f"已保留设备手工状态（{raw_state}），未由本机心跳覆盖",
        }
        return {"deviceId": config.device_id, "applied": False}

    if not hb["active"]:
        target["selfLiveness"] = hb
        return {"deviceId": config.device_id, "applied": False}

    prev_counted_online = (
        (disc.get("tracked") and disc.get("presence") == "online")
        or (not disc.get("tracked") and raw_state == "online" and not target.get("stale"))
    )
    prev_state = raw_state
    target["state"] = "online"
    target["freshness"] = "fresh"
    target["stale"] = False
    hb_dt = parse_iso_dt(hb.get("observedAt"))
    old_seen_dt = parse_iso_dt(target.get("seenAt"))
    if hb_dt is not None and (old_seen_dt is None or hb_dt > old_seen_dt):
        target["seenAt"] = hb["observedAt"]

    target["selfLiveness"] = {
        **hb,
        "applied": True,
        "previousState": prev_state,
    }
    return {
        "deviceId": config.device_id,
        "applied": True,
        "previouslyCountedOnline": prev_counted_online,
    }
