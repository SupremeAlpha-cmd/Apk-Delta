"""Regression tests for real-device bugs (Kirasa on InstaBox Android, 30 Dec 2026)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from apkdelta.adb import CmdResult
from apkdelta.device import clean_log_lines, device_launch
from apkdelta.flow import run_flow
from apkdelta.snapshot import Snapshot, UINode, load_snapshot_state, parse_xml, save_snapshot_state

COURTYARD = """<hierarchy>
<node class="android.widget.Button" text="" content-desc="Lantern" clickable="true" enabled="true" bounds="[100,200][300,400]" />
<node class="android.widget.Button" text="" content-desc="Gate" clickable="true" enabled="true" bounds="[400,200][600,400]" />
</hierarchy>"""
LESSON = """<hierarchy>
<node class="android.widget.Button" text="" content-desc="Back" clickable="true" enabled="true" bounds="[8,56][104,152]" />
<node class="android.widget.ProgressBar" text="" content-desc="17" clickable="false" enabled="true" bounds="[40,200][680,208]" />
<node class="android.view.View" text="こんにちは" content-desc="" clickable="false" enabled="true" bounds="[40,240][40,240]" />
</hierarchy>"""


def test_launch_resolves_activity_and_uses_am_start() -> None:
    calls = []

    def fake(device_id, args, **kw):
        calls.append(args)
        if "resolve-activity" in args:
            return CmdResult(0, b"com.javin.ozel.kirasa/.MainActivity\n", b"")
        if args[:3] == ["shell", "am", "start"]:
            return CmdResult(0, b"Starting: Intent { cmp=com.javin.ozel.kirasa/.MainActivity }", b"")
        return CmdResult(251, b"", b"monkey failed")

    with patch("apkdelta.device.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.device.adb_run", side_effect=fake):
        res = device_launch("com.javin.ozel.kirasa", device_id="emu-1")
    assert res["method"] == "am_start_component"
    assert res["component"] == "com.javin.ozel.kirasa/com.javin.ozel.kirasa.MainActivity"
    assert not any("monkey" in c for c in calls)


def test_launch_falls_back_to_monkey() -> None:
    def fake(device_id, args, **kw):
        if "resolve-activity" in args:
            return CmdResult(1, b"", b"unknown")
        if "monkey" in args:
            return CmdResult(0, b"Events injected: 1", b"")
        return CmdResult(1, b"Error: Activity not started", b"")

    with patch("apkdelta.device.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.device.adb_run", side_effect=fake):
        assert device_launch("com.example.app", device_id="emu-1")["method"] == "monkey"


def test_refs_survive_navigation_away_and_back(tmp_path: Path) -> None:
    s1 = parse_xml(COURTYARD, screen="Courtyard")
    lantern_ref = [n.ref for n in s1.nodes if n.label == "Lantern"][0]
    s2 = parse_xml(LESSON, screen="Lesson", prev=s1)
    s3 = parse_xml(COURTYARD, screen="Courtyard", prev=s2)
    assert [n.ref for n in s3.nodes if n.label == "Lantern"][0] == lantern_ref
    # Registry persists through state file too.
    save_snapshot_state("emu-1", s2, workspace=tmp_path)
    loaded = load_snapshot_state("emu-1", workspace=tmp_path)
    s4 = parse_xml(COURTYARD, screen="Courtyard", prev=loaded)
    assert [n.ref for n in s4.nodes if n.label == "Lantern"][0] == lantern_ref


def test_lesson_progress_and_degenerate_text() -> None:
    snap = parse_xml(LESSON, screen="Lesson")
    rendered = snap.render_full()
    assert 'progress "progress"' in rendered and 'value="17"' in rendered
    assert 'text "17"' not in rendered
    assert "こんにちは" in rendered  # degenerate-bounds text kept


def test_clean_log_lines_drops_graphics_noise() -> None:
    lines = [
        "12-30 01:00:00.000  100  100 E libEGL: eglMakeCurrent failed",
        "12-30 01:00:00.100  100  100 E BufferQueueProducer: queueBuffer failed",
        "12-30 01:00:00.200  100  100 E AndroidRuntime: FATAL EXCEPTION: main",
        "12-30 01:00:00.300  100  100 E AndroidRuntime: Process: com.javin.ozel.kirasa, PID: 100",
        "12-30 01:00:00.400  100  100 E libEGL: eglMakeCurrent failed",
    ]
    out = clean_log_lines(lines, "com.javin.ozel.kirasa")
    assert any("FATAL EXCEPTION" in ln for ln in out)
    assert not any("libEGL" in ln or "BufferQueue" in ln for ln in out)


def test_flow_writes_receipt(tmp_path: Path) -> None:
    s1 = Snapshot(rev="r1", screen="Main", next_ref_id=2,
                  nodes=[UINode(ref="e1", fingerprint="fp1", role="button", label="Welcome", bounds=(0, 0, 10, 10))])
    with patch("apkdelta.flow.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.flow.capture_snapshot", return_value=(s1, s1.render_full())):
        receipt = run_flow(steps=[{"snapshot": {"mode": "full"}}, {"assert": {"text": "Welcome"}}], workspace=tmp_path)
    path = Path(receipt["receipt_path"])
    assert path.is_file() and (path.parent / "receipt.txt").is_file()
    data = json.loads(path.read_text())
    assert data["ok"] is True and len(data["steps"]) == 2 and data["steps"][0]["action"] == "snapshot"
