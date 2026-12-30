"""Tests for XML pruning, res_id ref stability, diffing, and state persistence."""

from __future__ import annotations

from pathlib import Path

from apkdelta.snapshot import diff_snapshots, load_snapshot_state, parse_xml, save_snapshot_state

LOGIN_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node class="android.widget.FrameLayout" bounds="[0,0][1080,2400]">
    <node class="android.widget.EditText" resource-id="com.app:id/email" content-desc="Email" text="" focusable="true" enabled="true" bounds="[48,300][1032,420]" />
    <node class="android.widget.EditText" resource-id="com.app:id/password" content-desc="Password" text="secret123" password="true" focusable="true" enabled="true" bounds="[48,460][1032,580]" />
    <node class="android.widget.Button" resource-id="com.app:id/submit" text="Sign In" clickable="true" enabled="true" bounds="[48,620][1032,740]" />
    <node class="android.view.View" bounds="[0,0][0,0]" />
  </node>
</hierarchy>
"""

LOGIN_UPDATED_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node class="android.widget.FrameLayout" bounds="[0,0][1080,2400]">
    <node class="android.widget.EditText" resource-id="com.app:id/email" content-desc="Email" text="user@test.com" focusable="true" enabled="true" bounds="[48,300][1032,420]" />
    <node class="android.widget.EditText" resource-id="com.app:id/password" content-desc="Password" text="secret123" password="true" focusable="true" enabled="true" bounds="[48,460][1032,580]" />
    <node class="android.widget.Button" resource-id="com.app:id/submit" text="Signing in..." clickable="true" enabled="false" bounds="[48,620][1032,740]" />
  </node>
</hierarchy>
"""


def test_parse_xml_prunes_and_masks_secret() -> None:
    snap = parse_xml(LOGIN_XML, screen="LoginActivity")
    rendered = snap.render_full()
    assert "rev: r1" in rendered
    assert "screen: LoginActivity" in rendered
    assert 'input "Email" [ref=e1] value=""' in rendered
    assert 'input "Password" [ref=e2] secret=true' in rendered
    assert "secret123" not in rendered
    assert 'button "Sign In" [ref=e3]' in rendered
    assert len(snap.nodes) == 3


def test_diff_no_change() -> None:
    s1 = parse_xml(LOGIN_XML, screen="LoginActivity")
    s2 = parse_xml(LOGIN_XML, screen="LoginActivity", prev=s1)
    assert diff_snapshots(s1, s2) == "NO_CHANGE"


def test_res_id_keeps_ref_stable_on_label_change() -> None:
    s1 = parse_xml(LOGIN_XML, screen="LoginActivity")
    s2 = parse_xml(LOGIN_UPDATED_XML, screen="LoginActivity", prev=s1)
    diff = diff_snapshots(s1, s2)
    assert "rev: r2 (from r1)" in diff
    assert '~ updated: input "Email" [ref=e1] value="user@test.com"' in diff
    assert '~ updated: button "Signing in..." [ref=e3] enabled=false' in diff
    assert "- removed:" not in diff
    assert "+ added:" not in diff


def test_state_persistence_roundtrip(tmp_path: Path) -> None:
    s1 = parse_xml(LOGIN_XML, screen="LoginActivity")
    save_snapshot_state("emulator-5554", s1, workspace=tmp_path)
    loaded = load_snapshot_state("emulator-5554", workspace=tmp_path)
    assert loaded is not None
    assert loaded.rev == "r1"
    assert loaded.nodes == s1.nodes
