"""基于 AsyncSSH 的安全只读 SSH 传输实现（可选依赖懒加载）。

安全约束：
- 仅连接校验后的 IP 字面量（预建立 TCP socket，禁用 DNS 解析与重绑定）。
- 强制在认证前通过 validate_host_public_key 校对预期 OpenSSH SHA-256 指纹。
- 禁用 SSH config、known_hosts、SSH agent、转发、隧道、PTY、环境变量传递及多种凭据回退。
- 密钥与密码仅本次请求内存处理，不落盘、不进进程参数、不进日志与异常。
- 单一固定只读命令模板，严格墙钟超时与 stdout/stderr 字节上限。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import errno
import socket
import time
from typing import Any, Protocol

from .ssh_parser import (
    READ_ONLY_LINUX_PROBE_COMMAND,
    READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND,
    READ_ONLY_MULTI_OS_PROBE_COMMAND,
    READ_ONLY_MULTI_OS_PROBE_NO_CONTAINER_COMMAND,
)
from .ssh_policy import (
    SSHCollectError,
    SSHCollectRequest,
    fingerprints_match,
)

_READ_CHUNK_BYTES = 8192


@dataclass(frozen=True)
class ProbeOutput:
    """SSH 传输层返回的原始只读探测输出（不含任何凭据或原始命令行）。"""

    stdout: str
    host_key_fingerprint: str
    host_key_type: str
    exit_status: int | None
    elapsed_ms: int
    stdout_truncated: bool = False
    stderr_truncated: bool = False


class SSHTransportProtocol(Protocol):
    """可注入 mock 传输协议，用于离线单元测试。"""

    async def execute_probe(self, request: SSHCollectRequest, command: str) -> ProbeOutput:
        ...


def get_dependency_status() -> dict[str, Any]:
    """检测可选 SSH 依赖可用性，不抛出导入异常。"""
    status: dict[str, Any] = {}
    for mod_name in ("asyncssh", "cryptography", "bcrypt"):
        try:
            mod = __import__(mod_name)
            status[mod_name] = {
                "installed": True,
                "version": getattr(mod, "__version__", "unknown"),
            }
        except Exception:
            status[mod_name] = {"installed": False, "version": None}
    status["ready"] = bool(status["asyncssh"]["installed"] and status["cryptography"]["installed"])
    status["encryptedOpenSSHKeyReady"] = bool(status["ready"] and status["bcrypt"]["installed"])
    return status


def _load_asyncssh() -> Any:
    try:
        import asyncssh
    except Exception:
        raise SSHCollectError(
            "dependency_missing",
            "未安装可选 SSH 客户端依赖（asyncssh / cryptography），暂无法执行真实 SSH 采集",
            http_status=503,
        ) from None
    return asyncssh


def _import_in_memory_key(asyncssh: Any, private_key_text: str, passphrase: str | None) -> Any:
    """在内存中加载常见 OpenSSH/PEM 私钥（Ed25519、RSA、ECDSA），不写临时文件。"""
    key_buf = bytearray(private_key_text.encode("utf-8"))
    pass_buf = bytearray(passphrase.encode("utf-8")) if passphrase is not None else None
    try:
        return asyncssh.import_private_key(
            bytes(key_buf),
            passphrase=bytes(pass_buf) if pass_buf is not None else None,
        )
    except Exception as exc:
        name = type(exc).__name__
        if name == "KeyEncryptionError":
            raise SSHCollectError(
                "invalid_credential",
                "私钥口令不正确或无法解密私钥",
                http_status=401,
            ) from None
        if name == "KeyImportError":
            msg = str(exc).lower()
            if "passphrase" in msg or "encrypted" in msg or "decrypt" in msg:
                raise SSHCollectError(
                    "invalid_credential",
                    "私钥已加密，需要提供临时口令",
                    http_status=401,
                ) from None
            raise SSHCollectError(
                "invalid_credential",
                "无法解析内存私钥（支持 OpenSSH/PEM 的 Ed25519、RSA、ECDSA）",
                http_status=422,
            ) from None
        raise SSHCollectError(
            "invalid_credential",
            "私钥加载失败",
            http_status=422,
        ) from None
    finally:
        for i in range(len(key_buf)):
            key_buf[i] = 0
        if pass_buf is not None:
            for i in range(len(pass_buf)):
                pass_buf[i] = 0


def _open_literal_tcp_socket(ip_str: str, port: int, timeout: float) -> socket.socket:
    """直接按 IP 字面量建连，避免 getaddrinfo 触发 DNS 查询或外域解析。"""
    family = socket.AF_INET6 if ":" in ip_str else socket.AF_INET
    addr = (ip_str, port, 0, 0) if family == socket.AF_INET6 else (ip_str, port)
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(addr)
        sock.setblocking(False)
        return sock
    except TimeoutError:
        sock.close()
        raise SSHCollectError("timeout", "连接目标主机 SSH 端口超时", http_status=504) from None
    except OSError as exc:
        sock.close()
        if exc.errno == errno.ECONNREFUSED:
            raise SSHCollectError("connect_failed", "目标主机 SSH 端口拒绝连接", http_status=502) from None
        if exc.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH):
            raise SSHCollectError("connect_failed", "目标主机网络不可达", http_status=502) from None
        raise SSHCollectError("connect_failed", "建立 SSH TCP 连接失败", http_status=502) from None


def _make_pinned_client_class(asyncssh: Any, expected_fp: str, expected_key_type: str | None) -> type:
    """生成仅接受预期主机指纹（并在需要时限制密钥类型）的 AsyncSSH 客户端类。"""

    class _PinnedSSHClient(asyncssh.SSHClient):
        def __init__(self) -> None:
            super().__init__()
            self.observed_fingerprint: str | None = None
            self.observed_key_type: str | None = None
            self.key_type_mismatch: bool = False
            self.fingerprint_mismatch: bool = False

        def validate_host_public_key(self, host: str, addr: str, port: int, key: Any) -> bool:
            try:
                observed_fp = key.get_fingerprint("sha256")
                observed_type = key.get_algorithm()
            except Exception:
                self.fingerprint_mismatch = True
                return False
            self.observed_fingerprint = observed_fp
            self.observed_key_type = observed_type
            if expected_key_type is not None and observed_type != expected_key_type:
                self.key_type_mismatch = True
                return False
            if not fingerprints_match(observed_fp, expected_fp):
                self.fingerprint_mismatch = True
                return False
            return True

    return _PinnedSSHClient


async def _read_stream_bounded(stream: Any, limit_bytes: int, *, discard: bool = False) -> bytes:
    """按块读取子进程 stdout/stderr，超限立即抛错，防止内存 DoS。"""
    total = 0
    buf = bytearray()
    while True:
        chunk = await stream.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        if isinstance(chunk, str):
            raw = chunk.encode("utf-8", errors="replace")
        else:
            raw = chunk
        total += len(raw)
        if total > limit_bytes:
            raise SSHCollectError(
                "output_limit_exceeded",
                "目标主机输出超过允许大小上限，已中断采集",
                http_status=502,
                details={"limitBytes": limit_bytes, "stream": "stderr" if discard else "stdout"},
            )
        if not discard:
            buf.extend(raw)
    return bytes(buf)


def _map_asyncssh_error(exc: Exception, asyncssh: Any, client: Any | None) -> SSHCollectError:
    if isinstance(exc, SSHCollectError):
        return exc
    if isinstance(exc, asyncio.TimeoutError | TimeoutError):
        return SSHCollectError("timeout", "SSH 采集超过总时限，已终止连接", http_status=504)
    if isinstance(exc, asyncssh.HostKeyNotVerifiable):
        details: dict[str, Any] = {}
        if client is not None and getattr(client, "observed_fingerprint", None):
            details["observedFingerprint"] = client.observed_fingerprint
            details["observedHostKeyType"] = client.observed_key_type
        if client is not None and getattr(client, "key_type_mismatch", False):
            return SSHCollectError(
                "host_key_type_mismatch",
                "目标主机公钥算法与已登记类型不一致，已拒绝认证",
                http_status=409,
                details=details or None,
            )
        if client is not None and getattr(client, "fingerprint_mismatch", False):
            return SSHCollectError(
                "host_key_mismatch",
                "目标主机 SSH 指纹与已登记指纹不匹配，已拒绝认证与采集（请通过独立渠道重新核对）",
                http_status=409,
                details=details or None,
            )
        return SSHCollectError(
            "host_key_unknown",
            "无法验证目标主机 SSH 指纹，已拒绝认证与采集",
            http_status=409,
            details=details or None,
        )
    if isinstance(exc, asyncssh.PermissionDenied):
        return SSHCollectError(
            "auth_failed",
            "SSH 认证被拒绝（未自动尝试其他凭据或密钥）",
            http_status=401,
        )
    if isinstance(exc, (asyncssh.ConnectionLost, asyncssh.DisconnectError, asyncssh.ProtocolError, asyncssh.ChannelOpenError)):
        return SSHCollectError(
            "protocol_error",
            "SSH 连接中断、会话被拒绝或握手协议错误",
            http_status=502,
        )
    if isinstance(exc, OSError):
        return SSHCollectError("connect_failed", "SSH 网络连接失败", http_status=502)
    return SSHCollectError("unexpected_error", "SSH 采集过程中发生未预期错误", http_status=502)


class AsyncSSHReadOnlyTransport:
    """默认真实 SSH 只读传输层（基于 AsyncSSH）。"""

    async def execute_probe(self, request: SSHCollectRequest, command: str) -> ProbeOutput:
        if command not in (
            READ_ONLY_LINUX_PROBE_COMMAND,
            READ_ONLY_LINUX_PROBE_NO_CONTAINER_COMMAND,
            READ_ONLY_MULTI_OS_PROBE_COMMAND,
            READ_ONLY_MULTI_OS_PROBE_NO_CONTAINER_COMMAND,
        ):
            raise SSHCollectError("forbidden_command", "仅允许执行内置的固定只读采集命令", http_status=500)

        asyncssh = _load_asyncssh()
        started = time.monotonic()
        deadline = started + request.limits.total_timeout

        def remaining(cap: float) -> float:
            left = deadline - time.monotonic()
            if left <= 0:
                raise SSHCollectError("timeout", "SSH 采集超过总时限，已终止", http_status=504)
            return min(left, cap)

        parsed_key = None
        if request.auth.method == "private_key":
            parsed_key = await asyncio.get_running_loop().run_in_executor(
                None,
                _import_in_memory_key,
                asyncssh,
                request.auth.private_key or "",
                request.auth.passphrase,
            )

        client_holder: list[Any] = []
        client_cls = _make_pinned_client_class(
            asyncssh,
            request.expected_fingerprint,
            request.expected_host_key_type,
        )

        def client_factory() -> Any:
            inst = client_cls()
            client_holder.append(inst)
            return inst

        sock: socket.socket | None = None
        conn: Any = None
        try:
            sock = await asyncio.get_running_loop().run_in_executor(
                None,
                _open_literal_tcp_socket,
                request.host,
                request.port,
                remaining(request.limits.connect_timeout),
            )
            connect_options = asyncssh.SSHClientConnectionOptions(
                username=request.username,
                config=(),
                known_hosts=(),
                canonical=False,
                agent_path=None,
                agent_identities=(),
                agent_forwarding=False,
                x11_forwarding=False,
                x509_trusted_certs=(),
                x509_trusted_cert_paths=(),
                tunnel=None,
                proxy_command=None,
                gss_auth=False,
                gss_kex=False,
                gss_delegate_creds=False,
                host_based_auth=False,
                kbdint_auth=False,
                public_key_auth=request.auth.method == "private_key",
                password_auth=request.auth.method == "password",
                preferred_auth=["publickey"] if request.auth.method == "private_key" else ["password"],
                client_keys=[parsed_key] if parsed_key is not None else None,
                client_certs=[],
                client_host_keys=[],
                client_host_certs=[],
                password=request.auth.password if request.auth.method == "password" else None,
                passphrase=None,
                pkcs11_provider=None,
                pkcs11_pin=None,
                request_pty=False,
                env=None,
                send_env=(),
                keepalive_interval=0,
                keepalive_count_max=1,
                disable_trivial_auth=True,
                connect_timeout=remaining(request.limits.connect_timeout),
                login_timeout=remaining(request.limits.auth_timeout),
                client_factory=client_factory,
            )
            conn = await asyncio.wait_for(
                asyncssh.connect(sock=sock, options=connect_options),
                timeout=remaining(request.limits.connect_timeout + request.limits.auth_timeout),
            )
            sock = None  # 所有权已转移给 asyncssh 连接对象

            client_inst = client_holder[-1] if client_holder else None
            if client_inst is None or not client_inst.observed_fingerprint:
                raise SSHCollectError("host_key_unknown", "未获取到目标主机公钥指纹", http_status=409)
            if not fingerprints_match(client_inst.observed_fingerprint, request.expected_fingerprint):
                raise SSHCollectError("host_key_mismatch", "目标主机 SSH 指纹校验未通过", http_status=409)

            async def _run_bounded() -> tuple[bytes, int | None]:
                async with conn.create_process(
                    command,
                    stdin=asyncssh.DEVNULL,
                    stdout=asyncssh.PIPE,
                    stderr=asyncssh.PIPE,
                    encoding=None,
                    request_pty=False,
                    send_env=(),
                ) as proc:
                    stdout_task = asyncio.create_task(
                        _read_stream_bounded(proc.stdout, request.limits.max_stdout_bytes, discard=False)
                    )
                    stderr_task = asyncio.create_task(
                        _read_stream_bounded(proc.stderr, request.limits.max_stderr_bytes, discard=True)
                    )
                    try:
                        raw_out, _ = await asyncio.gather(stdout_task, stderr_task)
                    except BaseException:
                        for task in (stdout_task, stderr_task):
                            if not task.done():
                                task.cancel()
                        proc.close()
                        raise
                    exit_status = await proc.wait()
                    return raw_out, getattr(exit_status, "exit_status", None)

            raw_stdout, exit_status = await asyncio.wait_for(
                _run_bounded(),
                timeout=remaining(request.limits.command_timeout),
            )
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return ProbeOutput(
                stdout=raw_stdout.decode("utf-8", errors="replace"),
                host_key_fingerprint=client_inst.observed_fingerprint,
                host_key_type=client_inst.observed_key_type or "unknown",
                exit_status=exit_status,
                elapsed_ms=elapsed_ms,
            )
        except BaseException as exc:
            if isinstance(exc, Exception):
                client_inst = client_holder[-1] if client_holder else None
                raise _map_asyncssh_error(exc, asyncssh, client_inst) from None
            raise
        finally:
            parsed_key = None
            if conn is not None:
                try:
                    conn.close()
                    await asyncio.wait_for(conn.wait_closed(), timeout=2.0)
                except Exception:
                    pass
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
