# apkdelta — Technical Plan

> **The fast, diff-only verification loop for AI agents building APKs.**

## 1. What It Is
`apkdelta` is an open-source, zero-dependency Python CLI and minimal MCP server—**Playwright for APKs**. Instead of guessing whether generated code works, a coding agent builds an APK (or takes any existing one), runs it, inspects the screen as compact text, executes multi-step flows, and hands a verified, presentable build to the developer.

## 2. Why It Exists (The Token Trap)
Existing mobile automation MCPs either pull in heavy Node.js/Java runtimes or suffer from three token sinks:
- **Schema bloat:** Loading 25+ tool definitions burns thousands of tokens before the agent runs a single command.
- **Snapshot accumulation:** Dumping raw `uiautomator` XML or full accessibility trees after every tap floods the context window with stale screens.
- **Pixel overload:** Streaming full-resolution screenshots inline (or pasting raw base64 as text) eats thousands of tokens per step.

`apkdelta` acts as a **compression layer** between the Android runtime and the LLM.

## 3. Core Design Principles
1. **Text-First Ref Snapshots:** Prune noisy Android `uiautomator` XML into a tiny YAML tree with a revision ID (`r1`) and deterministic element refs (`e1`, `e2`). Agents tap `e3` instead of guessing pixel coordinates.
   ```yaml
   rev: r1
   screen: LoginActivity
   - input "Email" [ref=e1] value=""
   - input "Password" [ref=e2] secret=true
   - button "Sign In" [ref=e3]
   ```
2. **Revisioned Diff-Only Updates:** Hash and diff the new tree against the previous revision locally and return only what changed (`removed`, `updated`, `added`). If an action does nothing, return `NO_CHANGE`.
3. **One-Shot Flows:** Batch multi-step sequences (`launch`, `type`, `tap`, `wait_for`, `assert`, `screenshot`) into one call. Wake the LLM only on failure—with the exact failing step, diff, crash log excerpt, and screenshot path.
4. **Lazy, Smart Vision:** Save full-resolution PNGs to disk for the human developer. When an agent explicitly requests `inline: true`, return a downscaled, compressed WebP/JPEG as a real multimodal image attachment—never raw base64 text. Support element-level cropping (`screenshot e5`).
5. **CLI-First + Minimal MCP Surface:** Expose **6 core tools/commands**. Shell-capable coding agents use the CLI + `SKILL.md` (near-zero schema overhead). Sandboxed clients connect to the thin stdio MCP wrapper (`apkdelta mcp`).

## 4. Minimal Surface (6 Core Tools / Commands)
*All device-facing calls accept an optional `device_id` (defaults to the single active emulator or phone).*

| Tool | Subcommands / Behavior |
| :--- | :--- |
| `device` | `doctor`, `list`, `boot` (headless, waits for `sys.boot_completed`), `stop`, `install`, `launch`, `clear`, and `logs` (PID-scoped `logcat` with optional `since`). |
| `build` | Runs **Gradle** (native Android, bare React Native) or **Flutter** builds. Returns APK path, size, duration, and SHA-256 checksum. *(Optional for pre-built APKs.)* |
| `snapshot` | Captures pruned, revisioned ref-based YAML. Supports `diff` (default after actions), `full`, and `find`. |
| `act` | `tap`, `swipe`, `type` (safe escaping), `key`, and `wait_for`. Targets `ref` IDs or normalized coordinates (`0.0`–`1.0`). Returns diff or `NO_CHANGE`. |
| `screenshot` | Saves full PNG to `.apkdelta/runs/<timestamp>/` and returns its path. Optional `ref` crop; optional `inline: true` for downscaled WebP/JPEG. |
| `flow` | Runs a declarative YAML/JSON sequence in one call. Stops at first failure and returns a compact receipt. |

