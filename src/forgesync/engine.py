from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .history import append_history, create_snapshot, utc_now_iso
from .models import (
    ChangeType,
    FileMetadata,
    HistoryEntry,
    Side,
    SyncConfig,
    SyncState,
    SyncSummary,
)
from .scanner import resolve_safe_path, scan_directory
from .state import acquire_lock, load_state, release_lock, save_state

def classify_change(
    current: FileMetadata | None,
    baseline: FileMetadata | None,
) -> ChangeType:
    if baseline is None and current is None:
        return ChangeType.UNCHANGED
    if baseline is None and current is not None:
        return ChangeType.NEW
    if baseline is not None and current is None:
        return ChangeType.DELETED
    assert baseline is not None and current is not None
    if current.sha256 != baseline.sha256:
        return ChangeType.MODIFIED
    return ChangeType.UNCHANGED

def atomic_copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=dest.parent, prefix=".sync_", suffix=".tmp")
    os.close(fd)
    try:
        shutil.copy2(src, tmp_path)
        os.replace(tmp_path, dest)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

def _conflict_path(rel_path: str, side: Side, stamp: str) -> str:
    p = Path(rel_path)
    return str(p.with_name(f"{p.stem}.conflict.{stamp}.{side.value}{p.suffix}")).replace("\\", "/")

def compute_status(
    config: SyncConfig,
    meta_dir: Path,
) -> tuple[dict[str, tuple[ChangeType, ChangeType]], list[str]]:
    errors: list[str] = []
    state = load_state(meta_dir)
    left_files = scan_directory(Path(config.left_dir), config.excludes, errors)
    right_files = scan_directory(Path(config.right_dir), config.excludes, errors)

    all_paths = sorted(set(state.baseline) | set(left_files) | set(right_files))
    statuses: dict[str, tuple[ChangeType, ChangeType]] = {}
    for rel in all_paths:
        l_chg = classify_change(left_files.get(rel), state.baseline.get(rel))
        r_chg = classify_change(right_files.get(rel), state.baseline.get(rel))
        if l_chg != ChangeType.UNCHANGED or r_chg != ChangeType.UNCHANGED:
            statuses[rel] = (l_chg, r_chg)
    return statuses, errors

def run_sync(
    config: SyncConfig,
    meta_dir: Path,
    dry_run: bool = False,
) -> SyncSummary:
    summary = SyncSummary(dry_run=dry_run)
    left_root = Path(config.left_dir)
    right_root = Path(config.right_dir)

    lock_file: Path | None = None
    if not dry_run:
        lock_file = acquire_lock(meta_dir)

    try:
        state = load_state(meta_dir)
        left_files = scan_directory(left_root, config.excludes, summary.errors)
        right_files = scan_directory(right_root, config.excludes, summary.errors)

        all_paths = sorted(set(state.baseline) | set(left_files) | set(right_files))
        new_baseline: dict[str, FileMetadata] = dict(state.baseline)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

        for rel in all_paths:
            base = state.baseline.get(rel)
            l_meta = left_files.get(rel)
            r_meta = right_files.get(rel)

            l_chg = classify_change(l_meta, base)
            r_chg = classify_change(r_meta, base)

# Both unchanged
            if l_chg == ChangeType.UNCHANGED and r_chg == ChangeType.UNCHANGED:
                continue

# Identical content on both sides (e.g., both added/modified identically)
            if l_meta and r_meta and l_meta.sha256 == r_meta.sha256:
                new_baseline[rel] = l_meta
                continue

# Left only changed -> propagate to Right
            if l_chg in (ChangeType.NEW, ChangeType.MODIFIED) and r_chg == ChangeType.UNCHANGED:
                assert l_meta is not None
                if not dry_run:
                    src = resolve_safe_path(left_root, rel)
                    dest = resolve_safe_path(right_root, rel)
                    if dest.exists() and r_meta is not None:
                        snap_id = create_snapshot(meta_dir, dest, r_meta.sha256)
                        append_history(meta_dir, HistoryEntry(utc_now_iso(), "backup", rel, Side.RIGHT.value, r_meta.sha256, snap_id))
                    atomic_copy(src, dest)
                    append_history(meta_dir, HistoryEntry(utc_now_iso(), "copy_to_right", rel, Side.LEFT.value, l_meta.sha256))
                    new_baseline[rel] = l_meta
                summary.copied_to_right.append(rel)
                continue

