from __future__ import annotations

import hashlib
from pathlib import Path


def sha256_file(path: Path, buffer_size: int) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(buffer_size):
            digest.update(chunk)
    return digest.hexdigest()

