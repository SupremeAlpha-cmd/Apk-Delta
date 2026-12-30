"""Remote ADB host/port support via APKDELTA_ADB_HOST / APKDELTA_ADB_PORT."""

from __future__ import annotations

import os
from dataclasses import dataclass

from apkdelta.errors import ApkDeltaError


@dataclass(frozen=True)
class RemoteTarget:
    host: str
    port: int = 5037


def get_remote_target() -> RemoteTarget | None:
    """Read optional remote ADB server target from APKDELTA_ADB_HOST / APKDELTA_ADB_PORT."""
    host = os.environ.get("APKDELTA_ADB_HOST", "").strip()
    if not host:
        return None
    raw_port = os.environ.get("APKDELTA_ADB_PORT", "5037").strip()
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ApkDeltaError("INVALID_ADB_PORT", f"Invalid APKDELTA_ADB_PORT: {raw_port!r}") from exc
    if not (1 <= port <= 65535):
        raise ApkDeltaError("INVALID_ADB_PORT", f"APKDELTA_ADB_PORT out of range: {port}")
    return RemoteTarget(host=host, port=port)
