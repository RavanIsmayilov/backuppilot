from __future__ import annotations

from backuppilot.domain.models import OperationResult
from backuppilot.storage.repository import Repository


class GarbageCollector:
    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def collect(self, dry_run: bool) -> OperationResult:
        self.repo.open()
        referenced = self.repo.database.referenced_hashes()
        on_disk = self.repo.object_store().all_hashes()
        metadata = {str(row["sha256"]) for row in self.repo.database.object_rows()}
        unreferenced = sorted((on_disk | metadata) - referenced)
        recovered = 0
        if not dry_run:
            self.repo.database.delete_object_metadata(unreferenced)
            store = self.repo.object_store()
            for sha256 in unreferenced:
                recovered += store.delete(sha256)
        return OperationResult(True, "gc complete", {"objects": len(unreferenced), "recovered": recovered})

