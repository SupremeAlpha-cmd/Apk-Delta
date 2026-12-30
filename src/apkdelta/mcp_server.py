"""Minimal zero-dep stdio JSON-RPC 2.0 MCP server exposing the 6 apkdelta tools."""

from __future__ import annotations

import base64
import json
import os
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, TextIO
from urllib.parse import urlparse

from apkdelta import __version__
from apkdelta.actions import run_act
from apkdelta.adb import resolve_device_id
from apkdelta.builder import build_apk
from apkdelta.device import run_device_action
from apkdelta.errors import ApkDeltaError
from apkdelta.flow import run_flow
from apkdelta.inner_loop import run_fast_check
from apkdelta.locks import DeviceLockManager
from apkdelta.snapshot import Snapshot, capture_snapshot
from apkdelta.vision import capture_screenshot

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "device",
        "description": "Manage Android environment, devices, apps, and PID-scoped logs.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["doctor", "list", "boot", "stop", "install", "launch", "clear", "logs", "metrics"],
                },
                "device_id": {"type": "string", "description": "Optional adb serial. Defaults to single active device."},
                "avd": {"type": "string", "description": "AVD name for boot."},
                "apk_path": {"type": "string", "description": "Path to APK for install."},
                "package": {"type": "string", "description": "Android package name for launch, clear, or logs."},
                "since": {"type": "string", "description": "Log window (e.g. '30s', '5m')."},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "build",
        "description": "Build an Android APK with Gradle, Flutter, Expo, or React Native, or run fast headless unit/widget checks.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["toolchain"],
            "properties": {
                "toolchain": {"type": "string", "enum": ["auto", "flutter", "gradle", "expo", "react-native"]},
                "project_dir": {"type": "string", "default": "."},
                "mode": {"type": "string", "enum": ["debug", "release"], "default": "debug"},
                "fast_check": {"type": "boolean", "default": False, "description": "Run headless unit/widget tests instead of full APK build."},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "snapshot",
        "description": "Capture the screen as a pruned, revisioned YAML tree with element refs (e1, e2).",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "mode": {"type": "string", "enum": ["diff", "full"], "default": "diff"},
                "find": {"type": "string", "description": "Return only nodes whose label matches this substring."},
                "device_id": {"type": "string"},
            },
        },
        "annotations": {"readOnlyHint": True, "idempotentHint": True},
    },
    {
        "name": "act",
        "description": "Interact with the app using ref IDs or normalized coordinates (0.0-1.0). Returns revision diff or NO_CHANGE.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["tap", "swipe", "type", "key", "wait_for"]},
                "ref": {"type": "string", "description": "Element ref (e.g. 'e3')."},
                "coords": {"type": "string", "description": "Normalized 'x,y', 'x1,y1->x2,y2', or direction (up/down/left/right)."},
                "text": {"type": "string", "description": "Text to type or wait for."},
                "keycode": {"type": "string", "description": "Android keyevent (e.g. 'BACK', 'ENTER', 'HOME')."},
                "timeout_s": {"type": "integer", "minimum": 1, "maximum": 120, "default": 15},
                "clear_first": {"type": "boolean", "default": False},
                "gone": {"type": "boolean", "default": False},
                "device_id": {"type": "string"},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "screenshot",
        "description": "Save a full PNG to disk and return its path. Set inline=true only when visual inspection is required.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "ref": {"type": "string", "description": "Optional element ref to crop the screenshot."},
                "inline": {"type": "boolean", "default": False, "description": "Return downscaled WebP/JPEG image attachment."},
                "device_id": {"type": "string"},
            },
        },
        "annotations": {"readOnlyHint": true if False else True, "idempotentHint": True},
    },
    {
        "name": "flow",
        "description": (
            "Run a declarative YAML/JSON sequence (from flow_path or inline steps) in one call. "
            "Stops on first failure. Example inline steps: "
            "[{\"action\": \"launch\", \"package\": \"com.app\"}, "
            "{\"action\": \"snapshot\", \"mode\": \"full\"}, "
            "{\"action\": \"type\", \"ref\": \"e1\", \"text\": \"hi\"}, "
            "{\"action\": \"tap\", \"ref\": \"e2\"}, "
            "{\"action\": \"assert\", \"text\": \"Home\"}]"
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "flow_path": {"type": "string", "description": "Path to YAML or JSON flow file."},
                "steps": {
                    "type": "array",
                    "description": "Optional inline list of flow step objects.",
                    "items": {
                        "type": "object",
                        "required": ["action"],
                        "additionalProperties": False,
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "launch",
                                    "clear",
                                    "snapshot",
                                    "tap",
                                    "swipe",
                                    "type",
                                    "key",
                                    "wait_for",
                                    "assert",
                                    "screenshot",
                                ],
                            },
                            "package": {"type": "string"},
                            "mode": {"type": "string", "enum": ["diff", "full"]},
                            "find": {"type": "string"},
                            "ref": {"type": "string"},
                            "coords": {"type": "string"},
                            "text": {"type": "string"},
                            "keycode": {"type": "string"},
                            "timeout_s": {"type": "integer", "minimum": 1, "maximum": 120},
                            "clear_first": {"type": "boolean"},
                            "gone": {"type": "boolean"},
                            "screen": {"type": "string"},
                        },
                    },
                },
                "device_id": {"type": "string"},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
]

