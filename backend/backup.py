"""备份与恢复：SQLite 一致性快照 + 本地配置打包，带 manifest 校验。

设计：
- 备份文件是 zip：manifest.json + data/fundmon.db + config/*.yaml（存在的）；
- manifest 记录文件大小与 sha256、数据库表计数，不含任何金额明细；
- 恢复前先校验格式/路径/校验和/SQLite integrity_check，再自动为当前状态创建
  pre-restore 备份；验证通过后才替换数据库与配置；
- 备份 zip 含个人持仓与交易记录，只能保存在本机/私有云盘，不要提交或公开分享。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__
from .config import Config

BACKUP_FORMAT = "fund-sentinel-backup"
BACKUP_FORMAT_VERSION = 1
CONFIG_FILES = ("config/funds.yaml", "config/strategy.yaml", "config/rules.yaml", "config/settings.yaml")
MAX_ARCHIVE_BYTES = 500 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 300 * 1024 * 1024
REQUIRED_TABLES = {"nav", "txn", "dca_plan", "signal", "rule_state", "run_log"}


class BackupError(ValueError):
    """备份/恢复校验或执行错误。"""


def _db_path(cfg: Config) -> Path:
    p = Path(cfg.db_path)
    return p if p.is_absolute() else (cfg.root / p)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _backup_sqlite(src_path: Path, dst_path: Path) -> None:
    if not src_path.exists():
        raise BackupError(f"数据库不存在：{src_path}")
    src = sqlite3.connect(str(src_path))
    dst = sqlite3.connect(str(dst_path))
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()


def _db_stats(conn: sqlite3.Connection) -> dict[str, int]:
    stats: dict[str, int] = {}
    for table in ("nav", "txn", "dca_plan", "signal", "rule_state", "run_log", "strategy_trigger_event"):
        try:
            stats[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        except sqlite3.Error:
            stats[table] = 0
    return stats


def _unique_path(folder: Path, name: str) -> Path:
    candidate = folder / name
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for i in range(2, 1000):
        candidate = folder / f"{stem}-{i}{suffix}"
        if not candidate.exists():
            return candidate
    raise BackupError("无法生成不重复的备份文件名")


def create_backup(cfg: Config, output: Path | str | None = None, label: str = "auto") -> dict[str, Any]:
    """创建备份 zip，返回 {"path", "name", "size", "manifest"}。"""
    db_path = _db_path(cfg)
    if not db_path.exists():
        raise BackupError(f"数据库不存在，无法备份：{db_path}")
    now = datetime.now()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    prefix = "fund-sentinel-pre-restore" if label == "pre-restore" else "fund-sentinel"
    if output is not None:
        out_path = Path(output)
        if not out_path.is_absolute():
            out_path = cfg.root / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        folder = cfg.root / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        out_path = _unique_path(folder, f"{prefix}-{stamp}.zip")

    with tempfile.TemporaryDirectory(prefix="fs-backup-") as tmp:
        tmp_dir = Path(tmp)
        tmp_db = tmp_dir / "fundmon.db"
        _backup_sqlite(db_path, tmp_db)

        conn = sqlite3.connect(str(tmp_db))
        try:
            stats = _db_stats(conn)
            integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
        finally:
            conn.close()
        if integrity != "ok":
            raise BackupError(f"数据库一致性检查未通过：{integrity}")

        files: dict[str, dict[str, Any]] = {}
        payloads: dict[str, bytes] = {}
        for rel in CONFIG_FILES:
            src = cfg.root / rel
            if src.is_file():
                data = src.read_bytes()
                payloads[rel] = data
                files[rel] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        db_bytes = tmp_db.read_bytes()
        payloads["data/fundmon.db"] = db_bytes
        files["data/fundmon.db"] = {"size": len(db_bytes), "sha256": hashlib.sha256(db_bytes).hexdigest()}

        manifest = {
            "format": BACKUP_FORMAT,
            "format_version": BACKUP_FORMAT_VERSION,
            "app_version": __version__,
            "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "label": label,
            "files": files,
            "stats": stats,
            "note": "备份包含个人持仓、交易与策略配置，请仅保存在本机或私有位置，不要提交/公开分享。",
        }
        tmp_zip = tmp_dir / "backup.zip"
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            for rel, data in payloads.items():
                zf.writestr(rel, data)
        shutil.copy2(tmp_zip, out_path)

    return {
        "path": str(out_path),
        "name": out_path.name,
        "size": out_path.stat().st_size,
        "manifest": manifest,
    }


def _safe_member(name: str) -> bool:
    if not name or name.startswith(("/", "\\")) or "\\" in name:
        return False
    parts = Path(name).parts
    if any(p in ("..", "") for p in parts):
        return False
    if len(parts) > 1 and parts[0] == "":
        return False
    return name in ("manifest.json", "data/fundmon.db") or (name.startswith("config/") and name.endswith(".yaml"))


def _extract_validated(archive: Path | str, dest: Path) -> dict[str, Any]:
    path = Path(archive)
    if not path.exists() or not path.is_file():
        raise BackupError(f"备份文件不存在：{path}")
    if path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise BackupError("备份文件过大，拒绝处理")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise BackupError("不是有效的 zip 备份文件") from exc
    with zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        if len(names) != len(set(names)):
            raise BackupError("备份包含重名条目")
        total_size = sum(i.file_size for i in infos)
        if total_size > MAX_UNCOMPRESSED_BYTES:
            raise BackupError("备份解压后体积过大，拒绝处理")
        for info in infos:
            if not _safe_member(info.filename):
                raise BackupError(f"备份包含不允许的路径：{info.filename}")
            # 拒绝符号链接/设备文件
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode and stat.S_ISLNK(mode):
                raise BackupError(f"备份包含符号链接：{info.filename}")
        if "manifest.json" not in names or "data/fundmon.db" not in names:
            raise BackupError("备份缺少 manifest.json 或数据库文件")
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise BackupError("manifest.json 损坏") from exc
        if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT:
            raise BackupError("不是基金哨兵备份文件")
        if int(manifest.get("format_version") or 0) != BACKUP_FORMAT_VERSION:
            raise BackupError(f"不支持的备份格式版本：{manifest.get('format_version')}")
        files = manifest.get("files")
        if not isinstance(files, dict) or "data/fundmon.db" not in files:
            raise BackupError("manifest 缺少文件清单")
        extra = set(names) - set(files) - {"manifest.json"}
        if extra:
            raise BackupError(f"备份包含清单外文件：{', '.join(sorted(extra)[:3])}")
        for rel, meta in files.items():
            if rel not in names:
                raise BackupError(f"备份缺少清单文件：{rel}")
            raw = zf.read(rel)
            if len(raw) != int(meta.get("size", -1)):
                raise BackupError(f"文件大小校验失败：{rel}")
            if hashlib.sha256(raw).hexdigest() != meta.get("sha256"):
                raise BackupError(f"文件校验和不匹配：{rel}")
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)

    # 校验数据库完整性和必要表
    db_file = dest / "data" / "fundmon.db"
    try:
        conn = sqlite3.connect(str(db_file))
        try:
            integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
            tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise BackupError(f"备份数据库无法打开：{exc}") from exc
    if integrity != "ok":
        raise BackupError(f"备份数据库完整性检查失败：{integrity}")
    missing_tables = REQUIRED_TABLES - tables
    if missing_tables:
        raise BackupError(f"备份数据库缺少必要表：{', '.join(sorted(missing_tables))}")
    return manifest


def inspect_backup(archive: Path | str) -> dict[str, Any]:
    """只校验备份并返回 manifest（不修改任何现有数据）。"""
    with tempfile.TemporaryDirectory(prefix="fs-verify-") as tmp:
        return _extract_validated(archive, Path(tmp))


def restore_backup(archive: Path | str, cfg: Config, create_safety_backup: bool = True) -> dict[str, Any]:
    """校验并恢复备份；恢复前默认自动创建 pre-restore 备份。返回恢复摘要。"""
    with tempfile.TemporaryDirectory(prefix="fs-restore-") as tmp:
        tmp_dir = Path(tmp)
        manifest = _extract_validated(archive, tmp_dir)
        db_path = _db_path(cfg)
        safety = None
        if create_safety_backup and db_path.exists():
            safety = create_backup(cfg, label="pre-restore")

        restored: list[str] = []
        # 先替换数据库（同目录临时文件 + os.replace，原子替换）
        db_path.parent.mkdir(parents=True, exist_ok=True)
        staged_db = db_path.with_name(db_path.name + ".restore.tmp")
        shutil.copy2(tmp_dir / "data" / "fundmon.db", staged_db)
        os.replace(staged_db, db_path)
        for suffix in ("-wal", "-shm"):
            extra = Path(str(db_path) + suffix)
            if extra.exists():
                try:
                    extra.unlink()
                except OSError:
                    pass
        restored.append("data/fundmon.db")

        restored_configs: list[str] = []
        for rel in CONFIG_FILES:
            src = tmp_dir / rel
            if not src.is_file():
                continue
            dst = cfg.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            staged = dst.with_name(dst.name + ".restore.tmp")
            shutil.copy2(src, staged)
            os.replace(staged, dst)
            restored_configs.append(rel)
            restored.append(rel)

        return {
            "archive": str(Path(archive)),
            "pre_backup": safety["path"] if safety else None,
            "restored": restored,
            "configs": restored_configs,
            "manifest": manifest,
        }


def read_backup_bytes(path: Path | str) -> bytes:
    return Path(path).read_bytes()