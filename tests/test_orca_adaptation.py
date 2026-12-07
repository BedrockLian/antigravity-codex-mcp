"""Regression tests for Orca host adaptation: headless mode, adaptive native background,
diagnostics, workspace-write guardrails, canonical worktree root, and smart discovery.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import run_server
from codex_mcp.client import CodexAppServerClient, DEFAULT_SYNC_WAIT_SEC
from codex_mcp.discovery import _parse_semver_rank, inspect_codex_exe
from codex_mcp.runtime import (
    HEADLESS_TOOL_NAMES,
    is_valid_progress_token,
    resolve_headless_mode,
    should_use_native_background,
)
from codex_mcp.telemetry import TelemetryStore
from codex_mcp.workspace_guard import (
    canonical_workspace_root,
    is_require_git_write_enabled,
    validate_workspace_write,
)


def _create_junction_or_symlink(link_path: Path, target_path: Path) -> bool:
    """Create a Windows directory junction (no admin needed) or POSIX symlink."""
    if sys.platform == "win32":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0
    try:
        link_path.symlink_to(target_path, target_is_directory=True)
        return True
    except OSError:
        return False


class TestHeadlessAndDesktopRegression(unittest.TestCase):
    def test_headless_explicit_hides_desktop_and_app_tools_but_keeps_call_compat(self) -> None:
        client = mock.MagicMock()
        client.get_client_info.return_value = None
        client.get_telemetry.return_value = {
            "seq": 1, "active_calls": [], "stats": {}, "history": [], "defaults": {},
        }
        client.run_doctor.return_value = {"ok": True, "protocol": "codex app-server --stdio"}

        with mock.patch.dict(os.environ, {"CODEX_MCP_HEADLESS": "1"}):
            tools = run_server.handle_message(client, {"id": 1, "method": "tools/list", "params": {}})["tools"]
            names = [tool["name"] for tool in tools]
            self.assertEqual(set(names), HEADLESS_TOOL_NAMES)
            self.assertIn("codex_app_health", names)
            self.assertNotIn("codex_open_monitor", names)
            self.assertNotIn("codex_open_status", names)
            self.assertNotIn("codex_get_telemetry", names)
            self.assertNotIn("codex_app_quota", names)
            self.assertNotIn("codex_app_providers", names)
            self.assertNotIn("codex_app_settings", names)
            self.assertNotIn("codex_app_models", names)
            self.assertNotIn("codex_app_threads", names)

            resources = run_server.handle_message(client, {"id": 2, "method": "resources/list", "params": {}})["resources"]
            self.assertEqual(resources, [])

            # Existing tools/call path remains backward compatible for hidden tools.
            call_res = run_server.handle_message(
                client,
                {"id": 3, "method": "tools/call", "params": {"name": "codex_get_telemetry", "arguments": {"limit": 5}}},
            )
            self.assertFalse(call_res.get("isError", False))
            client.get_telemetry.assert_called_once()

    def test_desktop_regression_lists_all_tools_and_ui_resources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = CodexAppServerClient()
            client._jobs_path = Path(tmp) / "jobs.json"
            client.telemetry = TelemetryStore(Path(tmp) / "telemetry.jsonl")
            self.addCleanup(client.shutdown)

            with mock.patch.dict(os.environ, {"CODEX_MCP_HEADLESS": "0"}):
                run_server.handle_message(
                    client,
                    {
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-03-26",
                            "clientInfo": {"name": "antigravity-desktop", "version": "2.36.0"},
                        },
                    },
                )
                tools = run_server.handle_message(client, {"id": 2, "method": "tools/list", "params": {}})["tools"]
                resources = run_server.handle_message(client, {"id": 3, "method": "resources/list", "params": {}})["resources"]
                self.assertEqual(len(tools), len(run_server.TOOLS))
                self.assertEqual([r["uri"] for r in resources], [run_server.SIDEBAR_URI, run_server.DASHBOARD_URI])

    def test_auto_headless_requires_verified_client_info_not_bare_orca_env(self) -> None:
        env_with_orca_cli_only = {
            "CODEX_MCP_HEADLESS": "auto",
            "ORCA_CLI_COMMAND": r"C:\orca\orca.exe",
        }
        headless, reason = resolve_headless_mode(None, env_with_orca_cli_only)
        self.assertFalse(headless)
        self.assertIn("default_desktop_compatible", reason)

        headless_cli, reason_cli = resolve_headless_mode({"name": "antigravity-cli"}, env_with_orca_cli_only)
        self.assertTrue(headless_cli)
        self.assertIn("antigravity-cli", reason_cli)

        headless_desktop, _ = resolve_headless_mode(
            {"name": "antigravity-desktop"},
            {
                "CODEX_MCP_HEADLESS": "auto",
                "ORCA_STRUCTURED_SESSION": "1",
                "ORCA_SHARED_TOOL_PROCESS_PROVIDER": "antigravity",
            },
        )
        self.assertFalse(headless_desktop)

        headless_orca_ag, reason_orca = resolve_headless_mode(
            {"name": "antigravity"},
            {
                "CODEX_MCP_HEADLESS": "auto",
                "ORCA_STRUCTURED_SESSION": "1",
                "ORCA_SHARED_TOOL_PROCESS_PROVIDER": "antigravity",
            },
        )
        self.assertTrue(headless_orca_ag)
        self.assertIn("orca_structured_host", reason_orca)

        # Regression: 'antigravity-client' contains 'cli' as a substring of 'client'
        # and must NOT be misclassified as headless on Desktop without Orca env.
        headless_ag_client_desktop, reason_ag_desktop = resolve_headless_mode(
            {"name": "antigravity-client", "version": "v1.0.0"},
            {"CODEX_MCP_HEADLESS": "auto"},
        )
        self.assertFalse(headless_ag_client_desktop)
        self.assertIn("desktop_client", reason_ag_desktop)

        headless_ag_client_orca, reason_ag_orca = resolve_headless_mode(
            {"name": "antigravity-client", "version": "v1.0.0"},
            {
                "CODEX_MCP_HEADLESS": "auto",
                "ORCA_STRUCTURED_SESSION": "1",
                "ORCA_SHARED_TOOL_PROCESS_PROVIDER": "antigravity",
            },
        )
        self.assertTrue(headless_ag_client_orca)
        self.assertIn("orca_structured_host", reason_ag_orca)

        # Real interactive Orca sessions expose ORCA_STRUCTURED_SESSION=1 + ORCA_CLI_COMMAND
        # without ORCA_SHARED_TOOL_PROCESS_PROVIDER.
        headless_ag_client_orca_cli, reason_ag_orca_cli = resolve_headless_mode(
            {"name": "antigravity-client", "version": "v1.0.0"},
            {
                "CODEX_MCP_HEADLESS": "auto",
                "ORCA_STRUCTURED_SESSION": "1",
                "ORCA_CLI_COMMAND": r"C:\orca\orca.exe",
            },
        )
        self.assertTrue(headless_ag_client_orca_cli)
        self.assertIn("orca_structured_host", reason_ag_orca_cli)

        # Bare ORCA_CLI_COMMAND without ORCA_STRUCTURED_SESSION=1 must stay Desktop-safe.
        headless_ag_client_bare_orca_cli, reason_bare = resolve_headless_mode(
            {"name": "antigravity-client", "version": "v1.0.0"},
            {
                "CODEX_MCP_HEADLESS": "auto",
                "ORCA_CLI_COMMAND": r"C:\orca\orca.exe",
            },
        )
        self.assertFalse(headless_ag_client_bare_orca_cli)
        self.assertIn("desktop_client", reason_bare)


class TestAdaptiveNativeBackground(unittest.TestCase):
    def test_valid_progress_token_accepts_zero_and_rejects_bool_or_empty(self) -> None:
        self.assertTrue(is_valid_progress_token(0))
        self.assertTrue(is_valid_progress_token(42))
        self.assertTrue(is_valid_progress_token("tok-1"))
        self.assertFalse(is_valid_progress_token(None))
        self.assertFalse(is_valid_progress_token(""))
        self.assertFalse(is_valid_progress_token(False))
        self.assertFalse(is_valid_progress_token(True))

    def test_auto_mode_requires_verified_host_and_valid_progress_token_including_zero(self) -> None:
        env = {"CODEX_MCP_NATIVE_BACKGROUND": "auto"}
        enabled, reason = should_use_native_background(
            client_info={"name": "antigravity-cli"}, progress_token=0, env=env,
        )
        self.assertTrue(enabled)
        self.assertIn("verified_host+progress_token", reason)

        no_token, _ = should_use_native_background(
            client_info={"name": "antigravity-cli"}, progress_token=None, env=env,
        )
        self.assertFalse(no_token)

        unknown_host, _ = should_use_native_background(
            client_info={"name": "unknown-mcp-client"}, progress_token=0, env=env,
        )
        self.assertFalse(unknown_host)

        forced_on, _ = should_use_native_background(
            client_info=None, progress_token=None, env={"CODEX_MCP_NATIVE_BACKGROUND": "1"},
        )
        self.assertTrue(forced_on)

        forced_off, _ = should_use_native_background(
            client_info={"name": "antigravity-cli"}, progress_token=0, env={"CODEX_MCP_NATIVE_BACKGROUND": "0"},
        )
        self.assertFalse(forced_off)

    def test_handle_message_auto_native_background_with_zero_progress_token(self) -> None:
        dummy_client = mock.MagicMock()
        dummy_client.get_client_info.return_value = {"name": "antigravity-cli", "version": "1.5.0"}
        dummy_client.run_task.return_value = {
            "status": "completed", "thread_id": "t0", "model": "gpt-6.2-sol",
            "reasoning_effort": "low", "sandbox": "read-only", "text": "ok",
        }
        with mock.patch.dict(os.environ, {"CODEX_MCP_NATIVE_BACKGROUND": "auto"}):
            res_ok = run_server.handle_message(
                dummy_client,
                {
                    "jsonrpc": "2.0",
                    "id": 201,
                    "method": "tools/call",
                    "params": {
                        "name": "codex_run_task",
                        "arguments": {"prompt": "hi", "cwd": os.getcwd(), "sandbox": "read-only"},
                        "_meta": {"progressToken": 0},
                    },
                },
                received_at=10.0,
                can_wait=True,
            )
            self.assertFalse(res_ok.get("isError", False))
            _, kwargs_ok = dummy_client.run_task.call_args
            self.assertIsNone(kwargs_ok["sync_wait_sec"])
            self.assertIsNone(kwargs_ok["deadline"])
            self.assertTrue(kwargs_ok["native_background"])

            res_fallback = run_server.handle_message(
                dummy_client,
                {
                    "jsonrpc": "2.0",
                    "id": 202,
                    "method": "tools/call",
                    "params": {
                        "name": "codex_run_task",
                        "arguments": {"prompt": "hi", "cwd": os.getcwd(), "sandbox": "read-only"},
                    },
                },
                received_at=10.0,
                can_wait=True,
            )
            self.assertFalse(res_fallback.get("isError", False))
            _, kwargs_fb = dummy_client.run_task.call_args
            self.assertEqual(kwargs_fb["sync_wait_sec"], DEFAULT_SYNC_WAIT_SEC)
            self.assertEqual(kwargs_fb["deadline"], 10.0 + DEFAULT_SYNC_WAIT_SEC)

    def test_dispatch_emits_progress_notification_for_integer_zero_token(self) -> None:
        emitted: list[dict] = []
        dummy_client = mock.MagicMock()
        dummy_client.get_client_info.return_value = {"name": "antigravity-cli"}

        def fake_ask(*, progress_hook, **kwargs):
            self.assertIsNotNone(progress_hook)
            progress_hook("step zero")
            return {"status": "completed", "text": "ok"}

        dummy_client.ask.side_effect = fake_ask
        with mock.patch.object(run_server, "_write_stdout", side_effect=emitted.append):
            run_server._dispatch_request(
                dummy_client,
                {
                    "jsonrpc": "2.0",
                    "id": "req-zero-token",
                    "method": "tools/call",
                    "params": {
                        "name": "codex_ask",
                        "arguments": {"prompt": "ping"},
                        "_meta": {"progressToken": 0},
                    },
                },
            )
        progress_msgs = [m for m in emitted if m.get("method") == "notifications/progress"]
        self.assertEqual(len(progress_msgs), 1)
        self.assertEqual(progress_msgs[0]["params"]["progressToken"], 0)
        self.assertEqual(progress_msgs[0]["params"]["message"], "step zero")


class TestWorkspaceWriteGuardAndCanonicalRoot(unittest.TestCase):
    def test_blocks_drive_root_home_and_bot_home_including_subdirs_and_aliases(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            fake_home = Path(tmp) / "fake_home"
            bots_root = fake_home / ".orca" / "bots"
            bot_dir = bots_root / "bot"
            bot_sub = bot_dir / "memory"
            bot_sub.mkdir(parents=True)

            custom_bot = Path(tmp) / "custom_bot"
            custom_bot_sub = custom_bot / "nested"
            custom_bot_sub.mkdir(parents=True)
            (custom_bot / "bot.json").write_text("{}", encoding="utf-8")
            (custom_bot / "SOUL.md").write_text("# Bot", encoding="utf-8")

            normal_dir = Path(tmp) / "normal_project"
            normal_dir.mkdir()

            drive_root = Path(os.path.abspath(tmp)).anchor
            with self.assertRaisesRegex(ValueError, "filesystem root"):
                validate_workspace_write(drive_root, home_dir=fake_home)

            with self.assertRaisesRegex(ValueError, "user home directory"):
                validate_workspace_write(str(fake_home), home_dir=fake_home)

            for guarded in (bots_root, bot_dir, bot_sub, custom_bot, custom_bot_sub):
                with self.subTest(guarded=str(guarded)):
                    with self.assertRaisesRegex(ValueError, "Orca bot home"):
                        validate_workspace_write(str(guarded), home_dir=fake_home)

            # Relative traversal into bot home is also blocked.
            rel_to_bot = os.path.join(str(normal_dir), "..", "fake_home", ".orca", "bots", "bot")
            with self.assertRaisesRegex(ValueError, "Orca bot home"):
                validate_workspace_write(rel_to_bot, home_dir=fake_home)

            # Junction / symlink alias targeting bot home is resolved and blocked.
            alias_link = Path(tmp) / "bot_alias"
            if _create_junction_or_symlink(alias_link, bot_dir):
                try:
                    with self.assertRaisesRegex(ValueError, "Orca bot home"):
                        validate_workspace_write(str(alias_link), home_dir=fake_home)
                finally:
                    try:
                        os.rmdir(alias_link) if sys.platform == "win32" else alias_link.unlink()
                    except OSError:
                        pass

            # Normal non-Git temp directory is allowed by default.
            resolved = validate_workspace_write(str(normal_dir), home_dir=fake_home)
            self.assertEqual(os.path.normcase(resolved), os.path.normcase(os.path.realpath(str(normal_dir))))

            # Optional Git-only mode rejects non-Git directory.
            with self.assertRaisesRegex(ValueError, "non-Git directory"):
                validate_workspace_write(str(normal_dir), require_git=True, home_dir=fake_home)

    def test_client_entrypoints_enforce_guard_for_write_only_not_read_only(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            client = CodexAppServerClient()
            client._jobs_path = Path(tmp) / "jobs.json"
            client.telemetry = TelemetryStore(Path(tmp) / "telemetry.jsonl")
            self.addCleanup(client.shutdown)

            bot_dir = Path(tmp) / "my_bot"
            bot_dir.mkdir()
            (bot_dir / "bot.json").write_text("{}", encoding="utf-8")
            (bot_dir / "SOUL.md").write_text("# Soul", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Orca bot home"):
                client.run_task(prompt="edit", cwd=str(bot_dir), sandbox="workspace-write")
            with self.assertRaisesRegex(ValueError, "Orca bot home"):
                client.start_task(prompt="edit", cwd=str(bot_dir), sandbox="workspace-write")
            with self.assertRaisesRegex(ValueError, "Orca bot home"):
                client._launch_job(
                    mode="task", tool="direct", prompt="edit", cwd=str(bot_dir),
                    sandbox="workspace-write", model=None, reasoning_effort=None,
                    thread_id=None, timeout_sec=60.0,
                )

            # Read-only tasks on bot home remain allowed.
            with mock.patch.object(client, "_execute_turn", return_value={"status": "completed", "text": "ro ok"}):
                res = client.run_task(prompt="read", cwd=str(bot_dir), sandbox="read-only", sync_wait_sec=5)
                self.assertEqual(res["text"], "ro ok")

            # Optional require_git_for_write setting / env blocks non-Git write.
            non_git = Path(tmp) / "scratch"
            non_git.mkdir()
            with mock.patch.dict(os.environ, {"CODEX_MCP_REQUIRE_GIT_WRITE": "1"}):
                with self.assertRaisesRegex(ValueError, "non-Git directory"):
                    client.start_task(prompt="edit", cwd=str(non_git), sandbox="workspace-write")

            self.assertTrue(is_require_git_write_enabled(setting_value=True, env={}))
            self.assertFalse(is_require_git_write_enabled(setting_value=True, env={"CODEX_MCP_REQUIRE_GIT_WRITE": "0"}))

    def test_canonical_workspace_root_matches_subdir_case_junction_and_separates_worktrees(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "RepoMain"
            repo.mkdir()
            def git(cwd: Path, *args: str) -> None:
                subprocess.run(
                    ["git", "-C", str(cwd), *args],
                    check=True,
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                )

            git(repo, "init")
            git(repo, "config", "user.name", "Test")
            git(repo, "config", "user.email", "test@example.com")
            (repo / "README.md").write_text("hi\n", encoding="utf-8")
            git(repo, "add", ".")
            git(repo, "commit", "-m", "init")

            sub = repo / "src" / "pkg"
            sub.mkdir(parents=True)
            root_key = canonical_workspace_root(str(repo))
            self.assertEqual(canonical_workspace_root(str(sub)), root_key)
            if sys.platform == "win32":
                self.assertEqual(canonical_workspace_root(str(repo).lower()), root_key)

            alias = Path(tmp) / "repo_junction"
            if _create_junction_or_symlink(alias, sub):
                try:
                    self.assertEqual(canonical_workspace_root(str(alias)), root_key)
                finally:
                    try:
                        os.rmdir(alias) if sys.platform == "win32" else alias.unlink()
                    except OSError:
                        pass

            wt_dir = Path(tmp) / "repo_wt2"
            git(repo, "worktree", "add", "-b", "wt2", str(wt_dir))
            wt_key = canonical_workspace_root(str(wt_dir))
            self.assertNotEqual(wt_key, root_key)


class TestDiagnosticsAndSmartDiscovery(unittest.TestCase):
    def test_discovery_prefers_stable_release_over_windowsapps_alpha(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            alpha_exe = Path(tmp) / "windowsapps" / "codex.exe"
            stable_exe = Path(tmp) / "nvm" / "codex.exe"
            alpha_exe.parent.mkdir(parents=True)
            stable_exe.parent.mkdir(parents=True)
            alpha_exe.write_text("", encoding="utf-8")
            stable_exe.write_text("", encoding="utf-8")

            versions = {
                os.path.normpath(str(alpha_exe)): "codex-cli 0.174.0-alpha.17",
                os.path.normpath(str(stable_exe)): "codex-cli 0.174.0",
            }
            self.assertGreater(
                _parse_semver_rank("codex-cli 0.174.0"),
                _parse_semver_rank("codex-cli 0.174.0-alpha.17"),
            )

            with (
                mock.patch.dict(os.environ, {"CODEX_BIN": ""}),
                mock.patch("codex_mcp.discovery.sys.platform", "win32"),
                mock.patch("codex_mcp.discovery._extract_windowsapps_root_from_config", return_value=None),
                mock.patch("codex_mcp.discovery._windows_npm_nvm_candidates", return_value=[str(stable_exe)]),
                mock.patch("codex_mcp.discovery.glob.glob", return_value=[str(alpha_exe)]),
                mock.patch("codex_mcp.discovery.shutil.which", return_value=None),
            ):
                info = inspect_codex_exe(
                    appx_location_fn=lambda: None,
                    version_probe_fn=lambda p: versions.get(os.path.normpath(p)),
                    probe_version=True,
                )
            self.assertEqual(info["path"], os.path.normpath(str(stable_exe)))
            self.assertEqual(info["source"], "nvm_npm")
            self.assertEqual(info["version"], "codex-cli 0.174.0")

    def test_discovery_warns_when_codex_bin_is_missing_and_falls_back(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            fallback_exe = Path(tmp) / "codex.exe"
            fallback_exe.write_text("", encoding="utf-8")
            missing_env = str(Path(tmp) / "does-not-exist.exe")
            with (
                mock.patch.dict(os.environ, {"CODEX_BIN": missing_env}),
                mock.patch("codex_mcp.discovery.sys.platform", "win32"),
                mock.patch("codex_mcp.discovery._extract_windowsapps_root_from_config", return_value=None),
                mock.patch("codex_mcp.discovery._windows_npm_nvm_candidates", return_value=[str(fallback_exe)]),
                mock.patch("codex_mcp.discovery.glob.glob", return_value=[]),
                mock.patch("codex_mcp.discovery.shutil.which", return_value=None),
            ):
                info = inspect_codex_exe(
                    appx_location_fn=lambda: None,
                    version_probe_fn=lambda _: "codex-cli 0.174.0",
                    probe_version=True,
                )
            self.assertEqual(info["path"], os.path.normpath(str(fallback_exe)))
            self.assertFalse(info["codex_bin_env_valid"])
            self.assertIn("missing file", info["warning"])

    def test_run_doctor_includes_host_runtime_lock_dir_and_codex_metadata(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            client = CodexAppServerClient()
            client._jobs_path = Path(tmp) / "jobs.json"
            client.telemetry = TelemetryStore(Path(tmp) / "telemetry.jsonl")
            client.set_client_info({"name": "antigravity-cli", "version": "1.5.2"})
            self.addCleanup(client.shutdown)

            fake_exe_info = {
                "path": r"C:\fake\codex.exe",
                "source": "nvm_npm",
                "version": "codex-cli 0.174.0",
                "codex_bin_env": None,
                "codex_bin_env_valid": None,
                "warning": None,
            }
            with (
                mock.patch.dict(os.environ, {"CODEX_MCP_HEADLESS": "auto", "CODEX_MCP_NATIVE_BACKGROUND": "auto"}),
                mock.patch("codex_mcp.client.inspect_codex_exe", return_value=fake_exe_info),
                mock.patch.object(client, "ensure_started"),
                mock.patch.object(
                    client,
                    "list_models",
                    return_value={
                        "user_agent": "codex-cli/0.174.0",
                        "account": {"type": "chatgpt"},
                        "configured_default_model": "gpt-6.2-sol",
                        "configured_default_reasoning_effort": "high",
                        "models": [{"id": "gpt-6.2-sol"}],
                    },
                ),
            ):
                report = client.run_doctor()

            self.assertEqual(report["codex_exe"], r"C:\fake\codex.exe")
            self.assertEqual(report["codex_exe_source"], "nvm_npm")
            self.assertEqual(report["codex_version"], "codex-cli 0.174.0")
            hr = report["host_runtime"]
            self.assertTrue(hr["headless"])
            self.assertIn("antigravity-cli", hr["headless_reason"])
            self.assertEqual(hr["native_background_mode"], "auto")
            self.assertTrue(hr["lock_dir"]["writable"])
            self.assertEqual(hr["client_info"]["name"], "antigravity-cli")


if __name__ == "__main__":
    unittest.main()