_TOOL_NAMES = {t["name"] for t in TOOLS}


class MCPServer:
    def __init__(self, lock_timeout_s: float = 60.0) -> None:
        self._snapshots: dict[str, Snapshot] = {}
        self._locks = DeviceLockManager(timeout_s=lock_timeout_s)

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "device":
            out = run_device_action(
                args["action"],
                device_id=args.get("device_id"),
                avd=args.get("avd"),
                apk_path=args.get("apk_path"),
                package=args.get("package"),
                since=args.get("since"),
            )
            return {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]}

        if name == "build":
            if args.get("fast_check"):
                out = run_fast_check(
                    args["toolchain"],
                    project_dir=args.get("project_dir", "."),
                )
            else:
                out = build_apk(
                    args["toolchain"],
                    project_dir=args.get("project_dir", "."),
                    mode=args.get("mode", "debug"),
                )
            return {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]}

        if name == "snapshot":
            dev = resolve_device_id(args.get("device_id"))
            with self._locks.acquire(dev):
                snap, rendered = capture_snapshot(
                    dev,
                    mode=args.get("mode", "diff"),
                    find=args.get("find"),
                    prev=self._snapshots.get(dev),
                )
                self._snapshots[dev] = snap
            return {"content": [{"type": "text", "text": rendered}]}

        if name == "act":
            dev = resolve_device_id(args.get("device_id"))
            raw_timeout = args.get("timeout_s", 15)
            if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, int):
                raise ApkDeltaError(
                    "INVALID_ARGUMENT",
                    f"'timeout_s' must be an integer, got {raw_timeout!r}.",
                )
            with self._locks.acquire(dev):
                snap, rendered = run_act(
                    args["action"],
                    ref=args.get("ref"),
                    coords=args.get("coords"),
                    text=args.get("text"),
                    keycode=args.get("keycode"),
                    timeout_s=raw_timeout,
                    clear_first=bool(args.get("clear_first", False)),
                    gone=bool(args.get("gone", False)),
                    device_id=dev,
                    prev=self._snapshots.get(dev),
                )
                self._snapshots[dev] = snap
            return {"content": [{"type": "text", "text": rendered}]}

        if name == "screenshot":
            dev = resolve_device_id(args.get("device_id"))
            with self._locks.acquire(dev):
                shot = capture_screenshot(
                    ref=args.get("ref"),
                    inline=bool(args.get("inline", False)),
                    device_id=dev,
                    prev=self._snapshots.get(dev),
                )
            inline_bytes = shot.pop("inline_bytes", None)
            mime_type = shot.pop("mime_type", None)
            content: list[dict[str, Any]] = [{"type": "text", "text": json.dumps(shot, indent=2)}]
            if inline_bytes and mime_type:
                content.append({
                    "type": "image",
                    "data": base64.b64encode(inline_bytes).decode("ascii"),
                    "mimeType": mime_type,
                })
            return {"content": content}

        if name == "flow":
            dev = resolve_device_id(args.get("device_id"))
            with self._locks.acquire(dev):
                receipt = run_flow(
                    flow_path=args.get("flow_path"),
                    steps=args.get("steps"),
                    device_id=dev,
                    prev_snap=self._snapshots.get(dev),
                )
                last_snap = receipt.pop("_last_snapshot", None)
                if last_snap is not None:
                    self._snapshots[dev] = last_snap
            return {
                "content": [{"type": "text", "text": json.dumps(receipt, indent=2)}],
                "isError": not receipt.get("ok", False),
            }

        raise ApkDeltaError("UNKNOWN_TOOL", f"Unknown tool: {name!r}")

    def handle_request(self, req: Any) -> dict[str, Any] | None:
        if not isinstance(req, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request: expected a JSON object."},
            }
        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}

        # Notifications have no id and expect no response.
        if req_id is None and method in ("notifications/initialized", "notifications/cancelled"):
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "apkdelta", "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

        if method == "tools/call":
            name = params.get("name")
            if name not in _TOOL_NAMES:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {name!r}"},
                }
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "Tool arguments must be an object."},
                }
            try:
                result = self._call_tool(name, arguments)
            except ApkDeltaError as exc:
                result = {
                    "content": [{"type": "text", "text": json.dumps(exc.to_dict(), indent=2)}],
                    "isError": True,
                }
            except KeyError as exc:
                err = ApkDeltaError("MISSING_ARGUMENT", f"Missing required argument: {exc}")
                result = {
                    "content": [{"type": "text", "text": json.dumps(err.to_dict(), indent=2)}],
                    "isError": True,
                }
            except Exception as exc:
                err = ApkDeltaError("INTERNAL_ERROR", f"Unexpected error: {exc}")
                result = {
                    "content": [{"type": "text", "text": json.dumps(err.to_dict(), indent=2)}],
                    "isError": True,
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method!r}"},
        }


