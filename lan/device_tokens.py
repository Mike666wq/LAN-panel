"""设备级只读采集令牌（Schema v5）生成、SHA-256 哈希、校验与存储混入。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from typing import Any
from uuid import uuid4

from .schema import APIError, check_known_keys, clean_enum, clean_str, utc_now_iso

DEVICE_TOKEN_PREFIX = "lan_dev_"
DEVICE_TOKEN_SCOPE_REPORT = "report"
DEVICE_TOKEN_SCOPES = frozenset({DEVICE_TOKEN_SCOPE_REPORT})
DEVICE_TOKEN_CREATE_KEYS = frozenset({"label", "scope"})

DEVICE_TOKENS_SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS device_tokens (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    scope TEXT NOT NULL DEFAULT 'report',
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_device_tokens_device ON device_tokens(device_id, created_at DESC);
"""


def ensure_device_tokens_schema(conn: sqlite3.Connection) -> None:
    """幂等创建 schema v5 设备采集令牌表。"""
    for statement in DEVICE_TOKENS_SCHEMA_V5.split(";"):
        stmt = statement.strip()
        if stmt:
            conn.execute(stmt)


def generate_device_token() -> str:
    """生成带前缀的高熵设备级采集令牌（仅在创建响应中返回一次明文）。"""
    return f"{DEVICE_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"


