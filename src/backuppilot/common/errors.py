from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    UNEXPECTED = 1
    INVALID_ARGS = 2
    REPO = 3
    SOURCE = 4
    LOCK = 5
    INTEGRITY = 6
    RESTORE_CONFLICT = 7
    INTERRUPTED = 130


class BackupPilotError(Exception):
    exit_code = ExitCode.UNEXPECTED


class InvalidArgumentError(BackupPilotError):
    exit_code = ExitCode.INVALID_ARGS


class RepositoryError(BackupPilotError):
    exit_code = ExitCode.REPO


class SourceError(BackupPilotError):
    exit_code = ExitCode.SOURCE


class LockError(BackupPilotError):
    exit_code = ExitCode.LOCK


class IntegrityError(BackupPilotError):
    exit_code = ExitCode.INTEGRITY


class RestoreConflictError(BackupPilotError):
    exit_code = ExitCode.RESTORE_CONFLICT

