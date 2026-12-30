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
