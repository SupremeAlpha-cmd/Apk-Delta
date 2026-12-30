"""Pruned, revisioned ref-based UI snapshots and local diffing."""

from __future__ import annotations

import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

from apkdelta.adb import adb_run, get_foreground_screen
from apkdelta.errors import ApkDeltaError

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
    "ProgressBar": "progress",
    "SeekBar": "slider",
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
        return (self.label, self.value, self.checked, self.enabled, self.secret)

    def format_line(self) -> str:
        label_part = f' "{_escape(self.label)}"' if self.label else ""
        parts = [f"{self.role}{label_part} [ref={self.ref}]"]
        if self.role == "progress" and self.value:
            parts.append(f'value="{_escape(self.value)}"')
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
    # fingerprint -> ref for every element ever seen on this device, so refs
    # survive navigation away and back (courtyard -> lesson -> courtyard).
    ref_registry: dict[str, str] = field(default_factory=dict)

    def by_fingerprint(self) -> dict[str, UINode]:
        return {n.fingerprint: n for n in self.nodes}

    def by_ref(self) -> dict[str, UINode]:
        return {n.ref: n for n in self.nodes}

    def render_full(self) -> str:
        lines = [f"rev: {self.rev}", f"screen: {self.screen}"]
        for node in self.nodes:
            lines.append(f"- {node.format_line()}")
        return "\n".join(lines)

    def render_find(self, query: str) -> str:
        needle = query.strip().lower()
        matches = [n for n in self.nodes if needle in n.label.lower() or needle in n.value.lower()]
        lines = [f"rev: {self.rev}", f"screen: {self.screen}", f"matches: {len(matches)}"]
        for node in matches:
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


def _row_context(elem: ET.Element, parent_map: dict[ET.Element, ET.Element]) -> str:
    """Collect surrounding text from the nearest multi-child container to disambiguate list rows."""
    parent = parent_map.get(elem)
    while parent is not None and len(list(parent)) < 2:
        parent = parent_map.get(parent)
    if parent is None:
        return ""
    texts: list[str] = []
    for child in parent.iter("node"):
        if child is elem:
            continue
        t = child.attrib.get("text", "").strip() or child.attrib.get("content-desc", "").strip()
        if t and t not in texts:
            texts.append(t)
            if len(texts) >= 3:
                break
    return "|".join(texts)


def _fingerprint(role: str, label: str, res_id: str, row_ctx: str, idx: int, unique_res_id: bool) -> str:
    # Unique resource-id: keep ref stable across label changes ("Follow" -> "Following").
    # Shared or missing resource-id: include label + row context so removing row 1 never shifts row 2's ref.
    identity = res_id if unique_res_id else f"{res_id}|{label}|{row_ctx}"
    raw = f"{role}|{identity}|{idx}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:10]


