from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backuppilot.domain.enums import CompressionMode
from backuppilot.domain.models import RetentionPolicy


class BackupPilotConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Path | None = None
    includes: list[str] = Field(default_factory=list)
    excludes: list[str] = Field(default_factory=list)
    compression: CompressionMode = CompressionMode.NONE
    max_file_size: int | None = None
    hash_buffer_size: int = 1024 * 1024
    preserve_permissions: bool = True
    preserve_times: bool = True
    allow_symlinks_on_restore: bool = False
    lock_stale_seconds: int = 86_400
    retention: RetentionPolicy = Field(default_factory=RetentionPolicy)

    @field_validator("max_file_size")
    @classmethod
    def validate_max_file_size(cls, value: int | None) -> int | None:
        if value is not None and value < 0:
            raise ValueError("max_file_size must be non-negative")
        return value

    @field_validator("hash_buffer_size", "lock_stale_seconds")
    @classmethod
    def validate_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("value must be positive")
        return value

    @model_validator(mode="after")
    def validate_patterns(self) -> BackupPilotConfig:
        if any(pattern == "" for pattern in [*self.includes, *self.excludes]):
            raise ValueError("patterns cannot be empty")
        return self


class RepoInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    created_at: str
    compression: CompressionMode

