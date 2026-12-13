from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .models import SyncState

STATE_FILE_NAME = "state.json"
LOCK_FILE_NAME = "sync.lock"

class CorruptedStateError(Exception):
    """Raised when state.json is unreadable or invalid."""

def load_state(meta_dir: Path) -> SyncState:
    state_file = meta_dir / STATE_FILE_NAME
    if not state_file.exists():
        return SyncState()
    try:
        with state_file.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return SyncState.from_dict(data)
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise CorruptedStateError(f"Corrupted state file {state_file}: {exc}") from exc

def save_state(meta_dir: Path, state: SyncState) -> None:
    meta_dir.mkdir(parents=True, exist_ok=True)
    target = meta_dir / STATE_FILE_NAME
    fd, tmp_path = tempfile.mkstemp(dir=meta_dir, prefix=".state_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state.to_dict(), f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

def acquire_lock(meta_dir: Path) -> Path:
    meta_dir.mkdir(parents=True, exist_ok=True)
    lock_file = meta_dir / LOCK_FILE_NAME
    if lock_file.exists():
        raise RuntimeError(f"Sync lock exists ({lock_file}). Previous sync may have been interrupted.")
    lock_file.write_text(str(os.getpid()), encoding="utf-8")
    return lock_file

def release_lock(lock_file: Path) -> None:
    if lock_file.exists():
        lock_file.unlink()
