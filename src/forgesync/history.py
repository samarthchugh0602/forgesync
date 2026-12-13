from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .models import HistoryEntry
from .scanner import resolve_safe_path

HISTORY_FILE_NAME = "history.jsonl"
SNAPSHOTS_DIR_NAME = "snapshots"

def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def create_snapshot(meta_dir: Path, src_file: Path, sha256: str) -> str:
    """Store a content-addressed snapshot of src_file and return snapshot_id."""
    snap_dir = meta_dir / SNAPSHOTS_DIR_NAME
    snap_dir.mkdir(parents=True, exist_ok=True)
    snapshot_id = sha256[:16]
    dest = snap_dir / snapshot_id
    if not dest.exists():
        fd, tmp_path = tempfile.mkstemp(dir=snap_dir, prefix=".snap_", suffix=".tmp")
        os.close(fd)
        try:
            shutil.copy2(src_file, tmp_path)
            os.replace(tmp_path, dest)
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise
    return snapshot_id

def append_history(meta_dir: Path, entry: HistoryEntry) -> None:
    meta_dir.mkdir(parents=True, exist_ok=True)
    history_file = meta_dir / HISTORY_FILE_NAME
    with history_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry.to_dict()) + "\n")
        f.flush()

def read_history(meta_dir: Path, limit: int | None = None) -> list[HistoryEntry]:
    history_file = meta_dir / HISTORY_FILE_NAME
    if not history_file.exists():
        return []
    entries: list[HistoryEntry] = []
    with history_file.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            entries.append(HistoryEntry.from_dict(json.loads(line)))
    if limit is not None and limit > 0:
        return entries[-limit:]
    return entries

def restore_snapshot(meta_dir: Path, snapshot_id: str, target_root: Path, rel_path: str) -> Path:
    snap_file = meta_dir / SNAPSHOTS_DIR_NAME / snapshot_id
    if not snap_file.exists():
        raise FileNotFoundError(f"Snapshot not found: {snapshot_id}")
    dest = resolve_safe_path(target_root, rel_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=dest.parent, prefix=".restore_", suffix=".tmp")
    os.close(fd)
    try:
        shutil.copy2(snap_file, tmp_path)
        os.replace(tmp_path, dest)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    return dest
