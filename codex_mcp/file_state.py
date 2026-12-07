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
_INLINE_TAINT_PREFIX = b"TAINT:"
_RETAINED_LOCK_FILES: list[BinaryIO] = []


class IpcLockHandle:
    """Handle yielded by `ipc_lock` supporting inline taint fallback and lock retention."""

    def __init__(self, path: Path, file: BinaryIO) -> None:
        self.path = path
        self._file = file
        self._retained = False

    @property
    def retained(self) -> bool:
        return self._retained

    def retain_on_exit(self) -> None:
        self._retained = True

    def read_inline_taint(self) -> dict[str, Any] | None:
        """Read an inline taint record stored inside the lock file (bytes 1..EOF)."""
        try:
            self._file.seek(0, os.SEEK_END)
            if self._file.tell() <= 1:
                return None
            self._file.seek(1)
            raw = self._file.read()
        except OSError as exc:
            return {"reason": f"Unreadable inline lock taint: {exc}", "path": str(self.path)}
        if not raw:
            return None
        if not raw.startswith(_INLINE_TAINT_PREFIX):
            return None
        try:
            data = json.loads(raw[len(_INLINE_TAINT_PREFIX) :].decode("utf-8"))
            if isinstance(data, dict):
                data.setdefault("path", str(self.path))
                return data
        except (UnicodeDecodeError, ValueError):
            pass
        return {"reason": "Corrupted inline workspace taint marker.", "path": str(self.path)}

    def write_inline_taint(self, key: str, reason: str, *, pid: int | None = None) -> None:
        """Persist a taint payload directly into the already-open locked file (bytes 1..EOF)."""
        payload = {
            "workspace": key,
            "reason": reason,
            "owner_pid": os.getpid() if pid is None else pid,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "storage": "inline_lock_file",
        }
        encoded = b"\n" + _INLINE_TAINT_PREFIX + json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
        self._file.seek(0)
        self._file.write(encoded)
        self._file.truncate(len(encoded))
        self._file.flush()
        os.fsync(self._file.fileno())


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
) -> Iterator[IpcLockHandle]:
    """Hold a stable file's OS lock, waiting only while the lock is contended."""
    deadline = time.monotonic() + timeout_sec
    path.parent.mkdir(parents=True, exist_ok=True)
    # Open R/W without append-only semantics so byte 0 can be locked while bytes 1..EOF
    # remain usable as an inline fail-closed taint fallback if new files cannot be created.
    file = open(
        str(path),
        "r+b",
        buffering=0,
        opener=lambda p, _flags: os.open(p, os.O_RDWR | os.O_CREAT, 0o600),
    )
    locked = False
    handle = IpcLockHandle(path, file)
    try:
        while True:
            if cancel_check is not None and cancel_check():
                raise InterruptedError(f"Cancelled while waiting for lock: {path}")
            file.seek(0)
            if _try_lock(file):
                locked = True
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Timed out waiting for lock: {path}")
            time.sleep(min(LOCK_POLL_SEC, remaining))
        if cancel_check is not None and cancel_check():
            raise InterruptedError(f"Cancelled while waiting for lock: {path}")
        yield handle
    finally:
        if locked and handle.retained:
            # Keep the OS file handle open and locked until process exit so no other
            # writer can proceed after an unconfirmed shutdown when taint persistence failed.
            _RETAINED_LOCK_FILES.append(file)
        else:
            try:
                if locked:
                    if os.name == "nt":
                        file.seek(0)
                        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(file.fileno(), fcntl.LOCK_UN)
            finally:
                file.close()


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
