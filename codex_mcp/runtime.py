"""Host runtime capability detection, headless mode, adaptive native-background, and lock paths."""

from __future__ import annotations

import os
from pathlib import Path
import re
import threading
from typing import Any, Mapping


_CLIENT_TOKEN_RE = re.compile(r"[-_.\s/]+")


HEADLESS_TOOL_NAMES: frozenset[str] = frozenset({
    "codex_list_models",
    "codex_ask",
    "codex_run_task",
    "codex_start_task",
    "codex_task_status",
    "codex_cancel_task",
    "codex_manage_threads",
    "codex_app_health",
})

_VERIFIED_HEADLESS_CLIENTS: frozenset[str] = frozenset({
    "antigravity-cli",
    "orca",
    "codex",
    "codex-cli",
    "claude-code",
})

_VERIFIED_NATIVE_BG_CLIENTS: frozenset[str] = frozenset({
    "antigravity",
    "antigravity-cli",
    "antigravity-desktop",
    "antigravity-ide",
})


def is_valid_progress_token(token: Any) -> bool:
    """Return True when `token` is a valid MCP progressToken (int including 0, or non-empty str)."""
    if isinstance(token, bool):
        return False
    if isinstance(token, int):
        return True
    if isinstance(token, str):
        return bool(token)
    return False


def _client_name(client_info: Mapping[str, Any] | None) -> str:
    if not isinstance(client_info, Mapping):
        return ""
    raw = client_info.get("name")
    return raw.strip().lower() if isinstance(raw, str) else ""


def _orca_host_hints(env: Mapping[str, str]) -> list[str]:
    hints: list[str] = []
    if env.get("ORCA_STRUCTURED_SESSION", "").strip() == "1":
        hints.append("ORCA_STRUCTURED_SESSION=1")
    provider = env.get("ORCA_SHARED_TOOL_PROCESS_PROVIDER", "").strip()
    if provider:
        hints.append(f"ORCA_SHARED_TOOL_PROCESS_PROVIDER={provider}")
    if env.get("ORCA_CLI_COMMAND", "").strip():
        hints.append("ORCA_CLI_COMMAND")
    if env.get("ORCA_AGENT_SESSION_ID", "").strip():
        hints.append("ORCA_AGENT_SESSION_ID")
    return hints


