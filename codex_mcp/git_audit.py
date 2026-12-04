"""Git workspace fingerprinting and changed-file delta audit."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
from typing import Any


_MAX_HASH_BYTES = 2 * 1024 * 1024
_FileFingerprint = tuple[int, int, str | None]
_GitStatusMap = dict[str, tuple[str, _FileFingerprint | None]]
_WIN_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _run_git(cwd: str, args: list[str], timeout_sec: float = 10.0) -> subprocess.CompletedProcess[str] | None:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout_sec,
        "check": False,
        "env": env,
    }
    if _WIN_NO_WINDOW:
        kwargs["creationflags"] = _WIN_NO_WINDOW
    try:
        return subprocess.run(["git", "-C", cwd, *args], **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None


def _file_fingerprint(path: Path) -> _FileFingerprint | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    if stat.S_ISDIR(info.st_mode):
        return None

    digest = None
    if stat.S_ISREG(info.st_mode) and info.st_size <= _MAX_HASH_BYTES:
        try:
            with path.open("rb") as stream:
                content = stream.read(_MAX_HASH_BYTES + 1)
            if len(content) <= _MAX_HASH_BYTES:
                digest = hashlib.sha1(content, usedforsecurity=False).hexdigest()
        except OSError:
            pass
    return info.st_mtime_ns, info.st_size, digest


def _git_root(cwd: str) -> str | None:
    probe = _run_git(cwd, ["rev-parse", "--show-toplevel"])
    return probe.stdout.rstrip("\n") if probe and probe.returncode == 0 else None


class GitSnapshot(dict):
    head: str | None = None


def get_git_status_map(cwd: str) -> _GitStatusMap | None:
    """Snapshot repo-relative dirty paths with their status and file fingerprint."""
    root = _git_root(cwd)
    if root is None:
        return None
    status_proc = _run_git(root, ["status", "--porcelain", "-uall", "-z"])
    if status_proc is None or status_proc.returncode != 0:
        return None

    result = GitSnapshot()
    head = _run_git(root, ["rev-parse", "--verify", "HEAD"])
    result.head = head.stdout.strip() if head and head.returncode == 0 else None
    entries = iter(status_proc.stdout.split("\0"))
    for line in entries:
        if len(line) < 4:
            continue
        code = line[:2]
        path = line[3:]
        if "R" in code or "C" in code:
            next(entries, None)
        result[path] = (code, _file_fingerprint(Path(root) / path))
    return result


def compute_git_delta(
    cwd: str,
    before_map: _GitStatusMap | dict[str, str] | None,
) -> dict[str, Any]:
    """Compare git status before and after a task to report changed files and diff stats."""
    if before_map is None:
        return {"is_git_repo": False, "changed_files": [], "diff_stat": ""}

    after_map = get_git_status_map(cwd)
    if after_map is None:
        return {"is_git_repo": False, "changed_files": [], "diff_stat": ""}

    changed_files: list[dict[str, str]] = []
    for path, after_status in sorted(after_map.items()):
        after_code, _ = after_status
        previous = before_map.get(path)
        if previous != (after_code if isinstance(previous, str) else after_status):
            changed_files.append({"path": path, "status": after_code.strip() or after_code})

    for path in sorted(before_map):
        if path not in after_map:
            changed_files.append({"path": path, "status": "reverted_or_committed"})

    head_before = getattr(before_map, "head", None)
    if isinstance(before_map, GitSnapshot) and head_before is None:
        empty = _run_git(cwd, ["hash-object", "-t", "tree", "--stdin"])
        head_before = empty.stdout.strip() if empty and empty.returncode == 0 else None
    head_after = getattr(after_map, "head", None)
    known_paths = {item["path"] for item in changed_files}
    if head_before and head_after and head_before != head_after:
        committed = _run_git(cwd, ["diff", "--name-only", "-z", head_before, head_after])
        if committed and committed.returncode == 0:
            for path in committed.stdout.split("\0"):
                if path and path not in known_paths:
                    changed_files.append({"path": path, "status": "committed"})
    changed_paths = [item["path"] for item in changed_files if item["status"] != "??"]
    root = _git_root(cwd) if changed_paths else None
    diff_proc = _run_git(root, ["--literal-pathspecs", "diff", "--stat", *([head_before] if head_before else ["--cached"]), "--", *changed_paths]) if root else None
    diff_stat = diff_proc.stdout.strip() if diff_proc and diff_proc.returncode == 0 else ""

    return {
        "head_before": head_before,
        "head_after": head_after,
        "audit_scope": "Endpoint comparison; diff_stat excludes untracked content and may include pre-existing edits on changed paths.",
        "is_git_repo": True,
        "changed_files": changed_files,
        "diff_stat": diff_stat,
    }
