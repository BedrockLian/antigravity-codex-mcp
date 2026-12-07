"""Persistent official OpenAI Codex app-server client."""

from __future__ import annotations

import atexit
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
import json
import logging
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Literal
import uuid

from codex_mcp.__version__ import __version__
from codex_mcp.discovery import find_codex_exe, inspect_codex_exe, read_codex_defaults
from codex_mcp.file_state import (
    IpcLockHandle,
    LOCK_POLL_SEC,
    ipc_lock,
    lock_path,
    read_workspace_taint,
    workspace_taint_path,
    write_workspace_taint,
)
from codex_mcp.git_audit import compute_git_delta, get_git_status_map, _git_root
from codex_mcp.jobs import ACTIVE_JOB_STATES, MAX_FINISHED_JOBS, current_job_owner, update_job_records
from codex_mcp.process_tree import WindowsProcessJob, spawn_in_job
from codex_mcp.providers import ProviderManager
from codex_mcp.runtime import build_host_runtime_report, probe_lock_dir, resolve_lock_dir, should_use_native_background
from codex_mcp.settings import SettingsStore
from codex_mcp.telemetry import CancellationToken, TelemetryStore, _normalize_token_usage
from codex_mcp.workspace_guard import (
    canonical_workspace_root,
    is_require_git_write_enabled,
    validate_workspace_write,
)


_ITEM_LABELS = {
    "commandExecution": "command execution",
    "fileChange": "file changes",
    "reasoning": "reasoning",
    "agentMessage": "agent message",
    "mcpToolCall": "MCP tool call",
    "dynamicToolCall": "dynamic tool call",
    "webSearch": "web search",
    "plan": "plan",
}

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SYNC_WAIT_SEC = 120.0
MAX_SAFE_WAIT_SEC = 150.0
WORKSPACE_LOCK_WAIT_SEC = 1800.0
TURN_STOP_GRACE_SEC = 5.0
_LOG = logging.getLogger(__name__)


def _is_native_background_enabled() -> bool:
    return os.environ.get("CODEX_MCP_NATIVE_BACKGROUND", "").strip().lower() in {"1", "true", "yes", "on"}


def _is_temp_ask_cwd(cwd: str | None) -> bool:
    if not cwd:
        return True
    return Path(cwd).name.startswith("codex-mcp-ask-")


def _extract_project_name(cwd: str | None) -> str:
    if _is_temp_ask_cwd(cwd):
        return ""
    assert cwd is not None
    root = _git_root(cwd)
    return Path(root or cwd).name or os.path.basename(os.path.normpath(cwd))


