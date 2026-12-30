"""Persisted flow receipts: replayable evidence for every flow run.

Each run writes `.apkdelta/receipts/<utc>-<id>/receipt.json` + `receipt.txt`
with per-step action/params (type text redacted by caller), timing, diff size
and estimated tokens, artifacts, error and cleaned log excerpt. Raw logcat is
never dumped wholesale; only the cleaned excerpt from `device_logs`.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def estimate_tokens(text: str) -> int:
    return max(0, round(len(text.encode("utf-8")) / 4))


def write_receipt(payload: dict[str, Any], workspace: Path | None = None) -> str:
    root = (workspace or Path.cwd()).resolve()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = root / ".apkdelta" / "receipts" / f"{stamp}-{secrets.token_hex(3)}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "receipt.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"apkdelta flow receipt {stamp}",
        f"ok: {payload.get('ok')}  steps: {payload.get('completed_steps')}/{payload.get('total_steps')}  device: {payload.get('device_id')}",
    ]
    for step in payload.get("steps", []):
        mark = "ok " if step.get("ok") else "FAIL"
        lines.append(
            f"[{mark}] {step.get('index')}. {step.get('action')} {step.get('params')} "
            f"({step.get('duration_ms')}ms, diff ~{step.get('diff_tokens')} tok)"
        )
        if step.get("error"):
            lines.append(f"       error: {step['error']}")
    if payload.get("error"):
        lines.append(f"error: {payload['error']}")
    if payload.get("failure_screenshot"):
        lines.append(f"failure_screenshot: {payload['failure_screenshot']}")
    for art in payload.get("artifacts", []):
        lines.append(f"artifact: {art}")
    if payload.get("logs_excerpt"):
        lines.append("logs_excerpt:\n" + str(payload["logs_excerpt"]))
    if payload.get("last_diff"):
        lines.append("last_diff:\n" + str(payload["last_diff"]))
    (folder / "receipt.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(folder / "receipt.json")
