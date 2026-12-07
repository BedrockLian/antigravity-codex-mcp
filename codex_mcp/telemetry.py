"""Thread-safe active call tracker and cached local JSONL telemetry store."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
import math
import os
from pathlib import Path
import threading
import time
from typing import Any, BinaryIO, Callable
import uuid

from .file_state import atomic_write_text, ipc_lock, state_lock_path


_LOG = logging.getLogger(__name__)


def _finish_jsonl_tail(file: BinaryIO) -> None:
    """Separate a valid legacy last line or remove an incomplete append after a crash."""
    end = file.seek(0, os.SEEK_END)
    if not end:
        return
    file.seek(end - 1)
    if file.read(1) == b"\n":
        return
    offset = end
    while offset:
        step = min(offset, 8192)
        offset -= step
        file.seek(offset)
        newline = file.read(step).rfind(b"\n")
        if newline >= 0:
            offset += newline + 1
            break
    file.seek(offset)
    try:
        tail = json.loads(file.read())
    except ValueError:
        tail = None
    if isinstance(tail, dict):
        file.write(b"\n")
    else:
        file.truncate(offset)


class CancellationToken:
    """Thread-safe, event-driven cooperative cancellation token."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancelled = False
        self._callbacks: list[Callable[[], None]] = []

    @property
    def is_cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def on_cancel(self, cb: Callable[[], None]) -> Callable[[], None]:
        with self._lock:
            already = self._cancelled
            if not already:
                self._callbacks.append(cb)
        if already:
            try:
                cb()
            except Exception:
                pass

        def _unsubscribe() -> None:
            with self._lock:
                try:
                    self._callbacks.remove(cb)
                except ValueError:
                    pass

        return _unsubscribe

    def cancel(self) -> None:
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
            callbacks = list(self._callbacks)
            self._callbacks.clear()
        for cb in callbacks:
            try:
                cb()
            except Exception:
                pass


def _normalize_token_usage(raw: dict[str, Any] | None) -> dict[str, int] | None:
    if not isinstance(raw, dict):
        return None
    input_tokens = int(raw.get("inputTokens") or raw.get("input_tokens") or 0)
    cached_tokens = int(raw.get("cachedInputTokens") or raw.get("cached_input_tokens") or 0)
    output_tokens = int(raw.get("outputTokens") or raw.get("output_tokens") or 0)
    reasoning_tokens = int(raw.get("reasoningOutputTokens") or raw.get("reasoning_output_tokens") or 0)
    total_tokens = int(raw.get("totalTokens") or raw.get("total_tokens") or (input_tokens + output_tokens))
    return {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached_tokens,
        "output_tokens": output_tokens,
        "reasoning_output_tokens": reasoning_tokens,
        "total_tokens": total_tokens,
    }


