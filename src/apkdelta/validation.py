"""Strict input validation and path-traversal guards."""

from __future__ import annotations

import re
from pathlib import Path

from apkdelta.errors import ApkDeltaError

PACKAGE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+$")
REF_RE = re.compile(r"^e[1-9][0-9]*$")
SERIAL_RE = re.compile(r"^[a-zA-Z0-9._:-]+$")
AVD_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
KEYCODE_RE = re.compile(r"^[A-Z0-9_]+$")
SINCE_RE = re.compile(r"^(\d+)([smhd])$")

DIRECTION_SWIPES: dict[str, tuple[float, float, float, float]] = {
    "up": (0.5, 0.8, 0.5, 0.2),
    "down": (0.5, 0.2, 0.5, 0.8),
    "left": (0.8, 0.5, 0.2, 0.5),
    "right": (0.2, 0.5, 0.8, 0.5),
}


def validate_package(package: str) -> str:
    pkg = package.strip()
    if not PACKAGE_RE.fullmatch(pkg):
        raise ApkDeltaError(
            "INVALID_PACKAGE",
            f"Invalid Android package name: {package!r}",
            "Expected reverse-domain format like 'com.example.app'.",
        )
    return pkg


def validate_ref(ref: str) -> str:
    cleaned = ref.strip()
    if not REF_RE.fullmatch(cleaned):
        raise ApkDeltaError(
            "INVALID_REF",
            f"Invalid element ref: {ref!r}",
            "Expected ref like 'e1', 'e2', etc. from the latest snapshot.",
        )
    return cleaned


def validate_device_id(device_id: str | None) -> str | None:
    if device_id is None:
        return None
    cleaned = device_id.strip()
    if not cleaned or not SERIAL_RE.fullmatch(cleaned):
        raise ApkDeltaError(
            "INVALID_DEVICE_ID",
            f"Invalid device serial: {device_id!r}",
        )
    return cleaned


def validate_avd(avd: str) -> str:
    cleaned = avd.strip()
    if not AVD_RE.fullmatch(cleaned):
        raise ApkDeltaError("INVALID_AVD", f"Invalid AVD name: {avd!r}")
    return cleaned


def validate_keycode(keycode: str) -> str:
    cleaned = keycode.strip().upper()
    if not cleaned.startswith("KEYCODE_"):
        candidate = f"KEYCODE_{cleaned}"
    else:
        candidate = cleaned
    if not KEYCODE_RE.fullmatch(candidate):
        raise ApkDeltaError("INVALID_KEYCODE", f"Invalid Android keycode: {keycode!r}")
    return candidate


def parse_norm_point(raw: str) -> tuple[float, float]:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2:
        raise ApkDeltaError(
            "INVALID_COORDS",
            f"Expected 'x,y' normalized coordinates, got {raw!r}",
        )
    try:
        x, y = float(parts[0]), float(parts[1])
    except ValueError as exc:
        raise ApkDeltaError("INVALID_COORDS", f"Non-numeric coordinates: {raw!r}") from exc
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise ApkDeltaError(
            "COORDS_OUT_OF_BOUNDS",
            f"Coordinates must be between 0.0 and 1.0, got ({x}, {y}).",
        )
    return x, y


def parse_swipe_coords(raw: str) -> tuple[float, float, float, float]:
    cleaned = raw.strip().lower()
    if cleaned in DIRECTION_SWIPES:
        return DIRECTION_SWIPES[cleaned]
    if "->" not in raw:
        raise ApkDeltaError(
            "INVALID_COORDS",
            f"Expected 'x1,y1->x2,y2' or direction (up/down/left/right), got {raw!r}",
        )
    start, end = raw.split("->", 1)
    x1, y1 = parse_norm_point(start)
    x2, y2 = parse_norm_point(end)
    return x1, y1, x2, y2


def parse_since_seconds(since: str) -> int:
    m = SINCE_RE.fullmatch(since.strip().lower())
    if not m:
        raise ApkDeltaError(
            "INVALID_SINCE",
            f"Invalid duration {since!r}. Use e.g. '30s', '5m', '1h'.",
        )
    val = int(m.group(1))
    unit = m.group(2)
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    return val * mult


def resolve_workspace_path(raw_path: str, base_dir: Path | None = None, must_exist: bool = False) -> Path:
    """Resolve a path and guard against directory traversal outside base_dir."""
    root = (base_dir or Path.cwd()).resolve()
    candidate = Path(raw_path)
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ApkDeltaError(
            "PATH_TRAVERSAL",
            f"Path {raw_path!r} resolves outside workspace {str(root)!r}.",
        ) from exc
    if must_exist and not resolved.exists():
        raise ApkDeltaError("FILE_NOT_FOUND", f"File not found: {resolved}")
    return resolved


def escape_adb_input_text(text: str) -> str:
    """Escape text for `adb shell input text` (which passes through on-device sh)."""
    if not text:
        raise ApkDeltaError("EMPTY_TEXT", "Text to type cannot be empty.")
    if any(ord(ch) < 32 and ch != "\t" for ch in text):
        raise ApkDeltaError(
            "INVALID_TEXT",
            "Newlines and control characters are not allowed in `type` text.",
            "Split lines into multiple `type` calls and use `act key ENTER` between them.",
        )
    if "%s" in text:
        raise ApkDeltaError(
            "UNESCAPABLE_TEXT",
            "Literal '%s' cannot be typed via `adb shell input text` because Android treats '%s' as a space.",
        )
    try:
        text.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ApkDeltaError(
            "NON_ASCII_TEXT",
            "adb shell input text only supports ASCII characters.",
            "Replace non-ASCII characters or use a test-friendly ASCII input.",
        ) from exc

    # Escape characters interpreted by Android's sh and `input text` (%s = space).
    special = set(r"""\'"`$&|;<>(){}[]*?~!#^""")
    out: list[str] = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch == "\t":
            out.append("%s")
        elif ch in special:
            out.append(f"\\{ch}")
        else:
            out.append(ch)
    return "".join(out)
