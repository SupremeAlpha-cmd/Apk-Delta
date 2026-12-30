"""Remote ADB host/port support and SSH tunnel helpers (v0.2)."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

from apkdelta.adb import find_binary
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


def start_ssh_adb_tunnel(
    ssh_target: str,
    *,
    local_port: int = 15037,
    remote_port: int = 5037,
) -> subprocess.Popen[bytes]:
    """Start a background SSH port-forward for remote ADB (`ssh -N -L local:localhost:remote`)."""
    if not ssh_target or any(ch.isspace() for ch in ssh_target) or ssh_target.startswith("-"):
        raise ApkDeltaError("INVALID_SSH_TARGET", f"Invalid SSH target: {ssh_target!r}")
    ssh_bin = find_binary("ssh")
    if not ssh_bin:
        raise ApkDeltaError("SSH_NOT_FOUND", "ssh binary not found on PATH.")
    return subprocess.Popen(
        [
            ssh_bin,
            "-N",
            "-o",
            "ExitOnForwardFailure=yes",
            "-L",
            f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}",
            ssh_target,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        shell=False,
    )
