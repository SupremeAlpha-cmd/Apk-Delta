"""Safe subprocess and ADB command wrapper (shell=False, bounded timeouts)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from apkdelta.errors import ApkDeltaError
from apkdelta.validation import validate_device_id

WM_SIZE_RE = re.compile(r"Physical size:\s*(\d+)x(\d+)")
OVERRIDE_SIZE_RE = re.compile(r"Override size:\s*(\d+)x(\d+)")
FOCUS_RE = re.compile(r"mCurrentFocus=Window\{[^\}]+\s+([^\s\}]+)\}")
RESUMED_RE = re.compile(r"topResumedActivity=ActivityRecord\{[^\}]+\s+([^\s\}]+)\}")


@dataclass(frozen=True)
class CmdResult:
    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def text(self) -> str:
        return self.stdout.decode("utf-8", errors="replace")

    @property
    def err_text(self) -> str:
        return self.stderr.decode("utf-8", errors="replace")


def find_binary(name: str, env_hints: tuple[str, ...] = ()) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    sdk_root = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if sdk_root:
        for sub in env_hints:
            candidate = Path(sdk_root) / sub / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    local_bin = Path.home() / ".local" / "bin" / name
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return str(local_bin)
    return None


def run_cmd(
    args: list[str],
    *,
    timeout: float = 30.0,
    cwd: Path | None = None,
    check: bool = True,
) -> CmdResult:
    """Execute a subprocess with shell=False and explicit timeout."""
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ApkDeltaError(
            "BINARY_NOT_FOUND",
            f"Required binary not found: {args[0]}",
            "Run `apkdelta device doctor` to verify SDK and PATH setup.",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ApkDeltaError(
            "COMMAND_TIMEOUT",
            f"Command timed out after {timeout}s: {' '.join(args[:4])}",
        ) from exc

    res = CmdResult(proc.returncode, proc.stdout, proc.stderr)
    if check and res.returncode != 0:
        msg = res.err_text.strip() or res.text.strip() or f"exit code {res.returncode}"
        raise ApkDeltaError("COMMAND_FAILED", f"{args[0]} failed: {msg}")
    return res


def get_adb_bin() -> str:
    adb = find_binary("adb", ("platform-tools",))
    if not adb:
        raise ApkDeltaError(
            "ADB_NOT_FOUND",
            "adb binary not found on PATH or ANDROID_HOME.",
            "Install Android platform-tools and ensure adb is on PATH.",
        )
    return adb


def _adb_prefix() -> list[str]:
    from apkdelta.remote import get_remote_target

    adb = get_adb_bin()
    remote = get_remote_target()
    if remote:
        return [adb, "-H", remote.host, "-P", str(remote.port)]
    return [adb]


def list_connected_devices() -> list[dict[str, str]]:
    res = run_cmd([*_adb_prefix(), "devices", "-l"], timeout=10.0)
    devices: list[dict[str, str]] = []
    for line in res.text.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        meta = " ".join(parts[2:])
        devices.append({"id": serial, "state": state, "meta": meta})
    return devices


def resolve_device_id(device_id: str | None = None) -> str:
    validated = validate_device_id(device_id)
    if validated:
        return validated
    devices = [d for d in list_connected_devices() if d["state"] == "device"]
    if not devices:
        raise ApkDeltaError(
            "NO_DEVICE",
            "No online Android devices or emulators found.",
            "Boot an emulator with `apkdelta device boot --avd <name>` or connect a device via USB.",
        )
    if len(devices) > 1:
        ids = ", ".join(d["id"] for d in devices)
        raise ApkDeltaError(
            "MULTIPLE_DEVICES",
            f"Multiple devices connected ({ids}).",
            "Pass --device-id / device_id to target a specific device.",
        )
    return devices[0]["id"]


def adb_run(
    device_id: str,
    adb_args: list[str],
    *,
    timeout: float = 30.0,
    check: bool = True,
) -> CmdResult:
    return run_cmd([*_adb_prefix(), "-s", device_id, *adb_args], timeout=timeout, check=check)


def get_screen_size(device_id: str) -> tuple[int, int]:
    res = adb_run(device_id, ["shell", "wm", "size"], timeout=10.0)
    text = res.text
    m = OVERRIDE_SIZE_RE.search(text) or WM_SIZE_RE.search(text)
    if not m:
        raise ApkDeltaError("SCREEN_SIZE_FAILED", f"Could not parse screen size from: {text!r}")
    return int(m.group(1)), int(m.group(2))


def get_foreground_screen(device_id: str) -> str:
    """Best-effort foreground Activity name across Android API levels."""
    res = adb_run(device_id, ["shell", "dumpsys", "window", "windows"], timeout=10.0, check=False)
    m = FOCUS_RE.search(res.text)
    if m:
        return m.group(1).rsplit("/", 1)[-1].lstrip(".")
    res2 = adb_run(device_id, ["shell", "dumpsys", "activity", "activities"], timeout=10.0, check=False)
    m2 = RESUMED_RE.search(res2.text)
    if m2:
        return m2.group(1).rsplit("/", 1)[-1].lstrip(".")
    return "UnknownScreen"