## 5. Architecture & Runtime
- **Zero-dependency Python core:** Wraps `adb`, `emulator`, and pluggable build commands (`gradle`, `flutter`) with no Node.js or persistent server daemon.
- **Disk-backed artifact isolation:** Every session writes snapshots, screenshots, and logs to `.apkdelta/runs/<timestamp>/`.
- **Android-first, framework-agnostic:** Because runtime tools operate at the OS layer via `adb` and `uiautomator`, any Android APK works out of the box (native Kotlin/Java, React Native, Flutter, WebViews, Unity/Godot). *(Native Android and React Native populate the accessibility tree automatically; Flutter requires semantics labels or `ensureSemantics()`.)*
- **Two-speed verification loop (pluggable runners):**
  - *Fast inner loop (seconds):* Hook into headless UI renderers (e.g., Roborazzi/Paparazzi on JVM for native Android, headless `flutter test` for Flutter) for rapid checks without booting an OS.
  - *Final APK proof:* Verify the compiled APK on a real Android runtime—local headless emulator, USB/wireless physical phone, or a remote backend (SSH tunnel first, Streamable HTTP later).

## 6. Safety & Reliability
- **No shell injection:** All subprocess calls use `shell=False` with strict argument arrays.
- **Strict validation:** Regex checks on package names, bounds checks on coordinates, and workspace path-traversal guards on file paths.
- **Bounded execution:** Explicit timeouts on every command with clean subprocess teardown.
- **Structured errors:** Actionable tool execution errors (`isError: true` in MCP) with machine-readable codes and hints—never raw Python stack traces.
- **Credential-free:** No signing keys, API tokens, or user credentials stored by the tool.

## 7. Pre-Release Verification Gate
1. **Unit tests:** Expand mock-binary tests to cover XML-to-YAML pruning, diff generation (`NO_CHANGE`), `type` escaping, malformed package names, and timeouts.
2. **Token benchmark:** Measure total tokens on the exact same multi-step flow comparing *(raw XML + full screenshot)* vs. *(ref snapshot + diff-only + lazy vision)*.
3. **First verified real-APK target (Kirasa — Flutter):** Full end-to-end loop—build Kirasa, install, launch, tap the lantern, assert/screenshot the courtyard, capture logs, fix failures, repeat until clean.
4. **Release:** Tag `v0.1.0`, publish repo and PyPI package with a 2-minute quickstart, `SKILL.md`, and the token benchmark chart.

## 8. Roadmap
1. **v0.1 — Core Compression Loop (Android-First, Flutter-Verified):** CLI + 6-tool stdio MCP, `adb` (emulator + physical USB/wireless), Gradle/Flutter builds, ref snapshots, diffs, `flow`, and Kirasa proof.
2. **v0.2 — Fast Inner Loop & Remote Runners:** Headless UI snapshot hooks, SSH-tunneled remote VM offload, and ephemeral CI runner support (e.g., GitHub Actions).
3. **v0.3 — Build Wrappers & Telemetry:** Expo and React Native CLI wrappers, verified native Android/RN sample apps, and basic FPS/memory snapshots.
4. **v0.4 — Cross-Platform:** iOS Simulator (macOS) and desktop builds.
5. **v1.0 — Shared Device Lab:** Streamable HTTP transport, queued execution, and device locking for concurrent agents.

---

## 9. Reference Implementation: `apkdelta/snapshot.py`

Prunes raw `uiautomator dump` XML into a compact, revisioned YAML tree with deterministic element refs (`e1`, `e2`) and computes local diff-only updates (`NO_CHANGE` when nothing shifts). Zero third-party dependencies.

