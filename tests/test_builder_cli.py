"""Tests for APK builder, CLI argument parsing, and MCP inline image responses."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from apkdelta.adb import CmdResult
from apkdelta.builder import build_apk
from apkdelta.cli import main
from apkdelta.errors import ApkDeltaError
from apkdelta.mcp_server import MCPServer


def test_build_apk_detects_flutter_and_computes_sha256(tmp_path: Path) -> None:
    (tmp_path / "pubspec.yaml").write_text("name: demo\n", encoding="utf-8")
    apk_dir = tmp_path / "build" / "app" / "outputs" / "flutter-apk"
    apk_dir.mkdir(parents=True)
    apk_file = apk_dir / "app-debug.apk"
    apk_file.write_bytes(b"PK\x03\x04fake-apk-bytes")

    with patch("apkdelta.builder.find_binary", return_value="/usr/bin/flutter"), \
         patch("apkdelta.builder.run_cmd", return_value=CmdResult(0, b"Built", b"")):
        res = build_apk("auto", project_dir=".", mode="debug", workspace=tmp_path)

    assert res["toolchain"] == "flutter"
    assert res["mode"] == "debug"
    assert res["apk_path"] == str(apk_file)
    assert res["size_bytes"] == len(b"PK\x03\x04fake-apk-bytes")
    assert len(res["sha256"]) == 64


def test_build_apk_detects_gradle_and_raises_on_unknown(tmp_path: Path) -> None:
    with pytest.raises(ApkDeltaError) as exc:
        build_apk("auto", project_dir=".", workspace=tmp_path)
    assert exc.value.code == "TOOLCHAIN_NOT_DETECTED"

    gradlew = tmp_path / "gradlew"
    gradlew.write_text("#!/bin/sh\n", encoding="utf-8")
    apk_dir = tmp_path / "app" / "build" / "outputs" / "apk" / "debug"
    apk_dir.mkdir(parents=True)
    apk_file = apk_dir / "app-debug.apk"
    apk_file.write_bytes(b"gradle-apk")

    with patch("apkdelta.builder.run_cmd", return_value=CmdResult(0, b"BUILD SUCCESSFUL", b"")):
        res = build_apk("auto", project_dir=".", mode="debug", workspace=tmp_path)

    assert res["toolchain"] == "gradle"
    assert res["apk_path"] == str(apk_file)


def test_cli_dispatches_act_swipe_and_handles_errors(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("apkdelta.cli.run_act", return_value=(None, "NO_CHANGE")) as mock_act:
        code = main(["act", "swipe", "up"])
    assert code == 0
    mock_act.assert_called_once()
    assert mock_act.call_args.kwargs["coords"] == "up"
    assert "NO_CHANGE" in capsys.readouterr().out

    with patch("apkdelta.cli.run_act", side_effect=ApkDeltaError("NO_DEVICE", "No device")):
        err_code = main(["act", "tap", "e1"])
    assert err_code == 1
    assert "[NO_DEVICE]" in capsys.readouterr().err


def test_mcp_screenshot_returns_inline_image_block(tmp_path: Path) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (100, 200), color=(10, 20, 30)).save(buf, format="WEBP")
    webp_bytes = buf.getvalue()

    srv = MCPServer()
    with patch("apkdelta.mcp_server.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.mcp_server.capture_screenshot", return_value={
             "device_id": "emu-1",
             "path": str(tmp_path / "screen.png"),
             "width": 1080,
             "height": 2400,
             "inline_bytes": webp_bytes,
             "mime_type": "image/webp",
             "inline_width": 100,
             "inline_height": 200,
         }):
        resp = srv.handle_request({
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": "screenshot", "arguments": {"inline": True}},
        })

    assert resp is not None
    content = resp["result"]["content"]
    assert len(content) == 2
    assert content[0]["type"] == "text"
    meta = json.loads(content[0]["text"])
    assert "inline_bytes" not in meta
    assert content[1]["type"] == "image"
    assert content[1]["mimeType"] == "image/webp"
    assert base64.b64decode(content[1]["data"]) == webp_bytes
