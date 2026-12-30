"""Lazy, smart vision: full PNGs on disk, optional ref crop and downscaled WebP/JPEG."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image

from apkdelta.adb import adb_run, resolve_device_id
from apkdelta.errors import ApkDeltaError
from apkdelta.snapshot import Snapshot, load_snapshot_state
from apkdelta.validation import validate_ref


def capture_screenshot(
    *,
    ref: str | None = None,
    inline: bool = False,
    device_id: str | None = None,
    prev: Snapshot | None = None,
    workspace: Path | None = None,
    max_dim: int = 720,
) -> dict[str, Any]:
    target = resolve_device_id(device_id)
    root = (workspace or Path.cwd()).resolve()
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = root / ".apkdelta" / "runs" / ts
    out_dir.mkdir(parents=True, exist_ok=True)

    res = adb_run(target, ["exec-out", "screencap", "-p"], timeout=20.0)
    if not res.stdout.startswith(b"\x89PNG"):
        raise ApkDeltaError("SCREENCAP_FAILED", "adb screencap did not return a valid PNG stream.")

    img = Image.open(io.BytesIO(res.stdout))
    if ref:
        valid_ref = validate_ref(ref)
        snap = prev or load_snapshot_state(target, root)
        if snap is None or valid_ref not in snap.by_ref():
            raise ApkDeltaError(
                "REF_NOT_FOUND",
                f"Cannot crop screenshot: ref {valid_ref!r} not in latest snapshot.",
            )
        x1, y1, x2, y2 = snap.by_ref()[valid_ref].bounds
        img = img.crop((x1, y1, x2, y2))
        png_path = out_dir / f"screen_{valid_ref}.png"
    else:
        png_path = out_dir / "screen.png"

    img.save(png_path, format="PNG")
    result: dict[str, Any] = {
        "device_id": target,
        "path": str(png_path),
        "width": img.width,
        "height": img.height,
    }

    if inline:
        thumb = img.copy()
        thumb.thumbnail((max_dim, max_dim))
        if thumb.mode not in ("RGB", "RGBA"):
            thumb = thumb.convert("RGB")
        buf = io.BytesIO()
        try:
            thumb.save(buf, format="WEBP", quality=75)
            mime = "image/webp"
        except Exception:
            thumb.convert("RGB").save(buf, format="JPEG", quality=75)
            mime = "image/jpeg"
        result["inline_bytes"] = buf.getvalue()
        result["mime_type"] = mime
        result["inline_width"] = thumb.width
        result["inline_height"] = thumb.height

    return result