def hash_device_token(token: str) -> str:
    """返回采集令牌的 SHA-256 十六进制摘要（数据库只存储哈希）。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_device_token_format(token: str | None) -> bool:
    """判断是否符合设备级采集令牌格式。"""
    if not token or not token.startswith(DEVICE_TOKEN_PREFIX):
        return False
    if len(token) < len(DEVICE_TOKEN_PREFIX) + 16:
        return False
    return not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in token)


def verify_device_token_hash(token: str, expected_hash: str) -> bool:
    """常数时间校验令牌哈希是否匹配。"""
    if not isinstance(token, str) or not isinstance(expected_hash, str):
        return False
    if len(expected_hash) != 64:
        return False
    actual = hash_device_token(token).encode("ascii")
    expected = expected_hash.lower().encode("ascii")
    return hmac.compare_digest(actual, expected)


def _row_to_token_record(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "deviceId": row["device_id"],
        "label": row["label"],
        "scope": row["scope"],
        "createdAt": row["created_at"],
        "lastUsedAt": row["last_used_at"],
        "revokedAt": row["revoked_at"],
    }


class DeviceTokensMixin:
    """面向设备级只读采集令牌的持久化操作混入（依赖 InventoryStore 基类方法）。"""

    def create_device_token(self, device_id: str, payload: Any) -> dict[str, Any]:
        obj = check_known_keys(payload, DEVICE_TOKEN_CREATE_KEYS, "body")
        label = clean_str(obj.get("label"), "label", required=True, max_len=120)
        assert label is not None
        scope = clean_enum(obj.get("scope"), DEVICE_TOKEN_SCOPES, "scope", default=DEVICE_TOKEN_SCOPE_REPORT)
        token_plaintext = generate_device_token()
        token_hash = hash_device_token(token_plaintext)
        token_id = f"dtok-{uuid4().hex[:12]}"
        now = utc_now_iso()

        with self._write_tx() as conn:
            self._get_device_row(conn, device_id)
            conn.execute(
                """
                INSERT INTO device_tokens(
                    id, device_id, label, token_hash, scope, created_at, last_used_at, revoked_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)
                """,
                (token_id, device_id, label, token_hash, scope, now),
            )
            self._record_event(
                conn,
                text=f"创建设备采集令牌「{label}」（作用域：{scope}）",
                category="security",
                device_id=device_id,
                field="device_token",
                new_value={"id": token_id, "label": label, "scope": scope},
                source="admin",
                at=now,
            )
            row = conn.execute("SELECT * FROM device_tokens WHERE id = ?", (token_id,)).fetchone()
            record = _row_to_token_record(row)
        return {"ok": True, "token": token_plaintext, "record": record}

    def list_device_tokens(self, device_id: str) -> list[dict[str, Any]]:
        with self._read_conn() as conn:
            if conn is None:
                return []
            self._get_device_row(conn, device_id)
            rows = conn.execute(
                """
                SELECT id, device_id, label, scope, created_at, last_used_at, revoked_at
                FROM device_tokens
                WHERE device_id = ?
                ORDER BY created_at DESC, id DESC
                """,
                (device_id,),
            ).fetchall()
            return [_row_to_token_record(r) for r in rows]

    def revoke_device_token(self, device_id: str, token_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self._write_tx() as conn:
            self._get_device_row(conn, device_id)
            row = conn.execute(
                "SELECT * FROM device_tokens WHERE id = ? AND device_id = ?",
                (token_id, device_id),
            ).fetchone()
            if row is None:
                raise APIError(404, f"采集令牌不存在：{token_id}", code="not_found")
            if row["revoked_at"] is not None:
                return {"ok": True, "revoked": True, "id": token_id, "revokedAt": row["revoked_at"]}
            conn.execute(
                "UPDATE device_tokens SET revoked_at = ? WHERE id = ? AND device_id = ?",
                (now, token_id, device_id),
            )
            self._record_event(
                conn,
                text=f"撤销设备采集令牌「{row['label']}」",
                category="security",
                device_id=device_id,
                field="device_token",
                old_value={"id": token_id, "label": row["label"], "revokedAt": None},
                new_value={"id": token_id, "label": row["label"], "revokedAt": now},
                source="admin",
                at=now,
            )
            return {"ok": True, "revoked": True, "id": token_id, "revokedAt": now}

    def verify_device_token_exists_active(self, token: str) -> dict[str, Any]:
        """校验采集令牌是否存在且未撤销（不更新 last_used_at，不校验设备归属）。"""
        if not is_device_token_format(token):
            raise APIError(
                401,
                "采集令牌无效",
                code="unauthorized",
                headers={"WWW-Authenticate": 'Bearer realm="lan-panel"'},
            )
        token_hash = hash_device_token(token)
        with self._read_conn() as conn:
            if conn is None:
                raise APIError(
                    401,
                    "采集令牌无效",
                    code="unauthorized",
                    headers={"WWW-Authenticate": 'Bearer realm="lan-panel"'},
                )
            row = conn.execute(
                """
                SELECT id, device_id, label, token_hash, scope, created_at, last_used_at, revoked_at
                FROM device_tokens
                WHERE token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if (
                row is None
                or row["revoked_at"] is not None
                or not verify_device_token_hash(token, row["token_hash"])
            ):
                raise APIError(
                    401,
                    "采集令牌无效或已撤销",
                    code="unauthorized",
                    headers={"WWW-Authenticate": 'Bearer realm="lan-panel"'},
                )
            return _row_to_token_record(row)

    def verify_and_touch_device_token(self, token: str, target_device_id: str) -> dict[str, Any]:
        """校验采集令牌有效性、撤销状态、作用域与目标设备 ID，并在通过后更新 last_used_at。"""
        if not is_device_token_format(token):
            raise APIError(
                401,
                "采集令牌无效",
                code="unauthorized",
                headers={"WWW-Authenticate": 'Bearer realm="lan-panel"'},
            )
        token_hash = hash_device_token(token)
        now = utc_now_iso()
        with self._write_tx() as conn:
            row = conn.execute(
                """
                SELECT id, device_id, label, token_hash, scope, created_at, last_used_at, revoked_at
                FROM device_tokens
                WHERE token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if (
                row is None
                or row["revoked_at"] is not None
                or not verify_device_token_hash(token, row["token_hash"])
            ):
                raise APIError(
                    401,
                    "采集令牌无效或已撤销",
                    code="unauthorized",
                    headers={"WWW-Authenticate": 'Bearer realm="lan-panel"'},
                )
            if row["device_id"] != target_device_id:
                raise APIError(
                    403,
                    "采集令牌无权写入其他设备",
                    code="device_token_scope_mismatch",
                )
            if row["scope"] != DEVICE_TOKEN_SCOPE_REPORT:
                raise APIError(
                    403,
                    "采集令牌作用域不支持上报",
                    code="device_token_scope_mismatch",
                )
            conn.execute(
                "UPDATE device_tokens SET last_used_at = ? WHERE id = ?",
                (now, row["id"]),
            )
            record = _row_to_token_record(row)
            record["lastUsedAt"] = now
            return record
