from __future__ import annotations

from collections import defaultdict
from pathlib import PurePosixPath

from backuppilot.domain.enums import ChangeType, EntryType
from backuppilot.domain.models import Change, Entry


def compare_entries(old_entries: list[Entry], new_entries: list[Entry]) -> list[Change]:
    old_by_path = {entry.path: entry for entry in old_entries}
    new_by_path = {entry.path: entry for entry in new_entries}
    changes: list[Change] = []
    vanished = [entry for path, entry in old_by_path.items() if path not in new_by_path]
    added = [entry for path, entry in new_by_path.items() if path not in old_by_path]
    renames = _strict_renames(vanished, added)
    renamed_old = {old.path for old, _ in renames}
    renamed_new = {new.path for _, new in renames}
    for old, new in renames:
        changes.append(
            Change(
                type=ChangeType.RENAMED,
                path=new.path,
                old_path=old.path,
                old_sha256=old.sha256,
                new_sha256=new.sha256,
                size=new.size,
            )
        )
    for path, new in new_by_path.items():
        old = old_by_path.get(path)
        if old is None:
            if path not in renamed_new:
                changes.append(Change(ChangeType.ADDED, path, new_sha256=new.sha256, size=new.size))
            continue
        if _same_entry(old, new):
            changes.append(Change(ChangeType.UNCHANGED, path, old_sha256=old.sha256, new_sha256=new.sha256, size=new.size))
        else:
            changes.append(Change(ChangeType.MODIFIED, path, old_sha256=old.sha256, new_sha256=new.sha256, size=new.size))
    for old in vanished:
        if old.path not in renamed_old:
            changes.append(Change(ChangeType.DELETED, old.path, old_sha256=old.sha256, size=old.size))
    return sorted(changes, key=lambda change: (change.path.as_posix(), change.type.value))


def summarize_new_hashes(old_entries: list[Entry], new_entries: list[Entry]) -> frozenset[str]:
    old_hashes = {entry.sha256 for entry in old_entries if entry.sha256 is not None}
    new_hashes = {entry.sha256 for entry in new_entries if entry.sha256 is not None}
    return frozenset(new_hashes - old_hashes)


def _strict_renames(old_entries: list[Entry], new_entries: list[Entry]) -> list[tuple[Entry, Entry]]:
    old_by_hash: dict[str, list[Entry]] = defaultdict(list)
    new_by_hash: dict[str, list[Entry]] = defaultdict(list)
    for entry in old_entries:
        if entry.type is EntryType.FILE and entry.sha256 is not None:
            old_by_hash[entry.sha256].append(entry)
    for entry in new_entries:
        if entry.type is EntryType.FILE and entry.sha256 is not None:
            new_by_hash[entry.sha256].append(entry)
    renames: list[tuple[Entry, Entry]] = []
    for sha256, old_matches in old_by_hash.items():
        new_matches = new_by_hash.get(sha256, [])
        if len(old_matches) == 1 and len(new_matches) == 1:
            renames.append((old_matches[0], new_matches[0]))
    return renames


def _same_entry(old: Entry, new: Entry) -> bool:
    return (
        old.type == new.type
        and old.sha256 == new.sha256
        and old.size == new.size
        and old.mode == new.mode
        and old.link_target == new.link_target
    )