class TelemetryStore:
    """Thread-safe active call tracker and persistent local JSONL call history store."""

    MAX_RECORDS = 2000
    TRIM_THRESHOLD = 2200

    def __init__(self, path: Path | None = None) -> None:
        env_path = os.environ.get("CODEX_TELEMETRY_FILE", "").strip()
        self.path = path or (
            Path(env_path) if env_path else (Path.home() / ".gemini" / "config" / "codex-mcp-telemetry.jsonl")
        )
        self.enabled = os.environ.get("CODEX_TELEMETRY", "1").lower() not in {"0", "false", "no"}
        self.include_content = os.environ.get("CODEX_TELEMETRY_CONTENT", "1").lower() not in {"0", "false", "no"}
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._seq = 1
        self._active: dict[str, dict[str, Any]] = {}
        self._cached_sig: tuple[int, int, int] | None = None
        self._cached_records: list[dict[str, Any]] = []

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    def _bump_locked(self) -> None:
        self._seq += 1
        self._cond.notify_all()

    def wake_waiters(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def wait_for_change(
        self,
        since_seq: int,
        timeout_sec: float = 25.0,
        cancel_token: CancellationToken | None = None,
    ) -> int:
        clamped = max(0.0, min(float(timeout_sec), 60.0))
        unsubscribe = cancel_token.on_cancel(self.wake_waiters) if cancel_token is not None else None
        try:
            with self._cond:
                if self._seq > since_seq or clamped <= 0.0:
                    return self._seq
                if cancel_token is not None and cancel_token.is_cancelled:
                    return self._seq
                deadline = time.monotonic() + clamped
                while self._seq <= since_seq:
                    if cancel_token is not None and cancel_token.is_cancelled:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.0:
                        break
                    self._cond.wait(timeout=remaining)
                return self._seq
        finally:
            if unsubscribe is not None:
                unsubscribe()

    def start_call(
        self,
        *,
        tool: str,
        model: str | None,
        reasoning_effort: str | None,
        sandbox: str,
        cwd: str,
        prompt: str,
        thread_id: str | None = None,
        job_id: str | None = None,
        provider: str = "codex",
        provider_kind: str = "official",
        project: str = "",
        session_key: str | None = None,
    ) -> str:
        call_id = uuid.uuid4().hex[:12]
        now_dt = datetime.now().astimezone()
        entry: dict[str, Any] = {
            "call_id": call_id,
            "job_id": job_id,
            "tool": tool,
            "status": "running",
            "timestamp": now_dt.isoformat(timespec="seconds"),
            "started_mono": time.monotonic(),
            "provider": provider or "codex",
            "provider_kind": provider_kind or "official",
            "project": project or "",
            "session_key": session_key or None,
            "model": model,
            "reasoning_effort": reasoning_effort,
            "sandbox": sandbox,
            "cwd": cwd,
            "thread_id": thread_id,
            "prompt_preview": (prompt or "")[:240] if self.include_content else "",
            "progress_note": "initializing",
            "steps": [],
        }
        with self._lock:
            self._active[call_id] = entry
            self._bump_locked()
        return call_id

    def update_call(self, call_id: str, **fields: Any) -> None:
        with self._lock:
            entry = self._active.get(call_id)
            if not entry:
                return
            if not self.include_content:
                fields.pop("progress_note", None)
            changed = False
            for k, v in fields.items():
                if v is not None and entry.get(k) != v:
                    entry[k] = v
                    changed = True
            if changed:
                self._bump_locked()

    def record_step(self, call_id: str, kind: str, label: str) -> None:
        if not self.include_content:
            label = kind
        with self._lock:
            entry = self._active.get(call_id)
            if entry is None:
                return
            steps: list[dict[str, str]] = entry["steps"]
            steps.append(
                {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "kind": kind, "label": label}
            )
            del steps[:-12]
            entry["progress_note"] = label
            self._bump_locked()

    def finish_call(
        self,
        call_id: str,
        *,
        status: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
        sandbox: str | None = None,
        cwd: str | None = None,
        thread_id: str | None = None,
        duration_ms: int = 0,
        token_usage: dict[str, int] | None = None,
        summary_preview: str = "",
        changed_files: list[dict[str, str]] | None = None,
        diff_stat: str = "",
        error: str | None = None,
        provider: str | None = None,
        provider_kind: str | None = None,
        project: str | None = None,
        session_key: str | None = None,
        tool_calls_count: int = 0,
    ) -> dict[str, Any]:
        now_dt = datetime.now().astimezone()
        with self._lock:
            active = self._active.pop(call_id, None) or {}
            record: dict[str, Any] = {
                "call_id": call_id,
                "job_id": active.get("job_id"),
                "timestamp": active.get("timestamp") or now_dt.isoformat(timespec="seconds"),
                "date": now_dt.strftime("%Y-%m-%d"),
                "tool": active.get("tool") or "codex_ask",
                "status": status,
                "provider": provider or active.get("provider") or "codex",
                "provider_kind": provider_kind or active.get("provider_kind") or "official",
                "project": project if project is not None else (active.get("project") or ""),
                "session_key": session_key if session_key is not None else active.get("session_key"),
                "model": model or active.get("model") or "unknown",
                "reasoning_effort": reasoning_effort or active.get("reasoning_effort") or "unknown",
                "sandbox": sandbox or active.get("sandbox") or "unknown",
                "cwd": cwd or active.get("cwd") or "",
                "thread_id": thread_id or active.get("thread_id"),
                "duration_ms": int(duration_ms),
                "token_usage": token_usage,
                "tool_calls_count": int(tool_calls_count or 0),
                "prompt_preview": active.get("prompt_preview") or "",
                "summary_preview": (summary_preview or "")[:600] if self.include_content else "",
                "steps": [dict(step) for step in (active.get("steps") or [])[-8:]],
                "changed_files": list(changed_files or []),
                "diff_stat": (diff_stat or "")[:1500],
                "error": error,
            }
            self._append_record_locked(record)
            self._bump_locked()
        return record

    def _invalidate_cache_locked(self) -> None:
        self._cached_sig = None
        self._cached_records = []

    def _append_record_locked(self, record: dict[str, Any]) -> None:
        if not self.enabled:
            return
        try:
            with ipc_lock(state_lock_path("telemetry", self.path)):
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a+b") as file:
                    _finish_jsonl_tail(file)
                    file.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
                lines = self.path.read_text(encoding="utf-8", errors="replace").split("\n")[:-1]
                if len(lines) > self.TRIM_THRESHOLD:
                    atomic_write_text(self.path, "\n".join(lines[-self.MAX_RECORDS :]) + "\n")
        except OSError as exc:
            _LOG.warning("Could not persist or trim telemetry record %s: %s", record["call_id"], exc)
        finally:
            self._invalidate_cache_locked()

    def _read_records_locked(self) -> list[dict[str, Any]]:
        try:
            info = self.path.stat()
        except FileNotFoundError:
            self._invalidate_cache_locked()
            return []

        sig = (info.st_mtime_ns, info.st_size, info.st_ino)
        if self._cached_sig == sig:
            return list(self._cached_records)

        records: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8", errors="replace").split("\n"):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    records.append(item)
            except ValueError:
                continue

        self._cached_sig = sig
        self._cached_records = records
        return list(records)

    def get_snapshot(self, *, limit: int = 50, defaults: dict[str, Any] | None = None) -> dict[str, Any]:
        today = datetime.now().astimezone().date()
        today_str = today.isoformat()
        daily = {}
        for offset in range(6, -1, -1):
            day = today - timedelta(days=offset)
            day_str = day.isoformat()
            daily[day_str] = {"date": day_str, "label": day.strftime("%m-%d"), "calls": 0, "tokens": 0, "failed": 0}
        with self._lock:
            current_seq = self._seq
            now_mono = time.monotonic()
            active_calls: list[dict[str, Any]] = []
            for entry in self._active.values():
                snap = dict(entry)
                snap["steps"] = [dict(step) for step in entry["steps"]]
                started = snap.pop("started_mono", now_mono)
                snap["elapsed_ms"] = max(0, int((now_mono - started) * 1000))
                active_calls.append(snap)
            with ipc_lock(state_lock_path("telemetry", self.path)):
                records = self._read_records_locked()

        active_calls.sort(key=lambda x: x.get("elapsed_ms", 0), reverse=True)

        total_calls = len(records)
        success_count = 0
        failed_count = 0
        total_duration_ms = 0
        total_tokens = 0
        input_tokens = 0
        cached_input_tokens = 0
        output_tokens = 0
        reasoning_output_tokens = 0
        model_buckets: dict[str, dict[str, Any]] = {}
        durations: list[int] = []

        for rec in records:
            completed = rec.get("status") == "completed"
            if completed:
                success_count += 1
            else:
                failed_count += 1
            dur = int(rec.get("duration_ms") or 0)
            total_duration_ms += dur
            durations.append(dur)
            tu = rec.get("token_usage") or {}
            t_tok = int(tu.get("total_tokens") or 0)
            day_bucket = daily.get(rec.get("date"))
            if day_bucket is not None:
                day_bucket["calls"] += 1
                day_bucket["tokens"] += t_tok
                day_bucket["failed"] += int(not completed)
            i_tok = int(tu.get("input_tokens") or 0)
            c_tok = int(tu.get("cached_input_tokens") or 0)
            o_tok = int(tu.get("output_tokens") or 0)
            r_tok = int(tu.get("reasoning_output_tokens") or 0)
            total_tokens += t_tok
            input_tokens += i_tok
            cached_input_tokens += c_tok
            output_tokens += o_tok
            reasoning_output_tokens += r_tok

            m_name = rec.get("model") or "unknown"
            bucket = model_buckets.setdefault(
                m_name,
                {
                    "model": m_name,
                    "provider": rec.get("provider") or "codex",
                    "provider_kind": rec.get("provider_kind") or "official",
                    "calls": 0,
                    "completed": 0,
                    "failed": 0,
                    "total_tokens": 0,
                    "total_duration_ms": 0,
                    "efforts": {},
                },
            )
            bucket["calls"] += 1
            if completed:
                bucket["completed"] += 1
            else:
                bucket["failed"] += 1
            bucket["total_tokens"] += t_tok
            bucket["total_duration_ms"] += dur
            eff = rec.get("reasoning_effort") or "unknown"
            bucket["efforts"][eff] = bucket["efforts"].get(eff, 0) + 1

        by_model = sorted(model_buckets.values(), key=lambda b: (b["calls"], b["total_tokens"]), reverse=True)
        for b in by_model:
            b["avg_duration_ms"] = int(b["total_duration_ms"] / b["calls"]) if b["calls"] else 0

        cache_hit_rate = round((cached_input_tokens / input_tokens) * 100, 1) if input_tokens > 0 else 0.0
        avg_duration_ms = int(total_duration_ms / total_calls) if total_calls else 0
        p95_duration_ms = sorted(durations)[math.ceil(0.95 * total_calls) - 1] if durations else 0
        history = list(reversed(records[-max(1, min(int(limit), 200)) :]))

        return {
            "seq": current_seq,
            "active_calls": active_calls,
            "stats": {
                "today_calls": daily[today_str]["calls"],
                "total_calls": total_calls,
                "success_count": success_count,
                "failed_count": failed_count,
                "avg_duration_ms": avg_duration_ms,
                "p95_duration_ms": p95_duration_ms,
                "daily_7d": list(daily.values()),
                "total_tokens": total_tokens,
                "input_tokens": input_tokens,
                "cached_input_tokens": cached_input_tokens,
                "output_tokens": output_tokens,
                "reasoning_output_tokens": reasoning_output_tokens,
                "cache_hit_rate": cache_hit_rate,
                "by_model": by_model,
            },
            "history": history,
            "defaults": defaults or {},
        }

    def clear(self) -> dict[str, Any]:
        with self._lock:
            with ipc_lock(state_lock_path("telemetry", self.path)):
                try:
                    self.path.stat()
                except FileNotFoundError:
                    pass
                else:
                    atomic_write_text(self.path, "")
            self._invalidate_cache_locked()
            self._bump_locked()
        return {"cleared": True}