def resolve_headless_mode(
    client_info: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[bool, str]:
    """Determine whether MCP tool/resource listing should use headless compact mode.

    Explicit `CODEX_MCP_HEADLESS` (`1/true/yes/on` or `0/false/no/off`) always wins.
    In `auto` (default) mode, headless is enabled only when a verified CLI/headless
    host identity is present in `initialize.params.clientInfo` (optionally corroborated
    by Orca structured session hints), keeping Desktop and uninitialized callers compatible.
    """
    source = os.environ if env is None else env
    raw = source.get("CODEX_MCP_HEADLESS", "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True, "env:CODEX_MCP_HEADLESS=1"
    if raw in {"0", "false", "no", "off"}:
        return False, "env:CODEX_MCP_HEADLESS=0"

    name = _client_name(client_info)
    if not name:
        return False, "auto:default_desktop_compatible"

    tokens = set(_CLIENT_TOKEN_RE.split(name))
    if name in _VERIFIED_HEADLESS_CLIENTS or ("cli" in tokens and "desktop" not in tokens and "ide" not in tokens):
        return True, f"auto:client_info={name}"

    if (
        name.startswith("antigravity")
        and "desktop" not in tokens
        and "ide" not in tokens
        and source.get("ORCA_STRUCTURED_SESSION", "").strip() == "1"
        and (
            source.get("ORCA_SHARED_TOOL_PROCESS_PROVIDER", "").strip().lower() == "antigravity"
            or bool(source.get("ORCA_CLI_COMMAND", "").strip())
            or bool(source.get("ORCA_AGENT_SESSION_ID", "").strip())
        )
    ):
        return True, f"auto:orca_structured_host({name})"

    return False, f"auto:desktop_client({name})"


def resolve_native_background_mode(env: Mapping[str, str] | None = None) -> tuple[str, str]:
    """Parse CODEX_MCP_NATIVE_BACKGROUND into ('on' | 'off' | 'auto', reason)."""
    source = os.environ if env is None else env
    raw = source.get("CODEX_MCP_NATIVE_BACKGROUND", "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return "on", "env:CODEX_MCP_NATIVE_BACKGROUND=1"
    if raw == "auto":
        return "auto", "env:CODEX_MCP_NATIVE_BACKGROUND=auto"
    if raw in {"0", "false", "no", "off"}:
        return "off", "env:CODEX_MCP_NATIVE_BACKGROUND=0"
    return "off", "default:soft_handoff"


def _verified_native_bg_host(
    client_info: Mapping[str, Any] | None,
    env: Mapping[str, str],
) -> str | None:
    name = _client_name(client_info)
    if name in _VERIFIED_NATIVE_BG_CLIENTS or name.startswith("antigravity"):
        return f"client_info={name}"
    if (
        env.get("ORCA_STRUCTURED_SESSION", "").strip() == "1"
        and env.get("ORCA_SHARED_TOOL_PROCESS_PROVIDER", "").strip().lower() == "antigravity"
    ):
        return "orca_provider=antigravity"
    return None


def should_use_native_background(
    *,
    client_info: Mapping[str, Any] | None = None,
    progress_token: Any = None,
    env: Mapping[str, str] | None = None,
) -> tuple[bool, str]:
    """Decide whether `codex_run_task` should skip the 120s soft-handoff clamp.

    - `CODEX_MCP_NATIVE_BACKGROUND=1`: always enabled (forced on).
    - `CODEX_MCP_NATIVE_BACKGROUND=0` / unset: disabled (120s soft handoff).
    - `CODEX_MCP_NATIVE_BACKGROUND=auto`: enabled ONLY when BOTH a verified native-background
      host signal AND a valid MCP `progressToken` (including integer 0) are present.
    """
    source = os.environ if env is None else env
    mode, reason = resolve_native_background_mode(source)
    if mode == "on":
        return True, reason
    if mode == "off":
        return False, reason

    host_cue = _verified_native_bg_host(client_info, source)
    has_token = is_valid_progress_token(progress_token)
    if host_cue and has_token:
        return True, f"auto:verified_host+progress_token({host_cue})"
    if not host_cue and not has_token:
        return False, "auto:fallback_soft_handoff(unverified_host,no_progress_token)"
    if not host_cue:
        return False, "auto:fallback_soft_handoff(unverified_host)"
    return False, "auto:fallback_soft_handoff(no_progress_token)"


def resolve_lock_dir(
    state_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve the shared directory for cross-process lock files."""
    source = os.environ if env is None else env
    raw = source.get("CODEX_MCP_LOCK_DIR", "").strip()
    if raw:
        return Path(raw)
    base = state_dir or (Path.home() / ".gemini" / "config")
    return base / "locks"


def probe_lock_dir(lock_dir: Path) -> dict[str, Any]:
    """Check whether the cross-process lock directory exists and is writable."""
    result: dict[str, Any] = {
        "path": str(lock_dir),
        "exists": False,
        "writable": False,
        "error": None,
    }
    probe_file = lock_dir / f".probe-{os.getpid()}-{threading.get_ident()}.tmp"
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
        result["exists"] = lock_dir.is_dir()
        probe_file.write_bytes(b"ok")
        probe_file.unlink(missing_ok=True)
        result["writable"] = True
    except OSError as exc:
        result["error"] = str(exc)
        try:
            probe_file.unlink(missing_ok=True)
        except OSError:
            pass
    return result


def build_host_runtime_report(
    *,
    client_info: Mapping[str, Any] | None = None,
    state_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Assemble structured runtime diagnostics for `run_doctor()` / `codex_app_health`."""
    source = os.environ if env is None else env
    headless, headless_reason = resolve_headless_mode(client_info, source)
    native_bg_mode, native_bg_reason = resolve_native_background_mode(source)
    lock_dir = resolve_lock_dir(state_dir, source)
    return {
        "client_info": dict(client_info) if isinstance(client_info, Mapping) else None,
        "orca_hints": _orca_host_hints(source),
        "headless": headless,
        "headless_reason": headless_reason,
        "native_background_mode": native_bg_mode,
        "native_background_reason": native_bg_reason,
        "lock_dir": probe_lock_dir(lock_dir),
    }
