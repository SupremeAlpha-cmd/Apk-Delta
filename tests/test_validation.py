"""Tests for input validation, path traversal guards, and adb text escaping."""

from __future__ import annotations

from pathlib import Path

import pytest

from apkdelta.errors import ApkDeltaError
from apkdelta.validation import (
    escape_adb_input_text,
    parse_norm_point,
    parse_swipe_coords,
    resolve_workspace_path,
    validate_keycode,
    validate_package,
    validate_ref,
)


def test_validate_package() -> None:
    assert validate_package("com.example.kirasa") == "com.example.kirasa"
    with pytest.raises(ApkDeltaError) as exc:
        validate_package("invalid; rm -rf /")
    assert exc.value.code == "INVALID_PACKAGE"


def test_validate_ref() -> None:
    assert validate_ref("e12") == "e12"
    with pytest.raises(ApkDeltaError):
        validate_ref("e0")


def test_parse_coords_and_directions() -> None:
    assert parse_norm_point("0.5, 0.25") == (0.5, 0.25)
    assert parse_swipe_coords("up") == (0.5, 0.8, 0.5, 0.2)
    assert parse_swipe_coords("0.1,0.2->0.9,0.8") == (0.1, 0.2, 0.9, 0.8)
    with pytest.raises(ApkDeltaError) as exc:
        parse_norm_point("1.5,0.5")
    assert exc.value.code == "COORDS_OUT_OF_BOUNDS"


def test_validate_keycode() -> None:
    assert validate_keycode("back") == "KEYCODE_BACK"
    assert validate_keycode("KEYCODE_ENTER") == "KEYCODE_ENTER"


def test_path_traversal_blocked(tmp_path: Path) -> None:
    with pytest.raises(ApkDeltaError) as exc:
        resolve_workspace_path("../../etc/passwd", base_dir=tmp_path)
    assert exc.value.code == "PATH_TRAVERSAL"


def test_escape_adb_input_text() -> None:
    assert escape_adb_input_text("hello world!") == r"hello%sworld\!"
    assert escape_adb_input_text("a&b'c") == r"a\&b\'c"
    with pytest.raises(ApkDeltaError) as exc:
        escape_adb_input_text("café")
    assert exc.value.code == "NON_ASCII_TEXT"
    with pytest.raises(ApkDeltaError) as nl_exc:
        escape_adb_input_text("hi\nreboot")
    assert nl_exc.value.code == "INVALID_TEXT"
    with pytest.raises(ApkDeltaError) as pct_exc:
        escape_adb_input_text("100%sure")
    assert pct_exc.value.code == "UNESCAPABLE_TEXT"