# Right only changed -> propagate to Left
            if r_chg in (ChangeType.NEW, ChangeType.MODIFIED) and l_chg == ChangeType.UNCHANGED:
                assert r_meta is not None
                if not dry_run:
                    src = resolve_safe_path(right_root, rel)
                    dest = resolve_safe_path(left_root, rel)
                    if dest.exists() and l_meta is not None:
                        snap_id = create_snapshot(meta_dir, dest, l_meta.sha256)
                        append_history(meta_dir, HistoryEntry(utc_now_iso(), "backup", rel, Side.LEFT.value, l_meta.sha256, snap_id))
                    atomic_copy(src, dest)
                    append_history(meta_dir, HistoryEntry(utc_now_iso(), "copy_to_left", rel, Side.RIGHT.value, r_meta.sha256))
                    new_baseline[rel] = r_meta
                summary.copied_to_left.append(rel)
                continue

# Left deleted, Right unchanged -> delete Right
            if l_chg == ChangeType.DELETED and r_chg == ChangeType.UNCHANGED:
                if not dry_run:
                    dest = resolve_safe_path(right_root, rel)
                    if dest.exists() and r_meta is not None:
                        snap_id = create_snapshot(meta_dir, dest, r_meta.sha256)
                        append_history(meta_dir, HistoryEntry(utc_now_iso(), "delete_right", rel, Side.RIGHT.value, r_meta.sha256, snap_id))
                        dest.unlink()
                    new_baseline.pop(rel, None)
                summary.deleted_on_right.append(rel)
                continue

# Right deleted, Left unchanged -> delete Left
            if r_chg == ChangeType.DELETED and l_chg == ChangeType.UNCHANGED:
                if not dry_run:
                    dest = resolve_safe_path(left_root, rel)
                    if dest.exists() and l_meta is not None:
                        snap_id = create_snapshot(meta_dir, dest, l_meta.sha256)
                        append_history(meta_dir, HistoryEntry(utc_now_iso(), "delete_left", rel, Side.LEFT.value, l_meta.sha256, snap_id))
                        dest.unlink()
                    new_baseline.pop(rel, None)
                summary.deleted_on_left.append(rel)
                continue

# Both deleted
            if l_chg == ChangeType.DELETED and r_chg == ChangeType.DELETED:
                if not dry_run:
                    new_baseline.pop(rel, None)
                continue

# Conflict: both sides modified or one modified while other deleted
            summary.conflicts.append(rel)
            if not dry_run:
                if l_meta is not None:
                    l_src = resolve_safe_path(left_root, rel)
                    l_conf = _conflict_path(rel, Side.LEFT, stamp)
                    atomic_copy(l_src, resolve_safe_path(right_root, l_conf))
                    snap_l = create_snapshot(meta_dir, l_src, l_meta.sha256)
                    append_history(meta_dir, HistoryEntry(utc_now_iso(), "conflict_preserve", rel, Side.LEFT.value, l_meta.sha256, snap_l, f"saved as {l_conf}"))
                if r_meta is not None:
                    r_src = resolve_safe_path(right_root, rel)
                    r_conf = _conflict_path(rel, Side.RIGHT, stamp)
                    atomic_copy(r_src, resolve_safe_path(left_root, r_conf))
                    snap_r = create_snapshot(meta_dir, r_src, r_meta.sha256)
                    append_history(meta_dir, HistoryEntry(utc_now_iso(), "conflict_preserve", rel, Side.RIGHT.value, r_meta.sha256, snap_r, f"saved as {r_conf}"))

        if not dry_run:
            state.baseline = new_baseline
            state.last_sync_utc = utc_now_iso()
            save_state(meta_dir, state)

        return summary
    finally:
        if lock_file is not None:
            release_lock(lock_file)
