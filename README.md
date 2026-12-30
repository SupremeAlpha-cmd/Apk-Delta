<p align="center">
  <img src="assets/hero.svg" alt="apkdelta — Playwright for APKs. The diff-only verification loop for AI agents building Android apps." width="100%">
</p>

<p align="center">
  <a href="https://github.com/SupremeAlpha-cmd/Apk-Delta/actions"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/SupremeAlpha-cmd/Apk-Delta/ci.yml?branch=main&style=flat-square&label=CI"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="MCP" src="https://img.shields.io/badge/MCP-6_tools-A3E635?style=flat-square&labelColor=0B1220">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-5EEAD4?style=flat-square&labelColor=0B1220">
</p>

<p align="center">
  <img src="assets/logo.svg" alt="apkdelta logo — a hand-drawn delta on folded paper" width="144">
</p>

<h1 align="center">apkdelta</h1>

<p align="center"><strong>Playwright for APKs.</strong><br>
The fast, diff-only verification loop for AI agents building Android apps.</p>

<p align="center">
  <a href="#2-minute-quickstart">Quickstart</a> ·
  <a href="#mcp-server-setup">MCP setup</a> ·
  <a href="#measured-on-a-real-android">Benchmark</a> ·
  <a href="#how-it-works">How it works</a>
</p>

> **Agents shouldn't burn thousands of tokens re-reading a whole screen to learn that one button changed.**

`apkdelta` is a lightweight Python CLI and 6-tool stdio MCP server—**Playwright for APKs**. Instead of flooding an LLM's context window with raw `uiautomator` XML dumps and full-resolution screenshots on every tap, `apkdelta` compresses the Android UI into a tiny ref-based tree and returns **revisioned diffs** (`NO_CHANGE` when nothing shifts).

## Why `apkdelta`?

- **Ref-based YAML trees:** Prunes noisy Android view hierarchies into deterministic element refs (`e1`, `e2`) with `resource-id` stability across state updates.
- **Diff-only updates:** Locally hashes and diffs each screen against the previous revision (`~ updated`, `+ added`, `- removed`, or `NO_CHANGE`).
- **One-shot flows:** Run multi-step YAML/JSON verification sequences in a single call, waking the agent only on failure with a compact receipt (failing step, diff, screenshot path, and cleaned crash logs). Every run (pass or fail) persists a replayable receipt to `.apkdelta/receipts/<utc>-<id>/receipt.json` + `receipt.txt` (per-step timing, diff token estimates, artifacts; typed text redacted).
- **Stable refs + tap-by-text:** Refs survive navigation away and back via a persisted fingerprint registry; flows can also `tap` by `text:` label instead of hardcoding refs.
- **Reliable launch:** Resolves the LAUNCHER activity (`cmd package resolve-activity`) and starts it with `am start`, falling back to intent launch then `monkey` (which fails on some Android images).
- **Lazy vision:** Saves full PNGs to `.apkdelta/runs/<timestamp>/` for humans; only sends downscaled WebP/JPEG attachments (or `ref`-cropped regions) when `inline=true` is requested.
- **Minimal 6-tool surface:** `device`, `build`, `snapshot`, `act`, `screenshot`, `flow`.

```yaml
# Initial snapshot
rev: r1
screen: LoginActivity
- input "Email" [ref=e1] value=""
- input "Password" [ref=e2] secret=true
- button "Sign In" [ref=e3]

# After: apkdelta act type e1 "dev@example.com"
rev: r2 (from r1)
changed: true
~ updated: input "Email" [ref=e1] value="dev@example.com"
```

## Measured on a real Android

Not a mock. `apkdelta` was run end-to-end against a real Flutter app on Android 14
(build → install → launch → snapshot → tap → assert → screenshot → metrics),
driving the courtyard → lesson flow in **5/5 steps, 4.6s**.

| Screen | Raw `uiautomator` XML | apkdelta snapshot | Reduction |
| :--- | ---: | ---: | ---: |
| Courtyard | 10,290 B (~2,572 tok) | 705 B (~176 tok) | **93.1% · 14.6×** |
| Lesson 1 | 6,697 B (~1,674 tok) | 250 B (~62 tok) | **96.3% · 26.8×** |
| No-change diff | — | 10 B `NO_CHANGE` | **~2 tokens** |

