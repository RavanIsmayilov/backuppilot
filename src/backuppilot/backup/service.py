from __future__ import annotations

import uuid
from pathlib import Path

from rich.progress import Progress, SpinnerColumn, TextColumn

from backuppilot.backup.diff import compare_entries
from backuppilot.common.errors import SourceError
from backuppilot.common.paths import reject_nested_repo
from backuppilot.common.time import utc_now_iso
from backuppilot.config.models import BackupPilotConfig
from backuppilot.domain.enums import EntryType, OperationKind, OperationStatus, SnapshotState
from backuppilot.domain.models import OperationResult, Snapshot
from backuppilot.scanning.scanner import Scanner
from backuppilot.storage.lock import RepositoryLock
from backuppilot.storage.manifest import write_manifest
from backuppilot.storage.repository import Repository


class BackupService:
    def __init__(self, repo: Repository, config: BackupPilotConfig) -> None:
        self.repo = repo
        self.config = config

    def run(self, source: Path, name: str | None, dry_run: bool, quiet: bool = False) -> OperationResult:
        repo_info = self.repo.open()
        if self.config.compression != repo_info.compression:
            raise SourceError("repository compression cannot be changed after init")
        source_resolved = source.expanduser().resolve(strict=True)
        reject_nested_repo(source_resolved, self.repo.root)
        lock = RepositoryLock(self.repo.lock_path, self.config.lock_stale_seconds)
        with lock:
            operation_id = uuid.uuid4().hex
            if not dry_run:
                self.repo.database.start_operation(operation_id, OperationKind.BACKUP)
            try:
                scanner = Scanner(
                    source_resolved,
                    self.repo.root,
                    self.config.includes,
                    self.config.excludes,
                    self.config.max_file_size,
                    self.config.hash_buffer_size,
                )
                if quiet:
                    entries = scanner.scan()
                else:
                    with Progress(SpinnerColumn(), TextColumn("{task.description}")) as progress:
                        progress.add_task("Scanning source", total=None)
                        entries = scanner.scan()
                latest = self.repo.database.latest_snapshot(str(source_resolved))
                old_entries = [] if latest is None else self.repo.database.entries_for_snapshot(latest.id)
                changes = compare_entries(old_entries, entries)
                file_entries = [entry for entry in entries if entry.type is EntryType.FILE]
                logical_size = sum(entry.size for entry in file_entries)
                new_object_rows: list[tuple[str, int, int, str]] = []
                newly_stored_size = 0
                reused = 0
                if not dry_run:
                    store = self.repo.object_store()
                    for entry in file_entries:
                        if entry.sha256 is None:
                            continue
                        # A lost object must be stored again, even if the database knows it.
                        if self.repo.database.object_exists(entry.sha256) and store.has(entry.sha256):
                            reused += 1
                            continue
                        source_file = source_resolved if source_resolved.is_file() else source_resolved / Path(entry.path.as_posix())
                        if store.has(entry.sha256):
                            reused += 1
                            new_object_rows.append(
                                (
                                    entry.sha256,
                                    entry.size,
                                    store.object_path(entry.sha256).stat().st_size,
                                    repo_info.compression.value,
                                )
                            )
                            continue
                        size, stored_size, compression = store.put_file(
                            source_file,
                            entry.sha256,
                            self.config.hash_buffer_size,
                        )
                        newly_stored_size += stored_size
                        new_object_rows.append((entry.sha256, size, stored_size, compression))
                snapshot_id = uuid.uuid4().hex
                created_at = utc_now_iso()
                provisional = Snapshot(
                    id=snapshot_id,
                    name=name,
                    created_at=created_at,
                    source=str(source_resolved),
                    state=SnapshotState.COMPLETE,
                    file_count=len(file_entries),
                    logical_size=logical_size,
                    newly_stored_size=newly_stored_size,
                    reused_object_count=reused,
                    manifest_path="",
                    manifest_sha256="",
                )
                if dry_run:
                    return OperationResult(
                        True,
                        "dry run complete",
                        {
                            "changes": len([change for change in changes if change.type.value != "unchanged"]),
                            "files": len(file_entries),
                            "logical_size": logical_size,
                            "new_hashes": len({entry.sha256 for entry in file_entries}),
                        },
                    )
                manifest_path, manifest_sha = write_manifest(self.repo.manifests_path, provisional, entries)
                snapshot = Snapshot(
                    id=provisional.id,
                    name=provisional.name,
                    created_at=provisional.created_at,
                    source=provisional.source,
                    state=provisional.state,
                    file_count=provisional.file_count,
                    logical_size=provisional.logical_size,
                    newly_stored_size=provisional.newly_stored_size,
                    reused_object_count=provisional.reused_object_count,
                    manifest_path=manifest_path,
                    manifest_sha256=manifest_sha,
                )
                self.repo.database.put_snapshot(snapshot, entries, new_object_rows)
                self.repo.database.finish_operation(operation_id, OperationStatus.COMPLETE, snapshot.id)
                return OperationResult(True, "backup complete", {"snapshot_id": snapshot.id})
            except KeyboardInterrupt:
                if not dry_run:
                    self.repo.database.finish_operation(operation_id, OperationStatus.INTERRUPTED, "interrupted")
                raise
            except Exception as exc:
                if not dry_run:
                    self.repo.database.finish_operation(operation_id, OperationStatus.FAILED, str(exc))
                raise
