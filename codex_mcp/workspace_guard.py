"""Workspace path canonicalization and write-boundary safety guardrails."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping

from .git_audit import _git_root


def _resolve_real_path(path: str | Path) -> Path:
    """Resolve relative paths, symlinks, and Windows junctions to a real absolute path."""
    return Path(os.path.realpath(os.path.abspath(str(path))))


def _norm_key(path: Path | str) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _is_same_or_child(target: Path, parent: Path) -> bool:
    target_key = _norm_key(target)
    parent_key = _norm_key(parent)
    if target_key == parent_key:
        return True
    prefix = parent_key if parent_key.endswith(os.sep) else parent_key + os.sep
    return target_key.startswith(prefix)


def canonical_workspace_root(cwd: str) -> str:
    """Return the normalized canonical worktree root used as the workspace lock key.

    Resolves relative paths, symlinks, Windows junctions, and case differences before
    finding the Git worktree root. Distinct Git worktrees produce distinct keys, while
    subdirectories, case variants, and junctions targeting the same worktree share one key.
    """
    real = _resolve_real_path(cwd)
    git_root = _git_root(str(real))
    root = _resolve_real_path(git_root) if git_root else real
    return _norm_key(root)


def is_require_git_write_enabled(
    *,
    setting_value: bool = False,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Resolve whether strict Git-only workspace-write mode is active."""
    source = os.environ if env is None else env
    raw = source.get("CODEX_MCP_REQUIRE_GIT_WRITE", "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return bool(setting_value)


def _find_bot_home_ancestor(real: Path, home: Path) -> Path | None:
    """Return the nearest Orca bot home directory containing `real`, if any."""
    bots_root = _resolve_real_path(home / ".orca" / "bots")
    if _is_same_or_child(real, bots_root):
        return bots_root

    # Also catch custom-located Orca bot homes (containing both bot.json and SOUL.md).
    for candidate in (real, *real.parents):
        if candidate.parent == candidate:
            break
        if _norm_key(candidate) == _norm_key(home):
            break
        try:
            if (candidate / "bot.json").is_file() and (candidate / "SOUL.md").is_file():
                return candidate
        except OSError:
            continue
    return None


def validate_workspace_write(
    cwd: str | None,
    *,
    require_git: bool = False,
    home_dir: Path | None = None,
) -> str:
    """Validate that `cwd` is safe for `sandbox='workspace-write'` and return its real path.

    Always blocks:
    - Non-existent or non-directory paths
    - Filesystem / drive roots (e.g. `C:\\`, `/`)
    - User home directory root (`~`)
    - Orca bot home directories (`~/.orca/bots/...` or dirs with `bot.json` + `SOUL.md`)
      and their subdirectories

    Optionally blocks non-Git directories when `require_git=True`.
    """
    if not isinstance(cwd, str) or not cwd.strip() or not os.path.isdir(cwd):
        raise ValueError(f"Working directory does not exist: {cwd}")

    real = _resolve_real_path(cwd)
    if not real.is_dir():
        raise ValueError(f"Working directory does not exist: {cwd}")

    # 1. Block filesystem / drive roots.
    if real.parent == real:
        raise ValueError(
            f"Refusing workspace-write on filesystem root '{real}'. "
            "Use a dedicated project or worktree directory."
        )

    home = _resolve_real_path(home_dir or Path.home())

    # 2. Block user home root itself.
    if _norm_key(real) == _norm_key(home):
        raise ValueError(
            f"Refusing workspace-write on user home directory '{real}'. "
            "Use a dedicated project or worktree directory."
        )

    # 3. Block Orca bot home and any subdirectory inside it.
    bot_ancestor = _find_bot_home_ancestor(real, home)
    if bot_ancestor is not None:
        raise ValueError(
            f"Refusing workspace-write inside Orca bot home '{real}' (guarded root: '{bot_ancestor}'). "
            "Use a dedicated project or Git worktree, or use sandbox='read-only'."
        )

    # 4. Optional strict Git-only mode.
    if require_git and _git_root(str(real)) is None:
        raise ValueError(
            f"Refusing workspace-write on non-Git directory '{real}' because Git-only write mode is enabled "
            "(CODEX_MCP_REQUIRE_GIT_WRITE / require_git_for_write)."
        )

    return str(real)
