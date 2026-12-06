"""Third-party and relay OpenAI-compatible API provider store and SSE client."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import json
import os
from pathlib import Path
import re
import ssl
import threading
import time
from typing import Any
import urllib.error
import urllib.request
import uuid

from codex_mcp.__version__ import __version__
from codex_mcp.agent_tools import build_agent_system_prompt, execute_workspace_tool, get_tool_schemas


_PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_RESERVED_PROVIDER_IDS = frozenset({"codex", "openai", "official"})

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "id": "deepseek",
        "name": "DeepSeek 官方",
        "kind": "deepseek",
        "base_url": "https://api.deepseek.com",
        "models": ["deepseek-reasoner", "deepseek-chat"],
    },
    "openrouter": {
        "id": "openrouter",
        "name": "OpenRouter",
        "kind": "relay",
        "base_url": "https://openrouter.ai/api/v1",
        "models": ["deepseek/deepseek-r1", "anthropic/claude-sonnet-4"],
    },
    "custom": {
        "id": "relay",
        "name": "自定义中转站",
        "kind": "relay",
        "base_url": "https://your-relay-domain.com/v1",
        "models": ["gpt-5.4", "claude-sonnet-4"],
    },
}


def mask_api_key(raw: str | None) -> str:
    """Return a masked or env-reference representation; never return a full secret key."""
    val = (raw or "").strip()
    if not val:
        return ""
    if val.startswith("env:"):
        return val
    if len(val) <= 8:
        return "****"
    return f"{val[:4]}****{val[-4:]}"


def resolve_api_key(raw: str | None) -> str:
    """Resolve either a literal API key or an `env:VAR_NAME` reference."""
    val = (raw or "").strip()
    if not val:
        raise ValueError("API key is not configured.")
    if val.startswith("env:"):
        var_name = val[4:].strip()
        if not var_name:
            raise ValueError("Environment variable name after 'env:' cannot be empty.")
        secret = os.environ.get(var_name, "").strip()
        if not secret:
            raise ValueError(f"Environment variable '{var_name}' is not set or empty.")
        return secret
    return val


def _build_ssl_context(*, insecure_skip_verify: bool = False) -> ssl.SSLContext:
    """Create an SSL context compatible with enterprise CAs missing X.509 AKI under Python 3.13+."""
    if insecure_skip_verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    ctx = ssl.create_default_context()
    strict_flag = getattr(ssl, "VERIFY_X509_STRICT", 0)
    if strict_flag:
        ctx.verify_flags &= ~strict_flag
    return ctx


def _sanitize_error_text(text: str, secret: str | None = None) -> str:
    cleaned = str(text or "")
    if secret and len(secret) >= 6:
        cleaned = cleaned.replace(secret, mask_api_key(secret))
    return cleaned


def _infer_kind(provider_id: str, base_url: str, explicit_kind: str | None = None) -> str:
    if explicit_kind in {"deepseek", "relay"}:
        return explicit_kind
    if "deepseek" in provider_id.lower() or "deepseek.com" in base_url.lower():
        return "deepseek"
    return "relay"


def _normalize_models(raw_models: Any) -> list[str]:
    if isinstance(raw_models, str):
        items = re.split(r"[\r\n,]+", raw_models)
    elif isinstance(raw_models, list):
        items = raw_models
    else:
        raise ValueError("Parameter 'models' must be a non-empty list of model names.")
    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            continue
        name = item.strip()
        if name and name not in seen:
            seen.add(name)
            deduped.append(name)
    if not deduped:
        raise ValueError("At least one valid model name is required.")
    return deduped


def _normalize_headers(raw_headers: Any) -> dict[str, str]:
    if raw_headers is None or raw_headers == "":
        return {}
    if isinstance(raw_headers, str):
        try:
            raw_headers = json.loads(raw_headers)
        except ValueError as exc:
            raise ValueError(f"Custom headers must be valid JSON: {exc}") from exc
    if not isinstance(raw_headers, dict):
        raise ValueError("Custom headers must be a JSON object mapping header names to strings.")
    normalized: dict[str, str] = {}
    for k, v in raw_headers.items():
        if not isinstance(k, str) or not k.strip():
            raise ValueError("Custom header names must be non-empty strings.")
        if v is None or not isinstance(v, (str, int, float)):
            raise ValueError(f"Custom header '{k}' must have a string or scalar value.")
        normalized[k.strip()] = str(v)
    return normalized


def _normalize_base_url(raw_url: Any) -> str:
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ValueError("Base URL must be a non-empty http:// or https:// URL.")
    url = raw_url.strip().rstrip("/")
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError("Base URL must start with http:// or https://.")
    return url


def _is_reasoning_model(model_id: str) -> bool:
    low = model_id.lower()
    return "reasoner" in low or low.endswith("-r1") or "/deepseek-r1" in low or "thinking" in low


def _normalize_provider_usage(raw_usage: dict[str, Any] | None) -> dict[str, int] | None:
    if not isinstance(raw_usage, dict):
        return None
    prompt_tokens = int(raw_usage.get("prompt_tokens") or raw_usage.get("input_tokens") or 0)
    completion_tokens = int(raw_usage.get("completion_tokens") or raw_usage.get("output_tokens") or 0)
    prompt_details = raw_usage.get("prompt_tokens_details") if isinstance(raw_usage.get("prompt_tokens_details"), dict) else {}
    completion_details = (
        raw_usage.get("completion_tokens_details")
        if isinstance(raw_usage.get("completion_tokens_details"), dict)
        else {}
    )
    cached_tokens = int(
        raw_usage.get("prompt_cache_hit_tokens")
        or prompt_details.get("cached_tokens")
        or raw_usage.get("cached_input_tokens")
        or 0
    )
    reasoning_tokens = int(
        completion_details.get("reasoning_tokens")
        or raw_usage.get("reasoning_tokens")
        or raw_usage.get("reasoning_output_tokens")
        or 0
    )
    total_tokens = int(raw_usage.get("total_tokens") or (prompt_tokens + completion_tokens))
    return {
        "input_tokens": prompt_tokens,
        "cached_input_tokens": cached_tokens,
        "output_tokens": completion_tokens,
        "reasoning_output_tokens": reasoning_tokens,
        "total_tokens": total_tokens,
    }


def _merge_usage(acc: dict[str, int] | None, raw: dict[str, Any] | None) -> dict[str, int] | None:
    norm = _normalize_provider_usage(raw)
    if norm is None:
        return acc
    if acc is None:
        return dict(norm)
    for k, v in norm.items():
        acc[k] = acc.get(k, 0) + v
    return acc


_VALID_TOOL_MODES = ("auto", "write_no_cmd", "read_only", "disabled")


def _normalize_tool_mode(val: Any) -> str:
    mode = str(val or "auto").strip().lower()
    if mode not in _VALID_TOOL_MODES:
        raise ValueError(f"tool_mode must be one of {', '.join(_VALID_TOOL_MODES)}.")
    return mode


def _normalize_max_tool_rounds(val: Any) -> int:
    if val is None or val == "":
        return 24
    try:
        num = int(val)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_tool_rounds must be an integer between 1 and 60.") from exc
    return max(1, min(num, 60))


def _compact_tool_history(
    messages: list[dict[str, Any]],
    *,
    keep_recent_tool_msgs: int = 6,
    max_old_chars: int = 800,
) -> list[dict[str, Any]]:
    """Fold oversized older tool-result messages into head/tail previews to prevent context bloat."""
    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_indices) <= keep_recent_tool_msgs:
        return messages
    cutoff = tool_indices[-keep_recent_tool_msgs]
    compacted: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        if idx < cutoff and msg.get("role") == "tool":
            content = str(msg.get("content") or "")
            if len(content) > max_old_chars:
                head = content[:360]
                tail = content[-200:]
                omitted = len(content) - 560
                cloned = dict(msg)
                cloned["content"] = f"{head}\n...[compacted {omitted} chars of earlier tool output]...\n{tail}"
                compacted.append(cloned)
                continue
        compacted.append(msg)
    return compacted


class ProviderStore:
    """Thread-safe local JSON store for third-party / relay OpenAI-compatible providers."""

    def __init__(self, path: Path | None = None) -> None:
        env_path = os.environ.get("CODEX_PROVIDERS_FILE", "").strip()
        self.path = path or (
            Path(env_path) if env_path else (Path.home() / ".gemini" / "config" / "codex-mcp-providers.json")
        )
        self._lock = threading.Lock()
        self._providers: list[dict[str, Any]] = []
        self._load_locked()

    def _load_locked(self) -> None:
        if not self.path.is_file():
            self._providers = []
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._providers = []
            return
        items = raw.get("providers") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            self._providers = []
            return
        loaded: list[dict[str, Any]] = []
        for entry in items:
            if isinstance(entry, dict) and entry.get("id"):
                loaded.append(dict(entry))
        self._providers = loaded

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        payload = {"version": 1, "providers": self._providers}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _to_public(entry: dict[str, Any]) -> dict[str, Any]:
        raw_key = str(entry.get("api_key") or "")
        key_mode = "env" if raw_key.startswith("env:") else "raw"
        return {
            "id": entry["id"],
            "name": entry.get("name") or entry["id"],
            "kind": _infer_kind(entry["id"], entry.get("base_url") or "", entry.get("kind")),
            "enabled": bool(entry.get("enabled", True)),
            "base_url": entry.get("base_url") or "",
            "key_mode": key_mode,
            "api_key_masked": mask_api_key(raw_key),
            "has_api_key": bool(raw_key.strip()),
            "models": list(entry.get("models") or []),
            "headers": dict(entry.get("headers") or {}),
            "insecure_skip_verify": bool(entry.get("insecure_skip_verify", False)),
            "tool_mode": str(entry.get("tool_mode") or "auto"),
            "max_tool_rounds": _normalize_max_tool_rounds(entry.get("max_tool_rounds")),
            "last_latency_ms": entry.get("last_latency_ms"),
            "last_check": entry.get("last_check"),
            "updated_at": entry.get("updated_at"),
        }

    def list_public(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._to_public(item) for item in self._providers]

    def list_raw(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._providers]

    def get_raw(self, provider_id: str) -> dict[str, Any] | None:
        pid = (provider_id or "").strip().lower()
        with self._lock:
            for item in self._providers:
                if item.get("id") == pid:
                    return dict(item)
        return None

    def upsert(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Provider payload must be an object.")
        raw_id = payload.get("id")
        if not isinstance(raw_id, str) or not _PROVIDER_ID_RE.match(raw_id.strip()):
            raise ValueError(
                "Provider id must be 1-32 lowercase chars starting with a-z or 0-9 (only a-z, 0-9, '-', '_')."
            )
        pid = raw_id.strip()
        if pid in _RESERVED_PROVIDER_IDS:
            raise ValueError(f"Provider id '{pid}' is reserved.")

        name = str(payload.get("name") or pid).strip()
        if not name:
            raise ValueError("Provider display name cannot be empty.")
        base_url = _normalize_base_url(payload.get("base_url"))
        models = _normalize_models(payload.get("models"))
        headers = _normalize_headers(payload.get("headers"))
        kind = _infer_kind(pid, base_url, payload.get("kind"))
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")

        with self._lock:
            existing_idx = next((i for i, p in enumerate(self._providers) if p.get("id") == pid), -1)
            existing = self._providers[existing_idx] if existing_idx >= 0 else None

            incoming_key = payload.get("api_key")
            api_key = str(incoming_key).strip() if isinstance(incoming_key, str) else ""
            if existing is not None:
                prev_key = str(existing.get("api_key") or "")
                if not api_key or api_key == mask_api_key(prev_key):
                    api_key = prev_key
            if not api_key:
                raise ValueError("API key is required (literal key or env:VAR_NAME).")

            enabled = bool(payload.get("enabled", existing.get("enabled", True) if existing else True))
            insecure_skip_verify = bool(
                payload.get("insecure_skip_verify", existing.get("insecure_skip_verify", False) if existing else False)
            )
            tool_mode = _normalize_tool_mode(
                payload.get("tool_mode", existing.get("tool_mode", "auto") if existing else "auto")
            )
            max_tool_rounds = _normalize_max_tool_rounds(
                payload.get("max_tool_rounds", existing.get("max_tool_rounds", 24) if existing else 24)
            )
            record = {
                "id": pid,
                "name": name,
                "kind": kind,
                "enabled": enabled,
                "base_url": base_url,
                "api_key": api_key,
                "models": models,
                "headers": headers,
                "insecure_skip_verify": insecure_skip_verify,
                "tool_mode": tool_mode,
                "max_tool_rounds": max_tool_rounds,
                "last_latency_ms": payload.get("last_latency_ms", existing.get("last_latency_ms") if existing else None),
                "last_check": payload.get("last_check", existing.get("last_check") if existing else None),
                "updated_at": now_iso,
            }
            if existing_idx >= 0:
                self._providers[existing_idx] = record
            else:
                self._providers.append(record)
            self._save_locked()
            return self._to_public(record)

    def delete(self, provider_id: str) -> bool:
        pid = (provider_id or "").strip()
        with self._lock:
            before = len(self._providers)
            self._providers = [p for p in self._providers if p.get("id") != pid]
            removed = len(self._providers) != before
            if removed:
                self._save_locked()
            return removed

    def toggle(self, provider_id: str, enabled: bool) -> dict[str, Any]:
        pid = (provider_id or "").strip()
        with self._lock:
            for item in self._providers:
                if item.get("id") == pid:
                    item["enabled"] = bool(enabled)
                    item["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
                    self._save_locked()
                    return self._to_public(item)
        raise ValueError(f"Unknown provider: {provider_id}")

    def update_probe_status(self, provider_id: str, latency_ms: int | None, last_check: str) -> None:
        pid = (provider_id or "").strip()
        with self._lock:
            for item in self._providers:
                if item.get("id") == pid:
                    item["last_latency_ms"] = latency_ms
                    item["last_check"] = last_check
                    self._save_locked()
                    return


class ProviderManager:
    """Routes namespaced model calls to configured OpenAI-compatible HTTP providers."""

    def __init__(self, store: ProviderStore | None = None, telemetry: Any = None) -> None:
        self.store = store or ProviderStore()
        self.telemetry = telemetry
        self._lock = threading.Lock()
        self._threads: dict[str, dict[str, Any]] = {}

    def list_public_state(self) -> dict[str, Any]:
        return {
            "config_path": str(self.store.path),
            "presets": PROVIDER_PRESETS,
            "providers": self.store.list_public(),
        }

    def list_enabled_models(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for p in self.store.list_public():
            if not p.get("enabled"):
                continue
            pid = p["id"]
            for m in p.get("models") or []:
                is_reasoning = _is_reasoning_model(m)
                result.append(
                    {
                        "id": f"{pid}/{m}",
                        "raw_id": m,
                        "display_name": m,
                        "description": f"{p['name']} ({p['base_url']})",
                        "provider": pid,
                        "provider_name": p["name"],
                        "provider_kind": p["kind"],
                        "default_reasoning_effort": "reasoning" if is_reasoning else "standard",
                        "supported_reasoning_efforts": [],
                        "is_cli_default": False,
                        "is_configured_default": False,
                    }
                )
        return result

    def resolve_route(self, model: str | None, thread_id: str | None) -> tuple[dict[str, Any], str] | None:
        if isinstance(model, str) and "/" in model:
            prefix, model_id = model.split("/", 1)
            prefix = prefix.strip().lower()
            model_id = model_id.strip()
            provider = self.store.get_raw(prefix)
            if provider is not None:
                if not provider.get("enabled", True):
                    raise ValueError(f"Provider '{prefix}' is currently disabled in Codex Monitor.")
                if not model_id:
                    models = provider.get("models") or []
                    if not models:
                        raise ValueError(f"Provider '{prefix}' has no configured models.")
                    model_id = models[0]
                return provider, model_id

        if isinstance(thread_id, str) and thread_id.startswith("ext-"):
            with self._lock:
                thread = self._threads.get(thread_id)
            if thread is None:
                raise RuntimeError(f"External provider thread '{thread_id}' is not active or has been closed.")
            pid = thread["provider"]
            provider = self.store.get_raw(pid)
            if provider is None:
                raise RuntimeError(f"Provider '{pid}' for thread '{thread_id}' no longer exists.")
            if not provider.get("enabled", True):
                raise ValueError(f"Provider '{pid}' is currently disabled in Codex Monitor.")
            return provider, thread["raw_model"]

        return None

    def list_threads(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "thread_id": t["thread_id"],
                    "provider": t["provider"],
                    "provider_name": t["provider_name"],
                    "provider_kind": t["provider_kind"],
                    "model": t["model"],
                    "reasoning_effort": t["reasoning_effort"],
                    "cwd": t["cwd"],
                    "project": t.get("project") or "",
                    "session_key": t.get("session_key"),
                    "ephemeral": True,
                    "turn_count": t["turn_count"],
                }
                for t in self._threads.values()
            ]

    def has_thread(self, thread_id: str) -> bool:
        with self._lock:
            return thread_id in self._threads

    def close_thread(self, thread_id: str) -> bool:
        with self._lock:
            return self._threads.pop(thread_id, None) is not None

    def close_project_threads(self, project: str) -> list[str]:
        target = (project or "").strip()
        if not target:
            return []
        with self._lock:
            matched = [tid for tid, meta in self._threads.items() if (meta.get("project") or "") == target]
            for tid in matched:
                self._threads.pop(tid, None)
            return matched

    def _build_headers(self, api_key: str, extra: dict[str, str] | None = None, *, json_body: bool = False) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": f"antigravity-codex-mcp/{__version__}",
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        for k, v in (extra or {}).items():
            headers[k] = v
        return headers

    def _resolve_probe_target(
        self,
        *,
        provider_id: str | None = None,
        draft: dict[str, Any] | None = None,
        require_models: bool = True,
    ) -> tuple[dict[str, Any], str | None]:
        if draft and isinstance(draft, dict):
            draft_id = str(draft.get("id") or "").strip()
            existing = self.store.get_raw(draft_id) if draft_id else None
            saved_id = existing["id"] if existing is not None else None
            raw_key = str(draft.get("api_key") or "").strip()
            if existing is not None and (not raw_key or raw_key == mask_api_key(existing.get("api_key"))):
                raw_key = str(existing.get("api_key") or "")
            raw_models = draft.get("models")
            models: list[str] = []
            if raw_models or require_models:
                models = _normalize_models(
                    raw_models or (existing.get("models") if existing else ["deepseek-chat"])
                )
            return {
                "id": draft_id or "draft",
                "name": str(draft.get("name") or draft_id or "Provider").strip(),
                "base_url": _normalize_base_url(draft.get("base_url")),
                "api_key": raw_key,
                "headers": _normalize_headers(draft.get("headers")),
                "insecure_skip_verify": bool(
                    draft.get("insecure_skip_verify", existing.get("insecure_skip_verify", False) if existing else False)
                ),
                "tool_mode": _normalize_tool_mode(
                    draft.get("tool_mode", existing.get("tool_mode", "auto") if existing else "auto")
                ),
                "max_tool_rounds": _normalize_max_tool_rounds(
                    draft.get("max_tool_rounds", existing.get("max_tool_rounds", 24) if existing else 24)
                ),
                "models": models,
            }, saved_id
        if provider_id:
            existing = self.store.get_raw(provider_id)
            if existing is None:
                raise ValueError(f"Unknown provider: {provider_id}")
            return existing, existing["id"]
        raise ValueError("Either 'provider_id' or 'provider' draft is required.")

    @staticmethod
    def _extract_remote_model_ids(parsed: Any) -> list[str]:
        candidates: list[Any] = []
        if isinstance(parsed, dict):
            if isinstance(parsed.get("data"), list):
                candidates = parsed["data"]
            elif isinstance(parsed.get("models"), list):
                candidates = parsed["models"]
        elif isinstance(parsed, list):
            candidates = parsed
        seen: set[str] = set()
        models: list[str] = []
        for entry in candidates:
            mid = ""
            if isinstance(entry, str):
                mid = entry.strip()
            elif isinstance(entry, dict):
                raw_mid = entry.get("id") or entry.get("model") or entry.get("name")
                if isinstance(raw_mid, str):
                    mid = raw_mid.strip()
            if mid and mid not in seen:
                seen.add(mid)
                models.append(mid)
        return sorted(models)

    def fetch_remote_models(
        self, *, provider_id: str | None = None, draft: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        target, saved_id = self._resolve_probe_target(provider_id=provider_id, draft=draft, require_models=False)
        secret = ""
        started = time.monotonic()
        try:
            secret = resolve_api_key(target.get("api_key"))
            base_url = target["base_url"]
            headers = self._build_headers(secret, target.get("headers"))
            ssl_ctx = _build_ssl_context(insecure_skip_verify=bool(target.get("insecure_skip_verify", False)))
            req = urllib.request.Request(f"{base_url}/models", headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=15.0, context=ssl_ctx) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                latency_ms = max(1, int((time.monotonic() - started) * 1000))
                parsed = json.loads(body) if body.strip() else {}
                models = self._extract_remote_model_ids(parsed)
                return {
                    "ok": True,
                    "provider_id": saved_id or target["id"],
                    "latency_ms": latency_ms,
                    "status_code": getattr(resp, "status", 200),
                    "count": len(models),
                    "models": models,
                    "message": f"Fetched {len(models)} models ({latency_ms}ms)",
                }
        except urllib.error.HTTPError as exc:
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            err_body = exc.read().decode("utf-8", errors="replace")
            msg = _sanitize_error_text(f"HTTP {exc.code}: {err_body[:240]}", secret)
            return {
                "ok": False,
                "provider_id": saved_id or target["id"],
                "latency_ms": latency_ms,
                "status_code": exc.code,
                "count": 0,
                "models": [],
                "message": msg,
            }
        except Exception as exc:
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            msg = _sanitize_error_text(str(exc), secret)
            return {
                "ok": False,
                "provider_id": saved_id or target["id"],
                "latency_ms": latency_ms,
                "count": 0,
                "models": [],
                "message": msg,
            }

    def test_connection(self, *, provider_id: str | None = None, draft: dict[str, Any] | None = None) -> dict[str, Any]:
        target, saved_id = self._resolve_probe_target(provider_id=provider_id, draft=draft, require_models=True)

        secret = ""
        started = time.monotonic()
        try:
            secret = resolve_api_key(target.get("api_key"))
            base_url = target["base_url"]
            headers = self._build_headers(secret, target.get("headers"))
            ssl_ctx = _build_ssl_context(insecure_skip_verify=bool(target.get("insecure_skip_verify", False)))

            # Probe /models first; fall back to minimal /chat/completions if /models returns 404/405.
            req = urllib.request.Request(f"{base_url}/models", headers=headers, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=12.0, context=ssl_ctx) as resp:
                    body = resp.read().decode("utf-8", errors="replace")
                    latency_ms = max(1, int((time.monotonic() - started) * 1000))
                    parsed = json.loads(body) if body.strip() else {}
                    count = len(parsed.get("data") or []) if isinstance(parsed, dict) else None
                    msg = f"Connected ({latency_ms}ms)"
                    if saved_id:
                        self.store.update_probe_status(saved_id, latency_ms, "OK")
                    return {
                        "ok": True,
                        "provider_id": saved_id or target["id"],
                        "latency_ms": latency_ms,
                        "status_code": getattr(resp, "status", 200),
                        "model_count": count,
                        "message": msg,
                    }
            except urllib.error.HTTPError as exc:
                if exc.code not in {404, 405}:
                    err_body = exc.read().decode("utf-8", errors="replace")
                    raise RuntimeError(f"HTTP {exc.code}: {err_body[:240]}") from exc

            probe_model = (target.get("models") or ["gpt-3.5-turbo"])[0]
            payload = json.dumps(
                {
                    "model": probe_model,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 1,
                    "stream": False,
                },
                ensure_ascii=False,
            ).encode("utf-8")
            req2 = urllib.request.Request(
                f"{base_url}/chat/completions",
                data=payload,
                headers=self._build_headers(secret, target.get("headers"), json_body=True),
                method="POST",
            )
            with urllib.request.urlopen(req2, timeout=15.0, context=ssl_ctx) as resp2:
                _ = resp2.read()
                latency_ms = max(1, int((time.monotonic() - started) * 1000))
                if saved_id:
                    self.store.update_probe_status(saved_id, latency_ms, "OK")
                return {
                    "ok": True,
                    "provider_id": saved_id or target["id"],
                    "latency_ms": latency_ms,
                    "status_code": getattr(resp2, "status", 200),
                    "message": f"Connected ({latency_ms}ms)",
                }
        except urllib.error.HTTPError as exc:
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            err_body = exc.read().decode("utf-8", errors="replace")
            msg = _sanitize_error_text(f"HTTP {exc.code}: {err_body[:240]}", secret)
            if saved_id:
                self.store.update_probe_status(saved_id, latency_ms, f"HTTP {exc.code}")
            return {"ok": False, "provider_id": saved_id or target["id"], "latency_ms": latency_ms, "status_code": exc.code, "message": msg}
        except Exception as exc:
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            msg = _sanitize_error_text(str(exc), secret)
            if saved_id:
                self.store.update_probe_status(saved_id, latency_ms, "Error")
            return {"ok": False, "provider_id": saved_id or target["id"], "latency_ms": latency_ms, "message": msg}

    def manage(self, action: str, *, provider_id: str | None = None, enabled: bool | None = None, provider: dict[str, Any] | None = None) -> dict[str, Any]:
        if action == "list":
            return {"action": "list", **self.list_public_state()}
        if action == "save":
            saved = self.store.upsert(provider or {})
            return {"action": "save", "provider": saved, **self.list_public_state()}
        if action == "delete":
            if not provider_id:
                raise ValueError("Parameter 'provider_id' is required for action='delete'.")
            deleted = self.store.delete(provider_id)
            return {"action": "delete", "provider_id": provider_id, "deleted": deleted, **self.list_public_state()}
        if action == "toggle":
            if not provider_id or enabled is None:
                raise ValueError("Parameters 'provider_id' and 'enabled' are required for action='toggle'.")
            toggled = self.store.toggle(provider_id, bool(enabled))
            return {"action": "toggle", "provider": toggled, **self.list_public_state()}
        if action == "test":
            res = self.test_connection(provider_id=provider_id, draft=provider)
            return {"action": "test", **res}
        if action == "fetch_models":
            res = self.fetch_remote_models(provider_id=provider_id, draft=provider)
            return {"action": "fetch_models", **res}
        raise ValueError("action must be one of: 'list', 'save', 'delete', 'toggle', 'test', 'fetch_models'.")

    def get_deepseek_balance(self) -> dict[str, Any]:
        """Query DeepSeek official `GET /user/balance` for the first enabled DeepSeek provider."""
        target: dict[str, Any] | None = None
        for entry in self.store.list_raw():
            if not entry.get("enabled", True):
                continue
            pid = str(entry.get("id") or "")
            base = str(entry.get("base_url") or "")
            if _infer_kind(pid, base, entry.get("kind")) == "deepseek":
                target = entry
                break
        if target is None:
            return {"available": False, "configured": False, "reason": "No enabled DeepSeek provider configured."}

        secret = ""
        try:
            secret = resolve_api_key(target.get("api_key"))
            base_url = _normalize_base_url(target.get("base_url"))
            headers = self._build_headers(secret, target.get("headers"))
            ssl_ctx = _build_ssl_context(insecure_skip_verify=bool(target.get("insecure_skip_verify", False)))
            req = urllib.request.Request(f"{base_url}/user/balance", headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=12.0, context=ssl_ctx) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(body) if body.strip() else {}
                balances = parsed.get("balance_infos") if isinstance(parsed, dict) else []
                return {
                    "available": True,
                    "configured": True,
                    "provider_id": target["id"],
                    "provider_name": target.get("name") or target["id"],
                    "is_available": bool(parsed.get("is_available", True)) if isinstance(parsed, dict) else True,
                    "balances": list(balances) if isinstance(balances, list) else [],
                    "fetched_at": int(time.time()),
                }
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            msg = _sanitize_error_text(f"HTTP {exc.code}: {err_body[:240]}", secret)
            return {
                "available": False,
                "configured": True,
                "provider_id": target["id"],
                "provider_name": target.get("name") or target["id"],
                "reason": msg,
            }
        except Exception as exc:
            msg = _sanitize_error_text(str(exc), secret)
            return {
                "available": False,
                "configured": True,
                "provider_id": target["id"],
                "provider_name": target.get("name") or target["id"],
                "reason": msg,
            }

    def execute_ask(
        self,
        *,
        provider: dict[str, Any],
        model_id: str,
        prompt: str,
        thread_id: str | None = None,
        cwd: str = "",
        project: str = "",
        session_key: str | None = None,
        sandbox: str = "read-only",
        enable_tools: bool = False,
        allow_run_command: bool = True,
        timeout_sec: float = 600.0,
        progress_cb: Callable[[str, str | None, str | None, str | None, str, str | None], None] | None = None,
        milestone_cb: Callable[[str, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        pid = provider["id"]
        pname = provider.get("name") or pid
        pkind = _infer_kind(pid, provider.get("base_url") or "", provider.get("kind"))
        namespaced_model = f"{pid}/{model_id}"
        effort_label = "reasoning" if _is_reasoning_model(model_id) else "standard"
        tool_mode = str(provider.get("tool_mode") or "auto").strip().lower()
        if tool_mode not in _VALID_TOOL_MODES:
            tool_mode = "auto"

        if sandbox == "workspace-write":
            if tool_mode == "disabled":
                raise RuntimeError(
                    f"{pname} has tool_mode='disabled' (plain text only); enable tools or switch to 'auto' for workspace-write tasks."
                )
            if tool_mode == "read_only":
                raise RuntimeError(
                    f"{pname} has tool_mode='read_only'; switch provider tool_mode to 'auto' or 'write_no_cmd' for workspace-write tasks."
                )

        prior_messages: list[dict[str, str]] = []
        if thread_id:
            with self._lock:
                existing = self._threads.get(thread_id)
                if existing is None:
                    raise RuntimeError(f"External provider thread '{thread_id}' is not active or has been closed.")
                prior_messages = [dict(m) for m in existing.get("messages") or []]
            tid = thread_id
        else:
            tid = f"ext-{pid}-{uuid.uuid4().hex[:10]}"

        base_messages: list[dict[str, Any]] = [*prior_messages, {"role": "user", "content": prompt}]
        effective_sandbox = "read-only" if tool_mode == "read_only" else sandbox
        allow_cmd = bool(allow_run_command) and (tool_mode != "write_no_cmd")
        tools_active = bool(enable_tools and tool_mode != "disabled" and cwd and os.path.isdir(cwd))
        tool_schemas: list[dict[str, Any]] = (
            get_tool_schemas(effective_sandbox, allow_run_command=allow_cmd) if tools_active else []
        )
        if tool_schemas:
            loop_messages: list[dict[str, Any]] = [
                {"role": "system", "content": build_agent_system_prompt(cwd, effective_sandbox, allow_run_command=allow_cmd)},
                *base_messages,
            ]
        else:
            loop_messages = list(base_messages)

        secret = resolve_api_key(provider.get("api_key"))
        base_url = _normalize_base_url(provider.get("base_url"))
        extra_headers = dict(provider.get("headers") or {})
        url = f"{base_url}/chat/completions"
        ssl_ctx = _build_ssl_context(insecure_skip_verify=bool(provider.get("insecure_skip_verify", False)))

        if progress_cb:
            progress_cb(tid, None, namespaced_model, effort_label, "inProgress", f"connecting to {pname}")

        def _open_stream(
            req_messages: list[dict[str, Any]],
            active_tools: list[dict[str, Any]],
            include_stream_options: bool,
        ):
            body_obj: dict[str, Any] = {
                "model": model_id,
                "messages": req_messages,
                "stream": True,
            }
            if active_tools:
                body_obj["tools"] = active_tools
            if include_stream_options:
                body_obj["stream_options"] = {"include_usage": True}
            data = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
            headers = self._build_headers(secret, extra_headers, json_body=True)
            headers["Accept"] = "text/event-stream"
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            # Per-read socket timeout implements activity-based idle renewal!
            read_timeout = max(10.0, float(timeout_sec))
            return urllib.request.urlopen(req, timeout=read_timeout, context=ssl_ctx)

        idle_timeout = max(10.0, float(timeout_sec))
        hard_cap = max(idle_timeout * 3.0, 3600.0)
        env_rounds = os.environ.get("CODEX_EXTERNAL_MAX_TOOL_ROUNDS", "").strip()
        if env_rounds:
            try:
                max_rounds = max(1, min(int(env_rounds), 60))
            except ValueError:
                max_rounds = _normalize_max_tool_rounds(provider.get("max_tool_rounds"))
        else:
            max_rounds = _normalize_max_tool_rounds(provider.get("max_tool_rounds"))

        all_reasoning_parts: list[str] = []
        merged_usage: dict[str, int] | None = None
        seen_reasoning = False
        seen_content = False
        total_tool_calls = 0
        final_content_parts: list[str] = []

        def _stream_single_round(
            req_messages: list[dict[str, Any]],
            active_tools: list[dict[str, Any]],
        ) -> tuple[str, str, list[dict[str, Any]], dict[str, Any] | None, list[dict[str, Any]]]:
            nonlocal seen_reasoning, seen_content
            round_reasoning: list[str] = []
            round_content: list[str] = []
            round_usage: dict[str, Any] | None = None
            tc_acc: dict[int, dict[str, Any]] = {}
            include_stream_opts = True
            current_tools = active_tools
            current_msgs = req_messages

            while True:
                try:
                    resp = _open_stream(current_msgs, current_tools, include_stream_opts)
                    break
                except urllib.error.HTTPError as exc:
                    err_body = exc.read().decode("utf-8", errors="replace")
                    err_lower = err_body.lower()
                    if exc.code == 400 and include_stream_opts and "stream_options" in err_body:
                        include_stream_opts = False
                        continue
                    if exc.code == 400 and current_tools and ("tool" in err_lower or "function" in err_lower):
                        if sandbox == "workspace-write":
                            raise RuntimeError(
                                _sanitize_error_text(
                                    f"{pname} model '{model_id}' does not support OpenAI 'tools' (Function Calling) "
                                    f"required for workspace-write tasks. HTTP 400: {err_body[:300]}",
                                    secret,
                                )
                            ) from exc
                        # read-only gracefully falls back to plain-text Q&A
                        current_tools = []
                        current_msgs = list(base_messages)
                        continue
                    raise RuntimeError(_sanitize_error_text(f"{pname} HTTP {exc.code}: {err_body[:400]}", secret)) from exc

            with resp:
                resp_headers = getattr(resp, "headers", None)
                ctype = str(resp_headers.get("Content-Type", "") if resp_headers else "").lower()
                if "application/json" in ctype and "text/event-stream" not in ctype:
                    raw_body = resp.read().decode("utf-8", errors="replace")
                    try:
                        parsed = json.loads(raw_body)
                    except ValueError:
                        parsed = None
                    if isinstance(parsed, dict):
                        if isinstance(parsed.get("usage"), dict):
                            round_usage = parsed["usage"]
                        choices = parsed.get("choices")
                        if isinstance(choices, list) and choices:
                            msg = (choices[0] or {}).get("message") or {}
                            r_val = msg.get("reasoning_content") or msg.get("reasoning")
                            if isinstance(r_val, str) and r_val:
                                round_reasoning.append(r_val)
                                if not seen_reasoning:
                                    seen_reasoning = True
                                    if progress_cb:
                                        progress_cb(tid, None, namespaced_model, effort_label, "inProgress", f"{pname} reasoning")
                                    if milestone_cb:
                                        milestone_cb("reasoning", f"{pname} reasoning")
                            c_val = msg.get("content")
                            if isinstance(c_val, str) and c_val:
                                round_content.append(c_val)
                                if not seen_content and not current_tools:
                                    seen_content = True
                                    if progress_cb:
                                        progress_cb(tid, None, namespaced_model, effort_label, "inProgress", f"streaming from {pname}")
                                    if milestone_cb:
                                        milestone_cb("agentMessage", f"Streaming {model_id}")
                            msg_tcs = msg.get("tool_calls")
                            if isinstance(msg_tcs, list):
                                for idx, tc in enumerate(msg_tcs):
                                    if not isinstance(tc, dict):
                                        continue
                                    fn = tc.get("function") or {}
                                    tc_acc[idx] = {
                                        "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                                        "type": str(tc.get("type") or "function"),
                                        "function": {
                                            "name": str(fn.get("name") or ""),
                                            "arguments": str(fn.get("arguments") or ""),
                                        },
                                    }
                else:
                    for raw_line in resp:
                        if cancel_check is not None and cancel_check():
                            raise InterruptedError(f"{pname} request was cancelled.")
                        if (time.monotonic() - t0) > hard_cap:
                            raise RuntimeError(f"{pname} exceeded hard limit of {hard_cap:.0f}s.")
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except ValueError:
                            continue
                        if not isinstance(chunk, dict):
                            continue
                        if isinstance(chunk.get("usage"), dict):
                            round_usage = chunk["usage"]
                        choices = chunk.get("choices")
                        if not isinstance(choices, list) or not choices:
                            continue
                        delta = (choices[0] or {}).get("delta") or {}
                        r_chunk = delta.get("reasoning_content") or delta.get("reasoning")
                        if isinstance(r_chunk, str) and r_chunk:
                            round_reasoning.append(r_chunk)
                            if not seen_reasoning:
                                seen_reasoning = True
                                if progress_cb:
                                    progress_cb(tid, None, namespaced_model, effort_label, "inProgress", f"{pname} reasoning")
                                if milestone_cb:
                                    milestone_cb("reasoning", f"{pname} reasoning")
                        c_chunk = delta.get("content")
                        if isinstance(c_chunk, str) and c_chunk:
                            round_content.append(c_chunk)
                            if not seen_content and not current_tools:
                                seen_content = True
                                if progress_cb:
                                    progress_cb(tid, None, namespaced_model, effort_label, "inProgress", f"streaming from {pname}")
                                if milestone_cb:
                                    milestone_cb("agentMessage", f"Streaming {model_id}")
                        tc_list = delta.get("tool_calls")
                        if isinstance(tc_list, list):
                            for tc in tc_list:
                                if not isinstance(tc, dict):
                                    continue
                                idx = int(tc.get("index", 0) or 0)
                                slot = tc_acc.setdefault(
                                    idx,
                                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                                )
                                if isinstance(tc.get("id"), str) and tc["id"]:
                                    slot["id"] = tc["id"]
                                if isinstance(tc.get("type"), str) and tc["type"]:
                                    slot["type"] = tc["type"]
                                fn = tc.get("function")
                                if isinstance(fn, dict):
                                    if isinstance(fn.get("name"), str) and fn["name"]:
                                        slot["function"]["name"] += fn["name"]
                                    if isinstance(fn.get("arguments"), str) and fn["arguments"]:
                                        slot["function"]["arguments"] += fn["arguments"]

            assembled: list[dict[str, Any]] = []
            for idx in sorted(tc_acc):
                item = tc_acc[idx]
                if not item["id"]:
                    item["id"] = f"call_{uuid.uuid4().hex[:8]}"
                assembled.append(item)

            return (
                "".join(round_content),
                "".join(round_reasoning),
                assembled,
                round_usage,
                current_tools,
            )

        try:
            exhausted_with_tools = False
            for round_idx in range(max_rounds):
                if cancel_check is not None and cancel_check():
                    raise InterruptedError(f"{pname} request was cancelled.")
                round_input = _compact_tool_history(loop_messages) if round_idx > 0 else loop_messages
                r_content, r_reasoning, assembled_tcs, r_usage, tool_schemas = _stream_single_round(
                    round_input, tool_schemas
                )
                merged_usage = _merge_usage(merged_usage, r_usage)
                if r_reasoning:
                    all_reasoning_parts.append(r_reasoning)

                if not assembled_tcs or not tool_schemas:
                    final_content_parts = [r_content]
                    break

                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": r_content or "",
                    "tool_calls": assembled_tcs,
                }
                if r_reasoning:
                    # DeepSeek thinking mode requires reasoning_content across tool-call turns
                    assistant_msg["reasoning_content"] = r_reasoning
                loop_messages.append(assistant_msg)

                for tc in assembled_tcs:
                    if cancel_check is not None and cancel_check():
                        raise InterruptedError(f"{pname} request was cancelled.")
                    call_id = tc["id"]
                    fn = tc.get("function") or {}
                    fn_name = str(fn.get("name") or "")
                    raw_args = str(fn.get("arguments") or "").strip()
                    try:
                        parsed_args = json.loads(raw_args) if raw_args else {}
                    except ValueError as exc:
                        tool_output = json.dumps({"error": f"Invalid JSON tool arguments: {exc}"}, ensure_ascii=False)
                        m_kind = "plan"
                        m_label = f"{fn_name} (invalid args)"
                    else:
                        if not isinstance(parsed_args, dict):
                            tool_output = json.dumps({"error": "Tool arguments must be a JSON object."}, ensure_ascii=False)
                            m_kind = "plan"
                            m_label = f"{fn_name} (invalid args)"
                        else:
                            tool_output, m_kind, m_label = execute_workspace_tool(
                                fn_name,
                                parsed_args,
                                cwd=cwd,
                                sandbox=effective_sandbox,
                                allow_run_command=allow_cmd,
                                cancel_check=cancel_check,
                            )
                    total_tool_calls += 1
                    if progress_cb:
                        progress_cb(tid, None, namespaced_model, effort_label, "inProgress", m_label)
                    if milestone_cb:
                        milestone_cb(m_kind, m_label)
                    loop_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": tool_output,
                        }
                    )

                if round_idx == max_rounds - 1:
                    exhausted_with_tools = True

            if exhausted_with_tools:
                loop_messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Maximum tool rounds ({max_rounds}) reached. "
                            "Do not call more tools; summarize what you inspected/modified and the current status concisely."
                        ),
                    }
                )
                r_content, r_reasoning, _, r_usage, _ = _stream_single_round(_compact_tool_history(loop_messages), [])
                merged_usage = _merge_usage(merged_usage, r_usage)
                if r_reasoning:
                    all_reasoning_parts.append(r_reasoning)
                final_content_parts = [r_content]

        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(_sanitize_error_text(f"{pname} HTTP {exc.code}: {err_body[:400]}", secret)) from exc
        except InterruptedError:
            raise
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(_sanitize_error_text(str(exc), secret)) from exc

        output_text = "".join(final_content_parts).strip()
        reasoning_text = "\n".join(p.strip() for p in all_reasoning_parts if p.strip()).strip()
        if not output_text:
            raise RuntimeError(f"{pname} completed without returning any assistant content.")

        if not seen_content and milestone_cb:
            milestone_cb("agentMessage", output_text[:200])
        elif seen_content and milestone_cb:
            milestone_cb("agentMessage", output_text[:200])

        with self._lock:
            updated_messages = [*base_messages, {"role": "assistant", "content": output_text}]
            prev_meta = self._threads.get(tid, {})
            self._threads[tid] = {
                "thread_id": tid,
                "provider": pid,
                "provider_name": pname,
                "provider_kind": pkind,
                "model": namespaced_model,
                "raw_model": model_id,
                "reasoning_effort": effort_label,
                "cwd": cwd,
                "project": project or prev_meta.get("project") or "",
                "session_key": session_key if session_key is not None else prev_meta.get("session_key"),
                "messages": updated_messages[-40:],
                "created_at": time.time() if not thread_id else (prev_meta.get("created_at") or time.time()),
                "last_used": time.time(),
                "turn_count": (prev_meta.get("turn_count") or 0) + 1 if thread_id else 1,
            }

        result: dict[str, Any] = {
            "status": "completed",
            "provider": pid,
            "provider_name": pname,
            "provider_kind": pkind,
            "thread_id": tid,
            "turn_id": None,
            "model": namespaced_model,
            "reasoning_effort": effort_label,
            "sandbox": sandbox,
            "cwd": cwd,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "token_usage": merged_usage,
            "text": output_text,
        }
        if total_tool_calls:
            result["tool_calls_count"] = total_tool_calls
        if reasoning_text:
            result["reasoning_preview"] = reasoning_text[:1200]
        return result