Screenshots stayed on disk (128 KB / 78 KB PNGs) instead of entering the agent's
context — vision is opt-in, never the default. Every flow run, pass or fail, writes
a replayable receipt to `.apkdelta/receipts/<utc>-<id>/` (`receipt.json` +
`receipt.txt`: per-step action, timing, diff token estimate, artifacts, cleaned
crash logs; typed text redacted).

## How it works

```mermaid
flowchart LR
    A[AI agent] -->|6 MCP tools / CLI| B[apkdelta]
    B -->|adb| C[Android device / emulator]
    C -->|uiautomator XML| B
    B -->|prune + fingerprint refs| D[Ref tree e1, e2, …]
    D -->|diff vs last revision| E[~ updated · + added · - removed<br/>or NO_CHANGE]
    E --> A
    B -.->|every flow| F[Receipt on disk<br/>steps · timing · tokens · logs]
```

1. **Snapshot** — the noisy view hierarchy is pruned into a tiny, deterministic
   ref tree. Refs are fingerprinted and persisted, so they survive navigating
   away and back.
2. **Act** — tap, type, swipe, or key by ref (or by visible `text:` label).
3. **Diff** — the agent gets only what changed since the last revision.
   Nothing changed? Ten bytes: `NO_CHANGE`.
4. **Flow** — chain it all declaratively in YAML/JSON; the agent wakes only
   on failure, with a receipt that says exactly which step broke and why.

## 2-Minute Quickstart

Requires **Python 3.10+** and Android `adb` on your `PATH` (or `ANDROID_HOME`).

```bash
pip install git+https://github.com/SupremeAlpha-cmd/Apk-Delta.git
apkdelta device doctor
```

Run an interactive verification loop:

```bash
apkdelta build --check                # fast headless unit/widget test inner loop
apkdelta build --flutter              # or --gradle, --expo, --react-native
apkdelta device install build/app/outputs/flutter-apk/app-debug.apk
apkdelta device launch com.example.app
apkdelta snapshot --full
apkdelta act type e1 "dev@example.com"
apkdelta act tap e3
apkdelta device metrics com.example.app
apkdelta screenshot --inline
```

To target a remote ADB server (e.g., over an SSH tunnel `ssh -N -L 15037:127.0.0.1:5037 user@vm`):

```bash
export APKDELTA_ADB_HOST=127.0.0.1
export APKDELTA_ADB_PORT=15037
```

Or run a declarative flow in one shot (`flows/smoke.yaml`):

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
  - action: assert
    text: "Home"
```

```bash
apkdelta flow flows/smoke.yaml
```

## MCP Server Setup

Run `apkdelta mcp` over stdio. Add it to your MCP client configuration (Claude Desktop, Cursor, Gemini CLI, etc.):

```json
{
  "mcpServers": {
    "apkdelta": {
      "command": "apkdelta",
      "args": ["mcp"]
    }
  }
}
```

### Exposed MCP Tools (6)

| Tool | Purpose |
| :--- | :--- |
| `device` | `doctor`, `list`, `boot`, `stop`, `install`, `launch`, `clear`, `logs` (PID-scoped + crash buffer fallback), `metrics` (memory PSS & jank) |
| `build` | Build Flutter, Gradle, Expo, or React Native APKs (with SHA-256), or run `fast_check` headless tests |
| `snapshot` | Capture pruned, revisioned YAML tree (`diff`, `full`, or `find`) |
| `act` | `tap`, `swipe` (coords or `up`/`down`/`left`/`right`), `type`, `key`, `wait_for` |
| `screenshot` | Save full PNG to `.apkdelta/runs/`, optional `ref` crop and downscaled `inline` WebP/JPEG |
| `flow` | Execute YAML/JSON `flow_path` or inline `steps`, stopping on first failure |

For shared-device HTTP mode (requires Bearer token via `--token` or `APKDELTA_MCP_TOKEN`, `Content-Type: application/json`, and loopback `Origin` check):

```bash
APKDELTA_MCP_TOKEN="your-secret-token" apkdelta mcp --http --port 8765
```

## Development

```bash
pytest -v
```

## License

MIT — see [LICENSE](LICENSE).