def serve_stdio(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    server = MCPServer()
    for line in stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()
            continue

        resp = server.handle_request(req)
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_allowed_origin(origin: str) -> bool:
    parsed = urlparse(origin)
    return parsed.scheme in ("http", "https") and (parsed.hostname or "") in _LOOPBACK_HOSTS


def create_http_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    mcp_server: MCPServer | None = None,
    token: str | None = None,
) -> ThreadingHTTPServer:
    """Create a locked-down Streamable HTTP JSON-RPC 2.0 MCP server."""
    resolved_token = token if token is not None else os.environ.get("APKDELTA_MCP_TOKEN", "").strip()
    if host not in _LOOPBACK_HOSTS and not resolved_token:
        raise ApkDeltaError(
            "INSECURE_HTTP_BIND",
            f"Refusing to bind HTTP MCP server to non-loopback host {host!r} without an auth token.",
            "Pass --token or set APKDELTA_MCP_TOKEN.",
        )
    if not resolved_token:
        resolved_token = secrets.token_urlsafe(24)

    shared_mcp = mcp_server or MCPServer()

    class _MCPHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            if self.path not in ("/mcp", "/"):
                self.send_error(404, "Not Found")
                return

            origin = self.headers.get("Origin")
            if origin is not None and not _is_allowed_origin(origin):
                self._send_json(403, {"error": "FORBIDDEN_ORIGIN", "message": "Origin not allowed."})
                return

            auth = self.headers.get("Authorization", "")
            expected = f"Bearer {resolved_token}"
            if not secrets.compare_digest(auth, expected):
                self._send_json(401, {"error": "UNAUTHORIZED", "message": "Missing or invalid Bearer token."})
                return

            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                self._send_json(415, {"error": "UNSUPPORTED_MEDIA_TYPE", "message": "Content-Type must be application/json."})
                return

            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                req = json.loads(raw_body)
            except json.JSONDecodeError as exc:
                err_resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
                self._send_json(400, err_resp)
                return
            resp = shared_mcp.handle_request(req)
            if resp is None:
                self.send_response(202)
                self.end_headers()
                return
            self._send_json(200, resp)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    httpd = ThreadingHTTPServer((host, port), _MCPHandler)
    httpd.auth_token = resolved_token  # type: ignore[attr-defined]
    return httpd


def serve_http(host: str = "127.0.0.1", port: int = 8765, token: str | None = None) -> None:
    httpd = create_http_server(host=host, port=port, token=token)
    print(f"apkdelta MCP HTTP listening on http://{host}:{port}/mcp (Bearer token required)", file=sys.stderr)
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
