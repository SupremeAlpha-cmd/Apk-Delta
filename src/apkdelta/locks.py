"""Queued per-device locking for concurrent agents in a shared device lab (v1.0)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from apkdelta.errors import ApkDeltaError


class DeviceLockManager:
    """Thread-safe per-device lock registry with bounded acquisition timeout."""

    def __init__(self, timeout_s: float = 60.0) -> None:
        self._timeout_s = timeout_s
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def _get_lock(self, device_id: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(device_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[device_id] = lock
            return lock

    @contextmanager
    def acquire(self, device_id: str) -> Iterator[None]:
        lock = self._get_lock(device_id)
        acquired = lock.acquire(timeout=self._timeout_s)
        if not acquired:
            raise ApkDeltaError(
                "DEVICE_BUSY",
                f"Timed out waiting {self._timeout_s}s for device lock on {device_id!r}.",
                "Another agent is currently using this device; retry shortly.",
            )
        try:
            yield
        finally:
            lock.release()
