from __future__ import annotations

from backuppilot.domain.models import OperationResult, RetentionPolicy
from backuppilot.retention.policy import plan_retention
from backuppilot.storage.lock import RepositoryLock
from backuppilot.storage.repository import Repository


class RetentionService:
    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def prune(self, policy: RetentionPolicy, dry_run: bool) -> OperationResult:
        self.repo.open()
        with RepositoryLock(self.repo.lock_path, self.repo.load_config().lock_stale_seconds):
            return self._prune(policy, dry_run)

    def _prune(self, policy: RetentionPolicy, dry_run: bool) -> OperationResult:
        snapshots = self.repo.database.list_snapshots()
        plan = plan_retention(snapshots, policy)
        recovered = 0
        if not dry_run:
            self.repo.database.delete_snapshots_metadata(plan.remove)
            for snapshot in snapshots:
                if snapshot.id in plan.remove:
                    manifest = self.repo.manifests_path / snapshot.manifest_path
                    if manifest.exists():
                        recovered += manifest.stat().st_size
                        manifest.unlink()
        return OperationResult(True, "prune complete", {"remove": list(plan.remove), "keep": list(plan.keep), "recovered": recovered})

