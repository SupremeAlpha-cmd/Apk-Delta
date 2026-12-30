"""Minimal zero-dep stdio JSON-RPC 2.0 MCP server exposing the 6 apkdelta tools."""

from __future__ import annotations

import base64
import json
import sys
from typing import Any, TextIO

from apkdelta import __version__
from apkdelta.actions import run_act
from apkdelta.adb import resolve_device_id
from apkdelta.builder import build_apk
from apkdelta.device import run_device_action
from apkdelta.errors import ApkDeltaError
from apkdelta.flow import run_flow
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
                    "enum": ["doctor", "list", "boot", "stop", "install", "launch", "clear", "logs"],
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
        "description": "Build an Android APK with Gradle or Flutter. Returns path, size, duration, and SHA-256.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["toolchain"],
            "properties": {
                "toolchain": {"type": "string", "enum": ["auto", "flutter", "gradle"]},
                "project_dir": {"type": "string", "default": "."},
                "mode": {"type": "string", "enum": ["debug", "release"], "default": "debug"},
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
        "description": "Run a declarative YAML/JSON sequence (from flow_path or inline steps) in one call. Stops on first failure.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "flow_path": {"type": "string", "description": "Path to YAML or JSON flow file."},
                "steps": {"type": "array", "description": "Optional inline list of flow step objects."},
                "device_id": {"type": "string"},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
]

_TOOL_NAMES = {t["name"] for t in TOOLS}


class MCPServer:
    def __init__(self) -> None:
        self._snapshots: dict[str, Snapshot] = {}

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
            out = build_apk(
                args["toolchain"],
                project_dir=args.get("project_dir", "."),
                mode=args.get("mode", "debug"),
            )
            return {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]}

        if name == "snapshot":
            dev = resolve_device_id(args.get("device_id"))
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

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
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
