from __future__ import annotations

import gzip
import hashlib
import os
import uuid
from pathlib import Path

from backuppilot.common.errors import IntegrityError
from backuppilot.common.paths import fsync_dir, fsync_file
from backuppilot.domain.enums import CompressionMode


class ObjectStore:
    def __init__(self, root: Path, compression: CompressionMode) -> None:
        self.root = root
        self.compression = compression

    def object_path(self, sha256: str) -> Path:
        return self.root / sha256[:2] / sha256[2:]

    def has(self, sha256: str) -> bool:
        return self.object_path(sha256).is_file()

    def put_file(self, source: Path, sha256: str, buffer_size: int) -> tuple[int, int, str]:
        final_path = self.object_path(sha256)
        if final_path.exists():
            return source.stat().st_size, final_path.stat().st_size, self.compression.value
        final_path.parent.mkdir(parents=True, exist_ok=True)
        temp = final_path.parent / f".{sha256}.{uuid.uuid4().hex}.tmp"
        size = 0
        digest = hashlib.sha256()
        try:
            with source.open("rb") as src:
                if self.compression is CompressionMode.GZIP:
                    with temp.open("wb") as raw:
                        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as dst:
                            while chunk := src.read(buffer_size):
                                digest.update(chunk)
                                size += len(chunk)
                                dst.write(chunk)
                        raw.flush()
                        os.fsync(raw.fileno())
                else:
                    with temp.open("wb") as dst:
                        while chunk := src.read(buffer_size):
                            digest.update(chunk)
                            size += len(chunk)
                            dst.write(chunk)
                        dst.flush()
                        os.fsync(dst.fileno())
            if digest.hexdigest() != sha256:
                raise IntegrityError(f"file changed while storing: {source}")
            temp.replace(final_path)
            fsync_dir(final_path.parent)
            return size, final_path.stat().st_size, self.compression.value
        except Exception:
            temp.unlink(missing_ok=True)
            raise

    def read_bytes(self, sha256: str, compression: str) -> bytes:
        path = self.object_path(sha256)
        if not path.is_file():
            raise IntegrityError(f"missing object: {sha256}")
        if compression == CompressionMode.GZIP.value:
            return gzip.decompress(path.read_bytes())
        return path.read_bytes()

    def stream_to_temp(
        self,
        sha256: str,
        compression: str,
        destination: Path,
        buffer_size: int,
    ) -> None:
        path = self.object_path(sha256)
        if not path.is_file():
            raise IntegrityError(f"missing object: {sha256}")
        digest = hashlib.sha256()
        if compression == CompressionMode.GZIP.value:
            source = gzip.open(path, "rb")
        else:
            source = path.open("rb")
        with source as src, destination.open("xb") as dst:
            while chunk := src.read(buffer_size):
                digest.update(chunk)
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        if digest.hexdigest() != sha256:
            destination.unlink(missing_ok=True)
            raise IntegrityError(f"corrupt object: {sha256}")
        fsync_file(destination)

    def all_hashes(self) -> set[str]:
        if not self.root.exists():
            return set()
        hashes: set[str] = set()
        for path in self.root.glob("*/*"):
            if path.is_file() and not path.name.startswith("."):
                hashes.add(path.parent.name + path.name)
        return hashes

    def delete(self, sha256: str) -> int:
        path = self.object_path(sha256)
        if not path.exists():
            return 0
        size = path.stat().st_size
        path.unlink()
        fsync_dir(path.parent)
        return size

