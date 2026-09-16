from __future__ import annotations

import hashlib
from pathlib import Path

from backuppilot.domain.models import VerificationIssue
from backuppilot.storage.manifest import canonical_manifest, hash_manifest
from backuppilot.storage.repository import Repository


class Verifier:
    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def verify(self, snapshot_ref: str | None, full: bool) -> list[VerificationIssue]:
        self.repo.open()
        issues: list[VerificationIssue] = []
        issues.extend(VerificationIssue("sqlite", issue) for issue in self.repo.database.integrity_check())
        snapshots = [self.repo.database.get_snapshot(snapshot_ref)] if snapshot_ref else self.repo.database.list_snapshots()
        for snapshot in snapshots:
            manifest = self.repo.manifests_path / snapshot.manifest_path
            if not manifest.is_file():
                issues.append(VerificationIssue("manifest_missing", "manifest is missing", snapshot.id))
            elif hash_manifest(manifest) != snapshot.manifest_sha256:
                issues.append(VerificationIssue("manifest_hash", "manifest hash mismatch", snapshot.id))
            entries = self.repo.database.entries_for_snapshot(snapshot.id)
            canonical = hashlib.sha256(canonical_manifest(snapshot, entries)).hexdigest()
            if canonical != snapshot.manifest_sha256:
                issues.append(VerificationIssue("manifest_db", "manifest does not match database entries", snapshot.id))
        rows = self.repo.database.object_rows()
        object_hashes = {str(row["sha256"]) for row in rows}
        disk_hashes = self.repo.object_store().all_hashes()
        for sha256 in object_hashes - disk_hashes:
            issues.append(VerificationIssue("object_missing", "object is missing", path=sha256))
        for sha256 in disk_hashes - object_hashes:
            issues.append(VerificationIssue("object_orphan", "object is not referenced in metadata", path=sha256))
        if full:
            store = self.repo.object_store()
            for row in rows:
                sha256 = str(row["sha256"])
                try:
                    payload = store.read_bytes(sha256, str(row["compression"]))
                except Exception as exc:
                    issues.append(VerificationIssue("object_read", str(exc), path=sha256))
                    continue
                if hashlib.sha256(payload).hexdigest() != sha256:
                    issues.append(VerificationIssue("object_hash", "object content hash mismatch", path=sha256))
                if len(payload) != int(row["size"]):
                    issues.append(VerificationIssue("object_size", "object logical size mismatch", path=sha256))
        for path in self.repo.tmp_path.glob("*"):
            issues.append(VerificationIssue("tmp_leftover", "temporary file remains", path=str(path.name)))
        return issues
