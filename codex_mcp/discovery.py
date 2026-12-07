"""Cross-platform OpenAI Codex binary discovery and local defaults reader."""

from __future__ import annotations

import glob
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
from typing import Any


_WINDOWS_APPX_RE = re.compile(
    r"([A-Za-z]:[\\/]+Program Files[\\/]+WindowsApps[\\/]+OpenAI\.Codex_[^\\/\"']+)",
    re.IGNORECASE,
)
_VERSION_RE = re.compile(r"(\d+(?:\.\d+)+)")
_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?")


def _parse_version_tuple(text: str) -> tuple[int, ...]:
    match = _VERSION_RE.search(text)
    if not match:
        return (0,)
    return tuple(int(part) for part in match.group(1).split("."))


def _parse_semver_rank(version_text: str | None) -> tuple[tuple[int, int, int], int, tuple[tuple[int, int | str], ...]] | None:
    """Parse a Codex CLI version string so stable releases rank above prereleases."""
    if not version_text:
        return None
    match = _SEMVER_RE.search(version_text)
    if not match:
        return None
    core = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    prerelease = match.group(4)
    if not prerelease:
        return core, 1, ()
    parts: list[tuple[int, int | str]] = []
    for item in prerelease.split("."):
        if item.isdigit():
            parts.append((0, int(item)))
        else:
            parts.append((1, item.lower()))
    return core, 0, tuple(parts)


def probe_codex_version(exe_path: str) -> str | None:
    """Return the first line of `<codex> --version`, or None if probing fails."""
    if not exe_path or not os.path.isfile(exe_path):
        return None
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 3,
        "check": False,
    }
    if sys.platform == "win32":
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if no_window:
            kwargs["creationflags"] = no_window
    try:
        proc = subprocess.run([exe_path, "--version"], **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    out = (proc.stdout or proc.stderr or "").strip()
    return out.splitlines()[0].strip() if out else None


def _windows_npm_nvm_candidates() -> list[str]:
    """Discover official `@openai/codex` vendor binaries installed via npm or nvm on Windows."""
    vendor_rel_variants = (
        Path("node_modules") / "@openai" / "codex" / "node_modules" / "@openai" / "codex-win32-x64"
        / "vendor" / "x86_64-pc-windows-msvc" / "bin" / "codex.exe",
        Path("node_modules") / "@openai" / "codex" / "node_modules" / "@openai" / "codex-win32-arm64"
        / "vendor" / "aarch64-pc-windows-msvc" / "bin" / "codex.exe",
    )
    roots: list[Path] = []
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        roots.append(Path(appdata) / "npm")
    nvm_symlink = os.environ.get("NVM_SYMLINK", "").strip()
    if nvm_symlink:
        roots.append(Path(nvm_symlink))

    versioned_dirs: list[Path] = []
    localappdata = os.environ.get("LOCALAPPDATA", "").strip()
    nvm_roots = []
    if localappdata:
        nvm_roots.append(Path(localappdata) / "Author Software" / "nvm" / "installs")
    nvm_home = os.environ.get("NVM_HOME", "").strip()
    if nvm_home:
        nvm_roots.append(Path(nvm_home))
    for nvm_root in nvm_roots:
        try:
            if nvm_root.is_dir():
                children = [p for p in nvm_root.iterdir() if p.is_dir()]
                children.sort(key=lambda p: _parse_version_tuple(p.name), reverse=True)
                versioned_dirs.extend(children)
        except OSError:
            continue

    found: list[str] = []
    for base in (*roots, *versioned_dirs):
        for rel in vendor_rel_variants:
            found.append(str(base / rel))
    return found


def _query_appx_install_location() -> str | None:
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "timeout": 5,
        "check": False,
    }
    if sys.platform == "win32":
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if no_window:
            kwargs["creationflags"] = no_window
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "(Get-AppxPackage OpenAI.Codex).InstallLocation",
            ],
            **kwargs,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    location = proc.stdout.strip()
    return location or None


def _extract_windowsapps_root_from_config(config_path: Path) -> str | None:
    if not config_path.is_file():
        return None
    try:
        raw = config_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    match = _WINDOWS_APPX_RE.search(raw)
    if not match:
        return None
    return os.path.normpath(match.group(1))


