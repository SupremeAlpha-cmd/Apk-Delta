"""CLI entrypoint for apkdelta."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from apkdelta.actions import run_act
from apkdelta.adb import resolve_device_id
from apkdelta.builder import build_apk
from apkdelta.device import run_device_action
from apkdelta.errors import ApkDeltaError
from apkdelta.flow import run_flow
from apkdelta.inner_loop import run_fast_check
from apkdelta.mcp_server import serve_http, serve_stdio
from apkdelta.snapshot import capture_snapshot
from apkdelta.vision import capture_screenshot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="apkdelta",
        description="The fast, diff-only verification loop for AI agents building APKs.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # device
    p_dev = sub.add_parser("device", help="Manage Android devices, apps, logs, and metrics.")
    p_dev.add_argument("action", choices=["doctor", "list", "boot", "stop", "install", "launch", "clear", "logs", "metrics"])
    p_dev.add_argument("target", nargs="?", help="Optional positional APK path, package, or AVD depending on action.")
    p_dev.add_argument("--device-id", dest="device_id")
    p_dev.add_argument("--avd")
    p_dev.add_argument("--apk", dest="apk_path")
    p_dev.add_argument("--package")
    p_dev.add_argument("--since")

    # build
    p_build = sub.add_parser("build", help="Build an Android APK or run fast headless inner-loop checks.")
    grp = p_build.add_mutually_exclusive_group()
    grp.add_argument("--flutter", action="store_const", const="flutter", dest="toolchain")
    grp.add_argument("--gradle", action="store_const", const="gradle", dest="toolchain")
    grp.add_argument("--expo", action="store_const", const="expo", dest="toolchain")
    grp.add_argument("--react-native", action="store_const", const="react-native", dest="toolchain")
    grp.add_argument("--auto", action="store_const", const="auto", dest="toolchain")
    p_build.set_defaults(toolchain="auto")
    p_build.add_argument("--project-dir", default=".")
    p_build.add_argument("--mode", choices=["debug", "release"], default="debug")
    p_build.add_argument("--check", action="store_true", dest="fast_check", help="Run fast headless unit/widget tests instead of full APK build.")

    # snapshot
    p_snap = sub.add_parser("snapshot", help="Capture pruned, revisioned ref tree.")
    p_snap.add_argument("--full", action="store_true", help="Return full tree instead of diff.")
    p_snap.add_argument("--find", help="Return only matching nodes.")
    p_snap.add_argument("--device-id", dest="device_id")

    # act
    p_act = sub.add_parser("act", help="Interact with UI refs or normalized coordinates.")
    p_act.add_argument("action", choices=["tap", "swipe", "type", "key", "wait_for"])
    p_act.add_argument("arg1", nargs="?", help="ref/coords for tap, start/dir for swipe, ref/text for type, keycode, or text.")
    p_act.add_argument("arg2", nargs="?", help="end coords for swipe, or text when arg1 is ref for type.")
    p_act.add_argument("--ref")
    p_act.add_argument("--coords")
    p_act.add_argument("--text")
    p_act.add_argument("--keycode")
    p_act.add_argument("--timeout", type=int, default=15, dest="timeout_s")
    p_act.add_argument("--clear-first", action="store_true")
    p_act.add_argument("--gone", action="store_true")
    p_act.add_argument("--device-id", dest="device_id")

    # screenshot
    p_shot = sub.add_parser("screenshot", help="Save full PNG to .apkdelta/runs/, optionally crop or inline.")
    p_shot.add_argument("ref", nargs="?")
    p_shot.add_argument("--inline", action="store_true")
    p_shot.add_argument("--device-id", dest="device_id")

    # flow
    p_flow = sub.add_parser("flow", help="Run a declarative YAML/JSON flow file.")
    p_flow.add_argument("flow_path")
    p_flow.add_argument("--device-id", dest="device_id")

    # mcp
    p_mcp = sub.add_parser("mcp", help="Run MCP server (stdio by default, or --http for locked-down HTTP).")
    p_mcp.add_argument("--http", action="store_true", help="Serve MCP over HTTP instead of stdio.")
    p_mcp.add_argument("--host", default="127.0.0.1")
    p_mcp.add_argument("--port", type=int, default=8765)
    p_mcp.add_argument("--token", help="Bearer token for HTTP mode (or set APKDELTA_MCP_TOKEN).")

    return parser


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "mcp":
        if args.http:
            serve_http(host=args.host, port=args.port, token=args.token)
        else:
            serve_stdio()
        return 0

    if args.command == "device":
        avd = args.avd or (args.target if args.action == "boot" else None)
        apk = args.apk_path or (args.target if args.action == "install" else None)
        pkg = args.package or (args.target if args.action in ("launch", "clear", "logs", "metrics") else None)
        out = run_device_action(
            args.action,
            device_id=args.device_id,
            avd=avd,
            apk_path=apk,
            package=pkg,
            since=args.since,
        )
        print(json.dumps(out, indent=2))
        return 0

    if args.command == "build":
        if args.fast_check:
            out = run_fast_check(args.toolchain, project_dir=args.project_dir)
        else:
            out = build_apk(args.toolchain, project_dir=args.project_dir, mode=args.mode)
        print(json.dumps(out, indent=2))
        return 0

    if args.command == "snapshot":
        dev = resolve_device_id(args.device_id)
        _, rendered = capture_snapshot(dev, mode="full" if args.full else "diff", find=args.find)
        print(rendered)
        return 0

    if args.command == "act":
        ref = args.ref
        coords = args.coords
        text = args.text
        keycode = args.keycode

        if args.action == "tap" and args.arg1 and not (ref or coords):
            if args.arg1.startswith("e") and args.arg1[1:].isdigit():
                ref = args.arg1
            else:
                coords = args.arg1
        elif args.action == "swipe" and args.arg1 and not coords:
            coords = f"{args.arg1}->{args.arg2}" if args.arg2 else args.arg1
        elif args.action == "type":
            if args.arg1 and args.arg2 and not (ref or text):
                if args.arg1.startswith("e") and args.arg1[1:].isdigit():
                    ref = args.arg1
                else:
                    coords = args.arg1
                text = args.arg2
            elif args.arg1 and text is None:
                text = args.arg1
        elif args.action == "key" and args.arg1 and not keycode:
            keycode = args.arg1
        elif args.action == "wait_for" and args.arg1 and text is None:
            text = args.arg1

        _, rendered = run_act(
            args.action,
            ref=ref,
            coords=coords,
            text=text,
            keycode=keycode,
            timeout_s=args.timeout_s,
            clear_first=args.clear_first,
            gone=args.gone,
            device_id=args.device_id,
        )
        print(rendered)
        return 0

    if args.command == "screenshot":
        shot = capture_screenshot(ref=args.ref, inline=args.inline, device_id=args.device_id)
        inline_bytes = shot.pop("inline_bytes", None)
        if inline_bytes and "mime_type" in shot:
            ext = "webp" if shot["mime_type"] == "image/webp" else "jpg"
            png_path = Path(shot["path"])
            inline_path = png_path.with_name(f"{png_path.stem}_inline.{ext}")
            inline_path.write_bytes(inline_bytes)
            shot["inline_path"] = str(inline_path)
        print(json.dumps(shot, indent=2))
        return 0

    if args.command == "flow":
        receipt = run_flow(flow_path=args.flow_path, device_id=args.device_id)
        receipt.pop("_last_snapshot", None)
        print(json.dumps(receipt, indent=2))
        return 0 if receipt.get("ok") else 1

    return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except ApkDeltaError as exc:
        print(exc.format_text(), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
