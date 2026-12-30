# apkdelta

> **The fast, diff-only verification loop for AI agents building APKs.**

`apkdelta` is a lightweight Python CLI and 6-tool stdio MCP server—**Playwright for APKs**. Instead of flooding an LLM's context window with raw `uiautomator` XML dumps and full-resolution screenshots on every tap, `apkdelta` compresses the Android UI into a tiny ref-based tree and returns **revisioned diffs** (`NO_CHANGE` when nothing shifts).

## Why `apkdelta`?

- **Ref-based YAML trees:** Prunes noisy Android view hierarchies into deterministic element refs (`e1`, `e2`) with `resource-id` stability across state updates.
- **Diff-only updates:** Locally hashes and diffs each screen against the previous revision (`~ updated`, `+ added`, `- removed`, or `NO_CHANGE`).
- **One-shot flows:** Run multi-step YAML/JSON verification sequences in a single call, waking the agent only on failure with a compact receipt (failing step, diff, screenshot path, and crash logs).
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
pip install -e ".[dev]"
apkdelta device doctor
```

Run an interactive verification loop:

```bash
apkdelta build --flutter              # or --gradle
apkdelta device install build/app/outputs/flutter-apk/app-debug.apk
apkdelta device launch com.example.app
apkdelta snapshot --full
apkdelta act type e1 "dev@example.com"
apkdelta act tap e3
apkdelta screenshot --inline
```

Or run a declarative flow in one shot:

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
| `device` | `doctor`, `list`, `boot`, `stop`, `install`, `launch`, `clear`, `logs` (PID-scoped + crash buffer fallback) |
| `build` | Build Flutter or Gradle APKs and return path, size, duration, and SHA-256 |
| `snapshot` | Capture pruned, revisioned YAML tree (`diff`, `full`, or `find`) |
| `act` | `tap`, `swipe` (coords or `up`/`down`/`left`/`right`), `type`, `key`, `wait_for` |
| `screenshot` | Save full PNG to `.apkdelta/runs/`, optional `ref` crop and downscaled `inline` WebP/JPEG |
| `flow` | Execute YAML/JSON `flow_path` or inline `steps`, stopping on first failure |

## Development

```bash
pytest -v
```

## License

MIT — see [LICENSE](LICENSE).
