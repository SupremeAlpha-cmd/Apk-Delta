"""Tests for the stdio JSON-RPC 2.0 MCP server."""

from __future__ import annotations

import json
from unittest.mock import patch

from apkdelta.mcp_server import MCPServer


def test_mcp_initialize_and_tools_list() -> None:
    srv = MCPServer()
    init_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "apkdelta"

    assert srv.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    list_resp = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert list_resp is not None
    names = [t["name"] for t in list_resp["result"]["tools"]]
    assert names == ["device", "build", "snapshot", "act", "screenshot", "flow"]


def test_mcp_tool_error_returns_is_error() -> None:
    srv = MCPServer()
    with patch("apkdelta.mcp_server.resolve_device_id", return_value="emu-1"):
        resp = srv.handle_request({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "act", "arguments": {"action": "tap", "ref": "bad_ref"}},
        })
    assert resp is not None
    assert resp["result"]["isError"] is True
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["error"] == "INVALID_REF"


def test_mcp_unknown_tool_returns_jsonrpc_error() -> None:
    srv = MCPServer()
    resp = srv.handle_request({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "nonexistent", "arguments": {}},
    })
    assert resp is not None
    assert resp["error"]["code"] == -32602


def test_mcp_invalid_timeout_type_returns_is_error_without_crashing() -> None:
    srv = MCPServer()
    with patch("apkdelta.mcp_server.resolve_device_id", return_value="emu-1"):
        resp = srv.handle_request({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "act", "arguments": {"action": "wait_for", "text": "Home", "timeout_s": "abc"}},
        })
    assert resp is not None
    assert resp["result"]["isError"] is True
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["error"] == "INVALID_ARGUMENT"


def test_mcp_flow_updates_shared_snapshot_store() -> None:
    from apkdelta.snapshot import Snapshot, UINode

    flow_snap = Snapshot(
        rev="r3",
        screen="Home",
        nodes=[UINode(ref="e9", fingerprint="fp9", role="button", label="Go", bounds=(0, 0, 10, 10))],
        next_ref_id=10,
    )
    srv = MCPServer()
    with patch("apkdelta.mcp_server.resolve_device_id", return_value="emu-1"), \
         patch("apkdelta.mcp_server.run_flow", return_value={"ok": True, "_last_snapshot": flow_snap}):
        resp = srv.handle_request({
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "flow", "arguments": {"steps": [{"snapshot": {"mode": "full"}}]}},
        })
    assert resp is not None
    assert resp["result"]["isError"] is False
    assert srv._snapshots["emu-1"] is flow_snap


def test_mcp_non_object_request_returns_invalid_request() -> None:
    srv = MCPServer()
    resp = srv.handle_request([])
    assert resp is not None
    assert resp["error"]["code"] == -32600