def inspect_codex_exe(
    explicit_path: str | None = None,
    *,
    config_path: Path | None = None,
    appx_location_fn: Any = _query_appx_install_location,
    version_probe_fn: Any = probe_codex_version,
    probe_version: bool = False,
) -> dict[str, Any]:
    """Resolve the best local official OpenAI Codex binary with source and version metadata."""
    env_bin = os.environ.get("CODEX_BIN", "").strip()
    env_valid: bool | None = None
    warning: str | None = None

    if explicit_path and os.path.isfile(explicit_path):
        resolved = os.path.normpath(explicit_path)
        return {
            "path": resolved,
            "source": "explicit",
            "version": version_probe_fn(resolved) if probe_version else None,
            "codex_bin_env": env_bin or None,
            "codex_bin_env_valid": os.path.isfile(env_bin) if env_bin else None,
            "warning": None,
        }

    if env_bin:
        env_valid = os.path.isfile(env_bin)
        if env_valid:
            resolved = os.path.normpath(env_bin)
            return {
                "path": resolved,
                "source": "env:CODEX_BIN",
                "version": version_probe_fn(resolved) if probe_version else None,
                "codex_bin_env": env_bin,
                "codex_bin_env_valid": True,
                "warning": None,
            }
        warning = f"CODEX_BIN points to a missing file ({env_bin}); fell back to auto-discovery."

    raw_candidates: list[tuple[str, str]] = []
    if sys.platform == "win32":
        cfg_file = config_path or (Path.home() / ".codex" / "config.toml")
        cfg_root = _extract_windowsapps_root_from_config(cfg_file)
        if cfg_root:
            raw_candidates.append((str(Path(cfg_root) / "app" / "resources" / "codex.exe"), "config_windowsapps"))

        for npm_exe in _windows_npm_nvm_candidates():
            raw_candidates.append((npm_exe, "nvm_npm"))

        appx_root = appx_location_fn()
        if appx_root:
            raw_candidates.append((str(Path(appx_root) / "app" / "resources" / "codex.exe"), "appx"))

        glob_hits = glob.glob(r"C:\Program Files\WindowsApps\OpenAI.Codex_*\app\resources\codex.exe")
        for hit in sorted(glob_hits, key=_parse_version_tuple, reverse=True):
            raw_candidates.append((hit, "windowsapps_glob"))
        raw_candidates.append((str(Path.home() / ".codex" / ".sandbox-bin" / "codex.exe"), "sandbox_bin"))

    which_bin = shutil.which("codex")
    if which_bin:
        raw_candidates.append((which_bin, "path"))
    if sys.platform == "darwin":
        for p in (
            "/Applications/Codex.app/Contents/Resources/codex",
            "/opt/homebrew/bin/codex",
            "/usr/local/bin/codex",
        ):
            raw_candidates.append((p, "platform_default"))
    elif sys.platform.startswith("linux"):
        for p in (str(Path.home() / ".local" / "bin" / "codex"), "/usr/local/bin/codex"):
            raw_candidates.append((p, "platform_default"))

    existing: list[tuple[str, str]] = []
    seen: set[str] = set()
    for candidate, source in raw_candidates:
        if not candidate or not os.path.isfile(candidate):
            continue
        norm = os.path.normpath(candidate)
        key = os.path.normcase(norm)
        if key in seen:
            continue
        seen.add(key)
        existing.append((norm, source))

    if not existing:
        raise FileNotFoundError(
            "Unable to locate Codex. Set CODEX_BIN or install OpenAI Codex."
        )

    chosen_path, chosen_source = existing[0]
    chosen_version: str | None = None

    if len(existing) > 1 and version_probe_fn is not None:
        ranked: list[tuple[tuple[tuple[int, int, int], int, tuple[tuple[int, int | str], ...]], int, str, str, str]] = []
        for idx, (cand_path, cand_source) in enumerate(existing):
            ver = version_probe_fn(cand_path)
            parsed = _parse_semver_rank(ver)
            if parsed is not None and ver is not None:
                ranked.append((parsed, -idx, cand_path, cand_source, ver))
        if ranked:
            ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
            _, _, chosen_path, chosen_source, chosen_version = ranked[0]
    elif probe_version and version_probe_fn is not None:
        chosen_version = version_probe_fn(chosen_path)

    return {
        "path": chosen_path,
        "source": chosen_source,
        "version": chosen_version,
        "codex_bin_env": env_bin or None,
        "codex_bin_env_valid": env_valid,
        "warning": warning,
    }


def find_codex_exe(
    explicit_path: str | None = None,
    *,
    config_path: Path | None = None,
    appx_location_fn: Any = _query_appx_install_location,
    version_probe_fn: Any = probe_codex_version,
) -> str:
    """Resolve the best available local official OpenAI Codex binary."""
    info = inspect_codex_exe(
        explicit_path,
        config_path=config_path,
        appx_location_fn=appx_location_fn,
        version_probe_fn=version_probe_fn,
        probe_version=False,
    )
    return str(info["path"])


def read_codex_defaults(codex_home: Path | None = None) -> dict[str, Any]:
    """Read default model, reasoning effort, and cached model metadata from ~/.codex."""
    base = codex_home or (Path.home() / ".codex")
    config_path = base / "config.toml"
    cache_path = base / "models_cache.json"

    defaults: dict[str, Any] = {
        "default_model": None,
        "default_reasoning_effort": None,
        "service_tier": None,
        "cached_models": {},
    }

    if config_path.is_file():
        try:
            parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
            defaults["default_model"] = parsed.get("model")
            defaults["default_reasoning_effort"] = parsed.get("model_reasoning_effort")
            defaults["service_tier"] = parsed.get("service_tier")
        except (OSError, tomllib.TOMLDecodeError):
            pass

    if cache_path.is_file():
        try:
            cache_data = json.loads(cache_path.read_text(encoding="utf-8"))
            for item in cache_data.get("models", []):
                slug = item.get("slug")
                if not slug:
                    continue
                defaults["cached_models"][slug] = {
                    "slug": slug,
                    "display_name": item.get("display_name") or slug,
                    "description": item.get("description") or "",
                    "default_reasoning_level": item.get("default_reasoning_level"),
                    "supported_reasoning_levels": [
                        lvl.get("effort")
                        for lvl in (item.get("supported_reasoning_levels") or [])
                        if lvl.get("effort")
                    ],
                    "visibility": item.get("visibility", "list"),
                    "priority": item.get("priority", 999),
                }
        except (OSError, ValueError):
            pass

    return defaults
