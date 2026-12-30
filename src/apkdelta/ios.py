"""Cross-platform iOS Simulator driver via `xcrun simctl` (macOS only, v0.4)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from apkdelta.adb import find_binary, run_cmd
from apkdelta.errors import ApkDeltaError


def _ensure_macos_xcrun() -> str:
    if sys.platform != "darwin":
        raise ApkDeltaError(
            "UNSUPPORTED_PLATFORM",
            "iOS Simulator requires macOS (darwin) with Xcode command-line tools.",
        )
    xcrun = find_binary("xcrun")
    if not xcrun:
        raise ApkDeltaError("XCRUN_NOT_FOUND", "xcrun binary not found on PATH.")
    return xcrun


def list_simulators() -> list[dict[str, str]]:
    xcrun = _ensure_macos_xcrun()
    res = run_cmd([xcrun, "simctl", "list", "devices", "--json"], timeout=15.0)
    data = json.loads(res.text)
    out: list[dict[str, str]] = []
    for runtime, devices in data.get("devices", {}).items():
        for dev in devices:
            if dev.get("isAvailable", True):
                out.append({
                    "id": dev["udid"],
                    "name": dev["name"],
                    "state": dev["state"],
                    "runtime": runtime,
                })
    return out


def boot_simulator(udid: str) -> dict[str, str]:
    xcrun = _ensure_macos_xcrun()
    run_cmd([xcrun, "simctl", "boot", udid], timeout=60.0)
    return {"device_id": udid, "status": "booted", "platform": "ios"}


def stop_simulator(udid: str) -> dict[str, str]:
    xcrun = _ensure_macos_xcrun()
    run_cmd([xcrun, "simctl", "shutdown", udid], timeout=30.0)
    return {"device_id": udid, "status": "stopped", "platform": "ios"}


def install_ios_app(udid: str, app_path: Path) -> dict[str, str]:
    xcrun = _ensure_macos_xcrun()
    run_cmd([xcrun, "simctl", "install", udid, str(app_path)], timeout=120.0)
    return {"device_id": udid, "app_path": str(app_path), "status": "installed", "platform": "ios"}


def launch_ios_app(udid: str, bundle_id: str) -> dict[str, str]:
    xcrun = _ensure_macos_xcrun()
    run_cmd([xcrun, "simctl", "launch", udid, bundle_id], timeout=30.0)
    return {"device_id": udid, "bundle_id": bundle_id, "status": "launched", "platform": "ios"}


def screenshot_simulator(udid: str, out_path: Path) -> dict[str, str]:
    xcrun = _ensure_macos_xcrun()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    run_cmd([xcrun, "simctl", "io", udid, "screenshot", str(out_path)], timeout=20.0)
    return {"device_id": udid, "path": str(out_path), "platform": "ios"}
