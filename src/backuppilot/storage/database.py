from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from backuppilot.common.errors import IntegrityError, RepositoryError
from backuppilot.common.time import utc_now_iso
from backuppilot.domain.enums import EntryType, OperationKind, OperationStatus, SnapshotState
from backuppilot.domain.models import Entry, Snapshot
from backuppilot.storage.schema import SCHEMA, SCHEMA_VERSION


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            conn.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (SCHEMA_VERSION, utc_now_iso()),
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def set_info(self, key: str, value: object) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO repo_info(key, value) VALUES (?, ?)",
                (key, json.dumps(value, sort_keys=True)),
            )

    def get_info(self, key: str) -> dict[str, object] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM repo_info WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        value = json.loads(str(row["value"]))
        if not isinstance(value, dict):
            raise RepositoryError(f"invalid repository info: {key}")
        return value

    def start_operation(self, operation_id: str, kind: OperationKind) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO operations(id, kind, status, started_at) VALUES (?, ?, ?, ?)",
                (operation_id, kind.value, OperationStatus.RUNNING.value, utc_now_iso()),
            )

    def finish_operation(self, operation_id: str, status: OperationStatus, message: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE operations SET status = ?, finished_at = ?, message = ? WHERE id = ?",
                (status.value, utc_now_iso(), message, operation_id),
            )

    def object_exists(self, sha256: str) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT 1 FROM objects WHERE sha256 = ?", (sha256,)).fetchone()
        return row is not None

    def put_snapshot(
        self,
        snapshot: Snapshot,
        entries: Iterable[Entry],
        object_rows: Iterable[tuple[str, int, int, str]],
    ) -> None:
        with self.transaction() as conn:
            for sha256, size, stored_size, compression in object_rows:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO objects(sha256, size, stored_size, compression, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (sha256, size, stored_size, compression, utc_now_iso()),
                )
            conn.execute(
                """
                INSERT INTO snapshots(
                    id, name, created_at, source, state, file_count, logical_size,
                    newly_stored_size, reused_object_count, manifest_path, manifest_sha256
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.id,
                    snapshot.name,
                    snapshot.created_at,
                    snapshot.source,
                    snapshot.state.value,
                    snapshot.file_count,
                    snapshot.logical_size,
                    snapshot.newly_stored_size,
                    snapshot.reused_object_count,
                    snapshot.manifest_path,
                    snapshot.manifest_sha256,
                ),
            )
            seen_hashes: set[str] = set()
            for entry in entries:
                conn.execute(
                    """
                    INSERT INTO entries(
                        snapshot_id, path, type, size, mtime_ns, mode, sha256, link_target
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot.id,
                        entry.path.as_posix(),
                        entry.type.value,
                        entry.size,
                        entry.mtime_ns,
                        entry.mode,
                        entry.sha256,
                        entry.link_target,
                    ),
                )
                if entry.sha256 is not None and entry.sha256 not in seen_hashes:
                    conn.execute(
                        "INSERT INTO snapshot_objects(snapshot_id, sha256) VALUES (?, ?)",
                        (snapshot.id, entry.sha256),
                    )
                    seen_hashes.add(entry.sha256)

    def list_snapshots(self) -> list[Snapshot]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM snapshots ORDER BY created_at").fetchall()
        return [self._snapshot_from_row(row) for row in rows]

    def latest_snapshot(self, source: str | None = None) -> Snapshot | None:
        sql = "SELECT * FROM snapshots WHERE state = ?"
        params: list[object] = [SnapshotState.COMPLETE.value]
        if source is not None:
            sql += " AND source = ?"
            params.append(source)
        sql += " ORDER BY created_at DESC LIMIT 1"
        with self.connect() as conn:
            row = conn.execute(sql, params).fetchone()
        return None if row is None else self._snapshot_from_row(row)

    def get_snapshot(self, snapshot_id_or_name: str) -> Snapshot:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM snapshots WHERE id = ? OR name = ? ORDER BY created_at DESC LIMIT 1",
                (snapshot_id_or_name, snapshot_id_or_name),
            ).fetchone()
            if row is None and len(snapshot_id_or_name) >= 8:
                rows = conn.execute(
                    "SELECT * FROM snapshots WHERE id LIKE ? ORDER BY created_at DESC",
                    (f"{snapshot_id_or_name}%",),
                ).fetchall()
                if len(rows) == 1:
                    row = rows[0]
                elif len(rows) > 1:
                    raise RepositoryError(f"snapshot prefix is ambiguous: {snapshot_id_or_name}")
        if row is None:
            raise RepositoryError(f"snapshot not found: {snapshot_id_or_name}")
        return self._snapshot_from_row(row)

    def entries_for_snapshot(self, snapshot_id: str) -> list[Entry]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM entries WHERE snapshot_id = ? ORDER BY path",
                (snapshot_id,),
            ).fetchall()
        return [self._entry_from_row(row) for row in rows]

    def referenced_hashes(self) -> set[str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT DISTINCT sha256 FROM snapshot_objects").fetchall()
        return {str(row["sha256"]) for row in rows}

    def object_rows(self) -> list[sqlite3.Row]:
        with self.connect() as conn:
            return conn.execute("SELECT * FROM objects ORDER BY sha256").fetchall()

    def delete_snapshots_metadata(self, snapshot_ids: Iterable[str]) -> None:
        values = list(snapshot_ids)
        if not values:
            return
        with self.transaction() as conn:
            for snapshot_id in values:
                conn.execute("DELETE FROM snapshots WHERE id = ?", (snapshot_id,))

    def delete_object_metadata(self, hashes: Iterable[str]) -> None:
        values = list(hashes)
        if not values:
            return
        with self.transaction() as conn:
            for sha256 in values:
                conn.execute("DELETE FROM objects WHERE sha256 = ?", (sha256,))

    def integrity_check(self) -> list[str]:
        issues: list[str] = []
        with self.connect() as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()
            if result is None or result[0] != "ok":
                issues.append(str(result[0] if result is not None else "no integrity result"))
            fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
            issues.extend(str(tuple(row)) for row in fk_rows)
        return issues

    def stats(self) -> dict[str, object]:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM snapshots) AS snapshot_count,
                    (SELECT COUNT(*) FROM objects) AS object_count,
                    COALESCE((SELECT SUM(logical_size) FROM snapshots), 0) AS logical_size,
                    COALESCE((SELECT SUM(stored_size) FROM objects), 0) AS physical_size,
                    (SELECT MIN(created_at) FROM snapshots) AS oldest,
                    (SELECT MAX(created_at) FROM snapshots) AS latest
                """
            ).fetchone()
        logical = int(row["logical_size"])
        physical = int(row["physical_size"])
        return {
            "snapshot_count": int(row["snapshot_count"]),
            "object_count": int(row["object_count"]),
            "logical_size": logical,
            "physical_size": physical,
            "dedup_bytes": max(0, logical - physical),
            "dedup_ratio": None if physical == 0 else round(logical / physical, 3),
            "oldest": row["oldest"],
            "latest": row["latest"],
        }

    def assert_complete_snapshot(self, snapshot: Snapshot) -> None:
        if snapshot.state is not SnapshotState.COMPLETE:
            raise IntegrityError(f"snapshot is not complete: {snapshot.id}")

    @staticmethod
    def _snapshot_from_row(row: sqlite3.Row) -> Snapshot:
        return Snapshot(
            id=str(row["id"]),
            name=row["name"],
            created_at=str(row["created_at"]),
            source=str(row["source"]),
            state=SnapshotState(str(row["state"])),
            file_count=int(row["file_count"]),
            logical_size=int(row["logical_size"]),
            newly_stored_size=int(row["newly_stored_size"]),
            reused_object_count=int(row["reused_object_count"]),
            manifest_path=str(row["manifest_path"]),
            manifest_sha256=str(row["manifest_sha256"]),
        )

    @staticmethod
    def _entry_from_row(row: sqlite3.Row) -> Entry:
        return Entry(
            path=PurePosixPath(str(row["path"])),
            type=EntryType(str(row["type"])),
            size=int(row["size"]),
            mtime_ns=int(row["mtime_ns"]),
            mode=int(row["mode"]),
            sha256=row["sha256"],
            link_target=row["link_target"],
        )
