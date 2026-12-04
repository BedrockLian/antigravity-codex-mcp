# Changelog

All notable changes to `antigravity-codex-mcp` will be documented in this file.

## [Unreleased] - 2026-12-05

### Added
- **Native Antigravity Background Mode (`CODEX_MCP_NATIVE_BACKGROUND=1`)**: Skips the 120s/150s soft-timeout handoff when `sync_wait_sec` is omitted so Antigravity can run `codex_run_task` natively via `background: "always"` + `timeoutSeconds: 3600` with zero-polling reactive wakeup, while remaining 100% backward-compatible with default soft-handoff hosts.
- **Cooperative MCP `notifications/cancelled`**: Added `CancellationToken` tracking in `run_server.py` and `codex_mcp/client.py` so cancelling an Antigravity background task (`manage_task(kill)`) immediately cancels the underlying Codex turn (`turn/interrupt`) and suppresses the cancelled reply per MCP spec.
- **Event-Driven UI Long-Polling (`since_seq` + `wait_ms`)**: Added monotonic `seq` + `threading.Condition` to `TelemetryStore`, a dedicated `mcp-telemetry` thread pool with graceful EOF shutdown, and upgraded Sidebar/Dashboard UIs from `setInterval(2500/3000)` to `since_seq + wait_ms=25000` long-polling (preserving upstream SWR quota cache & 3-stage refresh feedback).

### Fixed
- **Windows Subprocess Pipe Isolation**: Added `stdin=subprocess.DEVNULL` and `CREATE_NO_WINDOW` to `codex_mcp/discovery.py` and `CREATE_NO_WINDOW` + `GIT_TERMINAL_PROMPT=0` to `codex_mcp/git_audit.py`.

### Changed
- **Single-Source Orchestration Protocol**: Removed the redundant always-on `examples/rules/codex-orchestrator.md` rule and updated `examples/skills/codex-orchestration/SKILL.md`.

## [2.2.0] - 2026-12-02

### Added
- **7-State Phase-Aware Morphing Particle Orb (36px / 40px)**: Compacted orb dimensions and added distinct physics per execution stage—`idle` (quiet breathing ring), `connecting` (sonar radar ripples), `thinking` (3D neural sphere + synapse pulses), `coding` (dual orbital helix streams), `executing` (kinetic core + amber sparks), `completed` (elastic burst → dotted ring + animated `✓`), and `failed` (damped tremor → coral ring + `×`), with automatic `visibilitychange` background sleep.
- **Unified Linear Icon Library & Micro-Interactions (`ui/src/icons.ts`)**: Added crisp 1.5px linear SVG icons across tabs, KPIs, buttons, and per-`step.kind` checklist items, plus 360° refresh spin, copy-to-checkmark pop-in feedback, glass shimmer progress bars, and hover lift transitions.
- **Upgraded Quota & Chart Visuals**: Added 28px SVG Mini Ring Gauges to the official 5h/weekly quota cards, plus subtle horizontal gridlines and custom frosted-glass hover tooltips to the 7-day activity chart.
- **Activity-Based Idle Timeout Renewal**: Raised default timeouts (`ask=600s`, `run=900s`, `start=1800s`, `CODEX_DEFAULT_TIMEOUT_SEC` override) and automatically extend idle deadlines while Codex emits active events so long-thinking runs are never cut short.

### Improved
- **Zero-Flicker DOM Diffing & Skeletons**: Added signature-based DOM updates to prevent 3s polling from interrupting hover states or animations, plus skeleton loading states and zero-flash dark theme initialization.
- **Input Validation Hardening**: Added strict parameter validation for strings, `timeout_sec`, and `limit` in `run_server.py`.

## [2.1.0] - 2026-11-30

### Added
- **Dedicated Execution-Only Right Sidebar (`codex_open_status` / `ui://codex/sidebar.html`)**: Cleanly separated from the global dashboard—shows only live/recent task progress, 4-state morphing particle orb, step checklist, and changed-file chips with zero clutter.
- **Official 5-Hour & Weekly Codex Quota (`codex_app_quota`)**: Reads live subscription rate limits directly from OpenAI's official `account/rateLimits/read` RPC (60s cache, zero reverse-engineering) and renders remaining percentages, reset countdowns, and free reset credits in the global dashboard.
- **4-State Morphing Particle Orb**: Smoothly transitions between `running` (3D rotating Fibonacci constellation sphere), `completed` (dotted circle ring + animated center checkmark `✓`), `idle` (quiet dotted ring), and `failed` (coral ring + `×`), automatically pausing animation frames when settled.

## [2.0.0] - 2026-11-30

### Added
- **Frosted Graphite UI v2.0**: Clean, Apple/Raycast-inspired minimalist redesign for both the inline Call Card and Codex Monitor dashboard, with automatic Dark/Light host theme sync and CSS Container Query adaptation for narrow Antigravity sidebars (`< 560px`) and wide Bento layouts.
- **Full ZH / EN Bilingual UI Switching**: Instant language toggle in both Call Card and Monitor persisted via `localStorage` with automatic locale detection.
- **Official Protocol Health (`codex_app_health`)**: New app-only MCP tool surfacing live official `codex app-server --stdio` transport verification, auth mode (`ChatGPT Official Session` / `Official API Key`), binary path, zero external proxy guarantee, and UI bundle health directly in the Monitor UI.
- **Modular `codex_mcp/` Package**: Split `codex_client.py` into `discovery.py`, `git_audit.py`, `telemetry.py`, `client.py`, and `__version__.py` while preserving backward-compatible imports and zero external Python dependencies.
- **Enhanced Card & Timeline UX**: Fixed file-chip status badges (`M`/`A`/`D`) with directory/filename separation, added lightweight Markdown rendering for summaries, live step strips in running async cards, single-metric `Calls / Tokens` 7-day chart switcher, "With Files" filter, and JSON export.
- **GitHub Engineering Polish**: Bilingual `README.md` (English) + `README.zh-CN.md` (Chinese), GitHub Actions cross-platform CI matrix, `pyproject.toml`, and issue templates.

### Improved
- **Telemetry Caching & Capacity**: Added `(mtime_ns, size)` in-memory cache to `TelemetryStore` and raised retention capacity to 2,000 records.
- **Unified Versioning**: Single `__version__` source shared across MCP `serverInfo`, Codex `clientInfo`, and `--doctor`.
- **Clean Shutdown**: Automatic cleanup of temporary `codex-mcp-ask-*` directories on exit.

## [1.2.0] - 2026-11-29
- Backend hardening (non-blocking stdio thread pool, per-thread turn locks, 60-line stderr ring buffer, dirty-worktree Git fingerprint audit) and `--doctor` CLI self-check.
- Initial MCP App Call Card and Monitor Dashboard release.
