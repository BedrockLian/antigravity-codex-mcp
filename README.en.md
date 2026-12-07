<div align="center">

# Antigravity Codex MCP (`antigravity-codex-mcp`)

**Seamlessly delegate coding, refactoring, testing, and code review from Google Antigravity (Orchestrator) to your local official OpenAI Codex — with a right-pane Frosted Graphite MCP App Monitor, 3D constellation particle orb, and ZH/EN bilingual switching.**

[简体中文](./README.md) · **English**

[![CI](https://github.com/poliucode/antigravity-codex-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/poliucode/antigravity-codex-mcp/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B%20(Zero%20Deps)-3776ab?style=flat-square)](https://www.python.org/)
[![Protocol](https://img.shields.io/badge/Protocol-Official%20codex%20app--server-10b981?style=flat-square)](https://openai.com/codex/)
[![MCP Apps](https://img.shields.io/badge/MCP-Tools%20%2B%20SEP--1865%20Apps-6366f1?style=flat-square)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-10b981?style=flat-square)](./LICENSE)

</div>

---

## Official Protocol Guarantee · Zero Unofficial Ban or Risk-Control Risk

> [!IMPORTANT]
> **`antigravity-codex-mcp` runs 100% on OpenAI's official local `codex app-server --stdio` protocol.**
> It is **NOT** a reverse-engineered web wrapper, cookie harvester, OAuth hijacker, or third-party proxy pool.

- **Direct Official Binary**: Spawns your locally installed official OpenAI Codex executable (`codex app-server --stdio`), the exact same JSON-RPC protocol used by the official Codex desktop app and IDE extensions.
- **Zero Credential Access**: Never reads, extracts, or transmits cookies, session tokens, or API keys from `~/.codex`.
- **Zero External Proxy / Zero Outbound HTTP**: This MCP server makes **zero** network requests of its own. All traffic goes directly from your local official OpenAI Codex binary to OpenAI's official servers—identical to running `codex` yourself in a terminal.
- **Official client access**: Calls use the official client. Account restrictions remain subject to official policies, quotas, and actual usage; this project cannot guarantee exemption.

| Security Dimension | `antigravity-codex-mcp` (This Project) | Unofficial Reverse Proxies / Cookie Wrappers |
| :--- | :--- | :--- |
| **Underlying Protocol** | Official OpenAI `codex app-server --stdio` | Reverse-engineered web endpoints / private APIs |
| **Credential Handling** | Never touches tokens or cookies (managed by official CLI) | Extracts & forwards ChatGPT cookies / OAuth tokens |
| **Network Path** | Local official `codex` binary → OpenAI directly | Routed through third-party proxies / shared pools |
| **Telemetry Storage** | Local JSONL file only (`~/.gemini/config/`), zero upload | Often logged on remote relay servers |
| **Account Safety** | Official client; no guarantee against account restrictions | High risk of fraud detection or account suspension |

---

## Event-Driven Architecture & Key Fixes (On Top of Upstream `v3.2.0`)

Built directly on top of upstream v3.2.0 (dual-engine providers & read/write Agent Loop, task safety hardening, settings center, SWR quota cache, and 3-stage refresh UI), this branch adds an end-to-end **zero-polling event-driven workflow** for Antigravity:

- **Native Antigravity Background Wakeup (`CODEX_MCP_NATIVE_BACKGROUND=1`)**: Configures `"timeoutSeconds": 3600`, `"CODEX_MCP_NATIVE_BACKGROUND": "1"`, and `"tools": { "codex_run_task": { "background": "always" } }` in [examples/mcp_config.json](./examples/mcp_config.json). Disables premature 120s/150s soft handoff so Antigravity runs `codex_run_task` as a native background task with automatic reactive wakeup (**zero polling turns, zero wasted tokens**), while preserving full backward compatibility when unset.
- **Cooperative MCP `notifications/cancelled`**: Tracks in-flight tool calls with a `CancellationToken`; cancelling an Antigravity background task (`manage_task(kill)`) immediately triggers `turn/interrupt` on `codex app-server` (or aborts third-party SSE/command trees) and suppresses the cancelled reply per MCP spec.
- **Event-Driven UI Long-Polling**: Adds monotonic `seq` + `threading.Condition` to `TelemetryStore` and `since_seq` / `wait_ms` to `codex_get_telemetry`. Sidebar and Dashboard UIs wake within milliseconds on state changes while cutting idle MCP traffic by ~10x.
- **Full Windows Subprocess Pipe Isolation**: Extends `stdin=subprocess.DEVNULL` + `CREATE_NO_WINDOW` across `codex_mcp/discovery.py`, `codex_mcp/git_audit.py` (`GIT_TERMINAL_PROMPT=0`), and `codex_mcp/agent_tools.py`, preventing silent-`stdin` pipe deadlocks and console window flashes.
- **Single-Source Orchestration Protocol**: Removed the redundant always-on `examples/rules/codex-orchestrator.md` rule and consolidated into [examples/skills/codex-orchestration/SKILL.md](./examples/skills/codex-orchestration/SKILL.md).

---

## Interface Preview (v3.2 Dual-Engine Providers · DeepSeek Preset + 7-State Morphing Orb + 5h/Weekly Quota)

Clean separation of concerns: the **right auxiliary pane (`codex_open_status`)** shows only active/latest task execution with a compact 36px **7-state phase-aware morphing orb**, while the **global dashboard (`codex_open_monitor`)** presents 28px mini ring quota gauges, 7-day charts with frosted tooltips, history, and thread controls—all with zero-flicker DOM diffing and automatic background sleep.

### Right Auxiliary Pane (Execution-Only · 7-State Morphing Orb & Typed Step Icons)
![Codex Monitor Right Sidebar](./docs/images/dashboard-sidebar.png)

### Official 5-Hour & Weekly Codex Quota (Live Official RPC · Zero LLM Tokens)

Reads live subscription rate limits directly from OpenAI's official local `codex app-server --stdio` RPC (`account/rateLimits/read`, 60s cache, zero reverse-engineering) via the app-only tool `codex_app_quota`:
- **5-Hour Window & Weekly (7d) Limit**: Remaining/used percentages, color-coded threshold bars (`<70%` blue, `>=70%` amber, `>=90%` coral), and exact reset countdowns/timestamps.
- **Plan & Reset Credits**: Shows active plan tier (`PLUS` / `PRO` / `TEAM`) and available free reset credits; gracefully notes pay-as-you-go status when `CODEX_ALLOW_API_KEY=1` is enabled.

![Official Codex Quota](./docs/images/quota-overview.png)

### Global Dashboard — Light Theme
![Codex Monitor Light](./docs/images/dashboard-light.png)

### Global Dashboard — Dark Theme
![Codex Monitor Dark](./docs/images/dashboard-dark.png)

### Third-Party / Relay Providers & DeepSeek Support (v3.0–v3.2)

Run **DeepSeek Official** (`https://api.deepseek.com`, `deepseek-reasoner` & `deepseek-chat`) or any OpenAI-compatible relay alongside Official Codex in strict isolation without modifying `~/.codex/config.toml`—now supporting **both read-only inspection (`codex_ask`) and full `workspace-write` coding tasks (`codex_run_task` / `codex_start_task`)**:
- **Zero-Dependency SSE Engine & Local Tool-Calling Loop (`codex_mcp/providers.py`, `codex_mcp/agent_tools.py`)**: Streams `/v1/chat/completions` (with automatic non-SSE JSON fallback), preserves DeepSeek `reasoning_content` across tool turns, compacts older tool outputs, and provides sandboxed workspace tools (`list_dir`, `read_file`, `search_files`, `write_file`, `edit_file`, `delete_file`, cancellable `run_command`) with `.git/` write protection, dangerous-command blocking, and Git change auditing.
- **Key Isolation & Granular Tool Policies**: Stored locally in `~/.gemini/config/codex-mcp-providers.json` (raw keys or `env:VAR_NAME`), managed exclusively via `codex_app_providers` so main LLMs never see secrets. Configure per-provider `tool_mode` (`auto`, `write_no_cmd`, `read_only`, `disabled`) and `max_tool_rounds` in Monitor UI, plus global workspace-write / shell toggles via `codex_app_settings`.
- **Autonomous Routing & Session Hygiene**: Enabled provider models appear in `codex_list_models` under `<provider_id>/<model_id>` and route across `codex_ask`, `codex_run_task`, and `codex_start_task`. MCP threads default to `ephemeral: true` (set `CODEX_PERSIST_THREADS=1` to persist) while `session_key`, project filtering, tool-call counters, and "By Thread" timeline grouping keep multi-turn work organized.

![Codex Monitor Providers](./docs/images/dashboard-providers.png)

### Real-World Usage in Google Antigravity

Live split-pane view during an active multi-phase Antigravity Orchestrator workflow:

- **Antigravity Orchestrator + `Codex Status` Right Sidebar**: Keeps the main chat clean while the right pane tracks the 7-state particle orb, provider/model badges, `#session_key` tag, and step checklist:

![Real Usage Sidebar](./docs/images/real-usage-sidebar.jpg)

- **`Codex Monitor` Live Overview**: Shows active task streaming, live step timeline, official 5h/weekly quota gauges, and 7-day usage metrics:

![Real Usage Monitor](./docs/images/real-usage-monitor.jpg)

---

## Quick Start

### 1. Prerequisites
- **Python 3.11+** (3.13 recommended, zero external packages needed)
- **Official OpenAI Codex** installed and signed in locally (`codex login` or Codex Desktop app)

### 2. Clone & Register MCP Server

```powershell
git clone https://github.com/poliucode/antigravity-codex-mcp.git
```

Add `"codex"` to your Antigravity MCP config `~/.gemini/config/mcp_config.json` (see [examples/mcp_config.json](./examples/mcp_config.json)) and verify your setup:

```powershell
python run_server.py --doctor
```

### 3. Enable Event-Driven Orchestration Protocol (Recommended)
Copy the single-source Skill into your Antigravity global config directory:
- Skill: [examples/skills/codex-orchestration/SKILL.md](./examples/skills/codex-orchestration/SKILL.md) → `~/.gemini/config/skills/codex-orchestration/SKILL.md`

> Note: The legacy always-on rule `examples/rules/codex-orchestrator.md` has been removed to avoid conflicts with global `GEMINI.md` and save per-turn tokens. If you previously copied `~/.gemini/config/rules/codex-orchestrator.md`, you can safely delete it.

---

## Development & Testing

- **Timeout Protection**: Defaults to generous idle timeouts (`codex_ask`: 600s, `codex_run_task`: 900s, `codex_start_task`: 1800s; override via `CODEX_DEFAULT_TIMEOUT_SEC`) that automatically extend whenever Codex emits active progress events so long-thinking runs are never cut short.

```powershell
python -m unittest discover -s tests -v
cd ui && npm install && npm run build
```

See [CHANGELOG.md](./CHANGELOG.md) for release history.

## Task and data boundaries

Write tasks serialize by canonical Git root within one server process. Reused threads explicitly apply the requested cwd, sandboxPolicy and approval policy at turn/start. Other processes must coordinate their own writes.

Each service accepts up to 16 unfinished tasks. The shared `codex-mcp-jobs.json` beside telemetry retains active records and the latest 200 terminal records. Services using the same state file can query each other's tasks. Send cancellation to the service that started the task. On Windows, recovery checks the owner's PID and process creation time. An unfinished task becomes `interrupted` once the owner has definitively exited or its PID has been reused. Ownerless older records and records whose owner cannot be checked keep their original status. Stop services running the older version before upgrading. Check the workspace before retrying an interrupted task.

A `workspace-write` task holds an exclusive lock for the actual Git worktree. Subdirectories, and Windows case variants and junctions, share that lock. Acquisition is cancellable and waits up to the smaller of the task timeout and 30 minutes. On Windows, each MCP service assigns its `codex app-server` at suspended creation time to a dedicated non-inheritable Job Object (`KILL_ON_JOB_CLOSE`), and refuses `workspace-write` if Job assignment fails. When an issued Windows `workspace-write` turn is cancelled or times out (including `interrupted`, cancel-vs-completed races, or unconfirmed stop paths), the service keeps the worktree lock until it terminates that generation's Job and verifies `ActiveProcesses == 0` plus tracked descendant handle exit. If process-tree shutdown cannot be confirmed, it persists a shared `.taint.json` blocker in `CODEX_MCP_LOCK_DIR` before releasing the lock so both already-queued same-service tasks and independent MCP services refuse writes to that worktree until inspected and cleared. Other turns on that app-server receive explicit disconnection/interruption errors, and the next task starts a fresh app-server. If an MCP host is forcibly terminated, the OS releases its locks and triggers `KILL_ON_JOB_CLOSE`; still inspect the worktree before retrying.

Workspace lock files default to `~/.gemini/config/locks`. State-file locks default to a `locks` directory beside the corresponding state. For cooperating hosts, point `CODEX_MCP_LOCK_DIR` to the same directory if overriding the default, and keep its `.lock` files in place while the services run. Appending, reading, trimming, and clearing telemetry share a lock. History trims to the latest 2000 records after exceeding 2200. Active call state and long-poll sequence numbers remain local to each service.

Telemetry contains prompt/answer previews, steps and paths. Set `CODEX_TELEMETRY=0` to disable history writes or `CODEX_TELEMETRY_CONTENT=0` to omit prompt/answer/step content. Existing records are not deleted. Async job results are stored separately and are not removed by these switches.

Git audit compares endpoint state and HEAD, including committed paths. It is not a complete operation log; diff_stat excludes untracked content and may include pre-existing changes on affected paths.
