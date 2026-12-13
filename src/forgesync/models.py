from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum, IntEnum
from typing import Any

class ExitCode(IntEnum):
    OK = 0
    ERROR = 1
    INVALID_ARGS = 2
    CONFLICTS = 3
    PARTIAL_FAILURE = 4
    CORRUPTED_STATE = 5

class ChangeType(str, Enum):
    NEW = "new"
    MODIFIED = "modified"
    DELETED = "deleted"
    UNCHANGED = "unchanged"

class Side(str, Enum):
    LEFT = "left"
    RIGHT = "right"

@dataclass
class FileMetadata:
    rel_path: str
    size: int
    mtime_ns: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FileMetadata:
        return cls(
            rel_path=str(data["rel_path"]),
            size=int(data["size"]),
            mtime_ns=int(data["mtime_ns"]),
            sha256=str(data["sha256"]),
        )

@dataclass
class SyncConfig:
    left_dir: str
    right_dir: str
    excludes: list[str] = field(default_factory=lambda: [".forgesync", ".git", "__pycache__", "*.tmp"])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SyncConfig:
        return cls(
            left_dir=str(data["left_dir"]),
            right_dir=str(data["right_dir"]),
            excludes=list(data.get("excludes", [])),
        )

@dataclass
class SyncState:
    version: int = 1
    last_sync_utc: str | None = None
    baseline: dict[str, FileMetadata] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "last_sync_utc": self.last_sync_utc,
            "baseline": {k: v.to_dict() for k, v in self.baseline.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SyncState:
        if not isinstance(data, dict) or "baseline" not in data:
            raise ValueError("Invalid state format")
        baseline = {
            k: FileMetadata.from_dict(v)
            for k, v in data["baseline"].items()
        }
        return cls(
            version=int(data.get("version", 1)),
            last_sync_utc=data.get("last_sync_utc"),
            baseline=baseline,
        )

@dataclass
class HistoryEntry:
    timestamp_utc: str
    operation: str
    rel_path: str
    side: str
    sha256: str | None = None
    snapshot_id: str | None = None
    details: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HistoryEntry:
        return cls(**data)

@dataclass
class SyncSummary:
    copied_to_right: list[str] = field(default_factory=list)
    copied_to_left: list[str] = field(default_factory=list)
    deleted_on_right: list[str] = field(default_factory=list)
    deleted_on_left: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    dry_run: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
