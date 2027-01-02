"""在线 SQLite 备份与保留清理脚本（纯标准库 CLI）。

示例：
    python3 -B -m lan.backup_runner --data-dir /opt/lan-panel/data --backup-dir /opt/lan-panel/backups/daily --keep 14
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from typing import Sequence

from .store import InventoryStore

BACKUP_NAME_RE = re.compile(r"^lan-\d{8}T\d{6}Z(?:-\d+)?\.db$")


def _verify_integrity(db_path: Path) -> str:
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return str(row[0]) if row else ""
    finally:
        conn.close()


def _cleanup_sqlite_sidecars(db_path: Path) -> None:
    for suffix in ("-wal", "-shm"):
        try:
            Path(f"{db_path}{suffix}").unlink(missing_ok=True)
        except OSError:
            pass


def _unique_backup_path(backup_dir: Path, now_dt: datetime) -> Path:
    stamp = now_dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    candidate = backup_dir / f"lan-{stamp}.db"
    if not candidate.exists():
        return candidate
    for idx in range(1, 1000):
        numbered = backup_dir / f"lan-{stamp}-{idx}.db"
        if not numbered.exists():
            return numbered
    raise RuntimeError(f"无法为时间戳 {stamp} 分配唯一备份文件名")


def _prune_old_backups(backup_dir: Path, keep: int) -> int:
    entries: list[tuple[int, str, Path]] = []
    for item in backup_dir.iterdir():
        if not BACKUP_NAME_RE.fullmatch(item.name):
            continue
        if item.is_symlink():
            continue
        try:
            st = item.lstat()
        except OSError:
            continue
        if not item.is_file():
            continue
        entries.append((st.st_mtime_ns, item.name, item))
    entries.sort(key=lambda t: (t[0], t[1]), reverse=True)
    to_remove = entries[keep:]
    pruned = 0
    for _, _, target in to_remove:
        try:
            target.unlink()
            pruned += 1
        except FileNotFoundError:
            continue
    return pruned


def run_backup(
    data_dir: Path,
    backup_dir: Path,
    *,
    keep: int = 14,
    now_dt: datetime | None = None,
) -> dict[str, object]:
    if isinstance(keep, bool) or keep < 1:
        raise ValueError("--keep 必须是大于等于 1 的整数")

    resolved_data = Path(data_dir)
    resolved_backup = Path(backup_dir)
    resolved_backup.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(resolved_backup, 0o700)
    except OSError:
        pass

    store = InventoryStore(resolved_data, read_only=True)
    dest = _unique_backup_path(resolved_backup, now_dt or datetime.now(UTC))

    fd, tmp_name = tempfile.mkstemp(prefix=".lan-backup-", suffix=".tmp", dir=str(resolved_backup))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        store.backup_to(tmp_path)
        check = _verify_integrity(tmp_path)
        if check != "ok":
            raise RuntimeError(f"SQLite 完整性校验失败：{check}")
        # 确保备份文件为独立的 DELETE journal 模式且不遗留临时 -wal/-shm 伴生文件。
        norm_conn = sqlite3.connect(str(tmp_path))
        try:
            norm_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            norm_conn.execute("PRAGMA journal_mode=DELETE")
        finally:
            norm_conn.close()
        _cleanup_sqlite_sidecars(tmp_path)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
    except BaseException:
        _cleanup_sqlite_sidecars(tmp_path)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    size_bytes = dest.stat().st_size
    pruned = _prune_old_backups(resolved_backup, keep)
    return {
        "ok": True,
        "backup": str(dest),
        "bytes": int(size_bytes),
        "pruned": int(pruned),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -B -m lan.backup_runner",
        description="使用 SQLite 在线备份 API 生成经完整性校验的备份并按保留数量清理旧文件。",
    )
    parser.add_argument("--data-dir", required=True, help="LAN Panel 数据目录（包含 lan.db）")
    parser.add_argument("--backup-dir", required=True, help="备份输出目录")
    parser.add_argument("--keep", type=int, default=14, help="保留最新备份文件数量（默认 14）")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        result = run_backup(Path(args.data_dir), Path(args.backup_dir), keep=args.keep)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
