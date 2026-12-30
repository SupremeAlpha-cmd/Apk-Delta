"""One-shot declarative YAML/JSON flow runner with failure receipt."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import yaml

from apkdelta.actions import run_act
from apkdelta.adb import resolve_device_id
from apkdelta.device import device_clear, device_launch, device_logs
from apkdelta.errors import ApkDeltaError
from apkdelta.receipts import estimate_tokens, write_receipt
from apkdelta.snapshot import Snapshot, capture_snapshot
from apkdelta.validation import resolve_workspace_path
from apkdelta.vision import capture_screenshot


def _load_steps(flow_path: str | None, steps: list[dict[str, Any]] | None, workspace: Path | None) -> tuple[str | None, list[dict[str, Any]]]:
    if steps is not None:
        if not isinstance(steps, list) or not steps:
            raise ApkDeltaError("INVALID_FLOW", "'steps' must be a non-empty list.")
        return None, steps
    if not flow_path:
        raise ApkDeltaError("MISSING_FLOW", "Provide either 'flow_path' or inline 'steps'.")

    resolved = resolve_workspace_path(flow_path, base_dir=workspace, must_exist=True)
    raw = resolved.read_text(encoding="utf-8")
    if resolved.suffix.lower() == ".json":
        data = json.loads(raw)
    else:
        data = yaml.safe_load(raw)

    if isinstance(data, dict):
        package = data.get("package")
        loaded_steps = data.get("steps")
    elif isinstance(data, list):
        package = None
        loaded_steps = data
    else:
        raise ApkDeltaError("INVALID_FLOW", f"Flow file {resolved.name!r} must be a mapping or list of steps.")

    if not isinstance(loaded_steps, list) or not loaded_steps:
        raise ApkDeltaError("INVALID_FLOW", f"Flow file {resolved.name!r} has no steps.")
    return package, loaded_steps


def _parse_step(raw_step: Any) -> tuple[str, dict[str, Any]]:
    if isinstance(raw_step, str):
        return raw_step, {}
    if not isinstance(raw_step, dict):
        raise ApkDeltaError("INVALID_FLOW_STEP", f"Step must be a dict or string, got {type(raw_step).__name__}")
    if "action" in raw_step:
        action = str(raw_step["action"])
        params = {k: v for k, v in raw_step.items() if k != "action"}
        return action, params
    if len(raw_step) == 1:
        action, val = next(iter(raw_step.items()))
        if isinstance(val, dict):
            return str(action), val
        return str(action), {"value": val}
    raise ApkDeltaError("INVALID_FLOW_STEP", f"Ambiguous flow step: {raw_step!r}")


def _redact_step_params(action: str, params: dict[str, Any]) -> dict[str, Any]:
    if action != "type":
        return dict(params)
    redacted = dict(params)
    for secret_key in ("text", "value"):
        if secret_key in redacted and redacted[secret_key] is not None:
            redacted[secret_key] = "[REDACTED]"
    return redacted


def run_flow(
    *,
    flow_path: str | None = None,
    steps: list[dict[str, Any]] | None = None,
    device_id: str | None = None,
    prev_snap: Snapshot | None = None,
    workspace: Path | None = None,
) -> dict[str, Any]:
    target = resolve_device_id(device_id)
    default_pkg, loaded_steps = _load_steps(flow_path, steps, workspace)

    last_diff = ""
    artifacts: list[str] = []
    completed = 0
    step_records: list[dict[str, Any]] = []
    flow_started = time.monotonic()

    for idx, raw_step in enumerate(loaded_steps, start=1):
        action, params = _parse_step(raw_step)
        step_started = time.monotonic()
        diff_before = last_diff
        try:
            if action == "launch":
                pkg = params.get("package") or params.get("value") or default_pkg
                if not pkg:
                    raise ApkDeltaError("MISSING_PACKAGE", "Flow step 'launch' requires 'package'.")
                device_launch(str(pkg), device_id=target)
            elif action == "clear":
                pkg = params.get("package") or params.get("value") or default_pkg
                if not pkg:
                    raise ApkDeltaError("MISSING_PACKAGE", "Flow step 'clear' requires 'package'.")
                device_clear(str(pkg), device_id=target)
            elif action == "snapshot":
                mode = str(params.get("mode", "full" if prev_snap is None else "diff"))
                prev_snap, last_diff = capture_snapshot(
                    target, mode=mode, find=params.get("find"), prev=prev_snap, workspace=workspace
                )
            elif action in ("tap", "swipe", "type", "key", "wait_for"):
                prev_snap, last_diff = run_act(
                    action,
                    ref=params.get("ref"),
                    coords=params.get("coords"),
                    text=params.get("text") if "text" in params else params.get("value"),
                    keycode=params.get("keycode") or (params.get("value") if action == "key" else None),
                    timeout_s=int(params.get("timeout_s", 15)),
                    clear_first=bool(params.get("clear_first", False)),
                    gone=bool(params.get("gone", False)),
                    device_id=target,
                    prev=prev_snap,
                    workspace=workspace,
                )
            elif action == "assert":
                # Always recapture: asserting a stale snapshot passes/fails wrongly.
                prev_snap, last_diff = capture_snapshot(target, mode="diff", prev=prev_snap, workspace=workspace)
                expected_text = params.get("text") or params.get("value")
                expected_screen = params.get("screen")
                if expected_text:
                    needle = str(expected_text).lower()
                    if not any(needle in n.label.lower() or needle in n.value.lower() for n in prev_snap.nodes):
                        raise ApkDeltaError("ASSERT_FAILED", f"Text {expected_text!r} not found on screen {prev_snap.screen!r}.")
                if expected_screen and str(expected_screen) != prev_snap.screen:
                    raise ApkDeltaError("ASSERT_FAILED", f"Expected screen {expected_screen!r}, got {prev_snap.screen!r}.")
            elif action == "screenshot":
                shot = capture_screenshot(
                    ref=params.get("ref"),
                    inline=False,
                    device_id=target,
                    prev=prev_snap,
                    workspace=workspace,
                )
                artifacts.append(shot["path"])
            else:
                raise ApkDeltaError("UNKNOWN_FLOW_STEP", f"Unsupported flow step action: {action!r}")

            completed += 1
            step_records.append({
                "index": idx, "action": action, "params": _redact_step_params(action, params),
                "ok": True, "duration_ms": round((time.monotonic() - step_started) * 1000),
                "diff_tokens": estimate_tokens(last_diff) if last_diff != diff_before else 0,
            })
        except ApkDeltaError as exc:
            step_records.append({
                "index": idx, "action": action, "params": _redact_step_params(action, params),
                "ok": False, "duration_ms": round((time.monotonic() - step_started) * 1000),
                "diff_tokens": estimate_tokens(last_diff), "error": exc.to_dict(),
            })
            # Capture failure artifacts best-effort without masking the original error.
            failure_shot: str | None = None
            try:
                shot = capture_screenshot(inline=False, device_id=target, prev=prev_snap, workspace=workspace)
                failure_shot = shot["path"]
                artifacts.append(failure_shot)
            except Exception:
                pass

            log_excerpt = ""
            try:
                logs = device_logs(default_pkg, since="30s", device_id=target, max_lines=25)
                log_excerpt = logs["logs"]
            except Exception:
                pass

            result = {
                "ok": False,
                "device_id": target,
                "completed_steps": completed,
                "total_steps": len(loaded_steps),
                "failed_step": {
                    "index": idx,
                    "action": action,
                    "params": _redact_step_params(action, params),
                },
                "error": exc.to_dict(),
                "last_diff": last_diff,
                "failure_screenshot": failure_shot,
                "logs_excerpt": log_excerpt,
                "artifacts": artifacts,
                "steps": step_records,
                "duration_ms": round((time.monotonic() - flow_started) * 1000),
                "_last_snapshot": prev_snap,
            }
            result["receipt_path"] = _save_receipt(result, workspace)
            return result

    result = {
        "ok": True,
        "device_id": target,
        "completed_steps": completed,
        "total_steps": len(loaded_steps),
        "last_rev": prev_snap.rev if prev_snap else None,
        "last_diff": last_diff,
        "artifacts": artifacts,
        "steps": step_records,
        "duration_ms": round((time.monotonic() - flow_started) * 1000),
        "_last_snapshot": prev_snap,
    }
    result["receipt_path"] = _save_receipt(result, workspace)
    return result


def _save_receipt(result: dict[str, Any], workspace: Path | None) -> str | None:
    try:
        payload = {k: v for k, v in result.items() if not k.startswith("_")}
        return write_receipt(payload, workspace)
    except Exception:
        return None
