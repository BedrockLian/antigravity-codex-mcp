"""Persistent job history shared by MCP service processes."""

import json
import os
from pathlib import Path
from typing import Any

from .file_state import atomic_write_text, ipc_lock, state_lock_path


ACTIVE_JOB_STATES = frozenset({"queued", "running", "cancelling"})
MAX_FINISHED_JOBS = 200
_RESTART_ERROR = "Service restarted; execution outcome is unknown. Inspect the workspace before retrying."


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel.CloseHandle.restype = wintypes.BOOL
    _kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    _kernel.GetProcessTimes.restype = wintypes.BOOL
    _kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel.WaitForSingleObject.restype = wintypes.DWORD

    def process_creation_time(pid: int) -> int | None:
        query_limited_information = 0x1000
        synchronize = 0x100000
        handle = _kernel.OpenProcess(query_limited_information | synchronize, False, pid)
        if not handle:
            error = ctypes.get_last_error()
            if error == 87:  # ERROR_INVALID_PARAMETER for a missing positive PID.
                raise ProcessLookupError(pid)
            raise ctypes.WinError(error)
        try:
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            wait = _kernel.WaitForSingleObject(handle, 0)
            if wait == 0:  # WAIT_OBJECT_0, the process has exited.
                raise ProcessLookupError(pid)
            if wait != 258:  # WAIT_TIMEOUT, the process is still live.
                raise ctypes.WinError(ctypes.get_last_error())
            if not _kernel.GetProcessTimes(handle, created, exited, kernel, user):
                raise ctypes.WinError(ctypes.get_last_error())
            return (created.dwHighDateTime << 32) | created.dwLowDateTime
        finally:
            _kernel.CloseHandle(handle)
else:
    def process_creation_time(pid: int) -> int | None:
        # POSIX has no portable process creation-time API in the standard library.
        os.kill(pid, 0)
        return None


def current_job_owner() -> dict[str, int | None]:
    pid = os.getpid()
    try:
        created_at = process_creation_time(pid)
    except OSError:
        created_at = None
    return {"owner_pid": pid, "owner_created_at": created_at}


def update_job_records(path: Path, update: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Read the latest records and persist recovery or one job's update under one lock."""
    try:
        with ipc_lock(state_lock_path("jobs", path)):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                raw = []
            if not isinstance(raw, list):
                raise ValueError("expected a list of task records")
            records = {record["job_id"]: record for record in raw}
            changed = False
            if update is None:
                changed = _recover_exit(records)
            else:
                job_id = update["job_id"]
                previous = records.get(job_id)
                if previous is None or previous["status"] in ACTIVE_JOB_STATES:
                    if previous is not None and update["status"] not in ACTIVE_JOB_STATES:
                        del records[job_id]  # Keep terminal jobs ordered by completion.
                    records[job_id] = {key: value for key, value in update.items() if key != "exception"}
                    changed = True
            finished = [job_id for job_id, record in records.items() if record["status"] not in ACTIVE_JOB_STATES]
            for job_id in finished[:-MAX_FINISHED_JOBS]:
                del records[job_id]
                changed = True
            if changed:
                atomic_write_text(path, json.dumps(list(records.values()), ensure_ascii=False))
            return records
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise RuntimeError(f"Cannot access task records: {exc}") from exc


def _recover_exit(records: dict[str, dict[str, Any]]) -> bool:
    observations: dict[int, tuple[bool, int | None]] = {}
    interrupted = []
    for job_id, record in records.items():
        pid = record.get("owner_pid")
        if record["status"] not in ACTIVE_JOB_STATES or type(pid) is not int or not 0 < pid < 2**32:
            continue  # An ownerless legacy active record has no verifiable identity.
        if pid not in observations:
            try:
                observations[pid] = (False, process_creation_time(pid))
            except ProcessLookupError:
                observations[pid] = (True, None)
            except (OSError, OverflowError):
                observations[pid] = (False, None)
        exited, actual_identity = observations[pid]
        saved_identity = record.get("owner_created_at")
        if exited or (type(saved_identity) is int and actual_identity is not None and actual_identity != saved_identity):
            interrupted.append(job_id)
    for job_id in interrupted:
        record = records.pop(job_id)
        records[job_id] = {**record, "status": "interrupted", "error": _RESTART_ERROR}
    return bool(interrupted)
