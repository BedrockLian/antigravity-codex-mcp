"""Windows Job Object process-tree isolation for Codex app-server child processes."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from typing import Any, Callable


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    CREATE_SUSPENDED = 0x00000004
    CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    HANDLE_FLAG_INHERIT = 0x00000001
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _JOB_OBJECT_BASIC_ACCOUNTING_INFO = 1
    _JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
    _JOB_OBJECT_EXTENDED_LIMIT_INFO = 9
    _ERROR_MORE_DATA = 234
    _SYNCHRONIZE = 0x00100000
    _WAIT_OBJECT_0 = 0
    _WAIT_TIMEOUT = 258

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_int64),
            ("TotalKernelTime", ctypes.c_int64),
            ("ThisPeriodTotalUserTime", ctypes.c_int64),
            ("ThisPeriodTotalKernelTime", ctypes.c_int64),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll", use_last_error=True)

    _kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetHandleInformation.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD)
    _kernel32.SetHandleInformation.restype = wintypes.BOOL
    _kernel32.GetHandleInformation.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _kernel32.GetHandleInformation.restype = wintypes.BOOL
    _kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.TerminateJobObject.restype = wintypes.BOOL
    _kernel32.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    )
    _kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD

    _ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)
    _ntdll.NtResumeProcess.restype = ctypes.c_long

    def _resume_process(proc_handle: int) -> None:
        status = _ntdll.NtResumeProcess(wintypes.HANDLE(proc_handle))
        if status != 0:
            raise OSError(f"NtResumeProcess failed with NTSTATUS 0x{status & 0xFFFFFFFF:08x}")

    class WindowsProcessJob:
        """Non-inheritable Windows Job Object with KILL_ON_JOB_CLOSE and verified tree shutdown."""

        def __init__(self) -> None:
            handle = _kernel32.CreateJobObjectW(None, None)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            self._lock = threading.Lock()
            self._handle: int | None = int(handle)
            self._verified_exited = False
            try:
                if not _kernel32.SetHandleInformation(self._handle, HANDLE_FLAG_INHERIT, 0):
                    raise ctypes.WinError(ctypes.get_last_error())
                ext = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
                ext.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                if not _kernel32.SetInformationJobObject(
                    self._handle, _JOB_OBJECT_EXTENDED_LIMIT_INFO, ctypes.byref(ext), ctypes.sizeof(ext),
                ):
                    raise ctypes.WinError(ctypes.get_last_error())
            except Exception:
                self.close()
                raise

        @property
        def is_open(self) -> bool:
            with self._lock:
                return self._handle is not None

        @property
        def verified_exited(self) -> bool:
            with self._lock:
                return self._verified_exited

        def is_inheritable(self) -> bool:
            if self._handle is None:
                return False
            flags = wintypes.DWORD()
            if not _kernel32.GetHandleInformation(self._handle, ctypes.byref(flags)):
                raise ctypes.WinError(ctypes.get_last_error())
            return bool(flags.value & HANDLE_FLAG_INHERIT)

        def assign(self, proc_handle: int) -> None:
            if self._handle is None:
                raise RuntimeError("Windows Job Object handle is closed.")
            if not _kernel32.AssignProcessToJobObject(self._handle, wintypes.HANDLE(proc_handle)):
                raise ctypes.WinError(ctypes.get_last_error())

        def active_process_count(self) -> int:
            if self._handle is None:
                return 0
            acct = _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
            if not _kernel32.QueryInformationJobObject(
                self._handle, _JOB_OBJECT_BASIC_ACCOUNTING_INFO, ctypes.byref(acct), ctypes.sizeof(acct), None,
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            return int(acct.ActiveProcesses)

        def active_pids(self) -> list[int]:
            if self._handle is None:
                return []
            capacity = 32
            while True:
                class _PidList(ctypes.Structure):
                    _fields_ = [
                        ("NumberOfAssignedProcesses", wintypes.DWORD),
                        ("NumberOfProcessIdsInList", wintypes.DWORD),
                        ("ProcessIdList", ctypes.c_size_t * capacity),
                    ]

                buf = _PidList()
                ok = _kernel32.QueryInformationJobObject(
                    self._handle, _JOB_OBJECT_BASIC_PROCESS_ID_LIST, ctypes.byref(buf), ctypes.sizeof(buf), None,
                )
                if ok:
                    count = int(buf.NumberOfProcessIdsInList)
                    return [int(buf.ProcessIdList[i]) for i in range(count)]
                err = ctypes.get_last_error()
                if err == _ERROR_MORE_DATA and capacity < 4096:
                    capacity = max(capacity * 2, int(buf.NumberOfAssignedProcesses) + 16)
                    continue
                raise ctypes.WinError(err)

        def terminate_and_wait(self, *, timeout_sec: float = 10.0, poll_sec: float = 0.02) -> None:
            """Terminate every process in this Job and verify both ActiveProcesses==0 and observed handles exit."""
            with self._lock:
                if self._verified_exited:
                    return
                if self._handle is None:
                    raise RuntimeError("Windows Job Object handle was closed before process-tree exit was verified.")
                if self.active_process_count() == 0:
                    self._verified_exited = True
                    return
                tracked_handles: dict[int, int] = {}

                def _track_current_pids() -> None:
                    try:
                        pids = self.active_pids()
                    except OSError:
                        return
                    for pid in pids:
                        if pid <= 0 or pid in tracked_handles:
                            continue
                        h = _kernel32.OpenProcess(_SYNCHRONIZE, False, pid)
                        if h:
                            tracked_handles[pid] = int(h)

                def _handles_still_alive() -> list[int]:
                    alive: list[int] = []
                    for pid, h in list(tracked_handles.items()):
                        wait = _kernel32.WaitForSingleObject(wintypes.HANDLE(h), 0)
                        if wait == _WAIT_OBJECT_0:
                            _kernel32.CloseHandle(wintypes.HANDLE(h))
                            tracked_handles.pop(pid, None)
                        elif wait == _WAIT_TIMEOUT:
                            alive.append(pid)
                        else:
                            _kernel32.CloseHandle(wintypes.HANDLE(h))
                            tracked_handles.pop(pid, None)
                    return alive

                try:
                    _track_current_pids()
                    if not _kernel32.TerminateJobObject(self._handle, 1):
                        raise ctypes.WinError(ctypes.get_last_error())
                    deadline = time.monotonic() + max(0.1, timeout_sec)
                    last_reissue = time.monotonic()
                    while True:
                        _track_current_pids()
                        active = self.active_process_count()
                        still_alive = _handles_still_alive()
                        if active == 0 and not still_alive:
                            self._verified_exited = True
                            return
                        now = time.monotonic()
                        if now >= deadline:
                            pids: list[int] = []
                            try:
                                pids = self.active_pids()
                            except OSError:
                                pass
                            raise TimeoutError(
                                f"Windows Job Object still has {active} active process(es) "
                                f"(job_pids={pids}, unsignaled_pids={still_alive}) after {timeout_sec:.1f}s."
                            )
                        if now - last_reissue >= 0.25:
                            _kernel32.TerminateJobObject(self._handle, 1)
                            last_reissue = now
                        time.sleep(min(poll_sec, max(0.0, deadline - now)))
                finally:
                    for h in tracked_handles.values():
                        _kernel32.CloseHandle(wintypes.HANDLE(h))

        def close(self) -> None:
            with self._lock:
                handle = self._handle
                if handle is not None:
                    self._handle = None
                    _kernel32.CloseHandle(handle)

    def spawn_in_job(
        cmd: list[str],
        *,
        popen_fn: Callable[..., subprocess.Popen[str]] = subprocess.Popen,
        **popen_kwargs: Any,
    ) -> tuple[subprocess.Popen[str], WindowsProcessJob | None, str | None]:
        """Spawn a Windows child suspended, attach to a dedicated Job Object, then resume.

        Returns `(proc, job, job_error)`. If Job creation or assignment fails, the process
        is still resumed with `job=None` and `job_error` populated so callers can allow
        read-only operations while explicitly refusing unisolated workspace-write turns.
        """
        job: WindowsProcessJob | None = None
        job_error: str | None = None
        try:
            job = WindowsProcessJob()
        except OSError as exc:
            job_error = f"Could not create Windows Job Object: {exc}"

        base_flags = int(popen_kwargs.pop("creationflags", 0) or 0)
        suspended = job is not None
        flags = base_flags | CREATE_NO_WINDOW | (CREATE_SUSPENDED if suspended else 0)
        try:
            proc = popen_fn(cmd, creationflags=flags, **popen_kwargs)
        except Exception:
            if job is not None:
                job.close()
            raise

        if not suspended:
            return proc, None, job_error

        assert job is not None
        proc_handle = getattr(proc, "_handle", None)
        if proc_handle is None:
            job.close()
            return proc, None, "Spawned process did not expose a Windows handle for Job assignment."

        try:
            job.assign(int(proc_handle))
        except OSError as exc:
            job_error = f"Could not assign Codex app-server to Windows Job Object: {exc}"
            job.close()
            job = None

        try:
            _resume_process(int(proc_handle))
        except OSError as exc:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
            if job is not None:
                job.close()
            raise RuntimeError(f"Could not resume suspended Codex app-server process: {exc}") from exc

        return proc, job, job_error

else:
    class WindowsProcessJob:  # pragma: no cover - non-Windows placeholder
        is_open = False
        verified_exited = True

        def active_process_count(self) -> int:
            return 0

        def active_pids(self) -> list[int]:
            return []

        def terminate_and_wait(self, *, timeout_sec: float = 10.0, poll_sec: float = 0.02) -> None:
            return None

        def close(self) -> None:
            return None

    def spawn_in_job(
        cmd: list[str],
        *,
        popen_fn: Callable[..., subprocess.Popen[str]] = subprocess.Popen,
        **popen_kwargs: Any,
    ) -> tuple[subprocess.Popen[str], WindowsProcessJob | None, str | None]:
        return popen_fn(cmd, **popen_kwargs), None, None
