"""Android device, emulator, app lifecycle, and PID-scoped logcat management."""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import Any

from apkdelta.adb import (
    adb_run,
    find_binary,
    get_adb_bin,
    list_connected_devices,
    resolve_device_id,
    run_cmd,
)
from apkdelta.errors import ApkDeltaError
from apkdelta.validation import (
    parse_since_seconds,
    resolve_workspace_path,
    validate_avd,
    validate_package,
)


def device_doctor() -> dict[str, Any]:
    """Check availability of adb, emulator, flutter, gradle, and connected devices."""
    adb = find_binary("adb", ("platform-tools",))
    emulator = find_binary("emulator", ("emulator",))
    flutter = find_binary("flutter")
    gradle = find_binary("gradle")

    devices: list[dict[str, str]] = []
    if adb:
        try:
            devices = list_connected_devices()
        except ApkDeltaError:
            devices = []

    return {
        "adb": adb or "missing",
        "emulator": emulator or "missing",
        "flutter": flutter or "missing",
        "gradle": gradle or "missing",
        "devices": devices,
        "ready": bool(adb),
    }


def device_list() -> list[dict[str, str]]:
    return list_connected_devices()


def device_boot(avd: str, timeout_s: int = 120) -> dict[str, Any]:
    avd_name = validate_avd(avd)
    emu = find_binary("emulator", ("emulator",))
    if not emu:
        raise ApkDeltaError(
            "EMULATOR_NOT_FOUND",
            "Android emulator binary not found on PATH or ANDROID_HOME.",
        )

    before = {d["id"] for d in list_connected_devices()}
    subprocess.Popen(
        [emu, "-avd", avd_name, "-no-window", "-no-audio", "-no-boot-anim"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        shell=False,
    )

    deadline = time.monotonic() + timeout_s
    target_id: str | None = None
    while time.monotonic() < deadline:
        current = list_connected_devices()
        new_online = [d["id"] for d in current if d["id"] not in before and d["state"] == "device"]
        if new_online:
            target_id = new_online[0]
            break
        time.sleep(1.5)

    if not target_id:
        raise ApkDeltaError(
            "BOOT_TIMEOUT",
            f"Emulator '{avd_name}' did not appear online within {timeout_s}s.",
        )

    while time.monotonic() < deadline:
        res = adb_run(target_id, ["shell", "getprop", "sys.boot_completed"], timeout=10.0, check=False)
        if res.text.strip() == "1":
            return {"device_id": target_id, "avd": avd_name, "status": "booted"}
        time.sleep(1.5)

    raise ApkDeltaError(
        "BOOT_TIMEOUT",
        f"Emulator '{target_id}' did not finish sys.boot_completed within {timeout_s}s.",
    )


def device_stop(device_id: str | None = None) -> dict[str, str]:
    target = resolve_device_id(device_id)
    adb_run(target, ["emu", "kill"], timeout=15.0)
    return {"device_id": target, "status": "stopped"}


def device_install(
    apk_path: str,
    *,
    device_id: str | None = None,
    workspace: Path | None = None,
) -> dict[str, str]:
    target = resolve_device_id(device_id)
    resolved = resolve_workspace_path(apk_path, base_dir=workspace, must_exist=True)
    if resolved.suffix.lower() != ".apk":
        raise ApkDeltaError("INVALID_APK", f"Expected an .apk file, got {resolved.name!r}")
    adb_run(target, ["install", "-r", "-t", str(resolved)], timeout=120.0)
    return {"device_id": target, "apk_path": str(resolved), "status": "installed"}


_COMPONENT_RE = re.compile(r"([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+)/(\.?[A-Za-z][A-Za-z0-9_$.]*)")


def _resolve_launcher_component(target: str, pkg: str) -> str | None:
    """Resolve LAUNCHER activity via cmd package; monkey is unreliable on some images."""
    for args in (
        ["shell", "cmd", "package", "resolve-activity", "--brief", "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", pkg],
        ["shell", "cmd", "package", "resolve-activity", "--brief", pkg],
        ["shell", "pm", "resolve-activity", "--brief", pkg],
    ):
        res = adb_run(target, args, timeout=15.0, check=False)
        if res.returncode != 0:
            continue
        for line in res.text.splitlines():
            m = _COMPONENT_RE.search(line.strip())
            if m and m.group(1) == pkg:
                activity = m.group(2)
                if activity.startswith("."):
                    activity = pkg + activity
                return f"{pkg}/{activity}"
    return None


def device_launch(package: str, *, device_id: str | None = None) -> dict[str, str]:
    target = resolve_device_id(device_id)
    pkg = validate_package(package)
    errors: list[str] = []
    component = _resolve_launcher_component(target, pkg)
    attempts: list[tuple[str, list[str]]] = []
    if component:
        attempts.append(("am_start_component", ["shell", "am", "start", "-n", component]))
    attempts.append(("am_start_intent", ["shell", "am", "start", "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", "-p", pkg]))
    attempts.append(("monkey", ["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"]))
    for method, args in attempts:
        res = adb_run(target, args, timeout=20.0, check=False)
        text = (res.text + "\n" + res.err_text).strip()
        failed = res.returncode != 0 or "No activities found" in text or "Error:" in text or "does not exist" in text
        if not failed:
            out = {"device_id": target, "package": pkg, "status": "launched", "method": method}
            if component:
                out["component"] = component
            return out
        errors.append(f"{method}: rc={res.returncode} {text[:300]}")
    raise ApkDeltaError(
        "LAUNCH_FAILED",
        f"Could not launch package {pkg!r}: " + " | ".join(errors),
        "Verify the package is installed and has a LAUNCHER activity.",
    )


def device_clear(package: str, *, device_id: str | None = None) -> dict[str, str]:
    target = resolve_device_id(device_id)
    pkg = validate_package(package)
    adb_run(target, ["shell", "pm", "clear", pkg], timeout=20.0)
    return {"device_id": target, "package": pkg, "status": "cleared"}


_NOISE_RE = re.compile(
    r"(EGL|gralloc|BufferQueue|SurfaceFlinger|HWUI|OpenGLRenderer|vulkan|Adreno|Mali|"
    r"libEGL|eglMakeCurrent|eglSwapBuffers|Choreographer.*Skipped|Davey!|"
    r"eglCreate|GraphicBuffer|BLASTBufferQueue|input.*(Channel|dispatcher)|"
    r"WindowManager.*(relayout|addWindow)|ActivityTaskManager.*START)",
    re.IGNORECASE,
)
_SIGNAL_RE = re.compile(
    r"(FATAL EXCEPTION|AndroidRuntime|Exception|Error|Caused by|flutter|Unhandled|"
    r"Process:.*PID|ANR in|signal \d+|Abort message)",
    re.IGNORECASE,
)


def clean_log_lines(lines: list[str], package: str | None = None, *, max_lines: int = 80) -> list[str]:
    """Drop graphics/window noise, dedupe, keep signal lines (crashes first in tail order)."""
    kept: list[str] = []
    seen: set[str] = set()
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        signal = bool(_SIGNAL_RE.search(line)) or bool(package and package in line)
        if _NOISE_RE.search(line) and not signal:
            continue
        # Collapse repeated identical lines (logcat spam) keeping first occurrence.
        key = re.sub(r"^\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+\s+\d+\s+\d+\s+", "", line)
        if key in seen:
            continue
        seen.add(key)
        kept.append(line)
    if len(kept) <= max_lines:
        return kept
    # Over budget: prefer signal lines, preserve chronological order among chosen.
    signal_idx = [i for i, ln in enumerate(kept) if _SIGNAL_RE.search(ln) or (package and package in ln)]
    chosen = set(signal_idx[-max_lines:]) if len(signal_idx) >= max_lines else set(signal_idx)
    # Fill remaining budget with most recent non-signal lines.
    for i in range(len(kept) - 1, -1, -1):
        if len(chosen) >= max_lines:
            break
        chosen.add(i)
    return [kept[i] for i in sorted(chosen)]


def device_logs(
    package: str | None = None,
    *,
    since: str | None = None,
    device_id: str | None = None,
    max_lines: int = 80,
) -> dict[str, Any]:
    target = resolve_device_id(device_id)
    pkg = validate_package(package) if package else None
    since_sec = parse_since_seconds(since) if since else 60

    pid: str | None = None
    if pkg:
        pid_res = adb_run(target, ["shell", "pidof", pkg], timeout=10.0, check=False)
        pids = pid_res.text.strip().split()
        if pids:
            pid = pids[0]

    if pid:
        res = adb_run(target, ["logcat", "-d", "--pid", pid, "*:W"], timeout=15.0, check=False)
        lines = [ln for ln in res.text.splitlines() if ln.strip()]
        source = f"pid:{pid}"
    else:
        # App may have crashed and exited; inspect crash buffer and recent logcat filtered by package.
        crash_res = adb_run(target, ["logcat", "-b", "crash", "-d"], timeout=15.0, check=False)
        main_res = adb_run(target, ["logcat", "-d", "-t", str(since_sec * 20), "*:E"], timeout=15.0, check=False)
        combined = crash_res.text.splitlines() + main_res.text.splitlines()
        if pkg:
            lines = [ln for ln in combined if pkg in ln or "FATAL EXCEPTION" in ln or "AndroidRuntime" in ln]
        else:
            lines = [ln for ln in combined if ln.strip()]
        source = "crash+error_buffer"

    tail = clean_log_lines(lines, pkg, max_lines=max_lines)
    return {
        "device_id": target,
        "package": pkg,
        "source": source,
        "line_count": len(tail),
        "logs": "\n".join(tail) if tail else "(no matching logs)",
    }


_TOTAL_PSS_RE = re.compile(r"TOTAL\s+PSS:\s*(\d+)")
_TOTAL_FRAMES_RE = re.compile(r"Total frames rendered:\s*(\d+)")
_JANKY_FRAMES_RE = re.compile(r"Janky frames:\s*(\d+)\s*\(([^)]+)\)")


def device_metrics(package: str, *, device_id: str | None = None) -> dict[str, Any]:
    """Capture compact memory (PSS) and frame/jank telemetry for a running package."""
    target = resolve_device_id(device_id)
    pkg = validate_package(package)
    mem = adb_run(target, ["shell", "dumpsys", "meminfo", pkg], timeout=15.0, check=False)
    gfx = adb_run(target, ["shell", "dumpsys", "gfxinfo", pkg], timeout=15.0, check=False)

    pss_match = _TOTAL_PSS_RE.search(mem.text)
    total_frames = _TOTAL_FRAMES_RE.search(gfx.text)
    janky_frames = _JANKY_FRAMES_RE.search(gfx.text)

    return {
        "device_id": target,
        "package": pkg,
        "total_pss_kb": int(pss_match.group(1)) if pss_match else None,
        "total_frames": int(total_frames.group(1)) if total_frames else None,
        "janky_frames": int(janky_frames.group(1)) if janky_frames else None,
        "jank_percent": janky_frames.group(2) if janky_frames else None,
    }


def run_device_action(
    action: str,
    *,
    device_id: str | None = None,
    avd: str | None = None,
    apk_path: str | None = None,
    package: str | None = None,
    since: str | None = None,
    workspace: Path | None = None,
) -> dict[str, Any]:
    if action == "doctor":
        return device_doctor()
    if action == "list":
        return {"devices": device_list()}
    if action == "boot":
        if not avd:
            raise ApkDeltaError("MISSING_AVD", "Action 'boot' requires 'avd'.")
        return device_boot(avd)
    if action == "stop":
        return device_stop(device_id)
    if action == "install":
        if not apk_path:
            raise ApkDeltaError("MISSING_APK_PATH", "Action 'install' requires 'apk_path'.")
        return device_install(apk_path, device_id=device_id, workspace=workspace)
    if action == "launch":
        if not package:
            raise ApkDeltaError("MISSING_PACKAGE", "Action 'launch' requires 'package'.")
        return device_launch(package, device_id=device_id)
    if action == "clear":
        if not package:
            raise ApkDeltaError("MISSING_PACKAGE", "Action 'clear' requires 'package'.")
        return device_clear(package, device_id=device_id)
    if action == "logs":
        return device_logs(package, since=since, device_id=device_id)
    if action == "metrics":
        if not package:
            raise ApkDeltaError("MISSING_PACKAGE", "Action 'metrics' requires 'package'.")
        return device_metrics(package, device_id=device_id)
    raise ApkDeltaError("UNKNOWN_DEVICE_ACTION", f"Unknown device action: {action!r}")
