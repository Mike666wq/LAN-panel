"""独立的 Linux 主机 SSH 单次只读采集入口模块。

最小调用示例（仅使用合成数据或已核实且已绑定的私有目标）：
    from lan.linux_ssh import collect_linux_host, parse_collect_request

    req = parse_collect_request(payload, bound_addresses=device["addresses"])
    result = collect_linux_host(req)
    # 持久化由上层 API 协调调用 store.import_report(device_id, result.report_payload)
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
import logging
import time
from typing import Any

from .ssh_parser import (
    READ_ONLY_LINUX_PROBE_COMMAND,
    READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND,
    READ_ONLY_MULTI_OS_PROBE_COMMAND,
    READ_ONLY_MULTI_OS_PROBE_NO_CONTAINER_COMMAND,
    ParsedLinuxProbe,
    ParsedMultiOSProbe,
    build_linux_host_report,
    build_multi_os_host_report,
    parse_multi_os_probe_stdout,
    parse_probe_stdout,
    stable_service_id,
)
from .ssh_policy import (
    CollectLimits,
    ConcurrencyLimiter,
    DEFAULT_COLLECT_LIMITS,
    DEFAULT_CONCURRENCY_LIMITER,
    DEFAULT_SOURCE,
    DEFAULT_SSH_PORT,
    DEFAULT_TARGET_POLICY,
    SSHAuth,
    SSHCollectError,
    SSHCollectRequest,
    TargetPolicy,
    fingerprints_match,
    parse_collect_request,
)
from .ssh_transport import (
    AsyncSSHReadOnlyTransport,
    ProbeOutput,
    SSHTransportProtocol,
    get_dependency_status,
)

LOGGER = logging.getLogger("lan.linux_ssh")

__all__ = [
    "CollectLimits",
    "ConcurrencyLimiter",
    "DEFAULT_COLLECT_LIMITS",
    "DEFAULT_SOURCE",
    "DEFAULT_SSH_PORT",
    "DEFAULT_TARGET_POLICY",
    "LinuxSSHCollectResult",
    "ParsedLinuxProbe",
    "ParsedMultiOSProbe",
    "ProbeOutput",
    "READ_ONLY_LINUX_PROBE_COMMAND",
    "READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND",
    "READ_ONLY_MULTI_OS_PROBE_COMMAND",
    "READ_ONLY_MULTI_OS_PROBE_NO_CONTAINER_COMMAND",
    "SSHAuth",
    "SSHCollectError",
    "SSHCollectRequest",
    "SSHTransportProtocol",
    "TargetPolicy",
    "collect_linux_host",
    "collect_linux_host_async",
    "collect_multi_os_host",
    "collect_multi_os_host_async",
    "get_dependency_status",
    "parse_collect_request",
    "parse_probe_result",
    "stable_service_id",
]


@dataclass(frozen=True)
class LinuxSSHCollectResult:
    """单次 Linux SSH 只读采集结果（不包含任何凭据、原始命令行或环境变量）。"""

    device_id: str
    host: str
    port: int
    source: str
    observed_at: str
    host_time: str | None
    host_key_fingerprint: str
    host_key_type: str
    hostname: str | None
    os_info: dict[str, Any]
    os_source_file: str | None
    service_manager: str | None
    system_services_status: str
    container_services_status: str
    services_complete: bool
    services: list[dict[str, Any]]
    service_details: dict[str, dict[str, Any]]
    listeners: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    elapsed_ms: int = 0
    report_payload: dict[str, Any] = field(default_factory=dict)
    parsed_report: dict[str, Any] = field(default_factory=dict)
    platform: str = "linux"
    hardware_model: str | None = None
    manufacturer: str | None = None
    addresses: list[str] = field(default_factory=list)

    def to_summary(self) -> dict[str, Any]:
        """返回适合日志或前端响应的安全摘要（绝不含凭据）。"""
        return {
            "deviceId": self.device_id,
            "host": self.host,
            "port": self.port,
            "source": self.source,
            "platform": self.platform,
            "observedAt": self.observed_at,
            "hostTime": self.host_time,
            "hostKeyFingerprint": self.host_key_fingerprint,
            "hostKeyType": self.host_key_type,
            "hostname": self.hostname,
            "hardwareModel": self.hardware_model,
            "addresses": list(self.addresses),
            "osSourceFile": self.os_source_file,
            "serviceManager": self.service_manager,
            "systemServicesStatus": self.system_services_status,
            "containerServicesStatus": self.container_services_status,
            "servicesComplete": self.services_complete,
            "serviceCount": len(self.services),
            "listenerCount": len(self.listeners),
            "warnings": list(self.warnings),
            "limitations": list(self.limitations),
            "elapsedMs": self.elapsed_ms,
        }


def _default_observed_at() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _select_probe_command(include_containers: bool, *, multi_os: bool = False) -> str:
    if multi_os:
        return (
            READ_ONLY_MULTI_OS_PROBE_COMMAND
            if include_containers
            else READ_ONLY_MULTI_OS_PROBE_NO_CONTAINER_COMMAND
        )
    return (
        READ_ONLY_LINUX_PROBE_COMMAND
        if include_containers
        else READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND
    )


def parse_probe_result(
    probe: ProbeOutput,
    *,
    request: SSHCollectRequest,
    observed_at: str | None = None,
    multi_os: bool = False,
) -> LinuxSSHCollectResult:
    """将传输层 ProbeOutput 校验、解析并转换为 lan/reports.py 兼容报告。"""
    if not probe.host_key_fingerprint or not fingerprints_match(
        probe.host_key_fingerprint, request.expected_fingerprint
    ):
        raise SSHCollectError(
            "host_key_mismatch",
            "传输层返回的主机指纹与预期指纹不匹配，已丢弃本次采集输出",
            http_status=409,
        )
    if request.expected_host_key_type and probe.host_key_type != request.expected_host_key_type:
        raise SSHCollectError(
            "host_key_type_mismatch",
            "传输层返回的主机密钥类型与预期不一致，已丢弃本次采集输出",
            http_status=409,
        )
    if probe.stdout_truncated:
        raise SSHCollectError(
            "output_limit_exceeded",
            "目标主机输出被截断，已拒绝将不完整数据作为采集结果",
            http_status=502,
        )

    obs_ts = observed_at or _default_observed_at()
    if multi_os:
        parsed_probe = parse_multi_os_probe_stdout(
            probe.stdout,
            device_id=request.device_id,
            host=request.host,
            source=request.source,
            observed_at=obs_ts,
            max_services=request.limits.max_services,
            include_containers=request.include_containers,
            extra_secrets=request.auth.secret_values(),
        )
        report_payload, validated_report = build_multi_os_host_report(
            parsed_probe,
            revision=request.revision,
            source=request.source,
            observed_at=obs_ts,
        )
        platform = parsed_probe.platform
        hw_model = parsed_probe.hardware_model
        manufacturer = parsed_probe.manufacturer
        addresses = list(parsed_probe.addresses)
    else:
        parsed_probe = parse_probe_stdout(
            probe.stdout,
            device_id=request.device_id,
            host=request.host,
            source=request.source,
            observed_at=obs_ts,
            max_services=request.limits.max_services,
            include_containers=request.include_containers,
            extra_secrets=request.auth.secret_values(),
        )
        report_payload, validated_report = build_linux_host_report(
            parsed_probe,
            revision=request.revision,
            source=request.source,
            observed_at=obs_ts,
        )
        platform = "linux"
        hw_model = None
        manufacturer = None
        addresses = []
    warnings = list(dict.fromkeys(parsed_probe.warnings + list(validated_report.get("warnings") or [])))
    os_info = validated_report.get("os") or {}

    return LinuxSSHCollectResult(
        device_id=request.device_id,
        host=request.host,
        port=request.port,
        source=request.source,
        observed_at=obs_ts,
        host_time=parsed_probe.host_time,
        host_key_fingerprint=probe.host_key_fingerprint,
        host_key_type=probe.host_key_type,
        hostname=parsed_probe.hostname,
        os_info=os_info,
        os_source_file=parsed_probe.os_source_file,
        service_manager=parsed_probe.service_manager,
        system_services_status=parsed_probe.system_services_status,
        container_services_status=parsed_probe.container_services_status,
        services_complete=parsed_probe.services_complete,
        services=parsed_probe.services,
        service_details=parsed_probe.service_details,
        listeners=parsed_probe.listeners,
        warnings=warnings,
        limitations=parsed_probe.limitations,
        elapsed_ms=probe.elapsed_ms,
        report_payload=report_payload,
        parsed_report=validated_report,
        platform=platform,
        hardware_model=hw_model,
        manufacturer=manufacturer,
        addresses=addresses,
    )


async def collect_linux_host_async(
    request: SSHCollectRequest,
    *,
    transport: SSHTransportProtocol | None = None,
    bound_addresses: Iterable[str] | None = None,
    policy: TargetPolicy | None = None,
    limiter: ConcurrencyLimiter | None = None,
    clock: Callable[[], str] | None = None,
    multi_os: bool = False,
) -> LinuxSSHCollectResult:
    """异步执行单次只读 SSH 采集。结束时无论成败都清理内存凭据引用。"""
    active_policy = policy or DEFAULT_TARGET_POLICY
    active_limiter = limiter or DEFAULT_CONCURRENCY_LIMITER
    started = time.monotonic()
    auth_method = request.auth.method if isinstance(request.auth, SSHAuth) else "unknown"

    try:
        # 再次在执行入口强制校验目标策略与设备绑定（防绕过 parse_collect_request 直接构造请求）。
        active_policy.validate(request.host, bound_addresses=bound_addresses)
        command = _select_probe_command(request.include_containers, multi_os=multi_os)
        active_transport = transport or AsyncSSHReadOnlyTransport()

        with active_limiter.acquire(request.device_id):
            probe = await asyncio.wait_for(
                active_transport.execute_probe(request, command),
                timeout=request.limits.total_timeout + 1.0,
            )
        obs_ts = clock() if clock is not None else _default_observed_at()
        result = parse_probe_result(probe, request=request, observed_at=obs_ts, multi_os=multi_os)
        LOGGER.info(
            "linux_ssh_collect_ok device_id=%s host=%s port=%d auth=%s manager=%s "
            "sys_status=%s ctr_status=%s services=%d complete=%s elapsed_ms=%d",
            result.device_id,
            result.host,
            result.port,
            auth_method,
            result.service_manager or "none",
            result.system_services_status,
            result.container_services_status,
            len(result.services),
            result.services_complete,
            result.elapsed_ms,
        )
        return result
    except SSHCollectError as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        LOGGER.warning(
            "linux_ssh_collect_failed device_id=%s host=%s port=%d auth=%s code=%s elapsed_ms=%d",
            request.device_id,
            request.host,
            request.port,
            auth_method,
            exc.code,
            elapsed_ms,
        )
        raise
    except TimeoutError:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        LOGGER.warning(
            "linux_ssh_collect_failed device_id=%s host=%s port=%d auth=%s code=timeout elapsed_ms=%d",
            request.device_id,
            request.host,
            request.port,
            auth_method,
            elapsed_ms,
        )
        raise SSHCollectError("timeout", "SSH 采集超过总时限，已终止", http_status=504) from None
    except Exception:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        LOGGER.warning(
            "linux_ssh_collect_failed device_id=%s host=%s port=%d auth=%s code=unexpected_error elapsed_ms=%d",
            request.device_id,
            request.host,
            request.port,
            auth_method,
            elapsed_ms,
        )
        raise SSHCollectError("unexpected_error", "SSH 采集过程中发生未预期错误", http_status=502) from None
    finally:
        request.clear_secrets()


def collect_linux_host(
    request: SSHCollectRequest,
    *,
    transport: SSHTransportProtocol | None = None,
    bound_addresses: Iterable[str] | None = None,
    policy: TargetPolicy | None = None,
    limiter: ConcurrencyLimiter | None = None,
    clock: Callable[[], str] | None = None,
    multi_os: bool = False,
) -> LinuxSSHCollectResult:
    """同步包装函数，便于标准库 HTTP、CLI 与同步测试调用。

    在已有 running event loop 的协程内请直接 ``await collect_linux_host_async(...)``。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(
            collect_linux_host_async(
                request,
                transport=transport,
                bound_addresses=bound_addresses,
                policy=policy,
                limiter=limiter,
                clock=clock,
                multi_os=multi_os,
            )
        )
    raise SSHCollectError(
        "invalid_context",
        "当前线程已有运行中的事件循环，请改用 await collect_linux_host_async()",
        http_status=500,
    )


