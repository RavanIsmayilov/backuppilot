from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from pathlib import PurePosixPath
from typing import Any

from rich.console import Console
from rich.table import Table

console = Console(stderr=False)
err_console = Console(stderr=True)


def to_jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return to_jsonable(asdict(value))
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, PurePosixPath):
        return value.as_posix()
    if hasattr(value, "value"):
        return value.value
    return value


def print_json(value: Any) -> None:
    # Not console.print: it wraps long lines, which breaks the JSON.
    print(json.dumps(to_jsonable(value), indent=2, sort_keys=True))


def snapshots_table(rows: list[dict[str, object]]) -> None:
    table = Table("ID", "Name", "Created", "Files", "Logical", "New", "Source")
    for row in rows:
        table.add_row(
            str(row["id"]),
            str(row["name"] or ""),
            str(row["created_at"]),
            str(row["file_count"]),
            str(row["logical_size"]),
            str(row["newly_stored_size"]),
            str(row["source"]),
        )
    console.print(table)
