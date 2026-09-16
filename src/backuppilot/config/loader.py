from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from backuppilot.common.errors import InvalidArgumentError
from backuppilot.config.models import BackupPilotConfig


def load_config(path: Path | None) -> BackupPilotConfig:
    if path is None:
        return BackupPilotConfig()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise InvalidArgumentError("configuration root must be an object")
        return BackupPilotConfig.model_validate(data)
    except OSError as exc:
        raise InvalidArgumentError(f"cannot read configuration: {path}") from exc
    except json.JSONDecodeError as exc:
        raise InvalidArgumentError(f"invalid JSON configuration: {path}") from exc
    except ValidationError as exc:
        raise InvalidArgumentError(str(exc)) from exc


def merge_config(config: BackupPilotConfig, overrides: dict[str, Any]) -> BackupPilotConfig:
    data = config.model_dump()
    for key, value in overrides.items():
        if value is not None:
            data[key] = value
    try:
        return BackupPilotConfig.model_validate(data)
    except ValidationError as exc:
        raise InvalidArgumentError(str(exc)) from exc

