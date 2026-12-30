"""Mocked ADB tests for device, act, and vision modules."""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from apkdelta.actions import run_act
from apkdelta.adb import CmdResult
from apkdelta.device import device_logs
from apkdelta.snapshot import parse_xml, save_snapshot_state
from apkdelta.vision import capture_screenshot

SAMPLE_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node class="android.widget.Button" resource-id="com.app:id/btn" text="Lantern" clickable="true" enabled="true" bounds="[100,200][300,400]" />
</hierarchy>
"""


def _png_bytes(w: int = 1080, h: int = 2400) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color=(20, 40, 80)).save(buf, format="PNG")
    return buf.getvalue()


def test_act_tap_uses_ref_center(tmp_path: Path) -> None:
    snap = parse_xml(SAMPLE_XML, screen="Courtyard")
    save_snapshot_state("emu-1", snap, workspace=tmp_path)

    calls: list[list[str]] = []

    def fake_adb(device_id: str, adb_args: list[str], **kwargs):  # type: ignore[no-untyped-def]
        calls.append(adb_args)
        if adb_args[:2] == ["exec-out", "uiautomator"]:
            return CmdResult(0, SAMPLE_XML.encode(), b"")
        if adb_args[:2] == ["shell", "dumpsys"]:
            return CmdResult(0, b"mCurrentFocus=Window{1 u0 com.app/.Courtyard}", b"")
        return CmdResult(0, b"", b"")

    with patch("apkdelta.actions.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.actions.adb_run", side_effect=fake_adb), \
         patch("apkdelta.snapshot.adb_run", side_effect=fake_adb), \
         patch("apkdelta.snapshot.get_foreground_screen", return_value="Courtyard"):
        _, out = run_act("tap", ref="e1", device_id="emu-1", workspace=tmp_path)

    assert out == "NO_CHANGE"
    assert ["shell", "input", "tap", "200", "300"] in calls


def test_device_logs_crash_fallback() -> None:
    def fake_adb(device_id: str, adb_args: list[str], **kwargs):  # type: ignore[no-untyped-def]
        if adb_args[:2] == ["shell", "pidof"]:
            return CmdResult(1, b"", b"")
        if "-b" in adb_args and "crash" in adb_args:
            return CmdResult(0, b"FATAL EXCEPTION: main com.app.kirasa", b"")
        return CmdResult(0, b"", b"")

    with patch("apkdelta.device.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.device.adb_run", side_effect=fake_adb):
        res = device_logs("com.app.kirasa", since="30s", device_id="emu-1")

    assert res["source"] == "crash+error_buffer"
    assert "FATAL EXCEPTION" in res["logs"]


def test_screenshot_crop_and_inline_webp(tmp_path: Path) -> None:
    snap = parse_xml(SAMPLE_XML, screen="Courtyard")
    save_snapshot_state("emu-1", snap, workspace=tmp_path)
    png = _png_bytes(1080, 2400)

    def fake_adb(device_id: str, adb_args: list[str], **kwargs):  # type: ignore[no-untyped-def]
        return CmdResult(0, png, b"")

    with patch("apkdelta.vision.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.vision.adb_run", side_effect=fake_adb):
        shot = capture_screenshot(ref="e1", inline=True, device_id="emu-1", workspace=tmp_path)

    assert Path(shot["path"]).is_file()
    assert shot["width"] == 200
    assert shot["height"] == 200
    assert shot["mime_type"] in ("image/webp", "image/jpeg")
    assert len(shot["inline_bytes"]) > 0
