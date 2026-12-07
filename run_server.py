"""Zero-dependency Python stdio MCP server bridging Antigravity to local Codex."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any

from codex_mcp import CodexAppServerClient, __version__
from codex_mcp.client import (
    DEFAULT_SYNC_WAIT_SEC,
    MAX_SAFE_WAIT_SEC,
    _is_native_background_enabled,
    _resolve_sync_wait,
    _validate_wait,
)
from codex_mcp.runtime import (
    HEADLESS_TOOL_NAMES,
    is_valid_progress_token,
    resolve_headless_mode,
    should_use_native_background,
)
from codex_mcp.telemetry import CancellationToken


SERVER_INFO = {"name": "codex-mcp", "version": __version__}

CARD_URI = "ui://codex/card.html"
SIDEBAR_URI = "ui://codex/sidebar.html"
DASHBOARD_URI = "ui://codex/dashboard.html"
MIME_MCP_APP = "text/html;profile=mcp-app"
UI_DIST_DIR = Path(__file__).resolve().parent / "ui" / "dist"
MAX_STRUCTURED_BYTES = 512 * 1024
MAX_CONCURRENT_WAITS = 6
PROGRESS_INTERVAL_SEC = 1.0
SYNC_WAIT_SCHEMA = {"type": "number", "minimum": 0, "maximum": MAX_SAFE_WAIT_SEC, "default": DEFAULT_SYNC_WAIT_SEC}
SYNC_HANDOFF_DESCRIPTION = (
    " If sync_wait_sec expires, the task continues in the background and returns status=\"running\" "
    "with a job_id before the 180-second MCP timeout."
)

RESOURCES: list[dict[str, Any]] = [
    {
        "uri": SIDEBAR_URI,
        "name": "Codex Execution Status",
        "description": "Minimalist right-pane execution monitor showing live 4-state morphing particle orb, progress, and step checklist.",
        "mimeType": MIME_MCP_APP,
        "_meta": {"ui": {"prefersBorder": False}},
    },
    {
        "uri": DASHBOARD_URI,
        "name": "Codex Monitor",
        "description": "Full global dashboard for local official Codex quota (5h/weekly), token telemetry, 7-day trends, history, and threads.",
        "mimeType": MIME_MCP_APP,
        "_meta": {"ui": {"prefersBorder": False}},
    },
]

TOOLS: list[dict[str, Any]] = [
    {
        "name": "codex_list_models",
        "description": (
            "List locally available Official OpenAI Codex models plus enabled third-party/relay "
            "provider models (namespaced as `<provider_id>/<model_id>`, e.g. `deepseek/deepseek-reasoner`), "
            "configured default model/effort, and detected codex.exe path."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "codex_ask",
        "description": (
            "Ask local Official Codex or an enabled third-party/relay model (via `<provider_id>/<model_id>`, "
            "such as `deepseek/deepseek-reasoner` or `deepseek/deepseek-chat`) a read-only question, "
            "architectural second opinion, root-cause diagnosis, or code review (when `cwd` is provided, "
            "third-party models also get read-only workspace inspection tools). Always returns the exact model "
            "and reasoning effort used, plus thread_id for follow-up turns." + SYNC_HANDOFF_DESCRIPTION
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "minLength": 1},
                "model": {"type": "string", "description": "Optional Official Codex model id or namespaced third-party model (e.g. gpt-6.2-sol, deepseek/deepseek-reasoner, deepseek/deepseek-chat)."},
                "reasoning_effort": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "xhigh", "max", "ultra"],
                    "description": "Optional reasoning effort level.",
                },
                "thread_id": {"type": "string", "description": "Optional existing thread_id for multi-turn follow-up."},
                "session_key": {"type": "string", "description": "Optional logical session tag (e.g. 'design-review') to reuse one thread across related calls in the same workspace."},
                "cwd": {"type": "string", "description": "Optional working directory for read-only inspection."},
                "timeout_sec": {"type": "number", "minimum": 10, "maximum": 3600, "default": 600, "description": "Idle timeout in seconds (auto-extends while Codex emits progress events)."},
                "sync_wait_sec": SYNC_WAIT_SCHEMA.copy(),
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    },
    {
        "name": "codex_run_task",
        "description": (
            "Delegate a coding task to local Official Codex or an enabled third-party/relay model "
            "(via `<provider_id>/<model_id>`, using built-in workspace file/command tools) sequentially in the given "
            "workspace cwd (defaults to sandbox='workspace-write'). Returns the exact model and "
            "reasoning effort used, thread_id, summary text, changed_files, and diff_stat." + SYNC_HANDOFF_DESCRIPTION
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "minLength": 1},
                "cwd": {"type": "string", "minLength": 1, "description": "Target workspace directory path."},
                "model": {"type": "string", "description": "Optional Official Codex model id or namespaced third-party model (e.g. gpt-6.2-sol, deepseek/deepseek-chat)."},
                "reasoning_effort": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "xhigh", "max", "ultra"],
                    "description": "Optional reasoning effort level.",
                },
                "sandbox": {
                    "type": "string",
                    "enum": ["workspace-write", "read-only"],
                    "default": "workspace-write",
                },
                "thread_id": {"type": "string", "description": "Optional existing thread_id for rework/follow-up."},
                "session_key": {"type": "string", "description": "Optional logical session tag (e.g. 'auth-refactor') to reuse one thread across related calls in the same workspace."},
                "timeout_sec": {"type": "number", "minimum": 10, "maximum": 3600, "default": 900, "description": "Idle timeout in seconds (auto-extends while Codex emits progress events)."},
                "sync_wait_sec": SYNC_WAIT_SCHEMA.copy(),
            },
            "required": ["prompt", "cwd"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    },
    {
        "name": "codex_start_task",
        "description": (
            "Start a long-running local Official Codex or third-party/relay coding task asynchronously in the background. "
            "Returns job_id immediately so progress can be polled via codex_task_status."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "minLength": 1},
                "cwd": {"type": "string", "minLength": 1, "description": "Required for workspace-write. Optional for read-only."},
                "model": {"type": "string"},
                "reasoning_effort": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "xhigh", "max", "ultra"],
                },
                "sandbox": {
                    "type": "string",
                    "enum": ["workspace-write", "read-only"],
                    "default": "workspace-write",
                },
                "thread_id": {"type": "string"},
                "session_key": {"type": "string", "description": "Optional logical session tag to reuse one thread across related calls in the same workspace."},
                "timeout_sec": {"type": "number", "minimum": 10, "maximum": 7200, "default": 1800, "description": "Idle timeout in seconds (auto-extends while Codex emits progress events)."},
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    },
    {
        "name": "codex_task_status",
        "description": "Check the status, active Codex model/effort, progress, or final result of an async job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "minLength": 1},
                "wait_sec": {"type": "number", "minimum": 0, "maximum": MAX_SAFE_WAIT_SEC, "default": 0},
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "codex_cancel_task",
        "description": "Cancel a running async Codex background job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "minLength": 1},
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "codex_manage_threads",
        "description": "List active Codex/external threads, close a thread or all threads for a project, or reset the persistent app-server process.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "close", "close_project", "reset"]},
                "thread_id": {"type": "string"},
                "project": {"type": "string", "description": "Project name used when action is 'close_project'."},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "codex_open_monitor",
        "description": "Open the full global Codex Monitor dashboard showing 5h/weekly quota, model usage, tokens, 7-day trends, and call history.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 60},
            },
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
        "_meta": {
            "ui": {"resourceUri": DASHBOARD_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "global", "title": "Codex Monitor"},
                ]
            },
        },
    },
    {
        "name": "codex_open_status",
        "description": "Open the minimalist right-pane Codex execution status monitor showing only live task progress and steps.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
        "_meta": {
            "ui": {"resourceUri": SIDEBAR_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Codex Status"},
                ]
            },
        },
    },
    {
        "name": "codex_get_telemetry",
        "description": (
            "App-only tool: fetch current Codex active calls, summary stats, and call history. "
            "Supports event-driven long-polling via since_seq + wait_ms."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 60},
                "since_seq": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Optional last-seen telemetry sequence number; blocks until seq advances or wait_ms elapses.",
                },
                "wait_ms": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 60000,
                    "default": 0,
                    "description": "Optional max long-poll wait in milliseconds when since_seq is provided.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "codex_clear_telemetry",
        "description": "App-only tool: clear persisted Codex call telemetry history.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "openWorldHint": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "codex_app_health",
        "description": "App-only tool: inspect official local Codex protocol health, auth mode, binary path, and UI bundle status.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "codex_app_quota",
        "description": "App-only tool: fetch official 5-hour and weekly Codex subscription rate limits via account/rateLimits/read.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "codex_app_providers",
        "description": "App-only tool: list, save, toggle, delete, test, or fetch remote models from third-party / relay OpenAI-compatible API providers with masked API keys.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "save", "delete", "toggle", "test", "fetch_models"]},
                "provider_id": {"type": "string"},
                "enabled": {"type": "boolean"},
                "provider": {"type": "object"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": True,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "codex_app_settings",
        "description": "App-only tool: read or update extensible local CodexMCP feature toggle settings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "update"]},
                "values": {"type": "object"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]

for public_name, app_name in (("codex_list_models", "codex_app_models"), ("codex_manage_threads", "codex_app_threads")):
    public_tool = next(tool for tool in TOOLS if tool["name"] == public_name)
    TOOLS.append({**public_tool, "name": app_name, "_meta": {"ui": {"visibility": ["app"]}}})


_STDOUT_LOCK = threading.Lock()
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_TOKENS: dict[Any, CancellationToken] = {}
WAIT_POOL_WORKERS = 8
TELEMETRY_POOL_WORKERS = 4


def _register_inflight(req_id: Any) -> CancellationToken:
    token = CancellationToken()
    with _INFLIGHT_LOCK:
        _INFLIGHT_TOKENS[req_id] = token
    return token


def _unregister_inflight(req_id: Any, token: CancellationToken) -> None:
    with _INFLIGHT_LOCK:
        if _INFLIGHT_TOKENS.get(req_id) is token:
            _INFLIGHT_TOKENS.pop(req_id, None)


def _cancel_inflight(req_id: Any) -> bool:
    with _INFLIGHT_LOCK:
        token = _INFLIGHT_TOKENS.get(req_id)
    if token is None:
        return False
    token.cancel()
    return True


def _cancel_all_inflight() -> None:
    with _INFLIGHT_LOCK:
        tokens = list(_INFLIGHT_TOKENS.values())
    for token in tokens:
        token.cancel()


def _write_stdout(message: dict[str, Any]) -> None:
    payload = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
    with _STDOUT_LOCK:
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()


def _bound_structured_content(data: dict[str, Any]) -> dict[str, Any]:
    def truncate(record: dict[str, Any]) -> dict[str, Any]:
        bounded = dict(record)
        for key, limit, suffix in (("text", 8000, " for UI"), ("diff_stat", 4000, "")):
            value = record.get(key)
            if isinstance(value, str) and len(value) > limit:
                bounded[key] = value[:limit] + f"\n...[truncated{suffix}]"
        return bounded

    encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
    if len(encoded) <= MAX_STRUCTURED_BYTES:
        return data
    bounded = truncate(data)
    if isinstance(data.get("result"), dict):
        bounded["result"] = truncate(data["result"])
    return bounded


def _format_tool_output(tool_name: str, data: dict[str, Any]) -> str:
    if tool_name in {"codex_list_models", "codex_app_models"}:
        header = (
            f"[Codex Default Model: {data.get('configured_default_model') or 'unknown'} | "
            f"Default Reasoning: {data.get('configured_default_reasoning_effort') or 'unknown'} | "
            f"Binary: {data.get('codex_exe')}]"
        )
    elif tool_name in {"codex_manage_threads", "codex_app_threads"}:
        header = f"[Codex Threads Action: {data.get('action')}]"
    elif tool_name in {"codex_open_monitor", "codex_open_status", "codex_get_telemetry"}:
        stats = data.get("stats") or {}
        active = data.get("active_calls") or []
        header = (
            f"[Codex Monitor | Active: {len(active)} | "
            f"Today: {stats.get('today_calls', 0)} | Total: {stats.get('total_calls', 0)} | "
            f"Tokens: {stats.get('total_tokens', 0)}]"
        )
    elif tool_name == "codex_clear_telemetry":
        header = "[Codex Telemetry Cleared]"
    elif tool_name == "codex_app_health":
        status = "OK" if data.get("ok") else "DEGRADED"
        header = f"[Codex Health: {status} | Protocol: {data.get('protocol') or 'official'} | Auth: {data.get('auth_mode') or 'unknown'}]"
    elif tool_name == "codex_app_quota":
        p = (data.get("primary") or {}).get("remaining_percent")
        s = (data.get("secondary") or {}).get("remaining_percent")
        header = f"[Codex Quota | 5h Remaining: {p}% | Weekly Remaining: {s}%]"
    elif tool_name == "codex_app_providers":
        if data.get("action") == "fetch_models":
            header = f"[Codex Providers Action: fetch_models | Models: {data.get('count', len(data.get('models') or []))}]"
        else:
            header = f"[Codex Providers Action: {data.get('action')} | Count: {len(data.get('providers') or [])}]"
    elif tool_name == "codex_app_settings":
        header = f"[Codex Settings Action: {data.get('action')}]"
    else:
        model = data.get("model") or "unknown"
        effort = data.get("reasoning_effort") or "unknown"
        sandbox = data.get("sandbox") or "unknown"
        thread_id = data.get("thread_id") or "pending"
        header = f"[Codex Model: {model} | Reasoning: {effort} | Sandbox: {sandbox} | Thread: {thread_id}]"

    if data.get("status") == "running" or data.get("handoff"):
        header += f" [job_id={data.get('job_id')} | status={data.get('status')} | next_action={data.get('next_action')}]"
    compact = {k: v for k, v in data.items() if k != "steps"}
    return f"{header}\n{json.dumps(compact, ensure_ascii=False, separators=(',', ':'))}"


def _read_ui_resource(uri: str) -> str:
    uri_map = {
        CARD_URI: UI_DIST_DIR / "card.html",
        SIDEBAR_URI: UI_DIST_DIR / "sidebar.html",
        DASHBOARD_URI: UI_DIST_DIR / "dashboard.html",
    }
    target = uri_map.get(uri)
    if target is None:
        raise LookupError(f"Unknown UI resource: {uri}")
    if not target.is_file():
        raise FileNotFoundError(
            f"UI bundle not found at {target}. Run `npm run build` in {UI_DIST_DIR.parent}."
        )
    return target.read_text(encoding="utf-8")


def _require_str(args: dict[str, Any], key: str) -> str:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"Parameter '{key}' must be a non-empty string.")
    return val


def _optional_timeout(args: dict[str, Any], maximum: float) -> float | None:
    raw = args.get("timeout_sec")
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("Parameter 'timeout_sec' must be a number.")
    if raw < 10 or raw > maximum:
        raise ValueError(f"Parameter 'timeout_sec' must be between 10 and {int(maximum)}.")
    return float(raw)


def _optional_int(args: dict[str, Any], key: str, *, minimum: int, maximum: int, default: int | None = None) -> int | None:
    raw = args.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < minimum or raw > maximum:
        raise ValueError(f"Parameter '{key}' must be an integer between {minimum} and {maximum}.")
    return raw


def _extract_progress_token(message: dict[str, Any]) -> Any:
    params = message.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    return meta.get("progressToken") if isinstance(meta, dict) else None


def _get_client_info(client: Any) -> dict[str, Any] | None:
    getter = getattr(client, "get_client_info", None)
    if callable(getter):
        info = getter()
        if isinstance(info, dict):
            return info
    return None


def _visible_tools(client: Any) -> list[dict[str, Any]]:
    headless, _ = resolve_headless_mode(_get_client_info(client))
    if not headless:
        return TOOLS
    return [tool for tool in TOOLS if tool["name"] in HEADLESS_TOOL_NAMES]


def _visible_resources(client: Any) -> list[dict[str, Any]]:
    headless, _ = resolve_headless_mode(_get_client_info(client))
    return [] if headless else RESOURCES


def _call_tool(
    client: CodexAppServerClient, name: str, args: dict[str, Any], *,
    received_at: float | None = None, can_wait: bool = True,
    progress_hook: Callable[[str], None] | None = None,
    cancel_token: CancellationToken | None = None,
    progress_token: Any = None,
) -> dict[str, Any]:
    def wait_budget(requested: float | None) -> tuple[float | None, float | None]:
        if not can_wait:
            return 0.0, None
        if requested is None:
            return None, None
        # MAX_SAFE_WAIT_SEC leaves 30 seconds for handling and returning the response.
        deadline = received_at + min(requested, MAX_SAFE_WAIT_SEC) if received_at is not None else None
        return requested, deadline

    if name in {"codex_list_models", "codex_app_models"}:
        return client.list_models()
    native_bg = False
    if name in {"codex_ask", "codex_run_task"}:
        if "sync_wait_sec" in args:
            requested: float | None = _validate_wait(args["sync_wait_sec"], "sync_wait_sec")
        elif name == "codex_run_task":
            native_bg, _ = should_use_native_background(
                client_info=_get_client_info(client),
                progress_token=progress_token,
            )
            requested = None if native_bg else _resolve_sync_wait(None)
        else:
            requested = _resolve_sync_wait(None)
        sync_wait_sec, deadline = wait_budget(requested)
    if name == "codex_ask":
        return client.ask(
            prompt=_require_str(args, "prompt"),
            model=args.get("model"),
            reasoning_effort=args.get("reasoning_effort"),
            thread_id=args.get("thread_id"),
            session_key=args.get("session_key"),
            cwd=args.get("cwd"),
            timeout_sec=_optional_timeout(args, 3600),
            sync_wait_sec=sync_wait_sec,
            deadline=deadline,
            progress_hook=progress_hook,
            cancel_token=cancel_token,
        )
    if name == "codex_run_task":
        run_kwargs: dict[str, Any] = {
            "prompt": _require_str(args, "prompt"),
            "cwd": _require_str(args, "cwd"),
            "model": args.get("model"),
            "reasoning_effort": args.get("reasoning_effort"),
            "sandbox": args.get("sandbox", "workspace-write"),
            "thread_id": args.get("thread_id"),
            "session_key": args.get("session_key"),
            "timeout_sec": _optional_timeout(args, 3600),
            "sync_wait_sec": sync_wait_sec,
            "deadline": deadline,
            "progress_hook": progress_hook,
            "cancel_token": cancel_token,
        }
        if native_bg and sync_wait_sec is None:
            run_kwargs["native_background"] = True
        return client.run_task(**run_kwargs)
    if name == "codex_start_task":
        return client.start_task(
            prompt=_require_str(args, "prompt"),
            cwd=_require_str(args, "cwd") if "cwd" in args else None,
            model=args.get("model"),
            reasoning_effort=args.get("reasoning_effort"),
            sandbox=args.get("sandbox", "workspace-write"),
            thread_id=args.get("thread_id"),
            session_key=args.get("session_key"),
            timeout_sec=_optional_timeout(args, 7200),
        )
    if name == "codex_task_status":
        wait_sec, deadline = wait_budget(_validate_wait(args.get("wait_sec", 0.0), "wait_sec"))
        assert wait_sec is not None
        return client.task_status(
            job_id=_require_str(args, "job_id"), wait_sec=wait_sec, deadline=deadline,
            progress_hook=progress_hook, cancel_token=cancel_token,
        )
    if name == "codex_cancel_task":
        return client.cancel_task(job_id=_require_str(args, "job_id"))
    if name in {"codex_manage_threads", "codex_app_threads"}:
        kwargs: dict[str, Any] = {
            "action": _require_str(args, "action"),
            "thread_id": args.get("thread_id"),
        }
        if "project" in args:
            kwargs["project"] = args.get("project")
        return client.manage_threads(**kwargs)
    if name in {"codex_open_monitor", "codex_open_status", "codex_get_telemetry"}:
        limit = _optional_int(args, "limit", minimum=1, maximum=200, default=60)
        assert limit is not None
        if name == "codex_get_telemetry":
            since_seq = _optional_int(args, "since_seq", minimum=0, maximum=2**62, default=None)
            wait_ms = _optional_int(args, "wait_ms", minimum=0, maximum=60000, default=0)
            assert wait_ms is not None
            if not can_wait:
                wait_ms = 0
            return client.get_telemetry(
                limit=limit,
                since_seq=since_seq,
                wait_ms=wait_ms,
                cancel_token=cancel_token,
            )
        return client.get_telemetry(limit=limit)
    if name == "codex_clear_telemetry":
        return client.clear_telemetry()
    if name == "codex_app_health":
        return client.run_doctor()
    if name == "codex_app_quota":
        return client.get_rate_limits(force=bool(args.get("force", False)))
    if name == "codex_app_providers":
        return client.manage_providers(
            action=_require_str(args, "action"),
            provider_id=args.get("provider_id"),
            enabled=args.get("enabled"),
            provider=args.get("provider"),
        )
    if name == "codex_app_settings":
        return client.manage_settings(
            action=_require_str(args, "action"),
            values=args.get("values"),
        )
    raise LookupError(f"Unknown tool: {name}")


def handle_message(
    client: CodexAppServerClient, message: dict[str, Any], *,
    received_at: float | None = None, can_wait: bool = True,
    progress_hook: Callable[[str], None] | None = None,
    cancel_token: CancellationToken | None = None,
) -> dict[str, Any]:
    method = message.get("method")
    params = message.get("params") or {}

    if method == "initialize":
        client_info = params.get("clientInfo")
        setter = getattr(client, "set_client_info", None)
        if callable(setter) and isinstance(client_info, dict):
            setter(client_info)
        return {
            "protocolVersion": params.get("protocolVersion", "2025-03-26"),
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": SERVER_INFO,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": _visible_tools(client)}
    if method == "resources/list":
        return {"resources": _visible_resources(client)}
    if method == "resources/read":
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri:
            raise ValueError("Invalid resources/read uri.")
        html = _read_ui_resource(uri)
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": MIME_MCP_APP,
                    "text": html,
                    "_meta": {"ui": {"prefersBorder": False}},
                }
            ]
        }
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            raise ValueError("Invalid tools/call parameters.")
        try:
            data = _call_tool(
                client, name, args, received_at=received_at, can_wait=can_wait,
                progress_hook=progress_hook, cancel_token=cancel_token,
                progress_token=_extract_progress_token(message),
            )
            return {
                "content": [{"type": "text", "text": _format_tool_output(name, data)}],
                "structuredContent": _bound_structured_content(data),
            }
        except (RuntimeError, ValueError, FileNotFoundError) as exc:
            return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}

    raise LookupError(f"Unknown MCP method: {method}")


def _dispatch_request(
    client: CodexAppServerClient, message: dict[str, Any], *,
    received_at: float | None = None, can_wait: bool = True, wait_slot: threading.BoundedSemaphore | None = None,
) -> None:
    req_id = message["id"]
    is_tool_call = message.get("method") == "tools/call"
    cancel_token = _register_inflight(req_id) if is_tool_call else None
    reply: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id}
    token = _extract_progress_token(message)
    progress_lock = threading.Lock()
    stopped = False
    last_sent = float("-inf")
    progress = 0

    def notify(note: str) -> None:
        nonlocal last_sent, progress
        with progress_lock:
            now = time.monotonic()
            if stopped or now - last_sent < PROGRESS_INTERVAL_SEC:
                return
            last_sent = now
            progress += 1
            _write_stdout({
                "jsonrpc": "2.0",
                "method": "notifications/progress",
                "params": {"progressToken": token, "progress": progress, "message": note},
            })

    try:
        hook = notify if is_valid_progress_token(token) else None
        reply["result"] = handle_message(
            client, message, received_at=received_at, can_wait=can_wait,
            progress_hook=hook, cancel_token=cancel_token,
        )
    except LookupError as exc:
        reply["error"] = {"code": -32601, "message": str(exc)}
    except ValueError as exc:
        reply["error"] = {"code": -32602, "message": str(exc)}
    except Exception as exc:
        reply["error"] = {"code": -32603, "message": f"CodexMCP internal error: {exc}"}
    finally:
        with progress_lock:
            stopped = True
        if cancel_token is not None:
            _unregister_inflight(req_id, cancel_token)
        try:
            if cancel_token is None or not cancel_token.is_cancelled:
                _write_stdout(reply)
        finally:
            if wait_slot is not None:
                wait_slot.release()


def main(argv: list[str] | None = None) -> int:
    client = CodexAppServerClient()
    if "--doctor" in (sys.argv[1:] if argv is None else argv):
        report = client.run_doctor()
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1

    wait_slots = threading.BoundedSemaphore(MAX_CONCURRENT_WAITS)
    telemetry_slots = threading.BoundedSemaphore(TELEMETRY_POOL_WORKERS)
    try:
        with (
            ThreadPoolExecutor(max_workers=4, thread_name_prefix="mcp-ctrl") as control_pool,
            ThreadPoolExecutor(max_workers=WAIT_POOL_WORKERS, thread_name_prefix="mcp-wait") as wait_pool,
            ThreadPoolExecutor(max_workers=TELEMETRY_POOL_WORKERS, thread_name_prefix="mcp-telemetry") as telemetry_pool,
        ):
            for raw_line in sys.stdin.buffer:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    _write_stdout(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32700, "message": "Invalid JSON."},
                        }
                    )
                    continue

                if not isinstance(message, dict):
                    continue
                if "id" not in message:
                    if message.get("method") == "notifications/cancelled":
                        params = message.get("params") or {}
                        if isinstance(params, dict) and "requestId" in params:
                            _cancel_inflight(params["requestId"])
                    continue

                if message.get("method") == "tools/call":
                    received_at = time.monotonic()
                    params = message.get("params")
                    name = params.get("name") if isinstance(params, dict) else None
                    args = params.get("arguments") if isinstance(params, dict) else None
                    args = args if isinstance(args, dict) else {}
                    if name == "codex_get_telemetry" and isinstance(args.get("wait_ms"), int) and not isinstance(args.get("wait_ms"), bool) and args.get("wait_ms", 0) > 0:
                        if telemetry_slots.acquire(blocking=False):
                            try:
                                telemetry_pool.submit(
                                    _dispatch_request, client, message, received_at=received_at, wait_slot=telemetry_slots,
                                )
                            except Exception:
                                telemetry_slots.release()
                                raise
                        else:
                            control_pool.submit(_dispatch_request, client, message, received_at=received_at, can_wait=False)
                        continue
                    native_bg = False
                    if name == "codex_run_task" and "sync_wait_sec" not in args:
                        native_bg, _ = should_use_native_background(
                            client_info=_get_client_info(client),
                            progress_token=_extract_progress_token(message),
                        )
                    requested = 0.0
                    if name in ("codex_ask", "codex_run_task"):
                        requested = args.get("sync_wait_sec", DEFAULT_SYNC_WAIT_SEC)
                    elif name == "codex_task_status":
                        requested = args.get("wait_sec", 0.0)
                    can_block = native_bg or (type(requested) in (int, float) and 0 < requested <= MAX_SAFE_WAIT_SEC)
                    if can_block and wait_slots.acquire(blocking=False):
                        try:
                            wait_pool.submit(
                                _dispatch_request, client, message, received_at=received_at, wait_slot=wait_slots,
                            )
                        except Exception:
                            wait_slots.release()
                            raise
                    else:
                        control_pool.submit(_dispatch_request, client, message, received_at=received_at, can_wait=False)
                else:
                    _dispatch_request(client, message)
            _cancel_all_inflight()
            client.telemetry.wake_waiters()
    finally:
        _cancel_all_inflight()
        client.telemetry.wake_waiters()
        client.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