async def collect_multi_os_host_async(
    request: SSHCollectRequest,
    *,
    transport: SSHTransportProtocol | None = None,
    bound_addresses: Iterable[str] | None = None,
    policy: TargetPolicy | None = None,
    limiter: ConcurrencyLimiter | None = None,
    clock: Callable[[], str] | None = None,
) -> LinuxSSHCollectResult:
    """异步执行跨平台（Linux / macOS / Windows）只读 SSH 采集。"""
    return await collect_linux_host_async(
        request,
        transport=transport,
        bound_addresses=bound_addresses,
        policy=policy,
        limiter=limiter,
        clock=clock,
        multi_os=True,
    )


def collect_multi_os_host(
    request: SSHCollectRequest,
    *,
    transport: SSHTransportProtocol | None = None,
    bound_addresses: Iterable[str] | None = None,
    policy: TargetPolicy | None = None,
    limiter: ConcurrencyLimiter | None = None,
    clock: Callable[[], str] | None = None,
) -> LinuxSSHCollectResult:
    """同步执行跨平台（Linux / macOS / Windows）只读 SSH 采集。"""
    return collect_linux_host(
        request,
        transport=transport,
        bound_addresses=bound_addresses,
        policy=policy,
        limiter=limiter,
        clock=clock,
        multi_os=True,
    )
