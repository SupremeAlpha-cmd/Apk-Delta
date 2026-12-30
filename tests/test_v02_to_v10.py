"""Tests for v0.2-v1.0 features: inner loop, remote ADB, Expo/RN, metrics, locks, locked-down HTTP MCP."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pytest

from apkdelta.adb import CmdResult
from apkdelta.builder import build_apk
from apkdelta.device import device_metrics
from apkdelta.errors import ApkDeltaError
from apkdelta.inner_loop import run_fast_check
from apkdelta.locks import DeviceLockManager
from apkdelta.mcp_server import create_http_server
from apkdelta.remote import get_remote_target


def test_fast_check_flutter(tmp_path: Path) -> None:
    (tmp_path / "pubspec.yaml").write_text("name: demo\n", encoding="utf-8")
    with patch("apkdelta.inner_loop.find_binary", return_value="/usr/bin/flutter"), \
         patch("apkdelta.inner_loop.run_cmd", return_value=CmdResult(0, b"All tests passed!\n", b"")):
        res = run_fast_check("auto", project_dir=".", workspace=tmp_path)
    assert res["ok"] is True
    assert res["toolchain"] == "flutter"
    assert "All tests passed!" in res["summary"]


def test_remote_target_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APKDELTA_ADB_HOST", "10.0.0.5")
    monkeypatch.setenv("APKDELTA_ADB_PORT", "15037")
    target = get_remote_target()
    assert target is not None
    assert target.host == "10.0.0.5"
    assert target.port == 15037


def test_build_apk_expo_and_react_native(tmp_path: Path) -> None:
    expo_dir = tmp_path / "expo_app"
    (expo_dir / "android" / "app" / "build" / "outputs" / "apk" / "debug").mkdir(parents=True)
    (expo_dir / "package.json").write_text(json.dumps({"dependencies": {"expo": "~51.0.0"}}), encoding="utf-8")
    (expo_dir / "android" / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
    expo_apk = expo_dir / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
    expo_apk.write_bytes(b"expo-apk")

    with patch("apkdelta.builder.find_binary", return_value="/usr/bin/npx"), \
         patch("apkdelta.builder.run_cmd", return_value=CmdResult(0, b"OK", b"")):
        res_expo = build_apk("auto", project_dir=str(expo_dir), workspace=tmp_path)
    assert res_expo["toolchain"] == "expo"

    rn_dir = tmp_path / "rn_app"
    (rn_dir / "android" / "app" / "build" / "outputs" / "apk" / "debug").mkdir(parents=True)
    (rn_dir / "package.json").write_text(json.dumps({"dependencies": {"react-native": "0.75.0"}}), encoding="utf-8")
    (rn_dir / "android" / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
    rn_apk = rn_dir / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
    rn_apk.write_bytes(b"rn-apk")

    with patch("apkdelta.builder.run_cmd", return_value=CmdResult(0, b"OK", b"")):
        res_rn = build_apk("auto", project_dir=str(rn_dir), workspace=tmp_path)
    assert res_rn["toolchain"] == "react-native"


def test_device_metrics_parses_meminfo_and_gfxinfo() -> None:
    mem_out = b"Applications Memory Usage (in Kilobytes):\nTOTAL PSS:   84210     TOTAL RSS:  120000\n"
    gfx_out = b"Total frames rendered: 120\nJanky frames: 3 (2.50%)\n"

    def fake_adb(device_id: str, adb_args: list[str], **kwargs):  # type: ignore[no-untyped-def]
        if "meminfo" in adb_args:
            return CmdResult(0, mem_out, b"")
        return CmdResult(0, gfx_out, b"")

    with patch("apkdelta.device.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.device.adb_run", side_effect=fake_adb):
        m = device_metrics("com.app.kirasa", device_id="emu-1")

    assert m["total_pss_kb"] == 84210
    assert m["total_frames"] == 120
    assert m["janky_frames"] == 3
    assert m["jank_percent"] == "2.50%"


def test_device_lock_manager_timeout_on_contention() -> None:
    mgr = DeviceLockManager(timeout_s=0.05)
    entered = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with mgr.acquire("emu-1"):
            entered.set()
            release.wait(timeout=1.0)

    t = threading.Thread(target=holder)
    t.start()
    entered.wait(timeout=1.0)
    try:
        with pytest.raises(ApkDeltaError) as exc:
            with mgr.acquire("emu-1"):
                pass
        assert exc.value.code == "DEVICE_BUSY"
    finally:
        release.set()
        t.join(timeout=1.0)


def test_http_mcp_requires_token_origin_and_json() -> None:
    with pytest.raises(ApkDeltaError) as exc:
        create_http_server(host="127.0.0.1", port=0, token="")
    assert exc.value.code == "MISSING_HTTP_TOKEN"

    httpd = create_http_server(host="127.0.0.1", port=0, token="secret-123")
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{port}/mcp"
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode()
    try:
        # 1. Evil Origin -> 403
        req_origin = urllib.request.Request(
            url, data=body, headers={"Origin": "https://evil.example", "Authorization": "Bearer secret-123", "Content-Type": "application/json"}, method="POST"
        )
        with pytest.raises(urllib.error.HTTPError) as e1:
            urllib.request.urlopen(req_origin, timeout=5.0)
        assert e1.value.code == 403

        # 2. Missing/wrong token -> 401
        req_auth = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        with pytest.raises(urllib.error.HTTPError) as e2:
            urllib.request.urlopen(req_auth, timeout=5.0)
        assert e2.value.code == 401

        # 3. text/plain -> 415
        req_ctype = urllib.request.Request(
            url, data=body, headers={"Authorization": "Bearer secret-123", "Content-Type": "text/plain"}, method="POST"
        )
        with pytest.raises(urllib.error.HTTPError) as e3:
            urllib.request.urlopen(req_ctype, timeout=5.0)
        assert e3.value.code == 415

        # 4. Valid request -> 200
        req_ok = urllib.request.Request(
            url, data=body, headers={"Authorization": "Bearer secret-123", "Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(req_ok, timeout=5.0) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
        assert data["result"]["serverInfo"]["name"] == "apkdelta"
    finally:
        httpd.shutdown()
        httpd.server_close()
        time.sleep(0.05)
