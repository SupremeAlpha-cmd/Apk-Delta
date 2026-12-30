"""Fast inner-loop headless test runner (Flutter widget tests / Gradle JVM tests)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from apkdelta.adb import find_binary, run_cmd
from apkdelta.builder import detect_toolchain
from apkdelta.errors import ApkDeltaError
from apkdelta.validation import resolve_workspace_path


def run_fast_check(
    toolchain: str = "auto",
    *,
    project_dir: str = ".",
    workspace: Path | None = None,
) -> dict[str, Any]:
    """Run headless JVM/widget tests in seconds without booting an Android emulator."""
    root = resolve_workspace_path(project_dir, base_dir=workspace, must_exist=True)
    selected = detect_toolchain(root) if toolchain == "auto" else toolchain
    start = time.monotonic()

    if selected == "flutter":
        flutter_bin = find_binary("flutter")
        if not flutter_bin:
            raise ApkDeltaError("FLUTTER_NOT_FOUND", "flutter binary not found on PATH.")
        res = run_cmd([flutter_bin, "test", "--no-pub"], cwd=root, timeout=300.0)
    elif selected in ("gradle", "react-native", "expo"):
        android_root = root / "android" if (root / "android").is_dir() else root
        gradlew = android_root / "gradlew"
        gradle_bin = str(gradlew) if gradlew.is_file() else find_binary("gradle")
        if not gradle_bin:
            raise ApkDeltaError("GRADLE_NOT_FOUND", "Neither ./gradlew nor system gradle found.")
        res = run_cmd([gradle_bin, "testDebugUnitTest"], cwd=android_root, timeout=300.0)
    else:
        raise ApkDeltaError("INVALID_TOOLCHAIN", f"Fast check unsupported for toolchain: {selected!r}")

    lines = [ln for ln in res.text.splitlines() if ln.strip()]
    return {
        "ok": True,
        "toolchain": selected,
        "duration_s": round(time.monotonic() - start, 2),
        "summary": "\n".join(lines[-15:]),
    }
