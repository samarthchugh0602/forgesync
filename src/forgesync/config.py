from __future__ import annotations

import fnmatch
import json
import os
import tempfile
from pathlib import Path

from .models import SyncConfig

META_DIR_NAME = ".forgesync"
CONFIG_FILE_NAME = "config.json"

def get_meta_dir(root: Path) -> Path:
    return root / META_DIR_NAME

def save_config(meta_dir: Path, config: SyncConfig) -> None:
    meta_dir.mkdir(parents=True, exist_ok=True)
    target = meta_dir / CONFIG_FILE_NAME
    fd, tmp_path = tempfile.mkstemp(dir=meta_dir, prefix=".config_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config.to_dict(), f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

def load_config(config_path: Path) -> SyncConfig:
    if not config_path.exists():
        raise FileNotFoundError(f"Config not found: {config_path}")
    with config_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return SyncConfig.from_dict(data)

def is_excluded(rel_path: str, excludes: list[str]) -> bool:
    parts = Path(rel_path).parts
    for pattern in excludes:
        if fnmatch.fnmatch(rel_path, pattern):
            return True
        if any(fnmatch.fnmatch(part, pattern) for part in parts):
            return True
    return False
