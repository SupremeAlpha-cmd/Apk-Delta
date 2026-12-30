# apkdelta

> **The fast, diff-only verification loop for AI agents building APKs.**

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
