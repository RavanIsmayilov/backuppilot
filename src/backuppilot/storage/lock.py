from __future__ import annotations

import json
import os
import signal
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from backuppilot.common.errors import LockError
from backuppilot.common.time import parse_utc, utc_now, utc_now_iso


@dataclass(frozen=True, slots=True)
class LockInfo:
    pid: int
    created_at: str


def process_exists(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if handle == 0:
                return False
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class RepositoryLock:
    def __init__(self, path: Path, stale_seconds: int) -> None:
        self.path = path
        self.stale_seconds = stale_seconds
        self.acquired = False

    def inspect(self) -> LockInfo | None:
        if not self.path.exists():
            return None
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return LockInfo(pid=int(data["pid"]), created_at=str(data["created_at"]))

    def stale_reason(self, info: LockInfo) -> str | None:
        age = (utc_now() - parse_utc(info.created_at)).total_seconds()
        if not process_exists(info.pid):
            return "process is not running"
        if age > self.stale_seconds:
            return "lock is older than the stale threshold"
        return None

    def acquire(self) -> RepositoryLock:
        payload = json.dumps({"pid": os.getpid(), "created_at": utc_now_iso()}, sort_keys=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            info = self.inspect()
            suffix = ""
            if info is not None:
                reason = self.stale_reason(info)
                suffix = f"; stale candidate: {reason}" if reason is not None else ""
            raise LockError(f"repository is locked{suffix}") from exc
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        self.acquired = True
        return self

    def release(self) -> None:
        if self.acquired:
            self.path.unlink(missing_ok=True)
            self.acquired = False

    def remove_stale(self) -> LockInfo:
        info = self.inspect()
        if info is None:
            raise LockError("repository is not locked")
        reason = self.stale_reason(info)
        if reason is None:
            raise LockError("lock does not appear stale")
        self.path.unlink()
        return info

    def __enter__(self) -> RepositoryLock:
        return self.acquire()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()

