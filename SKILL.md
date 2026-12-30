---
name: apkdelta
description: Build, run, inspect, and verify Android APKs using minimal-token ref snapshots and revisioned diffs.
---

# apkdelta

Use `apkdelta` to verify Android apps (Flutter, React Native, Expo, native Android, or any pre-built APK) before handing a build to the user.

## Rules (Save Tokens)
1. **Run fast checks first.** Use `apkdelta build --check` for headless unit/widget tests before booting an emulator or building a full APK.
2. **Never dump full screenshots by default.** Start with `apkdelta snapshot --full` once, then rely on the diff returned by `act`.
3. **Target refs, not pixels.** Use `[ref=eN]` from the snapshot; refs survive navigation away and back. In flows prefer `tap` with `text:` label for stability. If a ref expires (`REF_NOT_FOUND`), run `apkdelta snapshot --full` rather than guessing.
4. **Batch multi-step checks.** Use `apkdelta flow <file.yaml>` (or inline `steps` in MCP) for repeatable verification sequences.
5. **Use lazy vision.** Only pass `--inline` to `screenshot` when checking layout, colors, or sparse Flutter/game screens. Prefer cropping (`apkdelta screenshot e5 --inline`).
6. **Respect `NO_CHANGE`.** If an action returns `NO_CHANGE`, do not blindly repeat it—inspect `device logs` or take a `snapshot --full`.

## Quick Commands
- `apkdelta device doctor` — check SDK, adb, devices, and toolchains
- `apkdelta build --check` — fast headless unit/widget test inner loop
- `apkdelta build --flutter` (or `--gradle`, `--expo`, `--react-native`) — build APK and print path/checksum
- `apkdelta device install <apk> && apkdelta device launch <pkg>`
- `apkdelta snapshot --full` — initial ref tree (`rev: r1`)
- `apkdelta snapshot --find "<text>"` — locate matching nodes only
- `apkdelta act tap e3` | `type e1 "hello"` | `swipe up` | `key BACK` | `wait_for "Home"`
- `apkdelta screenshot [ref] [--inline]` — save PNG to `.apkdelta/runs/`, optional cropped preview
- `apkdelta flow flows/smoke.yaml` — run one-shot sequence, stop on first failure; receipt saved to `.apkdelta/receipts/<utc>-<id>/`
- `apkdelta device logs --since 30s` — PID-scoped crash/error logcat (with crash buffer fallback)
- `apkdelta device metrics <pkg>` — memory PSS and frame/jank stats
- Remote ADB: set `APKDELTA_ADB_HOST` and `APKDELTA_ADB_PORT` to target a tunneled ADB server.

## Flow Step Format (`YAML` / `JSON`)
Each step uses `action` plus its action-specific fields (`launch`, `clear`, `snapshot`, `tap`, `swipe`, `type`, `key`, `wait_for`, `assert`, `screenshot`):

```yaml
package: com.example.app
steps:
  - action: launch
  - action: snapshot
    mode: full
  - action: type
    ref: e1
    text: "dev@example.com"
  - action: tap
    ref: e3
  - action: wait_for
    text: "Home"
    timeout_s: 10
  - action: assert
    screen: HomeActivity
  - action: screenshot
```
