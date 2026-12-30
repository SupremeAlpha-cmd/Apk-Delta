"""Gradle, Flutter, Expo, and React Native APK build wrapper with SHA-256."""

from __future__ import annotations

import hashlib
import json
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


def detect_toolchain(project_root: Path) -> str:
    if (project_root / "pubspec.yaml").is_file():
        return "flutter"
    pkg_json = project_root / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
            deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
            if "expo" in deps:
                return "expo"
            if "react-native" in deps:
                return "react-native"
        except (OSError, ValueError):
            pass
    if (
        (project_root / "gradlew").is_file()
        or (project_root / "build.gradle").is_file()
        or (project_root / "build.gradle.kts").is_file()
    ):
        return "gradle"
    raise ApkDeltaError(
        "TOOLCHAIN_NOT_DETECTED",
        f"Could not detect Flutter, Expo, React Native, or Gradle project in {str(project_root)!r}.",
        "Pass toolchain='flutter'|'gradle'|'expo'|'react-native' explicitly, or check project_dir.",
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

    selected = detect_toolchain(root) if toolchain == "auto" else toolchain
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
    elif selected == "expo":
        npx_bin = find_binary("npx")
        if not npx_bin:
            raise ApkDeltaError("NPX_NOT_FOUND", "npx binary not found on PATH.")
        if not (root / "android").is_dir():
            run_cmd([npx_bin, "expo", "prebuild", "--platform", "android", "--non-interactive"], cwd=root, timeout=300.0)
        gradlew = root / "android" / "gradlew"
        gradle_bin = str(gradlew) if gradlew.is_file() else find_binary("gradle")
        if not gradle_bin:
            raise ApkDeltaError("GRADLE_NOT_FOUND", "Neither android/gradlew nor system gradle found.")
        task = "assembleDebug" if mode == "debug" else "assembleRelease"
        run_cmd([gradle_bin, task], cwd=root / "android", timeout=600.0)
        apk_path = _find_latest_apk([root / "android" / "app" / "build" / "outputs" / "apk"], mode)
    elif selected == "react-native":
        android_dir = root / "android"
        gradlew = android_dir / "gradlew"
        gradle_bin = str(gradlew) if gradlew.is_file() else find_binary("gradle")
        if not gradle_bin or not android_dir.is_dir():
            raise ApkDeltaError("GRADLE_NOT_FOUND", "React Native android/gradlew not found.")
        task = "assembleDebug" if mode == "debug" else "assembleRelease"
        run_cmd([gradle_bin, task], cwd=android_dir, timeout=600.0)
        apk_path = _find_latest_apk([android_dir / "app" / "build" / "outputs" / "apk"], mode)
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
