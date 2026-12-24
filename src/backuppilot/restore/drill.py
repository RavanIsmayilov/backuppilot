from __future__ import annotations

import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from backuppilot.common.errors import RepositoryError
from backuppilot.common.time import parse_utc, utc_now
from backuppilot.config.models import BackupPilotConfig
from backuppilot.domain.enums import EntryType, OverwriteMode
from backuppilot.domain.models import Entry
from backuppilot.restore.service import RestoreService
from backuppilot.scanning.scanner import Scanner
from backuppilot.storage.repository import Repository


@dataclass(frozen=True, slots=True)
class DrillReport:
    ok: bool
    snapshot_id: str
    snapshot_age_seconds: int
    restore_seconds: float
    files: int
    bytes: int
    problems: tuple[str, ...]

    def summary(self) -> str:
        result = "passed" if self.ok else "FAILED: " + "; ".join(self.problems[:10])
        return (
            f"restore drill {result}\n"
            f"{self.files} files, {self.bytes} bytes, restored in {self.restore_seconds} s, "
            f"snapshot is {self.snapshot_age_seconds} s old"
        )


def run_drill(
    repo: Repository, config: BackupPilotConfig, max_age_hours: float | None
) -> DrillReport:
    repo.open()
    snapshot = repo.database.latest_snapshot()
    if snapshot is None:
        raise RepositoryError("there is no snapshot to restore")
    age = int((utc_now() - parse_utc(snapshot.created_at)).total_seconds())
    expected = _files(repo.database.entries_for_snapshot(snapshot.id))

    with tempfile.TemporaryDirectory(prefix="backuppilot-drill-") as directory:
        target = Path(directory) / "restored"
        started = time.monotonic()
        RestoreService(repo, config).restore(
            snapshot.id, None, target, OverwriteMode.NEVER, False, True, True, False
        )
        seconds = round(time.monotonic() - started, 2)
        restored = _files(Scanner(target, repo.root, [], [], None, config.hash_buffer_size).scan())

    problems = [f"{path}: missing" for path in expected.keys() - restored.keys()]
    problems += [
        f"{path}: content or permissions differ"
        for path in expected.keys() & restored.keys()
        if expected[path] != restored[path]
    ]
    if max_age_hours is not None and age > max_age_hours * 3600:
        problems.append(f"latest snapshot is older than {max_age_hours:g} hours")
    return DrillReport(
        ok=not problems,
        snapshot_id=snapshot.id,
        snapshot_age_seconds=age,
        restore_seconds=seconds,
        files=len(expected),
        bytes=snapshot.logical_size,
        problems=tuple(sorted(problems)),
    )


def _files(entries: list[Entry]) -> dict[str, tuple[str | None, int]]:
    return {
        entry.path.as_posix(): (entry.sha256, entry.mode)
        for entry in entries
        if entry.type is EntryType.FILE
    }
