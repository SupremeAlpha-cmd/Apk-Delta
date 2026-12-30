---
name: apkdelta
description: Build, run, inspect, and verify Android APKs using minimal-token ref snapshots and revisioned diffs.
---

# apkdelta

Use `apkdelta` to verify Android apps (Flutter, React Native, native Android, or any pre-built APK) before handing a build to the user.

## Rules (Save Tokens)
1. **Never dump full screenshots by default.** Start with `apkdelta snapshot --full` once, then rely on the diff returned by `act`.
2. **Target refs, not pixels.** Use `[ref=eN]` from the snapshot. Only fall back to normalized coordinates (`0.0`–`1.0`) or directional swipes (`up`, `down`, `left`, `right`) for custom canvases/games.
3. **Batch multi-step checks.** Use `apkdelta flow <file.yaml>` for repeatable verification sequences instead of calling `act` one step at a time.
4. **Use lazy vision.** Only pass `--inline` to `screenshot` when checking layout, colors, or sparse Flutter/game screens. Prefer cropping (`apkdelta screenshot e5 --inline`).
5. **Respect `NO_CHANGE`.** If an action returns `NO_CHANGE`, do not blindly repeat it—inspect `device logs` or take a `snapshot --full`.

## Quick Commands
- `apkdelta device doctor` — check SDK, adb, devices, and toolchains
- `apkdelta build --flutter` (or `--gradle`) — build APK and print path/checksum
- `apkdelta device install <apk> && apkdelta device launch <pkg>`
- `apkdelta snapshot --full` — initial ref tree (`rev: r1`)
- `apkdelta snapshot --find "<text>"` — locate matching nodes only
- `apkdelta act tap e3` | `type e1 "hello"` | `swipe up` | `key BACK` | `wait_for "Home"`
- `apkdelta screenshot [ref] [--inline]` — save PNG to `.apkdelta/runs/`, optional cropped preview
- `apkdelta flow flows/smoke.yaml` — run one-shot sequence, stop on first failure
- `apkdelta device logs --since 30s` — PID-scoped crash/error logcat