```python
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")

ROLE_MAP = {
    "Button": "button",
    "ImageButton": "button",
    "EditText": "input",
    "AutoCompleteTextView": "input",
    "CheckBox": "checkbox",
    "Switch": "switch",
    "ToggleButton": "switch",
    "RadioButton": "radio",
    "SeekBar": "slider",
    "Spinner": "select",
    "TextView": "text",
    "ImageView": "image",
    "WebView": "webview",
}


@dataclass(frozen=True)
class UINode:
    ref: str
    fingerprint: str
    role: str
    label: str
    bounds: tuple[int, int, int, int]  # x1, y1, x2, y2
    value: str = ""
    checked: bool | None = None
    enabled: bool = True
    secret: bool = False
    scrollable: bool = False

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def state_tuple(self) -> tuple:
        return (self.value, self.checked, self.enabled, self.secret)

    def format_line(self) -> str:
        label_part = f' "{_escape(self.label)}"' if self.label else ""
        parts = [f"{self.role}{label_part} [ref={self.ref}]"]
        if self.role == "input":
            if self.secret:
                parts.append("secret=true")
            else:
                parts.append(f'value="{_escape(self.value)}"')
        if self.checked is not None:
            parts.append(f"checked={str(self.checked).lower()}")
        if not self.enabled:
            parts.append("enabled=false")
        if self.scrollable:
            parts.append("scrollable=true")
        return " ".join(parts)


@dataclass
class Snapshot:
    rev: str
    screen: str
    nodes: list[UINode]
    next_ref_id: int

    def by_fingerprint(self) -> dict[str, UINode]:
        return {n.fingerprint: n for n in self.nodes}

    def by_ref(self) -> dict[str, UINode]:
        return {n.ref: n for n in self.nodes}

    def render_full(self) -> str:
        lines = [f"rev: {self.rev}", f"screen: {self.screen}"]
        for node in self.nodes:
            lines.append(f"- {node.format_line()}")
        return "\n".join(lines)


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()


def _parse_bounds(raw: str) -> tuple[int, int, int, int] | None:
    m = BOUNDS_RE.fullmatch(raw.strip())
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return None if (x2 <= x1 or y2 <= y1) else (x1, y1, x2, y2)


def _infer_role(cls_name: str, clickable: bool, checkable: bool, scrollable: bool) -> str:
    short = cls_name.rsplit(".", 1)[-1]
    if short in ROLE_MAP:
        return ROLE_MAP[short]
    if checkable:
        return "checkbox"
    if clickable:
        return "button"
    if scrollable:
        return "list"
    return "text"


def _fingerprint(role: str, label: str, res_id: str, idx: int) -> str:
    raw = f"{role}|{label}|{res_id}|{idx}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:10]


def parse_xml(
    xml_text: str,
    screen: str,
    prev: Snapshot | None = None,
) -> Snapshot:
    """Parse raw `uiautomator dump` XML into a pruned, revisioned Snapshot."""
    root = ET.fromstring(xml_text)
    prev_map = prev.by_fingerprint() if prev else {}
    next_id = prev.next_ref_id if prev else 1
    rev_num = int(prev.rev[1:]) + 1 if prev else 1

    seen_counts: dict[tuple[str, str, str], int] = {}
    nodes: list[UINode] = []

    for elem in root.iter("node"):
        bounds = _parse_bounds(elem.attrib.get("bounds", ""))
        if bounds is None:
            continue

        text = elem.attrib.get("text", "").strip()
        desc = elem.attrib.get("content-desc", "").strip()
        res_id = elem.attrib.get("resource-id", "").rsplit("/", 1)[-1]
        clickable = elem.attrib.get("clickable") == "true"
        checkable = elem.attrib.get("checkable") == "true"
        scrollable = elem.attrib.get("scrollable") == "true"
        focusable = elem.attrib.get("focusable") == "true"
        enabled = elem.attrib.get("enabled", "true") == "true"
        secret = elem.attrib.get("password") == "true"
        checked = (elem.attrib.get("checked") == "true") if checkable else None

        is_interactive = clickable or checkable or scrollable or (
            focusable and "EditText" in elem.attrib.get("class", "")
        )
        if not is_interactive and not text and not desc:
            continue

        role = _infer_role(elem.attrib.get("class", ""), clickable, checkable, scrollable)
        if role == "input":
            label = desc or res_id
            value = "" if secret else text
        else:
            label = text or desc or res_id
            value = ""

        if not label and not is_interactive:
            continue

        key = (role, label, res_id)
        idx = seen_counts.get(key, 0)
        seen_counts[key] = idx + 1

        fp = _fingerprint(role, label, res_id, idx)
        if fp in prev_map:
            ref = prev_map[fp].ref
        else:
            ref = f"e{next_id}"
            next_id += 1

        nodes.append(
            UINode(
                ref=ref,
                fingerprint=fp,
                role=role,
                label=label,
                bounds=bounds,
                value=value,
                checked=checked,
                enabled=enabled,
                secret=secret,
                scrollable=scrollable,
            )
        )

    return Snapshot(rev=f"r{rev_num}", screen=screen, nodes=nodes, next_ref_id=next_id)


def diff_snapshots(prev: Snapshot | None, curr: Snapshot) -> str:
    """Return a compact diff string, a full snapshot if no prev, or NO_CHANGE."""
    if prev is None:
        return curr.render_full()

    prev_map = prev.by_fingerprint()
    curr_map = curr.by_fingerprint()

    removed = [n for fp, n in prev_map.items() if fp not in curr_map]
    added = [n for fp, n in curr_map.items() if fp not in prev_map]
    changed = [
        n for fp, n in curr_map.items()
        if fp in prev_map and prev_map[fp].state_tuple() != n.state_tuple()
    ]
    screen_changed = prev.screen != curr.screen

    if not (removed or added or changed or screen_changed):
        return "NO_CHANGE"

    lines = [f"rev: {curr.rev} (from {prev.rev})"]
    if screen_changed:
        lines.append(f"screen: {prev.screen} -> {curr.screen}")
    lines.append("changed: true")

    for n in removed:
        lines.append(f"- removed: {n.format_line()}")
    for n in changed:
        lines.append(f"~ updated: {n.format_line()}")
    for n in added:
        lines.append(f"+ added: {n.format_line()}")
    return "\n".join(lines)
```

