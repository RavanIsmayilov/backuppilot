from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath

from backuppilot.domain.enums import ChangeType, EntryType, SnapshotState


@dataclass(frozen=True, slots=True)
class FileIdentity:
    size: int
    mtime_ns: int


@dataclass(frozen=True, slots=True)
class Entry:
    path: PurePosixPath
    type: EntryType
    size: int
    mtime_ns: int
    mode: int
    sha256: str | None = None
    link_target: str | None = None


@dataclass(frozen=True, slots=True)
class Snapshot:
    id: str
    name: str | None
    created_at: str
    source: str
    state: SnapshotState
    file_count: int
    logical_size: int
    newly_stored_size: int
    reused_object_count: int
    manifest_path: str
    manifest_sha256: str


@dataclass(frozen=True, slots=True)
class Change:
    type: ChangeType
    path: PurePosixPath
    old_path: PurePosixPath | None = None
    old_sha256: str | None = None
    new_sha256: str | None = None
    size: int = 0


@dataclass(frozen=True, slots=True)
class BackupPlan:
    source: str
    entries: tuple[Entry, ...]
    previous_snapshot_id: str | None
    changes: tuple[Change, ...]
    logical_size: int
    new_hashes: frozenset[str]


@dataclass(frozen=True, slots=True)
class RestoreItem:
    entry: Entry
    destination: PurePosixPath


@dataclass(frozen=True, slots=True)
class RestorePlan:
    snapshot_id: str
    root: PurePosixPath
    items: tuple[RestoreItem, ...]
    conflicts: tuple[PurePosixPath, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class VerificationIssue:
    code: str
    detail: str
    snapshot_id: str | None = None
    path: str | None = None


@dataclass(frozen=True, slots=True)
class RetentionPolicy:
    keep_last: int = 0
    keep_newer_days: int = 0
    keep_named: bool = True
    keep_daily: int = 0
    keep_weekly: int = 0
    keep_monthly: int = 0


@dataclass(frozen=True, slots=True)
class RetentionPlan:
    keep: frozenset[str]
    remove: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OperationResult:
    ok: bool
    message: str
    data: dict[str, object] = field(default_factory=dict)

