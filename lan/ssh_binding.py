"""基于现有 InventoryStore SQLite 库（lan.db）的非敏感 Linux SSH 绑定存储。

设计原则：
- 不创建第二个独立数据库；使用 ssh_bindings 表并关联 devices(id) ON DELETE CASCADE。
- 严格仅保存非敏感绑定元数据（host、port、username、expectedFingerprint、expectedHostKeyType、
  linuxVerified、status、bindingVersion 与最近采集状态摘要）。
- 永不保存密码、私钥、口令或原始命令/输出。
- binding_version 独立于第一层周期更新的 devices.revision，避免定时发现误触发 SSH 冲突。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .schema import APIError, address_list_from_records, utc_now_iso
from .ssh_policy import (
    SSHCollectError,
    TargetPolicy,
    normalize_ip_str,
    validate_fingerprint,
    validate_host_key_type,
    validate_port,
    validate_username,
)

SSH_BINDING_SCHEMA = """
CREATE TABLE IF NOT EXISTS ssh_bindings (
    device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    binding_version INTEGER NOT NULL DEFAULT 1,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    username TEXT NOT NULL,
    expected_fingerprint TEXT NOT NULL,
    expected_host_key_type TEXT,
    linux_verified INTEGER NOT NULL DEFAULT 0,
    auto_poll_seconds INTEGER NOT NULL DEFAULT 0,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    verified_at TEXT NOT NULL,
    verified_by TEXT NOT NULL DEFAULT 'admin',
    last_collect_at TEXT,
    last_collect_status TEXT,
    last_collect_code TEXT,
    last_collect_summary TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

AUTO_POLL_MIN_SECONDS = 60
AUTO_POLL_MAX_SECONDS = 3600

BINDING_REQUEST_KEYS = frozenset({
    "revision",
    "bindingVersion",
    "host",
    "port",
    "username",
    "expectedFingerprint",
    "expectedHostKeyType",
    "fingerprintVerified",
    "linuxVerified",
    "autoPollSeconds",
})

BINDING_FORBIDDEN_KEYS = frozenset({
    "password", "passphrase", "privatekey", "private_key", "secret", "token", "auth",
    "command", "cmd", "exec", "shell", "script", "run", "sudo",
    "proxy", "proxycommand", "tunnel", "agent", "config", "knownhosts", "known_hosts",
    "allow_loopback", "allowloopback", "keypath", "key_path", "identityfile", "source",
})

LINUX_OS_IDS = frozenset({
    "linux", "ubuntu", "debian", "fedora", "archlinux", "linuxmint",
    "alpinelinux", "openwrt", "proxmox", "truenas", "unraid", "openmediavault",
})
NON_LINUX_OS_IDS = frozenset({"macos", "windows-10", "windows-11", "android", "ios"})


def ensure_ssh_schema(conn: sqlite3.Connection) -> None:
    """在现有 lan.db 上幂等建表与安全增量补列（不改变既有表结构或 schema user_version）。"""
    conn.execute(SSH_BINDING_SCHEMA.strip())
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(ssh_bindings)").fetchall()}
    if "auto_poll_seconds" not in cols:
        conn.execute("ALTER TABLE ssh_bindings ADD COLUMN auto_poll_seconds INTEGER NOT NULL DEFAULT 0")
    if "consecutive_failures" not in cols:
        conn.execute("ALTER TABLE ssh_bindings ADD COLUMN consecutive_failures INTEGER NOT NULL DEFAULT 0")


def _loads_json(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except ValueError:
        return fallback


def _device_addresses(row: sqlite3.Row) -> list[str]:
    records = _loads_json(row["addresses_json"], [])
    return address_list_from_records(records) if isinstance(records, list) else []


def classify_device_os_status(os_obj: dict[str, Any]) -> str:
    """返回 'linux' | 'non_linux' | 'unknown'。"""
    os_id = str(os_obj.get("id") or "").strip().lower()
    os_name = str(os_obj.get("name") or "").strip().lower()
    os_kernel = str(os_obj.get("kernel") or "").strip().lower()

    if os_id in NON_LINUX_OS_IDS:
        return "non_linux"
    non_linux_markers = ("windows", "macos", "mac os", "darwin", "android", "ios", "ipados", "freebsd", "esxi")
    linux_markers = (
        "linux", "ubuntu", "debian", "fedora", "arch", "alpine", "openwrt",
        "proxmox", "truenas", "unraid", "openmediavault", "centos", "rhel", "rocky", "almalinux", "suse",
    )
    has_non_linux = any(m in os_name for m in non_linux_markers)
    has_linux = os_id in LINUX_OS_IDS or any(m in os_name for m in linux_markers) or os_kernel.startswith("linux")
    if has_non_linux and not has_linux:
        return "non_linux"
    if has_linux:
        return "linux"
    return "unknown"


def validate_auto_poll_seconds(value: Any) -> int:
    """校验后台自动轮询周期：0（禁用）或 60..3600 整数秒。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise SSHCollectError(
            "invalid_request",
            "autoPollSeconds 必须是整数（0 表示禁用，或 60–3600 秒）",
            http_status=422,
        )
    if value == 0 or (AUTO_POLL_MIN_SECONDS <= value <= AUTO_POLL_MAX_SECONDS):
        return value
    raise SSHCollectError(
        "invalid_request",
        f"autoPollSeconds 必须为 0 或介于 {AUTO_POLL_MIN_SECONDS}–{AUTO_POLL_MAX_SECONDS} 秒之间",
        http_status=422,
    )


def row_to_binding(row: sqlite3.Row) -> dict[str, Any]:
    """转换为对外安全的非敏感绑定字典。"""
    keys = row.keys()
    return {
        "deviceId": row["device_id"],
        "bindingVersion": int(row["binding_version"]),
        "host": row["host"],
        "port": int(row["port"]),
        "username": row["username"],
        "expectedFingerprint": row["expected_fingerprint"],
        "expectedHostKeyType": row["expected_host_key_type"],
        "linuxVerified": bool(row["linux_verified"]),
        "autoPollSeconds": int(row["auto_poll_seconds"]) if "auto_poll_seconds" in keys else 0,
        "consecutiveFailures": int(row["consecutive_failures"]) if "consecutive_failures" in keys else 0,
        "status": row["status"],
        "verifiedAt": row["verified_at"],
        "verifiedBy": row["verified_by"],
        "lastCollectAt": row["last_collect_at"],
        "lastCollectStatus": row["last_collect_status"],
        "lastCollectCode": row["last_collect_code"],
        "lastCollectSummary": row["last_collect_summary"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _find_ip_owners(conn: sqlite3.Connection, target_ip: str, *, exclude_device_id: str) -> list[str]:
    norm_target = normalize_ip_str(target_ip)
    if not norm_target:
        return []
    owners: list[str] = []
    for r in conn.execute("SELECT id, addresses_json FROM devices WHERE id != ?", (exclude_device_id,)).fetchall():
        for addr in _device_addresses(r):
            if normalize_ip_str(addr) == norm_target:
                owners.append(r["id"])
                break
    return owners


def _require_binding_input(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise SSHCollectError("invalid_request", "SSH 绑定请求必须是 JSON 对象", http_status=422)
    for k in payload:
        if isinstance(k, str) and k.strip().lower() in BINDING_FORBIDDEN_KEYS:
            raise SSHCollectError(
                "forbidden_field",
                f"SSH 绑定禁止包含敏感凭据或危险字段：{k}",
                http_status=422,
                details={"field": k},
            )
    unknown = sorted(set(payload.keys()) - BINDING_REQUEST_KEYS)
    if unknown:
        raise SSHCollectError(
            "unknown_field",
            f"SSH 绑定包含不支持的字段：{', '.join(unknown)}",
            http_status=422,
            details={"unknown": unknown},
        )
    if payload.get("fingerprintVerified") is not True:
        raise SSHCollectError(
            "fingerprint_confirmation_required",
            "登记或更新 SSH 主机指纹前必须显式确认已通过独立渠道核对",
            http_status=422,
        )
    port = validate_port(payload.get("port", 22))
    username = validate_username(payload.get("username"))
    fingerprint = validate_fingerprint(payload.get("expectedFingerprint"))
    key_type = validate_host_key_type(payload.get("expectedHostKeyType"))
    linux_verified = payload.get("linuxVerified", False)
    if not isinstance(linux_verified, bool):
        raise SSHCollectError("invalid_request", "linuxVerified 必须是布尔值", http_status=422)

    expected_rev = payload.get("revision")
    if expected_rev is not None and (isinstance(expected_rev, bool) or not isinstance(expected_rev, int) or expected_rev < 1):
        raise SSHCollectError("invalid_request", "revision 必须是正整数", http_status=422)

    expected_bver = payload.get("bindingVersion")
    if expected_bver is not None and (isinstance(expected_bver, bool) or not isinstance(expected_bver, int) or expected_bver < 1):
        raise SSHCollectError("invalid_request", "bindingVersion 必须是正整数", http_status=422)

    has_auto_poll = "autoPollSeconds" in payload and payload["autoPollSeconds"] is not None
    auto_poll_seconds = validate_auto_poll_seconds(payload["autoPollSeconds"]) if has_auto_poll else None

    return {
        "host": payload.get("host"),
        "port": port,
        "username": username,
        "expectedFingerprint": fingerprint,
        "expectedHostKeyType": key_type,
        "linuxVerified": linux_verified,
        "autoPollSeconds": auto_poll_seconds,
        "revision": expected_rev,
        "bindingVersion": expected_bver,
    }


def get_ssh_binding(store: Any, device_id: str) -> dict[str, Any] | None:
    """安全读取单台设备的非敏感 SSH 绑定元数据。"""
    with store._read_conn() as conn:
        if conn is None:
            return None
        row = conn.execute("SELECT id FROM devices WHERE id = ?", (device_id,)).fetchone()
        if row is None:
            raise SSHCollectError("not_found", f"设备不存在：{device_id}", http_status=404)
        # 检查表是否已存在，避免只读连接执行 DDL。
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ssh_bindings'"
        ).fetchone()
        if exists is None:
            return None
        b_row = conn.execute("SELECT * FROM ssh_bindings WHERE device_id = ?", (device_id,)).fetchone()
        return row_to_binding(b_row) if b_row is not None else None


def save_ssh_binding(
    store: Any,
    device_id: str,
    payload: Any,
    *,
    policy: TargetPolicy,
    verified_by: str = "admin",
    allow_multi_os: bool = False,
) -> dict[str, Any]:
    """登记、更新或异动后重新确认设备的非敏感 SSH 绑定。"""
    data = _require_binding_input(payload)
    now = utc_now_iso()

    with store._write_tx() as conn:
        ensure_ssh_schema(conn)
        dev_row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
        if dev_row is None:
            raise SSHCollectError("not_found", f"设备不存在：{device_id}", http_status=404)

        current_rev = int(dev_row["revision"])
        if data["revision"] is not None and current_rev != data["revision"]:
            raise SSHCollectError(
                "revision_conflict",
                f"设备版本冲突：期望 revision={data['revision']}，当前为 {current_rev}",
                http_status=409,
                details={"expectedRevision": data["revision"], "currentRevision": current_rev},
            )

        bound_addrs = _device_addresses(dev_row)
        validated_ip = str(policy.validate(data["host"], bound_addresses=bound_addrs))

        other_owners = _find_ip_owners(conn, validated_ip, exclude_device_id=device_id)
        if other_owners:
            raise SSHCollectError(
                "address_reuse_conflict",
                "该 IP 地址同时登记在其他设备上，请先解决地址复用冲突后再绑定 SSH",
                http_status=409,
                details={"otherDeviceIds": other_owners},
            )

        os_obj = _loads_json(dev_row["os_json"], {})
        os_status = classify_device_os_status(os_obj if isinstance(os_obj, dict) else {})
        if not allow_multi_os:
            if os_status == "non_linux":
                raise SSHCollectError(
                    "unsupported_os",
                    "已知非 Linux 设备只需第一层在线观测，禁止绑定 SSH 采集",
                    http_status=422,
                )
            effective_linux_verified = True if os_status == "linux" else data["linuxVerified"]
            if not effective_linux_verified:
                raise SSHCollectError(
                    "linux_verification_required",
                    "当前设备系统未知，请先核实为 Linux 后再勾选确认并登记",
                    http_status=422,
                )
        else:
            effective_linux_verified = True if os_status == "linux" else bool(data["linuxVerified"])

        existing = conn.execute("SELECT * FROM ssh_bindings WHERE device_id = ?", (device_id,)).fetchone()
        if existing is None:
            binding_version = 1
            auto_poll_val = data["autoPollSeconds"] if data["autoPollSeconds"] is not None else 0
            conn.execute(
                """
                INSERT INTO ssh_bindings(
                    device_id, binding_version, host, port, username,
                    expected_fingerprint, expected_host_key_type, linux_verified,
                    auto_poll_seconds, consecutive_failures,
                    status, verified_at, verified_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'active', ?, ?, ?, ?)
                """,
                (
                    device_id, binding_version, validated_ip, data["port"], data["username"],
                    data["expectedFingerprint"], data["expectedHostKeyType"],
                    1 if effective_linux_verified else 0,
                    auto_poll_val,
                    now, verified_by, now, now,
                ),
            )
            action_text = f"登记设备 SSH 只读绑定 {validated_ip}:{data['port']}"
            old_val = None
        else:
            current_bver = int(existing["binding_version"])
            if data["bindingVersion"] is not None and current_bver != data["bindingVersion"]:
                raise SSHCollectError(
                    "binding_version_conflict",
                    f"SSH 绑定版本冲突：期望 bindingVersion={data['bindingVersion']}，当前为 {current_bver}",
                    http_status=409,
                    details={"expectedBindingVersion": data["bindingVersion"], "currentBindingVersion": current_bver},
                )
            binding_version = current_bver + 1
            existing_poll = int(existing["auto_poll_seconds"]) if "auto_poll_seconds" in existing.keys() else 0
            auto_poll_val = data["autoPollSeconds"] if data["autoPollSeconds"] is not None else existing_poll
            old_val = {
                "bindingVersion": current_bver,
                "host": existing["host"],
                "port": int(existing["port"]),
                "username": existing["username"],
                "expectedFingerprint": existing["expected_fingerprint"],
                "expectedHostKeyType": existing["expected_host_key_type"],
                "autoPollSeconds": existing_poll,
                "status": existing["status"],
            }
            conn.execute(
                """
                UPDATE ssh_bindings
                SET binding_version=?, host=?, port=?, username=?,
                    expected_fingerprint=?, expected_host_key_type=?,
                    linux_verified=?, auto_poll_seconds=?, consecutive_failures=0,
                    status='active', verified_at=?,
                    verified_by=?, updated_at=?
                WHERE device_id=? AND binding_version=?
                """,
                (
                    binding_version, validated_ip, data["port"], data["username"],
                    data["expectedFingerprint"], data["expectedHostKeyType"],
                    1 if effective_linux_verified else 0,
                    auto_poll_val,
                    now, verified_by, now, device_id, current_bver,
                ),
            )
            action_text = f"更新/重新确认设备 SSH 只读绑定 {validated_ip}:{data['port']}"

        saved_row = conn.execute("SELECT * FROM ssh_bindings WHERE device_id = ?", (device_id,)).fetchone()
        binding = row_to_binding(saved_row)
        store._record_event(
            conn,
            text=action_text,
            category="ssh_binding",
            device_id=device_id,
            field="sshBinding",
            old_value=old_val,
            new_value={
                "bindingVersion": binding["bindingVersion"],
                "host": binding["host"],
                "port": binding["port"],
                "username": binding["username"],
                "expectedFingerprint": binding["expectedFingerprint"],
                "expectedHostKeyType": binding["expectedHostKeyType"],
                "linuxVerified": binding["linuxVerified"],
                "autoPollSeconds": binding["autoPollSeconds"],
                "status": binding["status"],
            },
            source="ssh-binding",
            observed_at=now,
            at=now,
        )
        return {"binding": binding, "deviceRevision": current_rev}


def delete_ssh_binding(
    store: Any,
    device_id: str,
    *,
    expected_binding_version: int | None = None,
) -> dict[str, Any]:
    """解绑设备的 SSH 目标与指纹记录（不影响既有系统与服务报告历史）。"""
    now = utc_now_iso()
    with store._write_tx() as conn:
        ensure_ssh_schema(conn)
        dev_row = conn.execute("SELECT id FROM devices WHERE id = ?", (device_id,)).fetchone()
        if dev_row is None:
            raise SSHCollectError("not_found", f"设备不存在：{device_id}", http_status=404)
        existing = conn.execute("SELECT * FROM ssh_bindings WHERE device_id = ?", (device_id,)).fetchone()
        if existing is None:
            return {"deleted": False, "deviceId": device_id}
        current_bver = int(existing["binding_version"])
        if expected_binding_version is not None and current_bver != expected_binding_version:
            raise SSHCollectError(
                "binding_version_conflict",
                f"SSH 绑定版本冲突：期望 bindingVersion={expected_binding_version}，当前为 {current_bver}",
                http_status=409,
                details={"expectedBindingVersion": expected_binding_version, "currentBindingVersion": current_bver},
            )
        conn.execute("DELETE FROM ssh_bindings WHERE device_id = ?", (device_id,))
        store._record_event(
            conn,
            text=f"解除设备 SSH 只读绑定 {existing['host']}:{existing['port']}",
            category="ssh_binding",
            device_id=device_id,
            field="sshBinding",
            old_value={"bindingVersion": current_bver, "host": existing["host"], "port": int(existing["port"])},
            new_value=None,
            source="ssh-binding",
            at=now,
        )
        return {"deleted": True, "deviceId": device_id}


def mark_binding_needs_reconfirm(
    store: Any,
    device_id: str,
    *,
    expected_binding_version: int,
    error_code: str,
    summary: str,
) -> None:
    """主机指纹/密钥算法变化后将绑定置为待重新确认，防止盲目重试。"""
    now = utc_now_iso()
    with store._write_tx() as conn:
        ensure_ssh_schema(conn)
        updated = conn.execute(
            """
            UPDATE ssh_bindings
            SET status='needs_reconfirm', last_collect_at=?, last_collect_status='host_key_changed',
                last_collect_code=?, last_collect_summary=?, updated_at=?
            WHERE device_id=? AND binding_version=?
            """,
            (now, error_code[:64], summary[:300], now, device_id, expected_binding_version),
        ).rowcount
        if updated:
            store._record_event(
                conn,
                text="检测到 SSH 主机指纹或密钥算法异动，已暂停绑定并要求重新核对确认",
                category="conflict",
                device_id=device_id,
                field="sshBinding",
                new_value={"status": "needs_reconfirm", "code": error_code[:64]},
                source="linux-ssh",
                at=now,
            )


def record_binding_collect_outcome(
    store: Any,
    device_id: str,
    *,
    expected_binding_version: int,
    status: str,
    code: str | None,
    summary: str,
    observed_at: str | None = None,
    reset_failures: bool = False,
) -> None:
    """记录最近一次 SSH 采集的非敏感状态摘要（不修改 devices.revision）。"""
    ts = observed_at or utc_now_iso()
    now = utc_now_iso()
    with store._write_tx() as conn:
        ensure_ssh_schema(conn)
        if reset_failures:
            conn.execute(
                """
                UPDATE ssh_bindings
                SET last_collect_at=?, last_collect_status=?, last_collect_code=?,
                    last_collect_summary=?, consecutive_failures=0, updated_at=?
                WHERE device_id=? AND binding_version=?
                """,
                (ts, status[:40], code[:64] if code else None, summary[:300], now, device_id, expected_binding_version),
            )
        else:
            conn.execute(
                """
                UPDATE ssh_bindings
                SET last_collect_at=?, last_collect_status=?, last_collect_code=?,
                    last_collect_summary=?, updated_at=?
                WHERE device_id=? AND binding_version=?
                """,
                (ts, status[:40], code[:64] if code else None, summary[:300], now, device_id, expected_binding_version),
            )


def list_auto_poll_bindings(store: Any) -> list[dict[str, Any]]:
    """返回所有启用了后台自动轮询且状态为 active 的 SSH 绑定。"""
    with store._read_conn() as conn:
        if conn is None:
            return []
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ssh_bindings'"
        ).fetchone()
        if exists is None:
            return []
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(ssh_bindings)").fetchall()}
        if "auto_poll_seconds" not in cols:
            return []
        rows = conn.execute(
            "SELECT * FROM ssh_bindings WHERE status = 'active' AND auto_poll_seconds >= ?",
            (AUTO_POLL_MIN_SECONDS,),
        ).fetchall()
        return [row_to_binding(r) for r in rows]


def record_auto_poll_failure(
    store: Any,
    device_id: str,
    *,
    expected_binding_version: int,
    error_code: str,
    summary: str,
    observed_at: str | None = None,
) -> int:
    """递增连续连接失败计数并返回最新值（用于 2 次失败后标记 offline）。"""
    ts = observed_at or utc_now_iso()
    now = utc_now_iso()
    with store._write_tx() as conn:
        ensure_ssh_schema(conn)
        conn.execute(
            """
            UPDATE ssh_bindings
            SET consecutive_failures = consecutive_failures + 1,
                last_collect_at = ?, last_collect_status = 'failed',
                last_collect_code = ?, last_collect_summary = ?, updated_at = ?
            WHERE device_id = ? AND binding_version = ?
            """,
            (ts, error_code[:64], summary[:300], now, device_id, expected_binding_version),
        )
        row = conn.execute(
            "SELECT consecutive_failures FROM ssh_bindings WHERE device_id = ? AND binding_version = ?",
            (device_id, expected_binding_version),
        ).fetchone()
        return int(row["consecutive_failures"]) if row is not None else 0
