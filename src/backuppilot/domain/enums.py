from enum import StrEnum


class EntryType(StrEnum):
    FILE = "file"
    DIRECTORY = "directory"
    SYMLINK = "symlink"


class SnapshotState(StrEnum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


class ChangeType(StrEnum):
    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    RENAMED = "renamed"
    UNCHANGED = "unchanged"


class OverwriteMode(StrEnum):
    NEVER = "never"
    REPLACE = "replace"
    SKIP = "skip"
    RENAME = "rename"


class OutputMode(StrEnum):
    TERMINAL = "terminal"
    JSON = "json"


class CompressionMode(StrEnum):
    NONE = "none"
    GZIP = "gzip"


class OperationStatus(StrEnum):
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class OperationKind(StrEnum):
    INIT = "init"
    BACKUP = "backup"
    RESTORE = "restore"
    VERIFY = "verify"
    PRUNE = "prune"
    GC = "gc"
    UNLOCK = "unlock"

