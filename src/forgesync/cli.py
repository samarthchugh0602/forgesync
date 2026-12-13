from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import get_meta_dir, load_config, save_config
from .engine import compute_status, run_sync
from .history import read_history, restore_snapshot
from .models import ExitCode, SyncConfig
from .scanner import scan_directory
from .state import CorruptedStateError, load_state

def _resolve_config_and_meta(args: argparse.Namespace) -> tuple[SyncConfig, Path]:
    if args.config:
        cfg_path = Path(args.config).resolve()
        meta_dir = cfg_path.parent
    else:
        meta_dir = get_meta_dir(Path.cwd())
        cfg_path = meta_dir / "config.json"
    config = load_config(cfg_path)
    if getattr(args, "exclude", None):
        config.excludes.extend(args.exclude)
    return config, meta_dir

def cmd_init(args: argparse.Namespace) -> int:
    left = Path(args.left).resolve()
    right = Path(args.right).resolve()
    if not left.is_dir() or not right.is_dir():
        print("Error: Both left and right paths must be existing directories.", file=sys.stderr)
        return ExitCode.INVALID_ARGS

    meta_dir = Path(args.config).resolve().parent if args.config else get_meta_dir(Path.cwd())
    config = SyncConfig(left_dir=str(left), right_dir=str(right))
    if args.exclude:
        config.excludes.extend(args.exclude)
    save_config(meta_dir, config)

    if args.json:
        print(json.dumps({"status": "initialized", "meta_dir": str(meta_dir), "config": config.to_dict()}, indent=2))
    else:
        print(f"Initialized ForgeSync in {meta_dir}")
    return ExitCode.OK

def cmd_sync(args: argparse.Namespace) -> int:
    config, meta_dir = _resolve_config_and_meta(args)
    summary = run_sync(config, meta_dir, dry_run=args.dry_run)

    if args.json:
        print(json.dumps(summary.to_dict(), indent=2))
    else:
        prefix = "[DRY-RUN] " if args.dry_run else ""
        print(f"{prefix}Sync complete:")
        print(f"  Copied -> right: {len(summary.copied_to_right)}")
        print(f"  Copied -> left:  {len(summary.copied_to_left)}")
        print(f"  Deleted right:   {len(summary.deleted_on_right)}")
        print(f"  Deleted left:    {len(summary.deleted_on_left)}")
        print(f"  Conflicts:       {len(summary.conflicts)}")
        if summary.errors:
            print(f"  Errors:          {len(summary.errors)}")
            for err in summary.errors:
                print(f"    - {err}", file=sys.stderr)

    if summary.conflicts:
        return ExitCode.CONFLICTS
    if summary.errors:
        return ExitCode.PARTIAL_FAILURE
    return ExitCode.OK

def cmd_status(args: argparse.Namespace) -> int:
    config, meta_dir = _resolve_config_and_meta(args)
    statuses, errors = compute_status(config, meta_dir)
    if args.json:
        out = {
            "changes": {k: [v[0].value, v[1].value] for k, v in statuses.items()},
            "errors": errors,
        }
        print(json.dumps(out, indent=2))
    else:
        if not statuses:
            print("Directories are in sync.")
        else:
            for rel, (l_chg, r_chg) in statuses.items():
                print(f"  {rel}: left={l_chg.value}, right={r_chg.value}")
    return ExitCode.PARTIAL_FAILURE if errors else ExitCode.OK

def cmd_history(args: argparse.Namespace) -> int:
    _, meta_dir = _resolve_config_and_meta(args)
    entries = read_history(meta_dir, limit=args.limit)
    if args.json:
        print(json.dumps([e.to_dict() for e in entries], indent=2))
    else:
        if not entries:
            print("No history recorded.")
        for e in entries:
            snap = f" [snapshot={e.snapshot_id}]" if e.snapshot_id else ""
            print(f"{e.timestamp_utc} | {e.operation} | {e.side} | {e.rel_path}{snap}")
    return ExitCode.OK

def cmd_restore(args: argparse.Namespace) -> int:
    config, meta_dir = _resolve_config_and_meta(args)
    target_root = Path(config.left_dir if args.side == "left" else config.right_dir)
    restored = restore_snapshot(meta_dir, args.snapshot_id, target_root, args.path)
    if args.json:
        print(json.dumps({"restored": str(restored), "snapshot_id": args.snapshot_id}, indent=2))
    else:
        print(f"Restored {args.path} to {args.side} from snapshot {args.snapshot_id}")
    return ExitCode.OK

def cmd_verify(args: argparse.Namespace) -> int:
    config, meta_dir = _resolve_config_and_meta(args)
    state = load_state(meta_dir)
    errors: list[str] = []
    left_files = scan_directory(Path(config.left_dir), config.excludes, errors)
    right_files = scan_directory(Path(config.right_dir), config.excludes, errors)

    mismatches: list[str] = []
    for rel, base in state.baseline.items():
        l_f = left_files.get(rel)
        r_f = right_files.get(rel)
        if not l_f or not r_f or l_f.sha256 != base.sha256 or r_f.sha256 != base.sha256:
            mismatches.append(rel)

    ok = not mismatches and not errors
    if args.json:
        print(json.dumps({"verified": ok, "mismatches": mismatches, "errors": errors}, indent=2))
    else:
        if ok:
            print("Verification passed: baseline matches both directories.")
        else:
            print(f"Verification failed: {len(mismatches)} mismatch(es), {len(errors)} error(s).")
    return ExitCode.OK if ok else ExitCode.ERROR

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="forgesync", description="Local-first directory synchronization CLI")
    parser.add_argument("--config", help="Path to config.json")
    parser.add_argument("--exclude", action="append", default=[], help="Glob pattern to exclude")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--verbose", action="store_true", help="Verbose output")

    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize ForgeSync for two directories")
    p_init.add_argument("left", help="Left directory path")
    p_init.add_argument("right", help="Right directory path")
    p_init.set_defaults(func=cmd_init)

    p_sync = sub.add_parser("sync", help="Synchronize directories")
    p_sync.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files")
    p_sync.set_defaults(func=cmd_sync)

    p_status = sub.add_parser("status", help="Show pending changes")
    p_status.set_defaults(func=cmd_status)

    p_hist = sub.add_parser("history", help="Show operation history")
    p_hist.add_argument("--limit", type=int, default=50, help="Max entries to show")
    p_hist.set_defaults(func=cmd_history)

    p_rest = sub.add_parser("restore", help="Restore a file from snapshot")
    p_rest.add_argument("snapshot_id", help="Snapshot ID from history")
    p_rest.add_argument("path", help="Relative file path")
    p_rest.add_argument("--side", choices=["left", "right"], default="left", help="Target side")
    p_rest.set_defaults(func=cmd_restore)

    p_ver = sub.add_parser("verify", help="Verify baseline integrity")
    p_ver.set_defaults(func=cmd_verify)

    return parser

def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except CorruptedStateError as exc:
        print(f"State error: {exc}", file=sys.stderr)
        return ExitCode.CORRUPTED_STATE
    except FileNotFoundError as exc:
        print(f"Not found: {exc}", file=sys.stderr)
        return ExitCode.INVALID_ARGS
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return ExitCode.ERROR

if __name__ == "__main__":
    sys.exit(main())
