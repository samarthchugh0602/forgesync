from __future__ import annotations

import os
from pathlib import Path

from .config import is_excluded
from .hashing import hash_file
from .models import FileMetadata

class SecurityError(Exception):
    """Raised when a path traversal or unsafe symlink is detected."""

def resolve_safe_path(root: Path, rel_path: str) -> Path:
    """Resolve rel_path inside root, preventing path traversal."""
    root_resolved = root.resolve()
    candidate = (root_resolved / rel_path).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise SecurityError(f"Path traversal detected: {rel_path}") from exc
    return candidate

def scan_directory(
    root: Path,
    excludes: list[str],
    errors: list[str] | None = None,
) -> dict[str, FileMetadata]:
    """Recursively scan root and return {rel_posix_path: FileMetadata}."""
    if not root.exists():
        raise FileNotFoundError(f"Directory does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"Not a directory: {root}")

    root_resolved = root.resolve()
    results: dict[str, FileMetadata] = {}

    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        current_dir = Path(dirpath)
        rel_dir = current_dir.relative_to(root_resolved)

# Filter excluded directories in-place
        kept_dirs: list[str] = []
        for d in dirnames:
            d_path = current_dir / d
            rel_d = (rel_dir / d).as_posix()
            if d_path.is_symlink():
                if errors is not None:
                    errors.append(f"Skipped symlink directory: {rel_d}")
                continue
            if is_excluded(rel_d, excludes):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in filenames:
            f_path = current_dir / fname
            rel_f = (rel_dir / fname).as_posix()

            if is_excluded(rel_f, excludes):
                continue

            if f_path.is_symlink():
                try:
                    target = f_path.resolve()
                    target.relative_to(root_resolved)
                except ValueError:
                    if errors is not None:
                        errors.append(f"Blocked external symlink: {rel_f}")
                    continue

            try:
                stat = f_path.stat()
                digest = hash_file(f_path)
                results[rel_f] = FileMetadata(
                    rel_path=rel_f,
                    size=stat.st_size,
                    mtime_ns=stat.st_mtime_ns,
                    sha256=digest,
                )
            except PermissionError as exc:
                if errors is not None:
                    errors.append(f"Permission denied: {rel_f} ({exc})")
            except OSError as exc:
                if errors is not None:
                    errors.append(f"OS error reading {rel_f}: {exc}")

    return results
