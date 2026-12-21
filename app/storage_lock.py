"""Reentrant cross-process storage lock backed by advisory fcntl.flock."""

from __future__ import annotations

import fcntl
import os
import threading
from pathlib import Path


class CrossProcessRLock:
    """Reentrant in-process RLock synchronized across processes via flock."""

    def __init__(self, lock_path: Path) -> None:
        self._lock_path = lock_path
        self._rlock = threading.RLock()
        self._depth = 0
        self._fd: int | None = None

    def __enter__(self) -> CrossProcessRLock:
        self._rlock.acquire()
        try:
            if self._depth == 0:
                fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                except BaseException:
                    os.close(fd)
                    raise
                self._fd = fd
            self._depth += 1
        except BaseException:
            self._rlock.release()
            raise
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            self._depth -= 1
            if self._depth == 0 and self._fd is not None:
                fd = self._fd
                self._fd = None
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)
        finally:
            self._rlock.release()
