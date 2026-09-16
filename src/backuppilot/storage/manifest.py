from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path

from backuppilot.common.paths import fsync_dir
from backuppilot.domain.models import Entry, Snapshot


def entry_to_manifest(entry: Entry) -> dict[str, object]:
    return {
        "path": entry.path.as_posix(),
        "type": entry.type.value,
        "size": entry.size,
        "mtime_ns": entry.mtime_ns,
        "mode": entry.mode,
        "sha256": entry.sha256,
        "link_target": entry.link_target,
    }


def canonical_manifest(snapshot: Snapshot, entries: list[Entry]) -> bytes:
    data = {
        "snapshot": {
            "id": snapshot.id,
            "name": snapshot.name,
            "created_at": snapshot.created_at,
            "source": snapshot.source,
            "state": snapshot.state.value,
            "file_count": snapshot.file_count,
            "logical_size": snapshot.logical_size,
            "newly_stored_size": snapshot.newly_stored_size,
            "reused_object_count": snapshot.reused_object_count,
        },
        "entries": [entry_to_manifest(entry) for entry in sorted(entries, key=lambda item: item.path)],
    }
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


def write_manifest(root: Path, snapshot: Snapshot, entries: list[Entry]) -> tuple[str, str]:
    root.mkdir(parents=True, exist_ok=True)
    payload = canonical_manifest(snapshot, entries)
    digest = hashlib.sha256(payload).hexdigest()
    final_path = root / f"{snapshot.id}.json"
    temp = root / f".{snapshot.id}.{uuid.uuid4().hex}.tmp"
    try:
        with temp.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        temp.replace(final_path)
        fsync_dir(root)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    return final_path.name, digest


def hash_manifest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

