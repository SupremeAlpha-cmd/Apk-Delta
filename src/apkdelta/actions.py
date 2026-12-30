"""UI interaction primitives (`tap`, `swipe`, `type`, `key`, `wait_for`) returning diffs."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from apkdelta.adb import adb_run, get_screen_size, resolve_device_id
from apkdelta.errors import ApkDeltaError
from apkdelta.snapshot import Snapshot, capture_snapshot, diff_snapshots, load_snapshot_state
from apkdelta.validation import (
    escape_adb_input_text,
    parse_norm_point,
    parse_swipe_coords,
    validate_keycode,
    validate_ref,
)


def _resolve_target_xy(
    device_id: str,
    *,
    ref: str | None = None,
    coords: str | None = None,
    prev: Snapshot | None = None,
    workspace: Path | None = None,
) -> tuple[int, int]:
    if ref:
        valid_ref = validate_ref(ref)
        snap = prev or load_snapshot_state(device_id, workspace)
        if snap is None:
            raise ApkDeltaError(
                "NO_SNAPSHOT_STATE",
                f"Cannot resolve ref {valid_ref!r} without a prior snapshot.",
                "Run `snapshot --full` first.",
            )
        node = snap.by_ref().get(valid_ref)
        if node is None:
            raise ApkDeltaError(
                "REF_NOT_FOUND",
                f"Ref {valid_ref!r} not found in snapshot {snap.rev}.",
                "Run `snapshot --full` to inspect current screen refs.",
            )
        return node.center

    if coords:
        nx, ny = parse_norm_point(coords)
        w, h = get_screen_size(device_id)
        return int(round(nx * w)), int(round(ny * h))

    raise ApkDeltaError("MISSING_TARGET", "Provide either 'ref' or 'coords'.")


def run_act(
    action: str,
    *,
    ref: str | None = None,
    coords: str | None = None,
    text: str | None = None,
    keycode: str | None = None,
    timeout_s: int = 15,
    clear_first: bool = False,
    gone: bool = False,
    device_id: str | None = None,
    prev: Snapshot | None = None,
    workspace: Path | None = None,
) -> tuple[Snapshot, str]:
    target = resolve_device_id(device_id)
    prior = prev or load_snapshot_state(target, workspace)

    if action == "tap":
        if not ref and not coords and text:
            # Tap-by-text: stable across ref churn / navigation, ideal for flows.
            snap = prior
            if snap is None:
                snap, _ = capture_snapshot(target, mode="full", workspace=workspace)
                prior = snap
            needle = text.strip().lower()
            exact = [n for n in snap.nodes if n.label.lower() == needle]
            partial = [n for n in snap.nodes if needle in n.label.lower()]
            matches = exact or partial
            if not matches:
                raise ApkDeltaError("TEXT_NOT_FOUND", f"No element matching text {text!r} on screen {snap.screen!r}.", "Run snapshot --full to inspect labels.")
            if len(matches) > 1:
                raise ApkDeltaError("TEXT_AMBIGUOUS", f"Text {text!r} matches {len(matches)} elements: " + ", ".join(f"{n.label!r}[{n.ref}]" for n in matches), "Use a ref or more specific text.")
            ref = matches[0].ref
        x, y = _resolve_target_xy(target, ref=ref, coords=coords, prev=prior, workspace=workspace)
        adb_run(target, ["shell", "input", "tap", str(x), str(y)], timeout=15.0)
        return capture_snapshot(target, mode="diff", prev=prior, workspace=workspace)

    if action == "swipe":
        if not coords:
            raise ApkDeltaError("MISSING_COORDS", "Action 'swipe' requires 'coords' ('x1,y1->x2,y2' or up/down/left/right).")
        nx1, ny1, nx2, ny2 = parse_swipe_coords(coords)
        w, h = get_screen_size(target)
        x1, y1 = int(round(nx1 * w)), int(round(ny1 * h))
        x2, y2 = int(round(nx2 * w)), int(round(ny2 * h))
        adb_run(target, ["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), "300"], timeout=15.0)
        return capture_snapshot(target, mode="diff", prev=prior, workspace=workspace)

    if action == "type":
        if text is None:
            raise ApkDeltaError("MISSING_TEXT", "Action 'type' requires 'text'.")
        if ref or coords:
            x, y = _resolve_target_xy(target, ref=ref, coords=coords, prev=prior, workspace=workspace)
            adb_run(target, ["shell", "input", "tap", str(x), str(y)], timeout=15.0)
            time.sleep(0.15)
        if clear_first:
            # Select-all + backspace works across most Android EditTexts without extra permissions.
            adb_run(target, ["shell", "input", "keyevent", "KEYCODE_MOVE_END"], timeout=10.0)
            adb_run(target, ["shell", "input", "keyevent", "--longpress", "KEYCODE_DEL"], timeout=10.0)
        escaped = escape_adb_input_text(text)
        adb_run(target, ["shell", "input", "text", escaped], timeout=15.0)
        return capture_snapshot(target, mode="diff", prev=prior, workspace=workspace)

    if action == "key":
        if not keycode:
            raise ApkDeltaError("MISSING_KEYCODE", "Action 'key' requires 'keycode'.")
        kc = validate_keycode(keycode)
        adb_run(target, ["shell", "input", "keyevent", kc], timeout=15.0)
        return capture_snapshot(target, mode="diff", prev=prior, workspace=workspace)

    if action == "wait_for":
        if not text:
            raise ApkDeltaError("MISSING_TEXT", "Action 'wait_for' requires 'text' to wait for.")
        needle = text.strip().lower()
        initial_prior = prior
        deadline = time.monotonic() + max(1, min(timeout_s, 120))
        while time.monotonic() < deadline:
            curr, _ = capture_snapshot(target, mode="diff", prev=prior, workspace=workspace)
            matched = any(needle in n.label.lower() or needle in n.value.lower() for n in curr.nodes)
            if (not gone and matched) or (gone and not matched):
                return curr, diff_snapshots(initial_prior, curr)
            prior = curr
            time.sleep(0.6)
        cond = f"disappear: {text!r}" if gone else f"appear: {text!r}"
        raise ApkDeltaError("WAIT_TIMEOUT", f"Timed out after {timeout_s}s waiting for {cond}.")

    raise ApkDeltaError("UNKNOWN_ACT", f"Unknown act action: {action!r}")