def parse_xml(
    xml_text: str,
    screen: str,
    prev: Snapshot | None = None,
) -> Snapshot:
    """Parse raw `uiautomator dump` XML into a pruned, revisioned Snapshot."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ApkDeltaError("INVALID_UI_XML", f"Failed to parse uiautomator XML: {exc}") from exc

    prev_map = prev.by_fingerprint() if prev else {}
    next_id = prev.next_ref_id if prev else 1
    rev_num = int(prev.rev[1:]) + 1 if prev else 1

    parent_map: dict[ET.Element, ET.Element] = {}
    res_id_counts: dict[str, int] = {}
    for parent in root.iter():
        for child in parent:
            parent_map[child] = parent
        if parent.tag == "node":
            rid = parent.attrib.get("resource-id", "").rsplit("/", 1)[-1]
            if rid:
                res_id_counts[rid] = res_id_counts.get(rid, 0) + 1

    seen_counts: dict[tuple[str, str], int] = {}
    raw_nodes: list[tuple[str, str, str, str, str, str, tuple[int, int, int, int], str, bool | None, bool, bool, bool, tuple[str, str]]] = []

    for elem in root.iter("node"):
        bounds = _parse_bounds(elem.attrib.get("bounds", ""))
        text = elem.attrib.get("text", "").strip()
        desc = elem.attrib.get("content-desc", "").strip()
        if bounds is None:
            # Flutter semantics sometimes emit text nodes with degenerate bounds;
            # keep the text (audit: lesson Japanese was absent from raw XML, so
            # that loss is app semantics, but degenerate nodes must not add to it).
            m = BOUNDS_RE.fullmatch(elem.attrib.get("bounds", "").strip())
            if not m or not (text or desc):
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            bounds = (x1, y1, max(x2, x1 + 1), max(y2, y1 + 1))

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

        if role == "progress":
            # content-desc is usually the percent ("17"); expose as value, not stray text.
            value = label
            label = res_id or "progress"
        if not label and not is_interactive:
            continue

        unique_res_id = bool(res_id) and res_id_counts.get(res_id, 0) == 1
        row_ctx = _row_context(elem, parent_map)
        identity = res_id if unique_res_id else f"{res_id}|{label}|{row_ctx}"
        key = (role, identity)
        idx = seen_counts.get(key, 0)
        seen_counts[key] = idx + 1

        fp = _fingerprint(role, label, res_id, row_ctx, idx, unique_res_id)
        # Fallback fingerprint when a shared-id list shrinks from >=2 rows to 1 row:
        # preserve the surviving row's prior row-context fingerprint and ref.
        if unique_res_id and fp not in prev_map:
            row_fp = _fingerprint(role, label, res_id, row_ctx, idx, False)
            if row_fp in prev_map:
                fp = row_fp
                key = (role, f"{res_id}|{label}|{row_ctx}")
                seen_counts[key] = seen_counts.get(key, 0) + 1

        raw_nodes.append((fp, role, label, res_id, row_ctx, identity, bounds, value, checked, enabled, secret, scrollable, key))

    registry: dict[str, str] = dict(prev.ref_registry) if prev else {}
    if prev:
        for pn in prev.nodes:
            registry.setdefault(pn.fingerprint, pn.ref)
    used_refs = {n.ref for n in prev.nodes} if prev else set()
    prev_key_counts: dict[tuple[str, str], int] = {}
    if prev:
        for pn in prev.nodes:
            pk = (pn.role, pn.label)
            prev_key_counts[pk] = prev_key_counts.get(pk, 0) + 1

    nodes: list[UINode] = []
    for fp, role, label, res_id, row_ctx, identity, bounds, value, checked, enabled, secret, scrollable, key in raw_nodes:
        ambiguous = seen_counts[key] > 1
        same_ambiguous_count = ambiguous and prev_key_counts.get((role, label), 0) == sum(
            1 for _, r, lbl, *_ in raw_nodes if r == role and lbl == label
        )
        if fp in prev_map and (not ambiguous or same_ambiguous_count):
            ref = prev_map[fp].ref
        elif fp in registry and not ambiguous and registry[fp] not in {n.ref for n in nodes}:
            # Element seen on an earlier screen (navigation away and back):
            # restore its original ref instead of minting a new one.
            ref = registry[fp]
        else:
            # Expire refs when ambiguous identical siblings changed count so agents
            # re-snapshot instead of tapping the wrong row.
            while f"e{next_id}" in used_refs or f"e{next_id}" in registry.values():
                next_id += 1
            ref = f"e{next_id}"
            next_id += 1
        registry[fp] = ref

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

    return Snapshot(rev=f"r{rev_num}", screen=screen, nodes=nodes, next_ref_id=next_id, ref_registry=registry)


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
        if fp in prev_map and (
            prev_map[fp].state_tuple() != n.state_tuple()
            or prev_map[fp].ref != n.ref
        )
    ]
    screen_changed = prev.screen != curr.screen
    common = set(prev_map) & set(curr_map)
    prev_order = [n.ref for n in prev.nodes if n.fingerprint in common]
    curr_order = [n.ref for n in curr.nodes if n.fingerprint in common]
    order_changed = prev_order != curr_order

    if not (removed or added or changed or screen_changed or order_changed):
        return "NO_CHANGE"

    lines = [f"rev: {curr.rev} (from {prev.rev})"]
    if screen_changed:
        lines.append(f"screen: {prev.screen} -> {curr.screen}")
    lines.append("changed: true")
    if order_changed:
        lines.append(f"order: {','.join(curr_order)}")

    for n in removed:
        lines.append(f"- removed: {n.format_line()}")
    for n in changed:
        lines.append(f"~ updated: {n.format_line()}")
    for n in added:
        lines.append(f"+ added: {n.format_line()}")
    return "\n".join(lines)


def _state_file(device_id: str, workspace: Path | None = None) -> Path:
    root = (workspace or Path.cwd()).resolve()
    safe_id = re.sub(r"[^a-zA-Z0-9._-]", "_", device_id)
    return root / ".apkdelta" / "state" / f"{safe_id}.json"


def load_snapshot_state(device_id: str, workspace: Path | None = None) -> Snapshot | None:
    path = _state_file(device_id, workspace)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        nodes = [
            UINode(
                ref=n["ref"],
                fingerprint=n["fingerprint"],
                role=n["role"],
                label=n["label"],
                bounds=tuple(n["bounds"]),  # type: ignore[arg-type]
                value=n.get("value", ""),
                checked=n.get("checked"),
                enabled=n.get("enabled", True),
                secret=n.get("secret", False),
                scrollable=n.get("scrollable", False),
            )
            for n in data["nodes"]
        ]
        return Snapshot(
            rev=data["rev"],
            screen=data["screen"],
            nodes=nodes,
            next_ref_id=data["next_ref_id"],
            ref_registry=dict(data.get("ref_registry") or {n.fingerprint: n.ref for n in nodes}),
        )
    except (OSError, KeyError, TypeError, ValueError):
        return None


def save_snapshot_state(device_id: str, snap: Snapshot, workspace: Path | None = None) -> None:
    path = _state_file(device_id, workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "rev": snap.rev,
        "screen": snap.screen,
        "next_ref_id": snap.next_ref_id,
        "ref_registry": snap.ref_registry or {n.fingerprint: n.ref for n in snap.nodes},
        "nodes": [asdict(n) for n in snap.nodes],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def dump_ui_xml(device_id: str, retries: int = 3) -> str:
    """Dump UI hierarchy XML from device with retry/backoff for busy animations."""
    last_err = ""
    for attempt in range(retries):
        res = adb_run(
            device_id,
            ["exec-out", "uiautomator", "dump", "/dev/tty"],
            timeout=15.0,
            check=False,
        )
        text = res.text
        xml_start = text.find("<?xml")
        xml_end = text.find("</hierarchy>")
        if xml_start != -1 and xml_end != -1 and xml_end > xml_start:
            return text[xml_start : xml_end + len("</hierarchy>")]
        last_err = res.err_text.strip() or text.strip()
        if attempt < retries - 1:
            time.sleep(0.4 * (attempt + 1))

    raise ApkDeltaError(
        "UIAUTOMATOR_FAILED",
        f"Failed to dump UI hierarchy: {last_err or 'empty output'}",
        "Wait for animations to settle or use `screenshot --inline` if the screen uses a custom canvas.",
    )


def capture_snapshot(
    device_id: str,
    *,
    mode: str = "diff",
    find: str | None = None,
    prev: Snapshot | None = None,
    workspace: Path | None = None,
) -> tuple[Snapshot, str]:
    """Capture a fresh snapshot, persist it, and return (Snapshot, rendered_output)."""
    if prev is None:
        prev = load_snapshot_state(device_id, workspace)
    xml_text = dump_ui_xml(device_id)
    screen = get_foreground_screen(device_id)
    curr = parse_xml(xml_text, screen=screen, prev=prev)
    save_snapshot_state(device_id, curr, workspace)

    if find:
        return curr, curr.render_find(find)
    if mode == "full" or prev is None:
        return curr, curr.render_full()
    return curr, diff_snapshots(prev, curr)