---

## 10. Agent Skill: `SKILL.md`

Drop into the repo or agent skills directory so shell-capable coding agents (Claude Code, Codex, Cursor, Gemini CLI) use the zero-bloat CLI instead of loading MCP schemas.

```markdown
---
name: apkdelta
description: Build, run, inspect, and verify Android APKs using minimal-token ref snapshots and revisioned diffs.
---

# apkdelta

Use `apkdelta` to verify Android apps (Flutter, React Native, native Android, or any pre-built APK) before handing a build to the user.

## Rules (Save Tokens)
1. **Never dump full screenshots by default.** Start with `apkdelta snapshot --full` once, then rely on the diff returned by `act`.
2. **Target refs, not pixels.** Use `[ref=eN]` from the snapshot. Only fall back to normalized coordinates (`0.0`–`1.0`) for custom canvases/games without accessibility nodes.
3. **Batch multi-step checks.** Use `apkdelta flow <file.yaml>` for repeatable verification sequences instead of calling `act` one step at a time.
4. **Use lazy vision.** Only pass `--inline` to `screenshot` when checking layout, colors, or sparse Flutter/game screens. Prefer cropping (`apkdelta screenshot e5 --inline`).
5. **Respect `NO_CHANGE`.** If an action returns `NO_CHANGE`, do not blindly repeat it—inspect `device logs` or take a `snapshot --full`.

## Quick Commands
- `apkdelta device doctor` — check SDK, adb, devices, and toolchains
- `apkdelta build --flutter` (or `--gradle`) — build APK and print path/checksum
- `apkdelta device install <apk> && apkdelta device launch <pkg>`
- `apkdelta snapshot --full` — initial ref tree (`rev: r1`)
- `apkdelta snapshot --find "<text>"` — locate matching nodes only
- `apkdelta act tap e3` | `type e1 "hello"` | `swipe 0.5,0.8 0.5,0.2` | `key BACK` | `wait_for "Home"`
- `apkdelta screenshot [ref] [--inline]` — save PNG to `.apkdelta/runs/`, optional cropped preview
- `apkdelta flow flows/smoke.yaml` — run one-shot sequence, stop on first failure
- `apkdelta device logs --since 30s` — PID-scoped crash/error logcat
```

---

## 11. 6-Tool MCP JSON Schema (`tools/list`)

Follows the MCP tools specification (JSON Schema 2020-12 default on `inputSchema`, `additionalProperties: false`, lightweight `annotations`). Actionable failures return `isError: true`; JSON-RPC errors are reserved for unknown tools or malformed protocol requests.