def _validate_wait(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MAX_SAFE_WAIT_SEC:
        raise ValueError(f"Parameter '{name}' must be a number between 0 and {MAX_SAFE_WAIT_SEC:g}.")
    return float(value)


def _resolve_sync_wait(sync_wait_sec: float | None) -> float:
    if sync_wait_sec is None:
        raw = os.environ.get("CODEX_MCP_SYNC_WAIT_SEC", "").strip()
        try:
            sync_wait_sec = float(raw) if raw else DEFAULT_SYNC_WAIT_SEC
        except ValueError:
            raise ValueError("CODEX_MCP_SYNC_WAIT_SEC must be a number between 0 and 150.") from None
    return _validate_wait(sync_wait_sec, "sync_wait_sec")


def _resolve_timeout(explicit: float | None, fallback: float) -> float:
    if explicit is not None:
        return max(10.0, float(explicit))
    raw = os.environ.get("CODEX_DEFAULT_TIMEOUT_SEC", "").strip()
    if raw:
        try:
            parsed = float(raw)
            if parsed >= 10.0:
                return parsed
        except ValueError:
            pass
    return fallback


class _JobCancelledError(Exception):
    pass


class _PendingRequest:
    def __init__(self) -> None:
        self.event = threading.Event()
        self.response: dict[str, Any] | None = None


class _WorkspaceLockLease:
    """Bound to one acquired workspace IPC lock so cleanup always targets the exact locked key."""

    def __init__(self, key: str, ipc_handle: IpcLockHandle) -> None:
        self.key = key
        self._ipc_handle = ipc_handle

    @property
    def retained(self) -> bool:
        return self._ipc_handle.retained

    def mark_tainted(self, reason: str) -> None:
        """Record cross-process taint using the exact locked key; fall back to inline lock or retain lock."""
        try:
            write_workspace_taint(self.key, reason)
            return
        except OSError as exc:
            _LOG.warning(
                "Could not write sidecar taint file for %s (%s); falling back to inline lock taint.",
                self.key, exc,
            )
        try:
            self._ipc_handle.write_inline_taint(self.key, reason)
            return
        except OSError as inline_exc:
            _LOG.error(
                "Could not persist inline lock taint for %s (%s); retaining workspace lock to block subsequent writers.",
                self.key, inline_exc,
            )
            self._ipc_handle.retain_on_exit()


class CodexAppServerClient:
    """Thread-safe persistent wrapper around official `codex app-server --stdio`."""

    def __init__(self, codex_exe: str | None = None) -> None:
        self._explicit_exe = codex_exe
        self._resolved_exe: str | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._proc_job: WindowsProcessJob | None = None
        self._proc_job_error: str | None = None
        self._lifecycle_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._job_cond = threading.Condition(self._state_lock)
        self._next_id = 1
        self._pending: dict[int, _PendingRequest] = {}
        self._thread_queues: dict[str, Queue[dict[str, Any] | None]] = {}
        self._threads: dict[str, dict[str, Any]] = {}
        self._session_threads: dict[str, str] = {}
        self._thread_locks: dict[str, threading.Lock] = {}
        self._thread_lock_users: dict[str, int] = {}
        self._stderr_tail: deque[str] = deque(maxlen=60)
        self._stderr_thread: threading.Thread | None = None
        self._job_slots = threading.BoundedSemaphore(16)
        self._stopping = threading.Event()
        self._workspace_locks: dict[str, tuple[threading.Lock, int]] = {}
        self._active_workspace_lease = threading.local()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._job_events: dict[str, threading.Event] = {}
        self._finished_jobs: deque[str] = deque()
        self._job_progress_sinks: dict[str, dict[object, Callable[[str], None]]] = {}
        self._user_agent: str | None = None
        self._account: dict[str, Any] = {}
        self._client_info: dict[str, Any] | None = None
        self._ask_cwd: str | None = None
        self._worker_threads: dict[threading.Thread, bool] = {}
        self._quota_cache: tuple[float, dict[str, Any]] | None = None
        self._quota_refreshing = False
        self.telemetry = TelemetryStore()
        self.settings = SettingsStore()
        self.providers = ProviderManager(telemetry=self.telemetry)
        self._quota_cache_path = self.telemetry.path.parent / "codex-mcp-quota-cache.json"
        self._load_quota_disk_cache()
        self._jobs_path = self.telemetry.path.parent / "codex-mcp-jobs.json"
        self._restore_jobs()
        atexit.register(self.shutdown)

    def _restore_jobs(self) -> None:
        try:
            update_job_records(self._jobs_path)
        except RuntimeError as exc:
            _LOG.warning("Task history recovery failed: %s", exc)

    def _read_job(self, job_id: str) -> dict[str, Any]:
        job = update_job_records(self._jobs_path).get(job_id)
        if job is None:
            raise ValueError(f"Unknown job_id: {job_id}")
        now = time.monotonic()
        if job.get("owner_created_at") is None or job.get("status") == "interrupted":
            # The stored monotonic clock may belong to a previous boot.
            job.update(started_at=now, finished_at=now)
        return job

    @property
    def codex_exe(self) -> str:
        if not self._resolved_exe or not os.path.isfile(self._resolved_exe):
            self._resolved_exe = find_codex_exe(self._explicit_exe)
        return self._resolved_exe

    def set_client_info(self, client_info: dict[str, Any] | None) -> None:
        with self._state_lock:
            self._client_info = dict(client_info) if isinstance(client_info, dict) else None

    def get_client_info(self) -> dict[str, Any] | None:
        with self._state_lock:
            return dict(self._client_info) if isinstance(self._client_info, dict) else None

    def _get_ask_cwd(self) -> str:
        with self._state_lock:
            if not self._ask_cwd or not os.path.isdir(self._ask_cwd):
                self._ask_cwd = tempfile.mkdtemp(prefix="codex-mcp-ask-")
            return self._ask_cwd

    def _allow_api_key(self) -> bool:
        return os.environ.get("CODEX_ALLOW_API_KEY", "").strip().lower() in {"1", "true", "yes"}

    def _persist_threads(self) -> bool:
        raw = os.environ.get("CODEX_PERSIST_THREADS", "").strip().lower()
        if raw:
            return raw in {"1", "true", "yes"}
        return not self.settings.get_bool("ephemeral_threads", True)

    @staticmethod
    def _session_scope_key(provider_id: str, cwd: str | None, session_key: str) -> str:
        if _is_temp_ask_cwd(cwd):
            canonical_cwd = ""
        else:
            assert cwd is not None
            canonical_cwd = os.path.normcase(os.path.realpath(_git_root(cwd) or cwd))
        return f"{provider_id}|{canonical_cwd}|{session_key.strip()}"

    def _build_env(self) -> dict[str, str]:
        if self._allow_api_key():
            return dict(os.environ)
        return {
            k: v
            for k, v in os.environ.items()
            if k.upper() not in {"OPENAI_API_KEY", "CODEX_API_KEY"}
        }

    def _send_json(
        self, payload: dict[str, Any], *, expected_proc: subprocess.Popen[str] | None | Literal[False] = False,
    ) -> None:
        line = json.dumps(payload, ensure_ascii=True)
        with self._write_lock:
            proc = self._proc
            if expected_proc is not False and proc is not expected_proc:
                raise self._app_server_error("Codex app-server was replaced before the request could be sent.")
            if proc is None or proc.stdin is None or proc.poll() is not None:
                raise self._app_server_error("Codex app-server process is not running.")
            try:
                proc.stdin.write(line + "\n")
                proc.stdin.flush()
            except (OSError, ValueError) as exc:
                raise self._app_server_error("Codex app-server connection closed while writing.") from exc

    def _app_server_error(self, message: str, stderr_tail: deque[str] | None = None) -> RuntimeError:
        with self._state_lock:
            tail = "\n".join(self._stderr_tail if stderr_tail is None else stderr_tail)
        if tail:
            message += f"\nCodex app-server stderr:\n{tail}"
        return RuntimeError(message)

    def _read_stderr(self, proc: subprocess.Popen[str], tail: deque[str]) -> None:
        assert proc.stderr is not None
        with proc.stderr:
            for line in proc.stderr:
                with self._state_lock:
                    tail.append(line.rstrip())

    def _reader_loop(self, proc: subprocess.Popen[str], stderr_thread: threading.Thread) -> None:
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                if self._proc is not proc:
                    break
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    event = json.loads(raw_line)
                except ValueError:
                    continue

                if "method" in event and "id" in event:
                    try:
                        self._send_json(
                            {
                                "id": event["id"],
                                "error": {
                                    "code": -32601,
                                    "message": "Server requests are disabled.",
                                },
                            }
                        )
                    except RuntimeError:
                        break
                    continue

                if "id" in event and "method" not in event:
                    req_id = event["id"]
                    with self._state_lock:
                        pending = self._pending.get(req_id)
                    if pending is not None:
                        pending.response = event
                        pending.event.set()
                    continue

                params = event.get("params") or {}
                thread_id = params.get("threadId")
                if thread_id:
                    with self._state_lock:
                        queue = self._thread_queues.get(thread_id)
                    if queue is not None:
                        queue.put(event)
        finally:
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            stderr_thread.join(timeout=0.5)
            with self._state_lock:
                if self._proc is proc:
                    self._notify_disconnected_locked()

    def _notify_disconnected_locked(self) -> None:
        for pending in self._pending.values():
            pending.event.set()
        for queue in self._thread_queues.values():
            queue.put(None)

    def _request(
        self, method: str, params: dict[str, Any], timeout_sec: float = 30.0,
        *, expected_proc: subprocess.Popen[str] | None | Literal[False] = False,
    ) -> dict[str, Any]:
        with self._state_lock:
            req_id = self._next_id
            self._next_id += 1
            pending = _PendingRequest()
            self._pending[req_id] = pending
            stderr_tail = self._stderr_tail

        try:
            self._send_json({"id": req_id, "method": method, "params": params}, expected_proc=expected_proc)
            if not pending.event.wait(timeout=timeout_sec):
                raise RuntimeError(f"Codex {method} timed out after {timeout_sec:.0f}s.")
            if pending.response is None:
                raise self._app_server_error(f"Codex app-server closed while waiting for {method}.", stderr_tail)
            if "error" in pending.response:
                err = pending.response["error"]
                raise RuntimeError(f"Codex {method} failed: {err.get('message', err)}")
            return pending.response.get("result") or {}
        finally:
            with self._state_lock:
                self._pending.pop(req_id, None)

    def ensure_started(self) -> None:
        with self._lifecycle_lock:
            if self._stopping.is_set():
                raise _JobCancelledError("Codex MCP is shutting down.")
            if self._proc is not None and self._proc.poll() is None:
                return
            self._start_locked()

    def _start_locked(self) -> None:
        self._terminate_proc_locked()
        with self._state_lock:
            self._clear_threads_locked()
            self._thread_queues.clear()
            self._stderr_tail = deque(maxlen=60)
        self._user_agent = None
        self._account = {}
        exe = self.codex_exe
        env = self._build_env()
        try:
            proc, proc_job, proc_job_error = spawn_in_job(
                [exe, "app-server", "--stdio"],
                popen_fn=subprocess.Popen,
                cwd=str(Path.home()),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except (OSError, RuntimeError) as exc:
            raise self._app_server_error(f"Could not start Codex app-server: {exc}") from exc
        with self._state_lock:
            self._proc = proc
            self._proc_job = proc_job
            self._proc_job_error = proc_job_error
        stderr_thread = threading.Thread(target=self._read_stderr, args=(proc, self._stderr_tail), daemon=True)
        self._stderr_thread = stderr_thread
        stderr_thread.start()
        threading.Thread(target=self._reader_loop, args=(proc, stderr_thread), daemon=True).start()

        try:
            init_res = self._request(
                "initialize",
                {"clientInfo": {"name": "codex_mcp", "version": __version__}},
                timeout_sec=20.0,
            )
            self._user_agent = init_res.get("userAgent")
            self._send_json({"method": "initialized"})

            acct_res = self._request("account/read", {"refreshToken": False}, timeout_sec=15.0)
            account = acct_res.get("account") or {}
            if not self._allow_api_key() and account.get("type") != "chatgpt":
                raise RuntimeError(
                    "Codex app-server did not report an active ChatGPT login. Run `codex login` first."
                )
            self._account = account
        except Exception as exc:
            self._terminate_proc_locked()
            message = str(exc).partition("\nCodex app-server stderr:\n")[0]
            raise self._app_server_error(message) from exc

    def _terminate_proc_locked(self) -> None:
        proc = self._proc
        job = self._proc_job
        if proc is None:
            if job is not None:
                job.close()
                with self._state_lock:
                    self._proc_job = None
                    self._proc_job_error = None
            return
        tree_error: Exception | None = None
        if job is not None:
            try:
                job.terminate_and_wait(timeout_sec=10.0)
            except (OSError, TimeoutError) as exc:
                tree_error = exc
                _LOG.warning("Windows Job Object termination failed for Codex app-server %s: %s", proc.pid, exc)
            finally:
                try:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=5)
                except (OSError, subprocess.SubprocessError) as exc:
                    _LOG.warning("Waiting for Codex app-server %s to exit after Job stop failed: %s", proc.pid, exc)
                job.close()
        else:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    if proc.poll() is None:
                        proc.kill()
                except OSError as exc:
                    _LOG.warning("Waiting for Codex app-server %s to exit after stop failed: %s", proc.pid, exc)
                proc.wait()
        with self._state_lock:
            self._proc = None
            self._proc_job = None
            self._proc_job_error = None
            self._notify_disconnected_locked()
        if self._stderr_thread is not None:
            self._stderr_thread.join(timeout=0.5)
            self._stderr_thread = None
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if tree_error is not None:
            raise RuntimeError(f"Could not verify Codex process-tree shutdown: {tree_error}") from tree_error

    def shutdown(self) -> None:
        with self._state_lock:
            self._stopping.set()
            workers = [(t, writes) for t, writes in self._worker_threads.items() if t is not threading.current_thread()]
        with self._lifecycle_lock:
            self._terminate_proc_locked()
            with self._state_lock:
                self._clear_threads_locked()
        for worker, writes in workers:
            worker.join(timeout=None if writes else 2.0)
        if self._ask_cwd and os.path.isdir(self._ask_cwd):
            shutil.rmtree(self._ask_cwd, ignore_errors=True)
            self._ask_cwd = None

    def list_models(self) -> dict[str, Any]:
        self.ensure_started()
        defaults = read_codex_defaults()
        live = self._request("model/list", {}, timeout_sec=15.0)
        cached = defaults.get("cached_models") or {}

        models: list[dict[str, Any]] = []
        for entry in live.get("data") or []:
            model_id = entry.get("id") or entry.get("model")
            if not model_id:
                continue
            cache_meta = cached.get(model_id) or {}
            supported = cache_meta.get("supported_reasoning_levels") or [
                lvl.get("effort")
                for lvl in (entry.get("supportedReasoningEfforts") or [])
                if lvl.get("effort")
            ]
            models.append(
                {
                    "id": model_id,
                    "display_name": entry.get("displayName") or cache_meta.get("display_name") or model_id,
                    "description": entry.get("description") or cache_meta.get("description") or "",
                    "provider": "codex",
                    "provider_name": "Official Codex",
                    "provider_kind": "official",
                    "default_reasoning_effort": (
                        entry.get("defaultReasoningEffort")
                        or cache_meta.get("default_reasoning_level")
                    ),
                    "supported_reasoning_efforts": supported,
                    "is_cli_default": bool(entry.get("isDefault")),
                    "is_configured_default": model_id == defaults.get("default_model"),
                }
            )

        models.extend(self.providers.list_enabled_models())

        return {
            "codex_exe": self.codex_exe,
            "user_agent": self._user_agent,
            "account": {
                "type": self._account.get("type"),
                "plan_type": self._account.get("planType"),
            },
            "configured_default_model": defaults.get("default_model"),
            "configured_default_reasoning_effort": defaults.get("default_reasoning_effort"),
            "models": models,
        }

    def run_doctor(self) -> dict[str, Any]:
        defaults = read_codex_defaults()
        allow_api_key = self._allow_api_key()
        host_runtime = build_host_runtime_report(
            client_info=self.get_client_info(),
            state_dir=self.telemetry.path.resolve().parent,
        )
        workspace_lock_dir = resolve_lock_dir()
        if str(workspace_lock_dir) != host_runtime["lock_dir"]["path"]:
            host_runtime["workspace_lock_dir"] = probe_lock_dir(workspace_lock_dir)
        report: dict[str, Any] = {
            "ok": False,
            "server_version": __version__,
            "python_version": sys.version.split()[0],
            "protocol": "codex app-server --stdio",
            "official_binary": True,
            "external_proxy": False,
            "telemetry_storage": "local_jsonl",
            "auth_mode": "api_key" if allow_api_key else "chatgpt_official",
            "codex_exe": None,
            "codex_exe_source": None,
            "codex_version": None,
            "user_agent": None,
            "account": {},
            "configured_default_model": defaults.get("default_model"),
            "configured_default_reasoning_effort": defaults.get("default_reasoning_effort"),
            "model_count": 0,
            "ui_bundles": {},
            "host_runtime": host_runtime,
        }
        errors = []
        warnings = []
        if not host_runtime["lock_dir"]["writable"]:
            warnings.append(
                f"Lock directory is not writable ({host_runtime['lock_dir']['path']}): "
                f"{host_runtime['lock_dir']['error']}"
            )
        workspace_probe = host_runtime.get("workspace_lock_dir")
        if workspace_probe is not None and not workspace_probe["writable"]:
            warnings.append(
                f"Workspace lock directory is not writable ({workspace_probe['path']}): {workspace_probe['error']}"
            )
        if sys.version_info < (3, 11):
            errors.append("Python 3.11 or newer is required.")

        for name in ("sidebar", "dashboard"):
            path = _PROJECT_ROOT / "ui" / "dist" / f"{name}.html"
            exists = False
            size = 0
            try:
                info = path.stat()
                exists = stat.S_ISREG(info.st_mode)
                if exists:
                    size = info.st_size
            except OSError:
                pass
            report["ui_bundles"][name] = {"path": str(path), "exists": exists, "size_bytes": size}
            if not size:
                errors.append(f"UI bundle is missing or empty: {path}")

        try:
            if self._resolved_exe and os.path.isfile(self._resolved_exe):
                report["codex_exe"] = self._resolved_exe
            try:
                exe_info = inspect_codex_exe(self._explicit_exe, probe_version=True)
                if report["codex_exe"] is None:
                    report["codex_exe"] = exe_info["path"]
                    self._resolved_exe = exe_info["path"]
                report["codex_exe_source"] = exe_info.get("source")
                report["codex_version"] = exe_info.get("version")
                if exe_info.get("warning"):
                    warnings.append(exe_info["warning"])
            except FileNotFoundError:
                if report["codex_exe"] is None:
                    report["codex_exe"] = self.codex_exe
            self.ensure_started()
            models = self.list_models()
            for key in ("user_agent", "account", "configured_default_model", "configured_default_reasoning_effort"):
                report[key] = models[key]
            report["model_count"] = len(models["models"])
            acct_type = (report["account"] or {}).get("type")
            if acct_type == "chatgpt":
                report["auth_mode"] = "chatgpt_official"
            elif allow_api_key:
                report["auth_mode"] = "api_key"
            with self._state_lock:
                job = self._proc_job
                job_error = self._proc_job_error
            host_runtime["process_tree_isolation"] = {
                "platform": os.name,
                "windows_job_attached": bool(job is not None and job.is_open),
                "error": job_error,
            }
            if os.name == "nt" and not (job is not None and job.is_open):
                warnings.append(
                    f"Windows Job Object process-tree isolation is not active: {job_error or 'unattached'}"
                )
        except (OSError, RuntimeError) as exc:
            errors.append(str(exc))

        report["ok"] = not errors
        if warnings:
            report["warnings"] = warnings
        if errors:
            report["errors"] = errors
        return report

    @contextmanager
    def _thread_turn_lock(self, thread_id: str | None) -> Iterator[None]:
        if not thread_id:
            yield
            return
        with self._state_lock:
            lock = self._thread_locks.get(thread_id)
            if lock is None:
                lock = self._thread_locks[thread_id] = threading.Lock()
            self._thread_lock_users[thread_id] = self._thread_lock_users.get(thread_id, 0) + 1
        try:
            with lock:
                yield
        finally:
            with self._state_lock:
                self._thread_lock_users[thread_id] -= 1
                if not self._thread_lock_users[thread_id]:
                    del self._thread_lock_users[thread_id]
                    if thread_id not in self._threads:
                        self._thread_locks.pop(thread_id, None)

    def _clear_threads_locked(self) -> None:
        self._threads.clear()
        for thread_id in self._thread_locks.keys() - self._thread_lock_users.keys():
            del self._thread_locks[thread_id]

    @contextmanager
    def _workspace_lock(
        self, cwd: str, enabled: bool, *, cancel_check: Callable[[], bool] | None = None,
        timeout_sec: float = WORKSPACE_LOCK_WAIT_SEC,
    ) -> Iterator[_WorkspaceLockLease | None]:
        if not enabled:
            yield None
            return
        key = canonical_workspace_root(cwd)
        with self._state_lock:
            lock, users = self._workspace_locks.get(key, (threading.Lock(), 0))
            self._workspace_locks[key] = (lock, users + 1)
        deadline = time.monotonic() + timeout_sec
        lease: _WorkspaceLockLease | None = None
        try:
            while True:
                if cancel_check is not None and cancel_check():
                    raise _JobCancelledError("Cancelled while waiting for the workspace write lock.")
                remaining = max(0.0, deadline - time.monotonic())
                if lock.acquire(timeout=min(remaining, LOCK_POLL_SEC)):
                    break
                if remaining <= 0:
                    raise TimeoutError(f"Timed out waiting for the workspace write lock: {key}")
            try:
                with ipc_lock(lock_path("workspace", key), cancel_check=cancel_check,
                              timeout_sec=max(0.0, deadline - time.monotonic())) as ipc_handle:
                    taint = read_workspace_taint(key) or ipc_handle.read_inline_taint()
                    if taint is not None:
                        taint_file = taint.get("path") or str(workspace_taint_path(key))
                        raise RuntimeError(
                            f"Workspace write is blocked after unconfirmed process-tree shutdown ({key}): "
                            f"{taint.get('reason') or 'unknown error'}. "
                            f"Inspect the workspace for surviving processes and clear '{taint_file}' before retrying."
                        )
                    lease = _WorkspaceLockLease(key, ipc_handle)
                    previous_lease = getattr(self._active_workspace_lease, "current", None)
                    self._active_workspace_lease.current = lease
                    try:
                        yield lease
                    finally:
                        self._active_workspace_lease.current = previous_lease
            finally:
                if lease is None or not lease.retained:
                    lock.release()
        finally:
            if lease is None or not lease.retained:
                with self._state_lock:
                    _, users = self._workspace_locks[key]
                    if users == 1:
                        del self._workspace_locks[key]
                    else:
                        self._workspace_locks[key] = (lock, users - 1)

    def _start_or_resume_thread(
        self,
        *,
        cwd: str,
        sandbox: str,
        model: str | None,
        reasoning_effort: str | None,
        thread_id: str | None,
        session_key: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        project = _extract_project_name(cwd)
        if thread_id:
            with self._state_lock:
                tracked = self._threads.get(thread_id)
                if tracked is not None and session_key and not tracked.get("session_key"):
                    tracked["session_key"] = session_key
            if tracked is not None:
                return thread_id, dict(tracked)
            try:
                resumed = self._request("thread/resume", {"threadId": thread_id}, timeout_sec=15.0)
                resumed_cwd = resumed.get("cwd") or cwd
                meta = {
                    "thread_id": thread_id,
                    "model": resumed.get("model"),
                    "reasoning_effort": resumed.get("reasoningEffort"),
                    "model_provider": resumed.get("modelProvider"),
                    "sandbox": (resumed.get("sandbox") or {}).get("type"),
                    "cwd": resumed_cwd,
                    "project": _extract_project_name(resumed_cwd),
                    "session_key": session_key,
                    "ephemeral": not self._persist_threads(),
                    "created_at": time.time(),
                    "last_used": time.time(),
                    "turn_count": 0,
                }
                with self._state_lock:
                    self._threads[thread_id] = meta
                return thread_id, dict(meta)
            except RuntimeError as exc:
                raise RuntimeError(
                    f"Thread '{thread_id}' is not active or could not be resumed: {exc}"
                ) from exc

        ephemeral = not self._persist_threads()
        params: dict[str, Any] = {
            "cwd": cwd,
            "sandbox": sandbox,
            "approvalPolicy": "never",
            "ephemeral": ephemeral,
        }
        if model:
            params["model"] = model
        if reasoning_effort:
            params["config"] = {"model_reasoning_effort": reasoning_effort}

        started = self._request("thread/start", params, timeout_sec=20.0)
        new_tid = (started.get("thread") or {}).get("id")
        if not new_tid:
            raise RuntimeError("Codex thread/start did not return a thread id.")

        started_cwd = started.get("cwd") or cwd
        meta = {
            "thread_id": new_tid,
            "model": started.get("model"),
            "reasoning_effort": started.get("reasoningEffort"),
            "model_provider": started.get("modelProvider"),
            "sandbox": (started.get("sandbox") or {}).get("type") or sandbox,
            "cwd": started_cwd,
            "project": _extract_project_name(started_cwd) or project,
            "session_key": session_key,
            "ephemeral": ephemeral,
            "created_at": time.time(),
            "last_used": time.time(),
            "turn_count": 0,
        }
        with self._state_lock:
            self._threads[new_tid] = meta
        return new_tid, dict(meta)

    def _execute_turn(
        self,
        *,
        prompt: str,
        cwd: str,
        sandbox: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
        thread_id: str | None = None,
        session_key: str | None = None,
        timeout_sec: float = 180.0,
        progress_cb: Any = None,
        milestone_cb: Any = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        if not os.path.isdir(cwd):
            raise ValueError(f"Working directory does not exist: {cwd}")

        if cancel_check is not None and cancel_check():
            raise _JobCancelledError
        self.ensure_started()
        t0 = time.monotonic()
        if cancel_check is not None and cancel_check():
            raise _JobCancelledError
        tid, meta = self._start_or_resume_thread(
            cwd=cwd,
            sandbox=sandbox,
            model=model,
            reasoning_effort=reasoning_effort,
            thread_id=thread_id,
            session_key=session_key,
        )

        with self._thread_turn_lock(tid if not thread_id else None):
            return self._run_turn(
                tid, meta, prompt, cwd, sandbox, model, reasoning_effort, timeout_sec, t0, progress_cb, milestone_cb,
                thread_id=thread_id, cancel_check=cancel_check,
            )

    def _run_turn(
        self,
        tid: str,
        meta: dict[str, Any],
        prompt: str,
        cwd: str,
        sandbox: str,
        model: str | None,
        reasoning_effort: str | None,
        timeout_sec: float,
        t0: float,
        progress_cb: Any,
        milestone_cb: Any,
        *,
        thread_id: str | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        effective_model = model or meta.get("model")
        effective_effort = reasoning_effort or meta.get("reasoning_effort")
        effective_sandbox = meta.get("sandbox")
        sandbox_type = {"read-only": "readOnly", "workspace-write": "workspaceWrite"}[sandbox]

        event_queue: Queue[dict[str, Any] | None] = Queue()
        with self._state_lock:
            self._thread_queues[tid] = event_queue
            stderr_tail = self._stderr_tail
            writing_proc = self._proc if sandbox_type == "workspaceWrite" else None
            writing_job = self._proc_job if writing_proc is not None else None
            writing_job_error = self._proc_job_error if writing_proc is not None else None

        turn_id: str | None = None
        write_may_be_running = False
        write_needs_tree_cleanup = False
        workspace_lease: _WorkspaceLockLease | None = (
            getattr(self._active_workspace_lease, "current", None) if sandbox_type == "workspaceWrite" else None
        )
        token_usage: dict[str, int] | None = None
        try:
            if progress_cb:
                progress_cb(tid, None, effective_model, effective_effort, "inProgress", "thread ready")
            turn_params: dict[str, Any] = {
                "threadId": tid,
                "input": [{"type": "text", "text": prompt}],
            }
            if thread_id or cwd != meta.get("cwd") or effective_sandbox not in {sandbox, sandbox_type}:
                policy = {"type": sandbox_type, "networkAccess": False}
                if sandbox_type == "workspaceWrite":
                    policy.update(writableRoots=[], excludeTmpdirEnvVar=False, excludeSlashTmp=False)
                turn_params.update(sandboxPolicy=policy, cwd=cwd, approvalPolicy="never")
            if model:
                turn_params["model"] = model
            if reasoning_effort:
                turn_params["effort"] = reasoning_effort

            if cancel_check is not None and cancel_check():
                raise _JobCancelledError
            if os.name == "nt" and writing_proc is not None and (writing_job is None or not writing_job.is_open):
                raise RuntimeError(
                    "Refusing workspace-write on Windows without an isolated Job Object: "
                    f"{writing_job_error or 'Codex app-server is not assigned to a Job Object.'}"
                )
            write_may_be_running = writing_proc is not None
            request_options = {"expected_proc": writing_proc} if sandbox_type == "workspaceWrite" else {}
            turn_res = self._request("turn/start", turn_params, timeout_sec=20.0, **request_options)
            turn_id = (turn_res.get("turn") or {}).get("id")
            if write_may_be_running and not turn_id:
                raise RuntimeError("Codex turn/start did not confirm the write turn id.")
            if "sandboxPolicy" in turn_params:
                effective_sandbox = sandbox_type
                with self._state_lock:
                    if tid in self._threads:
                        self._threads[tid].update(sandbox=effective_sandbox, cwd=cwd)
            if progress_cb:
                progress_cb(tid, turn_id, effective_model, effective_effort, "inProgress", "running")

            final_messages: list[str] = []
            all_messages: list[str] = []
            idle_timeout = max(10.0, float(timeout_sec))
            hard_cap = max(idle_timeout * 3.0, 3600.0)
            turn_started = time.monotonic()
            last_activity = turn_started
            last_step = "running"
            stop_deadline: float | None = None
            timeout_error: RuntimeError | None = None

            while True:
                now = time.monotonic()
                if stop_deadline is None:
                    idle_remaining = (last_activity + idle_timeout) - now
                    hard_remaining = (turn_started + hard_cap) - now
                    remaining = min(idle_remaining, hard_remaining)
                    if remaining <= 0:
                        self._try_interrupt(tid, turn_id, **request_options)
                        reason = (
                            f"Codex turn exceeded hard limit of {hard_cap:.0f}s"
                            if hard_remaining <= 0
                            else f"Codex turn timed out after {idle_timeout:.0f}s without progress"
                        )
                        timeout_error = RuntimeError(f"{reason} (thread_id={tid}, last_step={last_step}).")
                        if not write_may_be_running:
                            raise timeout_error
                        stop_deadline = time.monotonic() + TURN_STOP_GRACE_SEC
                    elif write_may_be_running and cancel_check is not None and cancel_check():
                        stop_deadline = now + TURN_STOP_GRACE_SEC
                if stop_deadline is not None:
                    remaining = stop_deadline - time.monotonic()
                    if remaining <= 0:
                        raise timeout_error or _JobCancelledError(
                            "Codex did not confirm interruption before the app-server was stopped."
                        )
                elif write_may_be_running:
                    remaining = min(remaining, 0.1)
                try:
                    event = event_queue.get(timeout=remaining)
                except Empty:
                    continue

                if event is None:
                    raise timeout_error or self._app_server_error("Codex app-server connection closed during turn.", stderr_tail)

                method = event.get("method")
                params = event.get("params") or {}
                if turn_id and params.get("turnId", turn_id) != turn_id:
                    continue
                item = params.get("item") or {}

                if method == "thread/tokenUsage/updated":
                    last_activity = time.monotonic()
                    tu = params.get("tokenUsage") or {}
                    normalized = _normalize_token_usage(tu.get("last") or tu.get("total"))
                    if normalized is not None:
                        token_usage = normalized
                elif method in {"item/started", "item/completed"}:
                    last_activity = time.monotonic()
                    kind = item.get("type")
                    if not kind:
                        continue
                    completed = method == "item/completed"
                    item_label = _ITEM_LABELS.get(kind, kind)
                    label = f"{'Completed' if completed else 'Started'} {item_label}"
                    if completed and kind == "agentMessage":
                        text = item.get("text") or ""
                        if text:
                            all_messages.append(text)
                            if item.get("phase") == "final_answer":
                                final_messages.append(text)
                            label = text[:200]
                    last_step = label[:120]
                    if progress_cb:
                        progress_cb(tid, turn_id, effective_model, effective_effort, "inProgress", label)
                    if milestone_cb:
                        milestone_cb(kind, label)
                elif method == "turn/completed":
                    turn = params.get("turn") or {}
                    if turn_id and turn.get("id") and turn.get("id") != turn_id:
                        continue
                    if write_may_be_running and turn_id not in (turn.get("id"), params.get("turnId")):
                        continue
                    status = turn.get("status")
                    if write_may_be_running and status not in {"completed", "interrupted", "failed"}:
                        raise RuntimeError(f"Codex reported an unknown terminal turn status: {status}")
                    write_may_be_running = False
                    if os.name == "nt" and writing_proc is not None and (
                        timeout_error is not None
                        or status == "interrupted"
                        or stop_deadline is not None
                        or (cancel_check is not None and cancel_check())
                    ):
                        write_needs_tree_cleanup = True
                    if timeout_error is not None:
                        raise timeout_error
                    if status == "interrupted":
                        raise _JobCancelledError("Codex turn was interrupted.")
                    if status != "completed":
                        err = turn.get("error") or status
                        raise RuntimeError(f"Codex turn did not complete cleanly: {err}")

                    output_text = "\n\n".join(final_messages or all_messages).strip()
                    if not output_text:
                        raise RuntimeError("Codex completed the turn without returning any text.")

                    with self._state_lock:
                        if tid in self._threads:
                            self._threads[tid]["model"] = effective_model
                            self._threads[tid]["reasoning_effort"] = effective_effort
                            self._threads[tid]["last_used"] = time.time()
                            self._threads[tid]["turn_count"] = self._threads[tid].get("turn_count", 0) + 1

                    return {
                        "status": "completed",
                        "thread_id": tid,
                        "turn_id": turn.get("id") or turn_id,
                        "model": effective_model,
                        "reasoning_effort": effective_effort,
                        "sandbox": effective_sandbox or sandbox,
                        "cwd": cwd,
                        "duration_ms": int((time.monotonic() - t0) * 1000),
                        "token_usage": token_usage,
                        "text": output_text,
                    }
        finally:
            try:
                if write_may_be_running or write_needs_tree_cleanup:
                    try:
                        with self._lifecycle_lock:
                            if self._proc is writing_proc:
                                _LOG.warning(
                                    "Stopping Codex app-server %s (tree_cleanup=%s) before releasing workspace lock.",
                                    writing_proc.pid,
                                    write_needs_tree_cleanup,
                                )
                                self._terminate_proc_locked()
                        if writing_job is not None and not writing_job.verified_exited:
                            try:
                                writing_job.terminate_and_wait(timeout_sec=10.0)
                            finally:
                                writing_job.close()
                            if writing_proc is not None and writing_proc.poll() is None:
                                writing_proc.wait(timeout=5)
                    except Exception as exc:
                        if workspace_lease is not None:
                            workspace_lease.mark_tainted(str(exc))
                        else:
                            try:
                                write_workspace_taint(canonical_workspace_root(cwd), str(exc))
                            except OSError as taint_exc:
                                _LOG.error("Failed to persist workspace taint marker for %s: %s", cwd, taint_exc)
                        raise RuntimeError(f"Could not verify Codex process-tree shutdown: {exc}") from exc
            finally:
                with self._state_lock:
                    if self._thread_queues.get(tid) is event_queue:
                        self._thread_queues.pop(tid)

    def _try_interrupt(
        self, thread_id: str, turn_id: str | None, *, expected_proc: subprocess.Popen[str] | None = None,
    ) -> str | None:
        if not turn_id:
            return
        try:
            request_options = {"expected_proc": expected_proc} if expected_proc is not None else {}
            self._request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id}, timeout_sec=5.0, **request_options)
        except RuntimeError as exc:
            return f"Cancellation not confirmed: {exc}"
        return None

    def ask(
        self,
        *,
        prompt: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
        thread_id: str | None = None,
        session_key: str | None = None,
        cwd: str | None = None,
        timeout_sec: float | None = None,
        sync_wait_sec: float | None = None,
        progress_hook: Callable[[str], None] | None = None,
        deadline: float | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        route = self.providers.resolve_route(model, thread_id)
        explicit_cwd = bool(isinstance(cwd, str) and cwd.strip())
        wait_sec = _resolve_sync_wait(sync_wait_sec)
        if deadline is None:
            deadline = time.monotonic() + wait_sec
        job, event, sink = self._launch_job(
            mode="ask", tool="codex_ask", prompt=prompt, cwd=cwd or self._get_ask_cwd(),
            sandbox="read-only", model=model, reasoning_effort=reasoning_effort,
            thread_id=thread_id, session_key=session_key, timeout_sec=_resolve_timeout(timeout_sec, 600.0),
            progress_hook=progress_hook, external_route=route, enable_tools=explicit_cwd,
        )
        return self._wait_for_job(
            job, event, sink, wait_sec, deadline,
            handoff=True, cancel_token=cancel_token, cancel_job_on_cancel=True,
        )

    def run_task(
        self,
        *,
        prompt: str,
        cwd: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
        sandbox: str = "workspace-write",
        thread_id: str | None = None,
        session_key: str | None = None,
        timeout_sec: float | None = None,
        progress_cb: Any = None,
        milestone_cb: Any = None,
        sync_wait_sec: float | None = None,
        progress_hook: Callable[[str], None] | None = None,
        deadline: float | None = None,
        cancel_token: CancellationToken | None = None,
        native_background: bool | None = None,
    ) -> dict[str, Any]:
        route = self.providers.resolve_route(model, thread_id)
        if route is not None and sandbox == "workspace-write" and not self.settings.get_bool("allow_external_workspace_write", True):
            raise ValueError("Third-party workspace-write is disabled in Settings (allow_external_workspace_write).")
        if native_background is None:
            resolved_native_bg, _ = should_use_native_background(
                client_info=self.get_client_info(),
                progress_token=None,
            )
        else:
            resolved_native_bg = bool(native_background)
        native_bg = sync_wait_sec is None and resolved_native_bg
        wait_sec: float | None = None if native_bg else _resolve_sync_wait(sync_wait_sec)
        if deadline is None and wait_sec is not None:
            deadline = time.monotonic() + wait_sec
        job, event, sink = self._launch_job(
            mode="task", tool="codex_run_task", prompt=prompt, cwd=cwd, sandbox=sandbox,
            model=model, reasoning_effort=reasoning_effort, thread_id=thread_id, session_key=session_key,
            timeout_sec=_resolve_timeout(timeout_sec, 900.0), progress_hook=progress_hook,
            progress_cb=progress_cb, milestone_cb=milestone_cb, external_route=route, enable_tools=True,
        )
        return self._wait_for_job(
            job, event, sink, wait_sec, deadline,
            handoff=True, cancel_token=cancel_token, cancel_job_on_cancel=True,
        )

    def start_task(
        self,
        *,
        prompt: str,
        cwd: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        sandbox: str = "workspace-write",
        thread_id: str | None = None,
        session_key: str | None = None,
        timeout_sec: float | None = None,
    ) -> dict[str, Any]:
        route = self.providers.resolve_route(model, thread_id)
        if route is not None and sandbox == "workspace-write" and not self.settings.get_bool("allow_external_workspace_write", True):
            raise ValueError("Third-party workspace-write is disabled in Settings (allow_external_workspace_write).")
        explicit_cwd = bool(isinstance(cwd, str) and cwd.strip())
        if cwd is None:
            if sandbox == "workspace-write":
                raise ValueError("cwd is required when sandbox is 'workspace-write'")
            if sandbox == "read-only":
                cwd = self._get_ask_cwd()
        job, _, _ = self._launch_job(
            mode="task", tool="codex_start_task", prompt=prompt, cwd=cwd, sandbox=sandbox,
            model=model, reasoning_effort=reasoning_effort, thread_id=thread_id, session_key=session_key,
            timeout_sec=_resolve_timeout(timeout_sec, 1800.0),
            external_route=route, enable_tools=(sandbox == "workspace-write" or explicit_cwd),
        )
        with self._state_lock:
            return {
                "job_id": job["job_id"], "status": "running", "cwd": cwd, "sandbox": sandbox,
                "model": job["model"], "reasoning_effort": job["reasoning_effort"], "thread_id": job["thread_id"],
                "session_key": job.get("session_key"),
                "progress_note": "starting", "steps": [], "next_action": self._job_next_action(job["job_id"]),
            }

    def _launch_job(
        self, *, mode: str, tool: str, prompt: str, cwd: str | None, sandbox: str,
        model: str | None, reasoning_effort: str | None, thread_id: str | None, timeout_sec: float,
        session_key: str | None = None,
        progress_hook: Callable[[str], None] | None = None, progress_cb: Any = None, milestone_cb: Any = None,
        external_route: tuple[dict[str, Any], str] | None = None,
        enable_tools: bool = False,
    ) -> tuple[dict[str, Any], threading.Event, object]:
        if sandbox not in {"read-only", "workspace-write"}:
            raise ValueError("sandbox must be 'read-only' or 'workspace-write'.")
        if cwd is None or not os.path.isdir(cwd):
            raise ValueError(f"Working directory does not exist: {cwd}")
        if sandbox == "workspace-write":
            require_git = is_require_git_write_enabled(
                setting_value=self.settings.get_bool("require_git_for_write", False),
            )
            validate_workspace_write(cwd, require_git=require_git)
        if self._stopping.is_set():
            raise RuntimeError("Codex MCP is shutting down.")
        defaults = read_codex_defaults()
        if not self._job_slots.acquire(blocking=False):
            raise RuntimeError("Task capacity reached (16); wait for a task to finish.")
        job_id = uuid.uuid4().hex[:10]
        done_event = threading.Event()
        sink = object()
        normalized_session_key = session_key.strip() if isinstance(session_key, str) and session_key.strip() else None
        project = _extract_project_name(cwd)
        if external_route is not None:
            ext_provider, ext_model = external_route
            provider_id = ext_provider["id"]
            provider_kind = ext_provider.get("kind", "relay")
            init_model: str | None = f"{provider_id}/{ext_model}"
            init_effort: str | None = "reasoning" if "reasoner" in ext_model.lower() or ext_model.lower().endswith("-r1") else "standard"
        else:
            provider_id = "codex"
            provider_kind = "official"
            init_model = model or defaults.get("default_model")
            init_effort = reasoning_effort or defaults.get("default_reasoning_effort")

        scope_key = (
            self._session_scope_key(provider_id, cwd, normalized_session_key)
            if normalized_session_key
            else None
        )
        if not thread_id and scope_key:
            with self._state_lock:
                candidate = self._session_threads.get(scope_key)
                if candidate:
                    still_active = (
                        self.providers.has_thread(candidate)
                        if candidate.startswith("ext-")
                        else candidate in self._threads
                    )
                    if still_active:
                        thread_id = candidate
                    else:
                        self._session_threads.pop(scope_key, None)

        job: dict[str, Any] = {
            "job_id": job_id, "tool": tool, "status": "running", "cwd": cwd, "sandbox": sandbox,
            "provider": provider_id, "provider_kind": provider_kind,
            "project": project, "session_key": normalized_session_key,
            "model": init_model,
            "reasoning_effort": init_effort,
            "thread_id": thread_id, "turn_id": None, "started_at": time.monotonic(),
            "progress_note": "starting", "steps": [], "result": None, "error": None,
            **current_job_owner(),
        }
        call_id = job["call_id"] = self.telemetry.start_call(
            tool=tool, model=job["model"], reasoning_effort=job["reasoning_effort"], sandbox=sandbox,
            cwd=cwd, prompt=prompt, thread_id=thread_id, job_id=job_id,
            provider=provider_id, provider_kind=provider_kind,
            project=project, session_key=normalized_session_key,
        )
        with self._state_lock:
            self._jobs[job_id] = job
            self._job_events[job_id] = done_event
            try:
                update_job_records(self._jobs_path, job)
            except RuntimeError as exc:
                del self._jobs[job_id]
                del self._job_events[job_id]
                self._job_slots.release()
                self._flush_telemetry_finish({"call_id": call_id, "status": "failed", "error": str(exc)})
                raise
            if progress_hook is not None:
                self._job_progress_sinks[job_id] = {sink: progress_hook}

        def on_progress(tid: str, turn_id: str | None, m: str | None, e: str | None, st: str, note: str | None) -> None:
            with self._state_lock:
                first_turn_id = bool(turn_id and not job["turn_id"])
                if turn_id:
                    job["turn_id"] = turn_id
                cancelled = job["status"] in {"cancelling", "cancelled"}
                job["thread_id"] = tid
                if not cancelled:
                    if m:
                        job["model"] = m
                    if e:
                        job["reasoning_effort"] = e
                    if note:
                        job["progress_note"] = note
                    hooks = tuple(self._job_progress_sinks.get(job_id, {}).values())
            if cancelled:
                if first_turn_id:
                    error = self._try_interrupt(tid, turn_id)
                    if error:
                        with self._state_lock:
                            job["error"] = error
                return
            self.telemetry.update_call(call_id, thread_id=tid, model=m, reasoning_effort=e, progress_note=note)
            if progress_cb:
                progress_cb(tid, turn_id, m, e, st, note)
            if note:
                for hook in hooks:
                    try:
                        hook(note)
                    except Exception:
                        # A failed notification must not abort the turn.
                        continue

        def on_milestone(kind: str, label: str) -> None:
            with self._state_lock:
                if job["status"] != "running":
                    return
                steps = job["steps"]
                steps.append({"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "kind": kind, "label": label})
                del steps[:-12]
            self.telemetry.record_step(call_id, kind, label)
            if milestone_cb:
                milestone_cb(kind, label)

        def is_cancelled() -> bool:
            with self._state_lock:
                return self._stopping.is_set() or job["status"] in {"cancelling", "cancelled"}

        writes_workspace = mode == "task" and sandbox == "workspace-write"

        def worker() -> None:
            payload: dict[str, Any] | None = None
            try:
                try:
                    with (
                        self._workspace_lock(cwd, writes_workspace, cancel_check=is_cancelled,
                                             timeout_sec=min(timeout_sec, WORKSPACE_LOCK_WAIT_SEC)),
                        self._thread_turn_lock(thread_id),
                    ):
                        if is_cancelled():
                            raise _JobCancelledError
                        if mode == "task":
                            before_map = get_git_status_map(cwd)
                            if is_cancelled():
                                raise _JobCancelledError
                        if external_route is not None:
                            ext_provider, ext_model = external_route
                            result = self.providers.execute_ask(
                                provider=ext_provider, model_id=ext_model, prompt=prompt,
                                thread_id=thread_id, cwd=cwd, project=project, session_key=normalized_session_key,
                                sandbox=sandbox, enable_tools=enable_tools,
                                allow_run_command=self.settings.get_bool("allow_external_run_command", True),
                                timeout_sec=timeout_sec, progress_cb=on_progress, milestone_cb=on_milestone,
                                cancel_check=is_cancelled,
                            )
                        else:
                            result = self._execute_turn(
                                prompt=prompt, cwd=cwd, sandbox=sandbox, model=model, reasoning_effort=reasoning_effort,
                                thread_id=thread_id, session_key=normalized_session_key, timeout_sec=timeout_sec,
                                progress_cb=on_progress, milestone_cb=on_milestone, cancel_check=is_cancelled,
                            )
                        if scope_key and isinstance(result.get("thread_id"), str):
                            with self._state_lock:
                                self._session_threads[scope_key] = result["thread_id"]
                        if normalized_session_key:
                            result.setdefault("session_key", normalized_session_key)
                        if mode == "task":
                            result.update(compute_git_delta(cwd, before_map))
                        with self._state_lock:
                            payload = self._finish_job_locked(job, "completed", result=result)
                except (_JobCancelledError, InterruptedError) as exc:
                    with self._state_lock:
                        payload = self._finish_job_locked(job, "cancelled", exception=exc)
                except Exception as exc:
                    with self._state_lock:
                        payload = self._finish_job_locked(job, "failed", exception=exc)
                finally:
                    self._job_slots.release()
                self._flush_telemetry_finish(payload)
            finally:
                with self._state_lock:
                    self._worker_threads.pop(threading.current_thread(), None)

        worker_thread = threading.Thread(target=worker, daemon=True)
        try:
            with self._state_lock:
                if self._stopping.is_set():
                    raise _JobCancelledError("Codex MCP is shutting down.")
                self._worker_threads[worker_thread] = writes_workspace
                worker_thread.start()
        except Exception as exc:
            with self._state_lock:
                self._worker_threads.pop(worker_thread, None)
                status = "cancelled" if isinstance(exc, _JobCancelledError) else "failed"
                payload = self._finish_job_locked(job, status, exception=exc)
            self._job_slots.release()
            self._flush_telemetry_finish(payload)
        return job, done_event, sink

    def _finish_job_locked(
        self, job: dict[str, Any], status: str, *, result: dict[str, Any] | None = None,
        exception: Exception | None = None,
    ) -> dict[str, Any] | None:
        if job["status"] not in {"running", "cancelling"}:
            return None
        job_id = job["job_id"]
        job["finished_at"] = time.monotonic()
        job.update(status=status, result=result, error=str(exception) if exception is not None else None, exception=exception)
        fields = result or {}
        for key in ("model", "reasoning_effort", "thread_id", "turn_id"):
            if key in fields:
                job[key] = fields[key]
        self._job_progress_sinks.pop(job_id, None)
        self._finished_jobs.append(job_id)
        if len(self._finished_jobs) > MAX_FINISHED_JOBS:
            oldest = self._finished_jobs.popleft()
            del self._jobs[oldest]
            del self._job_events[oldest]
        self._job_events[job_id].set()
        self._job_cond.notify_all()
        try:
            update_job_records(self._jobs_path, job)
        except RuntimeError as exc:
            job["error"] = str(exc)
            _LOG.warning("Task %s finished but its record could not be saved: %s", job_id, exc)
        return {
            "call_id": job["call_id"], "status": status, "model": fields.get("model"),
            "provider": fields.get("provider") or job.get("provider") or "codex",
            "provider_kind": fields.get("provider_kind") or job.get("provider_kind") or "official",
            "project": job.get("project") or _extract_project_name(fields.get("cwd") or job.get("cwd")),
            "session_key": fields.get("session_key") or job.get("session_key"),
            "reasoning_effort": fields.get("reasoning_effort"), "sandbox": fields.get("sandbox"),
            "cwd": fields.get("cwd"), "thread_id": fields.get("thread_id"),
            "duration_ms": fields.get("duration_ms", 0) if result is not None else self._job_elapsed_ms(job),
            "token_usage": fields.get("token_usage"), "tool_calls_count": fields.get("tool_calls_count") or 0,
            "summary_preview": fields.get("text", ""),
            "changed_files": fields.get("changed_files"), "diff_stat": fields.get("diff_stat", ""), "error": job["error"],
        }

    def _flush_telemetry_finish(self, payload: dict[str, Any] | None) -> None:
        if payload is not None:
            try:
                self.telemetry.finish_call(**payload)
            except Exception:
                pass

    @staticmethod
    def _job_elapsed_ms(job: dict[str, Any]) -> int:
        now = time.monotonic()
        return max(0, int((job.get("finished_at", now) - job.get("started_at", now)) * 1000))

    @staticmethod
    def _job_next_action(job_id: str) -> str:
        return (
            f"Task is still running in the background. Call codex_task_status(job_id='{job_id}', wait_sec=120) "
            "to wait for completion without hitting the 180s MCP timeout."
        )

    def _job_snapshot_locked(self, job: dict[str, Any]) -> dict[str, Any]:
        keys = ("job_id", "status", "model", "reasoning_effort", "sandbox", "thread_id", "turn_id", "cwd",
                "progress_note", "result", "error")
        snapshot = {key: job.get(key) for key in keys}
        snapshot["elapsed_ms"] = self._job_elapsed_ms(job)
        snapshot["steps"] = [dict(step) for step in job.get("steps", [])]
        if job["status"] in ACTIVE_JOB_STATES:
            snapshot["next_action"] = self._job_next_action(job["job_id"])
        return snapshot

    def _wait_for_job(
        self, job: dict[str, Any], event: threading.Event, sink: object, wait_sec: float | None,
        deadline: float | None, *, handoff: bool = False,
        cancel_token: CancellationToken | None = None, cancel_job_on_cancel: bool = False,
    ) -> dict[str, Any]:
        unsubscribe = None
        if cancel_token is not None:
            job_id = job["job_id"]
            def _on_cancel() -> None:
                with self._job_cond:
                    self._job_cond.notify_all()
                if cancel_job_on_cancel:
                    try:
                        self.cancel_task(job_id)
                    except Exception:
                        pass
            unsubscribe = cancel_token.on_cancel(_on_cancel)
        try:
            if cancel_token is None:
                if wait_sec is None:
                    event.wait()
                else:
                    rem = wait_sec if deadline is None else min(wait_sec, deadline - time.monotonic())
                    event.wait(timeout=max(0.0, rem))
            else:
                end_at = None if wait_sec is None else (
                    time.monotonic() + wait_sec if deadline is None else min(time.monotonic() + wait_sec, deadline)
                )
                with self._job_cond:
                    while not event.is_set() and not cancel_token.is_cancelled:
                        if end_at is None:
                            self._job_cond.wait()
                        else:
                            rem = end_at - time.monotonic()
                            if rem <= 0.0:
                                break
                            self._job_cond.wait(timeout=rem)
            if cancel_token is not None and cancel_token.is_cancelled and handoff:
                raise RuntimeError("Task was cancelled.")
            with self._state_lock:
                if not handoff:
                    return self._job_snapshot_locked(job)
                if job["status"] == "completed":
                    return job["result"]
                if job["status"] in {"failed", "interrupted"}:
                    raise job.get("exception") or RuntimeError(job["error"] or "Task interrupted.")
                if job["status"] == "cancelled":
                    raise RuntimeError("Task was cancelled.")
                snapshot = self._job_snapshot_locked(job)
                for key in ("result", "error", "turn_id"):
                    del snapshot[key]
                return {**snapshot, "handoff": True, "tool": job["tool"]}
        finally:
            if unsubscribe is not None:
                unsubscribe()
            with self._state_lock:
                job_id = job["job_id"]
                sinks = self._job_progress_sinks.get(job_id)
                if sinks is not None:
                    sinks.pop(sink, None)
                    if not sinks:
                        del self._job_progress_sinks[job_id]

    def task_status(
        self, job_id: str, *, wait_sec: float = 0.0, progress_hook: Callable[[str], None] | None = None,
        deadline: float | None = None, cancel_token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        wait_sec = _validate_wait(wait_sec, "wait_sec")
        if deadline is None:
            deadline = time.monotonic() + wait_sec
        sink = object()
        with self._state_lock:
            job = self._jobs.get(job_id)
            if job is not None:
                if wait_sec == 0 or job["status"] not in ACTIVE_JOB_STATES:
                    return self._job_snapshot_locked(job)
                event = self._job_events[job_id]
                if progress_hook is not None:
                    self._job_progress_sinks.setdefault(job_id, {})[sink] = progress_hook
        if job is None:
            wake = threading.Event()
            unsubscribe = cancel_token.on_cancel(wake.set) if cancel_token is not None else None
            try:
                while True:
                    job = self._read_job(job_id)
                    remaining = deadline - time.monotonic()
                    if wait_sec == 0 or job["status"] not in ACTIVE_JOB_STATES or remaining <= 0 or wake.is_set():
                        return self._job_snapshot_locked(job)
                    wake.wait(min(remaining, 0.25))
            finally:
                if unsubscribe is not None:
                    unsubscribe()
        return self._wait_for_job(job, event, sink, wait_sec, deadline, cancel_token=cancel_token)

    def cancel_task(self, job_id: str) -> dict[str, Any]:
        with self._state_lock:
            job = self._jobs.get(job_id)
            if job is not None:
                if job["status"] != "running":
                    return self._job_snapshot_locked(job)
                tid, turn_id = job["thread_id"], job["turn_id"]
                job["status"] = "cancelling"
                try:
                    update_job_records(self._jobs_path, job)
                except RuntimeError as exc:
                    _LOG.warning("Task %s cancellation could not be saved: %s", job_id, exc)
        if job is None:
            remote_job = self._read_job(job_id)
            if remote_job["status"] in ACTIVE_JOB_STATES:
                raise RuntimeError("Cancel the task through the MCP service that started it.")
            return self._job_snapshot_locked(remote_job)
        if tid and turn_id:
            error = self._try_interrupt(tid, turn_id)
            if error:
                with self._state_lock:
                    if job["status"] == "cancelling":
                        job["error"] = error
        return self.task_status(job_id)

    def _drop_session_mappings_locked(self, thread_ids: set[str]) -> None:
        if not thread_ids:
            return
        stale_keys = [k for k, tid in self._session_threads.items() if tid in thread_ids]
        for k in stale_keys:
            self._session_threads.pop(k, None)

    def manage_threads(
        self, action: str, thread_id: str | None = None, project: str | None = None,
    ) -> dict[str, Any]:
        if action == "list":
            with self._state_lock:
                threads = [
                    {
                        **dict(v),
                        "project": v.get("project") or _extract_project_name(v.get("cwd")),
                        "provider": "codex",
                        "provider_name": "Official Codex",
                        "provider_kind": "official",
                    }
                    for v in self._threads.values()
                ]
            threads.extend(self.providers.list_threads())
            return {"action": "list", "count": len(threads), "threads": threads}

        if action == "close":
            if not thread_id:
                raise ValueError("thread_id is required when action is 'close'.")
            if thread_id.startswith("ext-"):
                closed = self.providers.close_thread(thread_id)
                if closed:
                    with self._state_lock:
                        self._drop_session_mappings_locked({thread_id})
                return {
                    "action": "close",
                    "thread_id": thread_id,
                    "closed": closed,
                }
            with self._state_lock:
                removed = self._threads.pop(thread_id, None)
                self._drop_session_mappings_locked({thread_id})
                if thread_id not in self._thread_lock_users:
                    self._thread_locks.pop(thread_id, None)
            return {
                "action": "close",
                "thread_id": thread_id,
                "closed": removed is not None,
            }

        if action == "close_project":
            target = (project or "").strip()
            if not target:
                raise ValueError("project is required when action is 'close_project'.")
            closed_ids: list[str] = []
            with self._state_lock:
                for tid, meta in list(self._threads.items()):
                    pname = meta.get("project") or _extract_project_name(meta.get("cwd"))
                    if pname == target:
                        self._threads.pop(tid, None)
                        closed_ids.append(tid)
                        if tid not in self._thread_lock_users:
                            self._thread_locks.pop(tid, None)
            closed_ids.extend(self.providers.close_project_threads(target))
            with self._state_lock:
                self._drop_session_mappings_locked(set(closed_ids))
            return {
                "action": "close_project",
                "project": target,
                "closed_count": len(closed_ids),
                "closed_thread_ids": closed_ids,
            }

        if action == "reset":
            with self._lifecycle_lock:
                self._terminate_proc_locked()
                with self._state_lock:
                    cleared_ids = set(self._threads.keys())
                    cleared = len(cleared_ids)
                    self._clear_threads_locked()
                    self._drop_session_mappings_locked(cleared_ids)
            return {"action": "reset", "cleared_threads": cleared}

        raise ValueError("action must be one of: 'list', 'close', 'close_project', 'reset'.")

    def manage_providers(
        self,
        action: str,
        *,
        provider_id: str | None = None,
        enabled: bool | None = None,
        provider: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.providers.manage(action, provider_id=provider_id, enabled=enabled, provider=provider)

    def manage_settings(
        self,
        action: str,
        *,
        values: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if action == "get":
            return {"action": "get", **self.settings.get_all()}
        if action == "update":
            return {"action": "update", **self.settings.update(values or {})}
        raise ValueError("action must be one of: 'get', 'update'.")

    def get_telemetry(
        self,
        limit: int = 50,
        *,
        since_seq: int | None = None,
        wait_ms: int = 0,
        cancel_token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        if since_seq is not None and wait_ms > 0:
            self.telemetry.wait_for_change(
                since_seq,
                timeout_sec=wait_ms / 1000.0,
                cancel_token=cancel_token,
            )
        defaults = read_codex_defaults()
        exe_path: str | None = None
        try:
            exe_path = self.codex_exe
        except FileNotFoundError:
            exe_path = None
        snap = self.telemetry.get_snapshot(
            limit=limit,
            defaults={
                "default_model": defaults.get("default_model"),
                "default_reasoning_effort": defaults.get("default_reasoning_effort"),
                "codex_exe": exe_path,
            },
        )
        cached_quota = self.get_cached_rate_limits()
        if cached_quota is not None:
            snap["quota"] = cached_quota
        return snap

    def clear_telemetry(self) -> dict[str, Any]:
        return self.telemetry.clear()

    def _load_quota_disk_cache(self) -> None:
        try:
            if not self._quota_cache_path.is_file():
                return
            data = json.loads(self._quota_cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("available"):
                age = max(0.0, time.time() - float(data.get("fetched_at") or 0))
                self._quota_cache = (time.monotonic() - age, data)
        except (OSError, ValueError):
            pass

    def _save_quota_disk_cache(self, payload: dict[str, Any]) -> None:
        if not payload.get("available"):
            return
        try:
            self._quota_cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._quota_cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def get_cached_rate_limits(self) -> dict[str, Any] | None:
        if self._allow_api_key():
            return {
                "available": False,
                "mode": "api_key",
                "reason": "API Key billing mode has no 5h/weekly subscription window.",
                "primary": None,
                "secondary": None,
                "plan_type": None,
                "reset_credits_available": 0,
            }
        with self._state_lock:
            cached = self._quota_cache
        return dict(cached[1]) if cached is not None else None

    def _fetch_rate_limits_live(self) -> dict[str, Any]:
        now = time.monotonic()
        try:
            self.ensure_started()
            raw = self._request("account/rateLimits/read", {}, timeout_sec=15.0)
            rl = raw.get("rateLimits") or {}
            primary = rl.get("primary") or None
            secondary = rl.get("secondary") or None
            reset_credits = raw.get("rateLimitResetCredits") or {}

            def _fmt_window(win: dict[str, Any] | None) -> dict[str, Any] | None:
                if not isinstance(win, dict):
                    return None
                used = int(win.get("usedPercent") or 0)
                return {
                    "used_percent": max(0, min(100, used)),
                    "remaining_percent": max(0, min(100, 100 - used)),
                    "window_minutes": int(win.get("windowDurationMins") or 0),
                    "resets_at": win.get("resetsAt"),
                }

            payload: dict[str, Any] = {
                "available": bool(primary or secondary),
                "mode": "chatgpt_official",
                "ordinary_usage_allowed": bool(raw.get("ordinaryUsageAllowed", True)),
                "plan_type": rl.get("planType") or self._account.get("planType"),
                "primary": _fmt_window(primary),
                "secondary": _fmt_window(secondary),
                "reset_credits_available": int(reset_credits.get("availableCount") or 0),
                "fetched_at": int(time.time()),
            }
        except (OSError, RuntimeError) as exc:
            payload = {
                "available": False,
                "mode": "unavailable",
                "reason": str(exc),
                "primary": None,
                "secondary": None,
                "plan_type": self._account.get("planType"),
                "reset_credits_available": 0,
            }

        with self._state_lock:
            if payload.get("available") or self._quota_cache is None:
                self._quota_cache = (now, payload)
        self._save_quota_disk_cache(payload)
        return dict(payload)

    def get_rate_limits(self, *, force: bool = False) -> dict[str, Any]:
        """Read official 5h/weekly rate limits (plus optional DeepSeek balance when enabled)."""
        ds_holder: dict[str, Any] = {}
        ds_thread: threading.Thread | None = None
        if self.settings.get_bool("show_deepseek_balance", True):
            def _fetch_ds() -> None:
                try:
                    ds_holder["balance"] = self.providers.get_deepseek_balance()
                except Exception as exc:
                    ds_holder["balance"] = {"available": False, "configured": False, "reason": str(exc)}
            ds_thread = threading.Thread(target=_fetch_ds, daemon=True)
            ds_thread.start()

        def _attach_ds(payload: dict[str, Any]) -> dict[str, Any]:
            if ds_thread is not None:
                ds_thread.join(timeout=13.0)
                if "balance" in ds_holder:
                    payload["deepseek_balance"] = ds_holder["balance"]
            return payload

        now = time.monotonic()
        if self._allow_api_key():
            return _attach_ds(self.get_cached_rate_limits() or {})

        with self._state_lock:
            cached = self._quota_cache
            refreshing = self._quota_refreshing

        if not force and cached is not None:
            age = now - cached[0]
            if age < 60.0:
                return _attach_ds(dict(cached[1]))
            # Stale-While-Revalidate: return cached immediately and refresh asynchronously
            if not refreshing:
                with self._state_lock:
                    self._quota_refreshing = True

                def _bg_refresh() -> None:
                    try:
                        self._fetch_rate_limits_live()
                    finally:
                        with self._state_lock:
                            self._quota_refreshing = False

                threading.Thread(target=_bg_refresh, daemon=True).start()
            return _attach_ds(dict(cached[1]))

        return _attach_ds(self._fetch_rate_limits_live())
