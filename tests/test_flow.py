"""Tests for YAML/JSON flow runner and failure receipts."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from apkdelta.flow import run_flow
from apkdelta.snapshot import Snapshot, UINode


def _snap(label: str) -> Snapshot:
    return Snapshot(
        rev="r1",
        screen="MainActivity",
        nodes=[UINode(ref="e1", fingerprint="fp1", role="button", label=label, bounds=(0, 0, 100, 100))],
        next_ref_id=2,
    )


def test_flow_inline_steps_success(tmp_path: Path) -> None:
    s1 = _snap("Welcome")
    with patch("apkdelta.flow.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.flow.capture_snapshot", return_value=(s1, s1.render_full())):
        receipt = run_flow(
            steps=[{"snapshot": {"mode": "full"}}, {"assert": {"text": "Welcome"}}],
            workspace=tmp_path,
        )
    assert receipt["ok"] is True
    assert receipt["completed_steps"] == 2


def test_flow_yaml_stops_on_failure_with_receipt(tmp_path: Path) -> None:
    flow_file = tmp_path / "smoke.yaml"
    flow_file.write_text(
        "package: com.app.kirasa\nsteps:\n  - snapshot:\n      mode: full\n  - assert:\n      text: MissingText\n  - snapshot:\n      mode: diff\n",
        encoding="utf-8",
    )
    s1 = _snap("Courtyard")
    with patch("apkdelta.flow.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.flow.capture_snapshot", return_value=(s1, s1.render_full())), \
         patch("apkdelta.flow.capture_screenshot", return_value={"path": str(tmp_path / "fail.png")}), \
         patch("apkdelta.flow.device_logs", return_value={"logs": "sample log"}):
        receipt = run_flow(flow_path="smoke.yaml", workspace=tmp_path)

    assert receipt["ok"] is False
    assert receipt["completed_steps"] == 1
    assert receipt["failed_step"]["index"] == 2
    assert receipt["failed_step"]["action"] == "assert"
    assert receipt["error"]["error"] == "ASSERT_FAILED"
    assert receipt["failure_screenshot"] == str(tmp_path / "fail.png")


def test_flow_redacts_failed_type_text(tmp_path: Path) -> None:
    from apkdelta.errors import ApkDeltaError

    with patch("apkdelta.flow.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.flow.run_act", side_effect=ApkDeltaError("REF_NOT_FOUND", "missing")), \
         patch("apkdelta.flow.capture_screenshot", side_effect=RuntimeError("no screen")), \
         patch("apkdelta.flow.device_logs", side_effect=RuntimeError("no logs")):
        receipt = run_flow(
            steps=[{"type": {"ref": "e2", "text": "SuperSecretPassword!"}}],
            workspace=tmp_path,
        )

    assert receipt["ok"] is False
    assert receipt["failed_step"]["params"]["text"] == "[REDACTED]"
    assert "SuperSecretPassword!" not in str(receipt)