```json
{
  "tools": [
    {
      "name": "device",
      "description": "Manage Android environment, devices, apps, and PID-scoped logs.",
      "inputSchema": {
        "type": "object",
        "additionalProperties": false,
        "required": ["action"],
        "properties": {
          "action": {
            "type": "string",
            "enum": ["doctor", "list", "boot", "stop", "install", "launch", "clear", "logs"]
          },
          "device_id": { "type": "string", "description": "Optional adb serial. Defaults to single active device." },
          "avd": { "type": "string", "description": "AVD name for boot." },
          "apk_path": { "type": "string", "description": "Path to APK for install." },
          "package": { "type": "string", "description": "Android package name for launch, clear, or logs." },
          "since": { "type": "string", "description": "Log window (e.g. '30s', '5m')." }
        }
      },
      "annotations": { "readOnlyHint": false, "destructiveHint": false }
    },
    {
      "name": "build",
      "description": "Build an Android APK with Gradle or Flutter. Returns path, size, duration, and SHA-256.",
      "inputSchema": {
        "type": "object",
        "additionalProperties": false,
        "required": ["toolchain"],
        "properties": {
          "toolchain": { "type": "string", "enum": ["auto", "flutter", "gradle"] },
          "project_dir": { "type": "string", "default": "." },
          "mode": { "type": "string", "enum": ["debug", "release"], "default": "debug" }
        }
      },
      "annotations": { "readOnlyHint": false, "destructiveHint": false }
    },
    {
      "name": "snapshot",
      "description": "Capture the screen as a pruned, revisioned YAML tree with element refs (e1, e2).",
      "inputSchema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "mode": { "type": "string", "enum": ["diff", "full"], "default": "diff" },
          "find": { "type": "string", "description": "Return only nodes whose label matches this substring." },
          "device_id": { "type": "string" }
        }
      },
      "annotations": { "readOnlyHint": true, "idempotentHint": true }
    },
    {
      "name": "act",
      "description": "Interact with the app using ref IDs or normalized coordinates (0.0-1.0). Returns revision diff or NO_CHANGE.",
      "inputSchema": {
        "type": "object",
        "additionalProperties": false,
        "required": ["action"],
        "properties": {
          "action": { "type": "string", "enum": ["tap", "swipe", "type", "key", "wait_for"] },
          "ref": { "type": "string", "description": "Element ref (e.g. 'e3')." },
          "coords": { "type": "string", "description": "Normalized 'x,y' or 'x1,y1->x2,y2' for swipe." },
          "text": { "type": "string", "description": "Text to type or wait for." },
          "keycode": { "type": "string", "description": "Android keyevent (e.g. 'BACK', 'ENTER', 'HOME')." },
          "timeout_s": { "type": "integer", "minimum": 1, "maximum": 120, "default": 15 },
          "device_id": { "type": "string" }
        }
      },
      "annotations": { "readOnlyHint": false, "destructiveHint": false }
    },
    {
      "name": "screenshot",
      "description": "Save a full PNG to disk and return its path. Set inline=true only when visual inspection is required.",
      "inputSchema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "ref": { "type": "string", "description": "Optional element ref to crop the screenshot." },
          "inline": { "type": "boolean", "default": false, "description": "Return downscaled WebP/JPEG image attachment." },
          "device_id": { "type": "string" }
        }
      },
      "annotations": { "readOnlyHint": true, "idempotentHint": true }
    },
    {
      "name": "flow",
      "description": "Run a declarative YAML/JSON sequence in one call. Stops on first failure with failing step, diff, logs, and artifact paths.",
      "inputSchema": {
        "type": "object",
        "additionalProperties": false,
        "required": ["flow_path"],
        "properties": {
          "flow_path": { "type": "string", "description": "Path to YAML or JSON flow file." },
          "device_id": { "type": "string" }
        }
      },
      "annotations": { "readOnlyHint": false, "destructiveHint": false }
    }
  ]
}
```