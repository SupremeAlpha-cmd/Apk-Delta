"""Gradle and Flutter APK build wrapper with artifact metadata & SHA-256."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

from apkdelta.adb import find_binary, run_cmd
from apkdelta.errors import ApkDeltaError
from apkdelta.validation import resolve_workspace_path


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _detect_toolchain(project_root: Path) -> str:
    if (project_root / "pubspec.yaml").is_file():
        return "flutter"
    if (project_root / "gradlew").is_file() or (project_root / "build.gradle").is_file() or (project_root / "build.gradle.kts").is_file():
        return "gradle"
    raise ApkDeltaError(
        "TOOLCHAIN_NOT_DETECTED",
        f"Could not detect Flutter or Gradle project in {str(project_root)!r}.",
        "Pass toolchain='flutter' or toolchain='gradle' explicitly, or check project_dir.",
    )


def _find_latest_apk(search_roots: list[Path], mode: str) -> Path:
    candidates: list[Path] = []
    for root in search_roots:
        if root.is_dir():
            candidates.extend(p for p in root.rglob("*.apk") if p.is_file())
    if not candidates:
        raise ApkDeltaError("APK_NOT_FOUND", "Build succeeded but no .apk artifact was found.")
    preferred = [p for p in candidates if mode in p.name.lower()]
    pool = preferred or candidates
    return max(pool, key=lambda p: p.stat().st_mtime)


def build_apk(
    toolchain: str = "auto",
    *,
    project_dir: str = ".",
    mode: str = "debug",
    workspace: Path | None = None,
) -> dict[str, Any]:
    if mode not in ("debug", "release"):
        raise ApkDeltaError("INVALID_BUILD_MODE", f"Invalid mode {mode!r}; expected 'debug' or 'release'.")

    root = resolve_workspace_path(project_dir, base_dir=workspace, must_exist=True)
    if not root.is_dir():
        raise ApkDeltaError("INVALID_PROJECT_DIR", f"project_dir is not a directory: {root}")

    selected = _detect_toolchain(root) if toolchain == "auto" else toolchain
    start = time.monotonic()

    if selected == "flutter":
        flutter_bin = find_binary("flutter")
        if not flutter_bin:
            raise ApkDeltaError("FLUTTER_NOT_FOUND", "flutter binary not found on PATH.")
        run_cmd([flutter_bin, "build", "apk", f"--{mode}"], cwd=root, timeout=600.0)
        apk_path = _find_latest_apk([root / "build" / "app" / "outputs" / "flutter-apk"], mode)
    elif selected == "gradle":
        gradlew = root / "gradlew"
        gradle_bin = str(gradlew) if gradlew.is_file() else find_binary("gradle")
        if not gradle_bin:
            raise ApkDeltaError("GRADLE_NOT_FOUND", "Neither ./gradlew nor system gradle found.")
        task = "assembleDebug" if mode == "debug" else "assembleRelease"
        run_cmd([gradle_bin, task], cwd=root, timeout=600.0)
        apk_path = _find_latest_apk([root / "app" / "build" / "outputs" / "apk", root / "build" / "outputs" / "apk"], mode)
    else:
        raise ApkDeltaError("INVALID_TOOLCHAIN", f"Unsupported toolchain: {selected!r}")

    duration_s = round(time.monotonic() - start, 2)
    return {
        "toolchain": selected,
        "mode": mode,
        "apk_path": str(apk_path),
        "size_bytes": apk_path.stat().st_size,
        "duration_s": duration_s,
        "sha256": _sha256_file(apk_path),
    }
