from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from backuppilot.common.errors import RepositoryError
from backuppilot.common.time import utc_now_iso
from backuppilot.config.models import BackupPilotConfig, RepoInfo
from backuppilot.domain.enums import CompressionMode
from backuppilot.storage.database import Database
from backuppilot.storage.objects import ObjectStore


class Repository:
    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        self.db_path = self.root / "metadata.sqlite3"
        self.objects_path = self.root / "objects"
        self.manifests_path = self.root / "manifests"
        self.tmp_path = self.root / "tmp"
        self.config_path = self.root / "config.json"
        self.lock_path = self.root / "repo.lock"
        self.database = Database(self.db_path)

    def create(self, config: BackupPilotConfig) -> None:
        if self.root.exists() and any(self.root.iterdir()):
            raise RepositoryError(f"repository is not empty: {self.root}")
        self.root.mkdir(parents=True, exist_ok=True)
        self.objects_path.mkdir()
        self.manifests_path.mkdir()
        self.tmp_path.mkdir()
        self.database.initialize()
        info = RepoInfo(created_at=utc_now_iso(), compression=config.compression)
        self.config_path.write_text(
            config.model_dump_json(indent=2, exclude_none=True) + "\n",
            encoding="utf-8",
        )
        self.database.set_info("repo", info.model_dump(mode="json"))

    def open(self) -> RepoInfo:
        if not self.db_path.is_file():
            raise RepositoryError(f"repository is not initialized: {self.root}")
        self.database.initialize()
        info = self.database.get_info("repo")
        if info is None:
            raise RepositoryError("repository metadata is missing")
        try:
            return RepoInfo.model_validate(info)
        except ValidationError as exc:
            raise RepositoryError("repository metadata is invalid") from exc

    def load_config(self) -> BackupPilotConfig:
        if not self.config_path.is_file():
            return BackupPilotConfig()
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        return BackupPilotConfig.model_validate(data)

    def object_store(self) -> ObjectStore:
        info = self.open()
        compression = CompressionMode(info.compression)
        return ObjectStore(self.objects_path, compression)

