from __future__ import annotations

import os
import uuid
from pathlib import Path, PurePosixPath

from backuppilot.common.errors import RestoreConflictError
from backuppilot.common.paths import fsync_dir, has_symlink_ancestor, safe_join
from backuppilot.config.models import BackupPilotConfig
from backuppilot.domain.enums import EntryType, OperationKind, OperationStatus, OverwriteMode
from backuppilot.domain.models import Entry, OperationResult, RestoreItem, RestorePlan
from backuppilot.storage.lock import RepositoryLock
from backuppilot.storage.repository import Repository


class RestoreService:
    def __init__(self, repo: Repository, config: BackupPilotConfig) -> None:
        self.repo = repo
        self.config = config

    def plan(self, snapshot_ref: str, path: str | None, destination: Path) -> RestorePlan:
        snapshot = self.repo.database.get_snapshot(snapshot_ref)
        self.repo.database.assert_complete_snapshot(snapshot)
        prefix = PurePosixPath(path) if path is not None else PurePosixPath(".")
        if prefix.is_absolute() or ".." in prefix.parts:
            raise RestoreConflictError("restore path is unsafe")
        entries = self.repo.database.entries_for_snapshot(snapshot.id)
        items: list[RestoreItem] = []
        for entry in entries:
            include = prefix == PurePosixPath(".") or entry.path == prefix or prefix in entry.path.parents
            if include:
                relative = entry.path if prefix == PurePosixPath(".") else PurePosixPath(entry.path.relative_to(prefix).as_posix())
                items.append(RestoreItem(entry, relative))
        return RestorePlan(snapshot.id, prefix, tuple(items))

    def restore(
        self,
        snapshot_ref: str,
        path: str | None,
        destination: Path,
        overwrite: OverwriteMode,
        dry_run: bool,
        preserve_permissions: bool,
        preserve_times: bool,
        allow_symlinks: bool,
    ) -> OperationResult:
        self.repo.open()
        destination_root = destination.expanduser().resolve(strict=False)
        lock = RepositoryLock(self.repo.lock_path, self.config.lock_stale_seconds)
        with lock:
            operation_id = uuid.uuid4().hex
            if not dry_run:
                self.repo.database.start_operation(operation_id, OperationKind.RESTORE)
            try:
                plan = self.plan(snapshot_ref, path, destination_root)
                conflicts = self._conflicts(plan, destination_root, overwrite)
                if conflicts and overwrite is OverwriteMode.NEVER:
                    raise RestoreConflictError("restore conflicts: " + ", ".join(item.as_posix() for item in conflicts[:10]))
                if dry_run:
                    return OperationResult(True, "dry run complete", {"items": len(plan.items), "conflicts": len(conflicts)})
                destination_root.mkdir(parents=True, exist_ok=True)
                store = self.repo.object_store()
                object_meta = {str(row["sha256"]): str(row["compression"]) for row in self.repo.database.object_rows()}
                directories: list[tuple[Path, Entry]] = []
                for item in sorted(plan.items, key=lambda value: (len(value.destination.parts), value.destination.as_posix())):
                    target = safe_join(destination_root, item.destination)
                    if has_symlink_ancestor(target.parent, destination_root):
                        raise RestoreConflictError(f"destination ancestry contains a symlink: {target}")
                    entry = item.entry
                    if entry.type is EntryType.DIRECTORY:
                        target.mkdir(parents=True, exist_ok=True)
                        directories.append((target, entry))
                    elif entry.type is EntryType.SYMLINK:
                        if not allow_symlinks:
                            continue
                        self._restore_symlink(target, entry.link_target, overwrite)
                    elif entry.sha256 is not None:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        final = self._target_for_mode(target, overwrite)
                        if final is None:
                            continue
                        temp = final.parent / f".{final.name}.{uuid.uuid4().hex}.tmp"
                        store.stream_to_temp(entry.sha256, object_meta[entry.sha256], temp, self.config.hash_buffer_size)
                        self._install_file(temp, final, overwrite)
                        self._apply_metadata(final, entry.mode, entry.mtime_ns, preserve_permissions, preserve_times, follow=False)
                # Last and deepest first: writing files changes the time of a directory and needs write access.
                for target, entry in reversed(directories):
                    self._apply_metadata(target, entry.mode, entry.mtime_ns, preserve_permissions, preserve_times, follow=False)
                fsync_dir(destination_root)
                self.repo.database.finish_operation(operation_id, OperationStatus.COMPLETE, "restore complete")
                return OperationResult(True, "restore complete", {"items": len(plan.items)})
            except Exception as exc:
                if not dry_run:
                    self.repo.database.finish_operation(operation_id, OperationStatus.FAILED, str(exc))
                raise

    def _conflicts(self, plan: RestorePlan, destination_root: Path, overwrite: OverwriteMode) -> tuple[PurePosixPath, ...]:
        if overwrite is not OverwriteMode.NEVER:
            return ()
        conflicts = []
        for item in plan.items:
            if safe_join(destination_root, item.destination).exists():
                conflicts.append(item.destination)
        return tuple(conflicts)

    def _target_for_mode(self, target: Path, overwrite: OverwriteMode) -> Path | None:
        if not target.exists():
            return target
        if overwrite is OverwriteMode.SKIP:
            return None
        if overwrite is OverwriteMode.RENAME:
            stem = target.stem
            suffix = target.suffix
            for index in range(1, 10_000):
                candidate = target.with_name(f"{stem}.restored-{index}{suffix}")
                if not candidate.exists():
                    return candidate
        if overwrite is OverwriteMode.REPLACE:
            return target
        raise RestoreConflictError(f"destination exists: {target}")

    def _install_file(self, temp: Path, final: Path, overwrite: OverwriteMode) -> None:
        if overwrite is OverwriteMode.REPLACE:
            temp.replace(final)
            fsync_dir(final.parent)
            return
        try:
            os.link(temp, final)
            temp.unlink()
            fsync_dir(final.parent)
        except FileExistsError as exc:
            temp.unlink(missing_ok=True)
            raise RestoreConflictError(f"destination exists: {final}") from exc

    def _restore_symlink(self, target: Path, link_target: str | None, overwrite: OverwriteMode) -> None:
        if link_target is None or Path(link_target).is_absolute() or ".." in PurePosixPath(link_target).parts:
            raise RestoreConflictError(f"unsafe symlink target: {target}")
        final = self._target_for_mode(target, overwrite)
        if final is None:
            return
        if final.exists() and overwrite is OverwriteMode.REPLACE:
            final.unlink()
        os.symlink(link_target, final)

    def _apply_metadata(
        self,
        path: Path,
        mode: int,
        mtime_ns: int,
        preserve_permissions: bool,
        preserve_times: bool,
        follow: bool,
    ) -> None:
        if preserve_permissions:
            os.chmod(path, mode, follow_symlinks=follow)
        if preserve_times:
            os.utime(path, ns=(mtime_ns, mtime_ns), follow_symlinks=follow)
