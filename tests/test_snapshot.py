"""Tests for XML pruning, res_id ref stability, diffing, and state persistence."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from apkdelta.adb import CmdResult
from apkdelta.snapshot import diff_snapshots, dump_ui_xml, load_snapshot_state, parse_xml, save_snapshot_state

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


def test_res_id_keeps_ref_stable_on_label_and_input_change() -> None:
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


def test_dump_ui_xml_strips_trailing_status_line() -> None:
    raw_adb_out = LOGIN_XML + "\nUI hierchary dumped to: /dev/tty\n"
    with patch("apkdelta.snapshot.adb_run", return_value=CmdResult(0, raw_adb_out.encode(), b"")):
        xml = dump_ui_xml("emu-1")
    assert xml.endswith("</hierarchy>")
    snap = parse_xml(xml, screen="LoginActivity")
    assert len(snap.nodes) == 3


def test_identical_list_buttons_never_shift_refs() -> None:
    list_before = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node class="android.widget.LinearLayout" bounds="[0,100][500,200]">
        <node class="android.widget.TextView" text="Alice" bounds="[0,100][200,200]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,100][500,200]" />
      </node>
      <node class="android.widget.LinearLayout" bounds="[0,220][500,320]">
        <node class="android.widget.TextView" text="Bob" bounds="[0,220][200,320]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,220][500,320]" />
      </node>
      <node class="android.widget.LinearLayout" bounds="[0,340][500,440]">
        <node class="android.widget.TextView" text="Charlie" bounds="[0,340][200,440]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,340][500,440]" />
      </node>
    </hierarchy>
    """
    list_after = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node class="android.widget.LinearLayout" bounds="[0,100][500,200]">
        <node class="android.widget.TextView" text="Bob" bounds="[0,100][200,200]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,100][500,200]" />
      </node>
      <node class="android.widget.LinearLayout" bounds="[0,220][500,320]">
        <node class="android.widget.TextView" text="Charlie" bounds="[0,220][200,320]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,220][500,320]" />
      </node>
    </hierarchy>
    """
    s1 = parse_xml(list_before, screen="Contacts")
    s2 = parse_xml(list_after, screen="Contacts", prev=s1)
    assert s1.by_ref()["e2"].label == "Delete"
    assert s1.by_ref()["e4"].label == "Delete"
    assert s1.by_ref()["e6"].label == "Delete"
    assert "e2" not in s2.by_ref()
    assert s2.by_ref()["e4"].label == "Delete"
    assert s2.by_ref()["e6"].label == "Delete"


def test_named_rows_swap_keeps_refs_and_reports_order() -> None:
    before = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node class="android.widget.LinearLayout" bounds="[0,100][500,200]">
        <node class="android.widget.TextView" text="Alice" bounds="[0,100][200,200]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,100][500,200]" />
      </node>
      <node class="android.widget.LinearLayout" bounds="[0,220][500,320]">
        <node class="android.widget.TextView" text="Bob" bounds="[0,220][200,320]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,220][500,320]" />
      </node>
    </hierarchy>
    """
    after = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node class="android.widget.LinearLayout" bounds="[0,100][500,200]">
        <node class="android.widget.TextView" text="Bob" bounds="[0,100][200,200]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,100][500,200]" />
      </node>
      <node class="android.widget.LinearLayout" bounds="[0,220][500,320]">
        <node class="android.widget.TextView" text="Alice" bounds="[0,220][200,320]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,220][500,320]" />
      </node>
    </hierarchy>
    """
    s1 = parse_xml(before, screen="Contacts")
    s2 = parse_xml(after, screen="Contacts", prev=s1)
    assert [n.label for n in s2.nodes] == ["Bob", "Delete", "Alice", "Delete"]
    assert [n.ref for n in s2.nodes] == ["e3", "e4", "e1", "e2"]
    diff = diff_snapshots(s1, s2)
    assert diff != "NO_CHANGE"
    assert "order: e3,e4,e1,e2" in diff


def test_two_named_rows_shrink_to_one_keeps_surviving_ref() -> None:
    two_rows = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node class="android.widget.LinearLayout" bounds="[0,100][500,200]">
        <node class="android.widget.TextView" text="Alice" bounds="[0,100][200,200]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,100][500,200]" />
      </node>
      <node class="android.widget.LinearLayout" bounds="[0,220][500,320]">
        <node class="android.widget.TextView" text="Bob" bounds="[0,220][200,320]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,220][500,320]" />
      </node>
    </hierarchy>
    """
    one_row = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node class="android.widget.LinearLayout" bounds="[0,100][500,200]">
        <node class="android.widget.TextView" text="Bob" bounds="[0,100][200,200]" />
        <node class="android.widget.Button" resource-id="com.app:id/delete" text="Delete" clickable="true" bounds="[200,100][500,200]" />
      </node>
    </hierarchy>
    """
    s1 = parse_xml(two_rows, screen="Contacts")
    s2 = parse_xml(one_row, screen="Contacts", prev=s1)
    assert s1.by_ref()["e4"].label == "Delete"
    assert s2.by_ref()["e4"].label == "Delete"
    assert "e2" not in s2.by_ref()


def test_ambiguous_identical_siblings_keep_refs_when_unchanged_and_expire_on_change() -> None:
    three_buttons = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node class="android.widget.Button" text="Delete" clickable="true" bounds="[0,100][500,200]" />
      <node class="android.widget.Button" text="Delete" clickable="true" bounds="[0,220][500,320]" />
      <node class="android.widget.Button" text="Delete" clickable="true" bounds="[0,340][500,440]" />
    </hierarchy>
    """
    two_buttons = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node class="android.widget.Button" text="Delete" clickable="true" bounds="[0,100][500,200]" />
      <node class="android.widget.Button" text="Delete" clickable="true" bounds="[0,220][500,320]" />
    </hierarchy>
    """
    s1 = parse_xml(three_buttons, screen="List")
    s2 = parse_xml(three_buttons, screen="List", prev=s1)
    assert list(s1.by_ref().keys()) == ["e1", "e2", "e3"]
    assert list(s2.by_ref().keys()) == ["e1", "e2", "e3"]
    assert diff_snapshots(s1, s2) == "NO_CHANGE"

    s3 = parse_xml(two_buttons, screen="List", prev=s2)
    assert "e1" not in s3.by_ref()
    assert "e2" not in s3.by_ref()
    diff = diff_snapshots(s2, s3)
    assert diff != "NO_CHANGE"
    assert "[ref=e4]" in diff
    assert "[ref=e5]" in diff
