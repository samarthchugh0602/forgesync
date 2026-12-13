from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from forgesync.cli import main
from forgesync.engine import run_sync
from forgesync.history import read_history, restore_snapshot
from forgesync.models import ExitCode, SyncConfig
from forgesync.scanner import SecurityError, resolve_safe_path
from forgesync.state import CorruptedStateError, load_state

@pytest.fixture
def sync_env(tmp_path: Path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    meta = tmp_path / ".forgesync"
    left.mkdir()
    right.mkdir()
    config = SyncConfig(left_dir=str(left), right_dir=str(right))
    return left, right, meta, config

def test_new_modified_deleted_unchanged(sync_env):
    left, right, meta, config = sync_env
    (left / "a.txt").write_text("hello", encoding="utf-8")
    (right / "b.txt").write_text("world", encoding="utf-8")

# Initial two-way sync
    res = run_sync(config, meta)
    assert res.copied_to_right == ["a.txt"]
    assert res.copied_to_left == ["b.txt"]
    assert (right / "a.txt").read_text(encoding="utf-8") == "hello"
    assert (left / "b.txt").read_text(encoding="utf-8") == "world"

# Idempotency
    res2 = run_sync(config, meta)
    assert not res2.copied_to_right and not res2.copied_to_left

# Modify on left, delete on right
    (left / "a.txt").write_text("hello v2", encoding="utf-8")
    (right / "b.txt").unlink()
    res3 = run_sync(config, meta)
    assert res3.copied_to_right == ["a.txt"]
    assert res3.deleted_on_left == ["b.txt"]
    assert (right / "a.txt").read_text(encoding="utf-8") == "hello v2"
    assert not (left / "b.txt").exists()

def test_conflict_preservation(sync_env):
    left, right, meta, config = sync_env
    (left / "doc.txt").write_text("base", encoding="utf-8")
    run_sync(config, meta)

    (left / "doc.txt").write_text("left edit", encoding="utf-8")
    (right / "doc.txt").write_text("right edit", encoding="utf-8")

    res = run_sync(config, meta)
    assert res.conflicts == ["doc.txt"]
    assert (left / "doc.txt").read_text(encoding="utf-8") == "left edit"
    assert (right / "doc.txt").read_text(encoding="utf-8") == "right edit"
    assert any(".conflict." in p.name for p in left.iterdir())
    assert any(".conflict." in p.name for p in right.iterdir())

def test_dry_run_integrity(sync_env):
    left, right, meta, config = sync_env
    (left / "x.txt").write_text("data", encoding="utf-8")
    res = run_sync(config, meta, dry_run=True)
    assert res.copied_to_right == ["x.txt"]
    assert not (right / "x.txt").exists()
    assert not (meta / "state.json").exists()

def test_recovery_and_history(sync_env):
    left, right, meta, config = sync_env
    (left / "notes.txt").write_text("v1", encoding="utf-8")
    run_sync(config, meta)

    (left / "notes.txt").write_text("v2", encoding="utf-8")
    run_sync(config, meta)

    entries = read_history(meta)
    backups = [e for e in entries if e.operation == "backup" and e.snapshot_id]
    assert len(backups) == 1
    restore_snapshot(meta, backups[0].snapshot_id, left, "notes.txt")
    assert (left / "notes.txt").read_text(encoding="utf-8") == "v1"

def test_path_traversal_and_external_symlink(sync_env, tmp_path: Path):
    left, right, meta, config = sync_env
    with pytest.raises(SecurityError):
        resolve_safe_path(left, "../escape.txt")

    outside = tmp_path / "secret.txt"
    outside.write_text("topsecret", encoding="utf-8")
    link = left / "bad_link.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks require elevated privileges on this OS")

    res = run_sync(config, meta)
    assert any("Blocked external symlink" in e for e in res.errors)
    assert not (right / "bad_link.txt").exists()

def test_corrupted_state_and_lock(sync_env):
    left, right, meta, config = sync_env
    meta.mkdir(parents=True, exist_ok=True)
    (meta / "state.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(CorruptedStateError):
        load_state(meta)

    (meta / "state.json").unlink()
    (meta / "sync.lock").write_text("99999", encoding="utf-8")
    with pytest.raises(RuntimeError):
        run_sync(config, meta)

def test_large_tree_and_cli(tmp_path: Path, monkeypatch):
    left = tmp_path / "l"
    right = tmp_path / "r"
    left.mkdir()
    right.mkdir()
    for i in range(60):
        sub = left / f"dir_{i % 5}"
        sub.mkdir(exist_ok=True)
        (sub / f"file_{i}.txt").write_text(f"content {i}", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    assert main(["init", str(left), str(right)]) == ExitCode.OK
    assert main(["--json", "sync"]) == ExitCode.OK
    assert main(["verify"]) == ExitCode.OK
    assert main(["status"]) == ExitCode.OK
