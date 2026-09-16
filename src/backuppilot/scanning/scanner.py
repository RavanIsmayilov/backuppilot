from __future__ import annotations

import fnmatch
import os
import stat
from pathlib import Path, PurePosixPath

from backuppilot.common.errors import SourceError
from backuppilot.common.paths import child_relative, resolve_existing
from backuppilot.domain.enums import EntryType
from backuppilot.domain.models import Entry
from backuppilot.scanning.hasher import sha256_file


class Scanner:
    def __init__(
        self,
        source: Path,
        repo: Path,
        includes: list[str],
        excludes: list[str],
        max_file_size: int | None,
        hash_buffer_size: int,
    ) -> None:
        self.source = resolve_existing(source)
        self.repo = repo.resolve()
        self.includes = includes
        self.excludes = excludes
        self.max_file_size = max_file_size
        self.hash_buffer_size = hash_buffer_size

    def scan(self) -> list[Entry]:
        if self.source.is_file() or self.source.is_symlink():
            return [self._entry_for(self.source, Path(self.source.name))]
        if not self.source.is_dir():
            raise SourceError(f"source is not a file or directory: {self.source}")
        entries: list[Entry] = []
        for root, dirs, files in os.walk(self.source, topdown=True, followlinks=False):
            root_path = Path(root)
            dirs[:] = sorted(
                name
                for name in dirs
                if not self._is_repo_path(root_path / name) and self._included(root_path / name)
            )
            for name in dirs:
                path = root_path / name
                entries.append(self._entry_for(path, child_relative(self.source, path)))
            for name in sorted(files):
                path = root_path / name
                if self._is_repo_path(path) or not self._included(path):
                    continue
                entries.append(self._entry_for(path, child_relative(self.source, path)))
        return sorted(entries, key=lambda entry: entry.path)

    def _is_repo_path(self, path: Path) -> bool:
        try:
            path.resolve(strict=False).relative_to(self.repo)
            return True
        except ValueError:
            return False

    def _included(self, path: Path) -> bool:
        relative = path.name if path == self.source else child_relative(self.source, path).as_posix()
        if self.includes and not any(fnmatch.fnmatch(relative, pattern) for pattern in self.includes):
            return False
        return not any(fnmatch.fnmatch(relative, pattern) for pattern in self.excludes)

    def _entry_for(self, path: Path, relative: Path) -> Entry:
        try:
            st = path.lstat()
        except OSError as exc:
            raise SourceError(f"cannot inspect source path: {path}") from exc
        mode = stat.S_IMODE(st.st_mode)
        entry_path = PurePosixPath(relative.as_posix())
        if entry_path.is_absolute() or ".." in entry_path.parts or entry_path.as_posix() in {"", "."}:
            raise SourceError(f"unsafe source-relative path: {relative}")
        if stat.S_ISLNK(st.st_mode):
            return Entry(
                path=entry_path,
                type=EntryType.SYMLINK,
                size=0,
                mtime_ns=st.st_mtime_ns,
                mode=mode,
                link_target=os.readlink(path),
            )
        if stat.S_ISDIR(st.st_mode):
            return Entry(path=entry_path, type=EntryType.DIRECTORY, size=0, mtime_ns=st.st_mtime_ns, mode=mode)
        if not stat.S_ISREG(st.st_mode):
            raise SourceError(f"unsupported source file type: {path}")
        if self.max_file_size is not None and st.st_size > self.max_file_size:
            raise SourceError(f"file exceeds max-file-size: {path}")
        digest = sha256_file(path, self.hash_buffer_size)
        after = path.lstat()
        if after.st_size != st.st_size or after.st_mtime_ns != st.st_mtime_ns:
            digest = sha256_file(path, self.hash_buffer_size)
            after = path.lstat()
        return Entry(
            path=entry_path,
            type=EntryType.FILE,
            size=after.st_size,
            mtime_ns=after.st_mtime_ns,
            mode=mode,
            sha256=digest,
        )
