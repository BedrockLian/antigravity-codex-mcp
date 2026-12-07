"""Cross-process locks and atomic replacement for local state files."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
import errno
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any, BinaryIO

from .runtime import resolve_lock_dir

if os.name == "nt":
    import ctypes
    import msvcrt

    _get_doserrno = ctypes.CDLL("ucrtbase")._get_doserrno
    _get_doserrno.argtypes = (ctypes.POINTER(ctypes.c_ulong),)
    _get_doserrno.restype = ctypes.c_int
else:
    import fcntl


LOCK_POLL_SEC = 0.05


def lock_path(kind: str, key: str, state_dir: Path | None = None) -> Path:
    digest = hashlib.sha256(os.fsencode(key)).hexdigest()
    return resolve_lock_dir(state_dir) / f"{kind}-{digest}.lock"


def state_lock_path(kind: str, path: Path) -> Path:
    real = path.resolve()
    return lock_path(kind, os.path.normcase(str(real)), real.parent)


def workspace_taint_path(key: str, state_dir: Path | None = None) -> Path:
    digest = hashlib.sha256(os.fsencode(key)).hexdigest()
    return resolve_lock_dir(state_dir) / f"workspace-{digest}.taint.json"


def read_workspace_taint(key: str, state_dir: Path | None = None) -> dict[str, Any] | None:
    """Return the shared on-disk taint record for a workspace if present (fail-closed on corrupt files)."""
    path = workspace_taint_path(key, state_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        return {"workspace": key, "reason": f"Unreadable taint marker: {exc}", "path": str(path)}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            data.setdefault("path", str(path))
            return data
    except ValueError:
        pass
    return {"workspace": key, "reason": "Corrupted workspace taint marker.", "path": str(path)}


def write_workspace_taint(
    key: str,
    reason: str,
    *,
    state_dir: Path | None = None,
    pid: int | None = None,
) -> Path:
    """Persist a cross-process workspace taint marker (caller should hold the workspace IPC lock)."""
    path = workspace_taint_path(key, state_dir)
    payload = {
        "workspace": key,
        "reason": reason,
        "owner_pid": os.getpid() if pid is None else pid,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path


def _try_lock(file: BinaryIO) -> bool:
    try:
        if os.name == "nt":
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if os.name == "nt" and exc.errno == errno.EACCES:
            # msvcrt.locking exposes errno only. Consult the UCRT's native error
            # to distinguish ERROR_LOCK_VIOLATION (33) from access failures.
            winerror = ctypes.c_ulong()
            if _get_doserrno(ctypes.byref(winerror)) == 0 and winerror.value == 33:
                return False
        if os.name != "nt" and exc.errno in {errno.EACCES, errno.EAGAIN}:
            return False
        raise
    return True


@contextmanager
def ipc_lock(
    path: Path, *, timeout_sec: float = 10.0, cancel_check: Callable[[], bool] | None = None,
) -> Iterator[None]:
    """Hold a stable file's OS lock, waiting only while the lock is contended."""
    deadline = time.monotonic() + timeout_sec
    path.parent.mkdir(parents=True, exist_ok=True)
    # The sidecar must survive release so concurrent openers keep using the
    # same file. Windows can lock byte zero even when the file is empty.
    with path.open("a+b", buffering=0) as file:
        while True:
            if cancel_check is not None and cancel_check():
                raise InterruptedError(f"Cancelled while waiting for lock: {path}")
            file.seek(0)
            if _try_lock(file):
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Timed out waiting for lock: {path}")
            time.sleep(min(LOCK_POLL_SEC, remaining))
        try:
            if cancel_check is not None and cancel_check():
                raise InterruptedError(f"Cancelled while waiting for lock: {path}")
            yield
        finally:
            if os.name == "nt":
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)


def atomic_write_text(path: Path, text: str) -> None:
    """Replace a local file with a complete, uniquely named same-directory file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            name = temporary.name
            temporary.write(text)
        os.replace(name, path)
        name = None
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)
