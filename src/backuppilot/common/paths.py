from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

from backuppilot.common.errors import InvalidArgumentError, RestoreConflictError, SourceError


def resolve_existing(path: Path) -> Path:
    try:
        return path.expanduser().resolve(strict=True)
    except FileNotFoundError as exc:
        raise SourceError(f"path does not exist: {path}") from exc


def resolve_parent(path: Path) -> Path:
    return path.expanduser().parent.resolve(strict=True) / path.name


def ensure_relative_posix(path: Path) -> PurePosixPath:
    value = path.as_posix()
    pure = PurePosixPath(value)
    if pure.is_absolute() or ".." in pure.parts:
        raise InvalidArgumentError(f"unsafe relative path: {value}")
    return pure


def child_relative(root: Path, child: Path) -> PurePosixPath:
    try:
        return PurePosixPath(child.relative_to(root).as_posix())
    except ValueError as exc:
        raise SourceError(f"path escaped source root: {child}") from exc


def is_relative_to(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def reject_nested_repo(source: Path, repo: Path) -> None:
    if source == repo or is_relative_to(source, repo):
        raise SourceError("source cannot be the repository or inside the repository")


def reject_repo_inside_source(source: Path, repo: Path) -> None:
    if is_relative_to(repo, source):
        return


def safe_join(root: Path, relative: PurePosixPath) -> Path:
    if relative.is_absolute() or ".." in relative.parts:
        raise RestoreConflictError(f"unsafe restore path: {relative}")
    target = root.joinpath(*relative.parts)
    try:
        target.resolve(strict=False).relative_to(root.resolve(strict=False))
    except ValueError as exc:
        raise RestoreConflictError(f"restore path escapes destination: {relative}") from exc
    return target


def has_symlink_ancestor(path: Path, stop: Path) -> bool:
    current = path
    stop_resolved = stop.resolve(strict=False)
    while current != stop_resolved and current != current.parent:
        if current.exists() and current.is_symlink():
            return True
        current = current.parent
    return False


def fsync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def fsync_dir(path: Path) -> None:
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

