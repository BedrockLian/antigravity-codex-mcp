"""Unit tests for CodexMCP discovery, config parsing, telemetry, git delta, and MCP App framing."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
import ntpath
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import codex_client
import codex_mcp.client as codex_mcp_client
import run_server


class TestCodexDiscoveryAndConfig(unittest.TestCase):
    def test_find_codex_exe_prefers_explicit_and_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            explicit = Path(tmp) / "explicit.exe"
            env_exe = Path(tmp) / "env.exe"
            explicit.write_text("", encoding="utf-8")
            env_exe.write_text("", encoding="utf-8")

            self.assertEqual(
                codex_client.find_codex_exe(str(explicit), appx_location_fn=lambda: None),
                os.path.normpath(str(explicit)),
            )
            with mock.patch.dict(os.environ, {"CODEX_BIN": str(env_exe)}):
                self.assertEqual(
                    codex_client.find_codex_exe(None, appx_location_fn=lambda: None),
                    os.path.normpath(str(env_exe)),
                )

    def test_find_codex_exe_prefers_config_windowsapps_over_glob(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = r"C:\Program Files\WindowsApps\OpenAI.Codex_26.1120.6357.0_x64__abc"
            expected_exe = ntpath.join(fake_root, "app", "resources", "codex.exe")
            glob_exe = expected_exe.replace("26.1120.6357.0", "26.1121.6357.0")

            cfg_file = Path(tmp) / "config.toml"
            notify_exe = ntpath.join(fake_root, "app", "tool.exe")
            cfg_file.write_text(f"notify = [{json.dumps(notify_exe)}]", encoding="utf-8")

            with (
                mock.patch.dict(os.environ, {"CODEX_BIN": ""}),
                mock.patch("codex_mcp.discovery.sys.platform", "win32"),
                mock.patch("codex_mcp.discovery.glob.glob", return_value=[glob_exe]),
                mock.patch("codex_mcp.discovery.shutil.which", return_value=None),
                mock.patch(
                    "codex_mcp.discovery.os.path.isfile",
                    side_effect=lambda p: Path(p) == cfg_file or ntpath.normpath(p) in {expected_exe, glob_exe},
                ),
            ):
                resolved = codex_client.find_codex_exe(
                    None,
                    config_path=cfg_file,
                    appx_location_fn=lambda: None,
                )
            self.assertEqual(ntpath.normpath(resolved), expected_exe)

    def test_find_codex_exe_uses_platform_fallbacks(self) -> None:
        cases = (
            ("darwin", "/Applications/Codex.app/Contents/Resources/codex"),
            ("darwin", "/opt/homebrew/bin/codex"),
            ("linux", str(Path.home() / ".local" / "bin" / "codex")),
            ("linux", "/usr/local/bin/codex"),
        )
        for platform, expected in cases:
            with (
                self.subTest(platform=platform, expected=expected),
                mock.patch("codex_mcp.discovery.sys.platform", platform),
                mock.patch.dict(os.environ, {"CODEX_BIN": ""}),
                mock.patch("codex_mcp.discovery.shutil.which", return_value=None),
                mock.patch("codex_mcp.discovery.os.path.isfile", side_effect=lambda path: path == expected),
            ):
                appx_location_fn = mock.Mock()
                actual = codex_client.find_codex_exe(appx_location_fn=appx_location_fn)
                self.assertEqual(actual, os.path.normpath(expected))
                appx_location_fn.assert_not_called()

    def test_read_codex_defaults_parses_toml_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "config.toml").write_text(
                'model = "gpt-6.2-sol"\nmodel_reasoning_effort = "medium"\nservice_tier = "default"\n',
                encoding="utf-8",
            )
            (base / "models_cache.json").write_text(
                json.dumps(
                    {
                        "models": [
                            {
                                "slug": "gpt-6.2-sol",
                                "display_name": "GPT-6.2-Sol",
                                "default_reasoning_level": "low",
                                "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}],
                                "visibility": "list",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            defaults = codex_client.read_codex_defaults(base)
            self.assertEqual(defaults["default_model"], "gpt-6.2-sol")
            self.assertEqual(defaults["default_reasoning_effort"], "medium")
            self.assertIn("gpt-6.2-sol", defaults["cached_models"])
            self.assertEqual(
                defaults["cached_models"]["gpt-6.2-sol"]["supported_reasoning_levels"],
                ["low", "high"],
            )

    def test_git_delta_reports_non_git_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(codex_client.get_git_status_map(tmp))
            delta = codex_client.compute_git_delta(tmp, None)
            self.assertEqual(delta, {"is_git_repo": False, "changed_files": [], "diff_stat": ""})

    def test_git_audit_does_not_inherit_mcp_stdin(self) -> None:
        not_a_repo = subprocess.CompletedProcess(["git"], 128, stdout="", stderr="")
        with mock.patch("codex_mcp.git_audit.subprocess.run", return_value=not_a_repo) as run_git:
            self.assertIsNone(codex_client.get_git_status_map("."))
        self.assertEqual(run_git.call_args.kwargs.get("stdin"), subprocess.DEVNULL)

    def test_git_delta_detects_edits_to_already_dirty_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args: str) -> None:
                subprocess.run(["git", "-C", tmp, *args], check=True, capture_output=True)

            git("init")
            git("config", "core.autocrlf", "false")
            git("config", "commit.gpgsign", "false")
            git("config", "user.email", "test@example.com")
            git("config", "user.name", "CodexMCP Test")
            subdir = root / "workspace"
            subdir.mkdir()
            touched = subdir / "dirty file.txt"
            untouched = root / "previously-dirty.txt"
            for path in (touched, untouched):
                path.write_bytes(b"clean\n")
            git("add", ".")
            git("commit", "-m", "Initial commit")

            touched.write_bytes(b"dirty\n")
            untouched.write_bytes(b"user edits\n")
            untracked = root / "untracked.txt"
            untracked.write_bytes(b"first\n")
            before = codex_client.get_git_status_map(str(subdir))
            self.assertEqual(codex_client.compute_git_delta(str(subdir), before)["diff_stat"], "")

            old_stat = touched.stat()
            touched.write_bytes(b"codex\n")
            os.utime(touched, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))
            untracked.write_bytes(b"second\n")
            (root / "new.txt").write_bytes(b"new\n")
            delta = codex_client.compute_git_delta(str(subdir), before)
            self.assertEqual(delta["changed_files"], [
                {"path": "new.txt", "status": "??"},
                {"path": "untracked.txt", "status": "??"},
                {"path": "workspace/dirty file.txt", "status": "M"},
            ])
            self.assertIn("workspace/dirty file.txt", delta["diff_stat"])
            self.assertNotIn("previously-dirty.txt", delta["diff_stat"])


class TestTelemetryStore(unittest.TestCase):
    def test_daily_trend_and_p95_use_all_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "telemetry.jsonl"
            store = codex_client.TelemetryStore(path=path)
            today = datetime.now().astimezone().date()
            days = [(today - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
            self.assertEqual(store.get_snapshot()["stats"]["p95_duration_ms"], 0)
            records = [
                {"date": days[-1], "duration_ms": i, "status": "completed", "token_usage": {"total_tokens": 2}}
                for i in range(1, 19)
            ]
            records.extend([
                {"date": days[-1], "duration_ms": 19, "status": "failed"},
                {"date": (today - timedelta(days=7)).isoformat(), "duration_ms": 200, "status": "completed"},
            ])
            path.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")

            snapshot = store.get_snapshot(limit=1)
            stats = snapshot["stats"]
            self.assertEqual(len(snapshot["history"]), 1)
            self.assertEqual(stats["p95_duration_ms"], 19)
            self.assertEqual([day["date"] for day in stats["daily_7d"]], days)
            self.assertEqual(stats["daily_7d"][0], {
                "date": days[0], "label": days[0][5:], "calls": 0, "tokens": 0, "failed": 0,
            })
            self.assertEqual(stats["daily_7d"][-1], {
                "date": days[-1], "label": days[-1][5:], "calls": 19, "tokens": 36, "failed": 1,
            })

    def test_record_active_complete_aggregate_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = codex_client.TelemetryStore(path=Path(tmp) / "telemetry.jsonl")
            cid = store.start_call(
                tool="codex_ask",
                model="gpt-6.1-sol",
                reasoning_effort="low",
                sandbox="read-only",
                cwd=tmp,
                prompt="Explain X",
            )
            snap_live = store.get_snapshot(limit=10)
            self.assertEqual(len(snap_live["active_calls"]), 1)
            self.assertEqual(snap_live["active_calls"][0]["model"], "gpt-6.1-sol")

            store.finish_call(
                cid,
                status="completed",
                model="gpt-6.1-sol",
                reasoning_effort="low",
                sandbox="readOnly",
                cwd=tmp,
                thread_id="th-1",
                duration_ms=1200,
                token_usage={
                    "input_tokens": 1000,
                    "cached_input_tokens": 400,
                    "output_tokens": 150,
                    "reasoning_output_tokens": 20,
                    "total_tokens": 1150,
                },
                summary_preview="Done",
            )

            snap = store.get_snapshot(limit=10)
            self.assertEqual(len(snap["active_calls"]), 0)
            self.assertEqual(snap["stats"]["total_calls"], 1)
            self.assertEqual(snap["stats"]["success_count"], 1)
            self.assertEqual(snap["stats"]["total_tokens"], 1150)
            self.assertEqual(snap["stats"]["cache_hit_rate"], 40.0)
            self.assertEqual(snap["stats"]["by_model"][0]["model"], "gpt-6.1-sol")
            self.assertEqual(snap["history"][0]["thread_id"], "th-1")

            store.clear()
            snap_cleared = store.get_snapshot(limit=10)
            self.assertEqual(snap_cleared["stats"]["total_calls"], 0)
            self.assertEqual(snap_cleared["history"], [])


class TestAppServerClient(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.client = codex_client.CodexAppServerClient(sys.executable)
        self.client.telemetry = codex_client.TelemetryStore(Path(self.tmp) / "telemetry.jsonl")
        self.client._jobs_path = Path(self.tmp) / "jobs.json"
        self.client._jobs.clear()
        self.client._finished_jobs.clear()
        self.client._job_events.clear()
        self.addCleanup(self.client.shutdown)
        threads = []

        def track_thread(*args, **kwargs):
            thread = threading.Thread(*args, **kwargs)
            threads.append(thread)
            return thread

        def join_threads():
            for thread in threads:
                if thread.ident is not None:
                    thread.join(timeout=3)
                    self.assertFalse(thread.is_alive())

        client_threading = mock.Mock(wraps=threading)
        client_threading.Thread.side_effect = track_thread
        self.enterContext(mock.patch.object(codex_mcp_client, "threading", client_threading))
        self.addCleanup(join_threads)

    def test_turn_notifications_update_live_steps_and_keep_final_message(self) -> None:
        snapshots = []
        def request(method, params, *, timeout_sec):
            if method == "thread/start":
                return {"thread": {"id": "th-1"}}
            self.assertEqual(method, "turn/start")
            events = self.client._thread_queues["th-1"]
            for kind in ("commandExecution", "fileChange", "reasoning", "mcpToolCall", "plan", "agentMessage"):
                item = {"type": kind, "phase": "final_answer", "text": "Final answer"}
                for state in ("started", "completed"):
                    events.put({"method": f"item/{state}", "params": {"turnId": "turn-1", "item": item}})
            events.put({"method": "turn/completed", "params": {"turn": {"id": "turn-1", "status": "completed"}}})
            return {"turn": {"id": "turn-1"}}

        telemetry = self.client.telemetry
        record_step = telemetry.record_step

        def on_step(call_id, kind, label):
            record_step(call_id, kind, label)
            snapshots.append(telemetry.get_snapshot()["active_calls"][0])

        with (
            mock.patch.object(self.client, "ensure_started"),
            mock.patch.object(self.client, "_request", side_effect=request),
            mock.patch.object(telemetry, "record_step", side_effect=on_step),
        ):
            result = self.client.ask(prompt="Test", cwd=self.tmp)

        self.assertEqual(result["text"], "Final answer")
        self.assertEqual(snapshots[0]["progress_note"], "Started command execution")
        self.assertEqual(len(snapshots[0]["steps"]), 1)
        self.assertEqual(len(snapshots[-1]["steps"]), 12)
        self.assertEqual(snapshots[-1]["steps"][-1]["label"], "Final answer")
        self.assertEqual(snapshots[-1]["steps"][-1]["kind"], "agentMessage")
        self.assertIn("ts", snapshots[-1]["steps"][-1])

    def test_step_history_is_bounded(self) -> None:
        store = self.client.telemetry
        call_id = store.start_call(tool="codex_ask", model=None, reasoning_effort=None,
                                   sandbox="read-only", cwd=self.tmp, prompt="Test")
        for i in range(14):
            store.record_step(call_id, "reasoning", str(i))
        active = store.get_snapshot()["active_calls"][0]
        self.assertEqual([step["label"] for step in active["steps"]], list(map(str, range(2, 14))))
        self.assertEqual(active["progress_note"], "13")

    def test_sync_jobs_preserve_results_errors_and_execution_modes(self) -> None:
        result = {"status": "completed", "text": "answer"}
        error = RuntimeError("original turn error")
        audit_calls = []

        def baseline(cwd):
            self.assertTrue(self.client._thread_locks["thread"].locked())
            audit_calls.append(cwd)
            return {"before": "state"}

        def delta(cwd, before):
            self.assertTrue(self.client._thread_locks["thread"].locked())
            self.assertEqual(before, {"before": "state"})
            audit_calls.append(cwd)
            return {"diff_stat": "1 file changed"}

        with (
            mock.patch.dict(os.environ, {"CODEX_DEFAULT_TIMEOUT_SEC": ""}),
            mock.patch.object(self.client, "_get_ask_cwd", return_value=self.tmp) as ask_cwd,
            mock.patch.object(self.client, "_execute_turn", return_value=result) as execute,
            mock.patch.object(codex_mcp_client, "get_git_status_map", side_effect=baseline),
            mock.patch.object(codex_mcp_client, "compute_git_delta", side_effect=delta),
        ):
            self.assertIs(self.client.ask(prompt="read", sync_wait_sec=2), result)
            ask_cwd.assert_called_once_with()
            self.assertEqual(execute.call_args.kwargs["cwd"], self.tmp)
            self.assertEqual(execute.call_args.kwargs["sandbox"], "read-only")
            self.assertEqual(execute.call_args.kwargs["timeout_sec"], 600.0)
            self.assertEqual(audit_calls, [])

            self.assertIs(self.client.run_task(prompt="write", cwd=self.tmp, thread_id="thread", sync_wait_sec=2), result)
            self.assertEqual(result["diff_stat"], "1 file changed")
            self.assertEqual(execute.call_args.kwargs["sandbox"], "workspace-write")
            self.assertEqual(execute.call_args.kwargs["timeout_sec"], 900.0)
            self.assertEqual(audit_calls, [self.tmp, self.tmp])

            execute.side_effect = error
            for call, kwargs in (
                (self.client.ask, {}),
                (self.client.run_task, {"cwd": self.tmp, "thread_id": "thread"}),
            ):
                with self.subTest(tool=call.__name__), self.assertRaises(RuntimeError) as raised:
                    call(prompt="fail", sync_wait_sec=2, **kwargs)
                self.assertIs(raised.exception, error)
                response = run_server.handle_message(self.client, {
                    "method": "tools/call",
                    "params": {"name": f"codex_{call.__name__}", "arguments": {"prompt": "fail", "sync_wait_sec": 2, **kwargs}},
                })
                self.assertTrue(response["isError"])
                self.assertEqual(response["content"][0]["text"], str(error))

    def test_sync_handoff_then_status_wait_returns_result_and_one_telemetry_record(self) -> None:
        for tool in ("ask", "run_task"):
            with self.subTest(tool=tool):
                result = {"status": "completed", "text": tool}
                release = threading.Event()
                waiting = threading.Event()
                telemetry_written = threading.Event()
                sync_progress = mock.Mock()
                status_progress = mock.Mock()
                finish = self.client.telemetry.finish_call

                def finish_call(**payload):
                    finish(**payload)
                    telemetry_written.set()

                def execute(**kwargs):
                    self.assertTrue(release.wait(3))
                    kwargs["progress_cb"]("thread", "turn", "model", "low", "inProgress", "finalizing")
                    return result

                with (
                    mock.patch.object(self.client, "_execute_turn", side_effect=execute),
                    mock.patch.object(codex_mcp_client, "get_git_status_map"),
                    mock.patch.object(codex_mcp_client, "compute_git_delta", return_value={}),
                    mock.patch.object(self.client, "_try_interrupt") as interrupt,
                    mock.patch.object(self.client.telemetry, "finish_call", side_effect=finish_call),
                    ThreadPoolExecutor(max_workers=1) as pool,
                ):
                    handoff = getattr(self.client, tool)(
                        prompt=tool, cwd=self.tmp, sync_wait_sec=0.05, progress_hook=sync_progress,
                    )
                    self.assertEqual(handoff["status"], "running")
                    self.assertIs(handoff["handoff"], True)
                    job_id = handoff["job_id"]
                    self.assertEqual(handoff["tool"], f"codex_{tool}")
                    self.assertIn(job_id, handoff["next_action"])
                    event = self.client._job_events[job_id]
                    wait = event.wait

                    def observe_wait(timeout):
                        waiting.set()
                        return wait(timeout)

                    with mock.patch.object(event, "wait", side_effect=observe_wait):
                        future = pool.submit(self.client.task_status, job_id, wait_sec=2.0, progress_hook=status_progress)
                        try:
                            self.assertTrue(waiting.wait(1))
                            self.assertFalse(future.done())
                        finally:
                            release.set()
                        snapshot = future.result(timeout=1)
                    interrupt.assert_not_called()
                    self.assertTrue(telemetry_written.wait(1))
                self.assertEqual(snapshot["status"], "completed")
                self.assertIs(snapshot["result"], result)
                self.assertEqual(snapshot["turn_id"], "turn")
                sync_progress.assert_not_called()
                status_progress.assert_called_once_with("finalizing")
                self.assertNotIn(job_id, self.client._job_progress_sinks)
                records = self.client.telemetry.get_snapshot()["history"]
                self.assertEqual(
                    [(record["tool"], record["status"]) for record in records if record["job_id"] == job_id],
                    [(f"codex_{tool}", "completed")],
                )

    def test_sync_wait_reads_terminal_state_even_if_event_wait_reports_timeout(self) -> None:
        release = threading.Event()
        result = {"status": "completed", "text": "deadline result"}
        launch = self.client._launch_job

        def launch_at_deadline(**kwargs):
            job, event, sink = launch(**kwargs)
            wait = event.wait

            def timeout_at_completion(timeout):
                self.assertGreaterEqual(timeout, 0)
                self.assertLessEqual(timeout, 0.05)
                release.set()
                self.assertTrue(wait(1))
                return False

            event.wait = timeout_at_completion
            return job, event, sink

        def execute(**kwargs):
            self.assertTrue(release.wait(2))
            return result

        with (
            mock.patch.object(self.client, "_execute_turn", side_effect=execute),
            mock.patch.object(self.client, "_launch_job", side_effect=launch_at_deadline),
        ):
            self.assertIs(self.client.ask(prompt="race", cwd=self.tmp, sync_wait_sec=0.05), result)

    def test_status_wait_wakes_on_failure(self) -> None:
        release = threading.Event()
        waiting = threading.Event()

        def execute(**kwargs):
            self.assertTrue(release.wait(3))
            raise RuntimeError("turn failed")

        with mock.patch.object(self.client, "_execute_turn", side_effect=execute), ThreadPoolExecutor(1) as pool:
            job_id = self.client.ask(prompt="fail", cwd=self.tmp, sync_wait_sec=0)["job_id"]
            event = self.client._job_events[job_id]
            wait = event.wait

            def observe_wait(timeout):
                waiting.set()
                return wait(timeout)

            with mock.patch.object(event, "wait", side_effect=observe_wait):
                future = pool.submit(self.client.task_status, job_id, wait_sec=2.0)
                try:
                    self.assertTrue(waiting.wait(1))
                    self.assertFalse(future.done())
                finally:
                    release.set()
                status = future.result(timeout=1)
        self.assertEqual(status["status"], "failed")
        self.assertEqual(status["error"], "turn failed")
        self.assertIsNone(status["result"])

    def test_cancel_queued_job_skips_turn_and_completed_job_skips_interrupt(self) -> None:
        waiting = threading.Event()
        worker_exited = threading.Event()
        real_lock = self.client._thread_turn_lock

        @contextmanager
        def observe_lock(thread_id):
            waiting.set()
            try:
                with real_lock(thread_id):
                    yield
            finally:
                worker_exited.set()

        with (
            mock.patch.object(self.client, "_thread_turn_lock", side_effect=observe_lock),
            mock.patch.object(self.client, "_execute_turn", return_value={"thread_id": "thread", "turn_id": "turn"}) as execute,
            mock.patch.object(self.client, "_try_interrupt") as interrupt,
        ):
            with real_lock("thread"):
                queued = self.client.ask(prompt="queued", cwd=self.tmp, thread_id="thread", sync_wait_sec=0)
                self.assertTrue(waiting.wait(1))
                job_id = queued["job_id"]
                self.assertEqual(self.client.cancel_task(job_id)["status"], "cancelling")
                self.assertFalse(self.client._job_events[job_id].is_set())
                self.assertEqual(self.client.task_status(job_id)["status"], "cancelling")
            self.assertTrue(worker_exited.wait(1))
            self.assertEqual(self.client.task_status(job_id, wait_sec=2)["status"], "cancelled")
            execute.assert_not_called()

            self.client.ask(prompt="finish", cwd=self.tmp, sync_wait_sec=2)
            completed_id = next(reversed(self.client._jobs))
            self.assertEqual(self.client.cancel_task(completed_id)["status"], "completed")
            interrupt.assert_not_called()

    def test_cancel_before_turn_id_interrupts_when_turn_id_is_published(self) -> None:
        release = threading.Event()
        reached_turn_start = threading.Event()
        interrupted = threading.Event()

        def execute(**kwargs):
            progress = kwargs["progress_cb"]
            progress("thread", None, None, None, "inProgress", "thread ready")
            reached_turn_start.set()
            self.assertTrue(release.wait(2))
            progress("thread", "turn", None, None, "inProgress", "running")
            progress("thread", "turn", None, None, "inProgress", "second event")
            return {"thread_id": "thread", "turn_id": "turn"}

        with (
            mock.patch.object(self.client, "_execute_turn", side_effect=execute),
            mock.patch.object(self.client, "_try_interrupt", side_effect=lambda *_: interrupted.set()) as interrupt,
        ):
            job_id = self.client.ask(prompt="cancel", cwd=self.tmp, sync_wait_sec=0)["job_id"]
            try:
                self.assertTrue(reached_turn_start.wait(1))
                self.assertEqual(self.client.cancel_task(job_id)["status"], "cancelling")
                interrupt.assert_not_called()
            finally:
                release.set()
            self.assertTrue(interrupted.wait(1))
            self.assertEqual(self.client.task_status(job_id, wait_sec=2)["status"], "completed")
            interrupt.assert_called_once_with("thread", "turn")

    def test_start_task_allows_omitted_cwd_for_read_only(self) -> None:
        telemetry_written = threading.Event()
        finish = self.client.telemetry.finish_call

        def finish_call(**payload):
            finish(**payload)
            telemetry_written.set()

        with (
            mock.patch.dict(os.environ, {"CODEX_DEFAULT_TIMEOUT_SEC": ""}),
            mock.patch.object(self.client, "_get_ask_cwd", return_value=self.tmp) as get_cwd,
            mock.patch.object(self.client, "_execute_turn", return_value={"text": "done"}) as execute,
            mock.patch.object(codex_mcp_client, "get_git_status_map"),
            mock.patch.object(codex_mcp_client, "compute_git_delta", return_value={}),
            mock.patch.object(self.client.telemetry, "finish_call", side_effect=finish_call),
        ):
            response = run_server.handle_message(self.client, {
                "method": "tools/call", "params": {"name": "codex_start_task", "arguments": {
                    "prompt": "read", "sandbox": "read-only",
                }},
            })
            started = response["structuredContent"]
            self.assertEqual(started["cwd"], self.tmp)
            self.assertEqual(self.client.task_status(started["job_id"], wait_sec=2)["status"], "completed")
            get_cwd.assert_called_once_with()
            self.assertEqual(execute.call_args.kwargs["timeout_sec"], 1800.0)
            self.assertTrue(telemetry_written.wait(1))
            self.assertEqual(self.client.telemetry.get_snapshot()["history"][0]["tool"], "codex_start_task")
            with self.assertRaisesRegex(ValueError, "cwd is required when sandbox is 'workspace-write'"):
                self.client.start_task(prompt="write", sandbox="workspace-write")

    def test_wait_budgets_validate_values_and_read_environment(self) -> None:
        resolve = codex_mcp_client._resolve_sync_wait
        with mock.patch.dict(os.environ, {"CODEX_MCP_SYNC_WAIT_SEC": ""}):
            self.assertEqual(resolve(None), 120.0)
        with mock.patch.dict(os.environ, {"CODEX_MCP_SYNC_WAIT_SEC": "42.5"}):
            self.assertEqual(resolve(None), 42.5)
            self.assertEqual(resolve(0), 0.0)
            self.assertEqual(resolve(150), 150.0)
        for value in (True, -1, 151, float("nan"), float("inf"), "2"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    resolve(value)
                with self.assertRaisesRegex(ValueError, "wait_sec"):
                    self.client.task_status("unused", wait_sec=value)

    def test_followup_turn_uses_requested_sandbox_on_shared_thread(self) -> None:
        self.client._threads["shared"] = {"sandbox": "workspaceWrite", "cwd": self.tmp}

        def start_turn(method, params, *, timeout_sec):
            self.assertEqual(method, "turn/start")
            events = self.client._thread_queues["shared"]
            events.put({"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": "done"}}})
            events.put({"method": "turn/completed", "params": {"turn": {"id": "turn", "status": "completed"}}})
            return {"turn": {"id": "turn"}}

        with (
            mock.patch.object(self.client, "ensure_started"),
            mock.patch.object(self.client, "_request", side_effect=start_turn) as request,
            mock.patch.object(codex_mcp_client, "get_git_status_map"),
            mock.patch.object(codex_mcp_client, "compute_git_delta", return_value={}),
        ):
            answer = self.client.ask(prompt="read", cwd=self.tmp, thread_id="shared", sync_wait_sec=2)
            self.assertEqual(answer["sandbox"], "readOnly")
            self.assertEqual(request.call_args.args[1]["sandboxPolicy"], {"type": "readOnly", "networkAccess": False})
            task = self.client.run_task(prompt="write", cwd=self.tmp, thread_id="shared", sync_wait_sec=2)
            self.assertEqual(task["sandbox"], "workspaceWrite")
            self.assertEqual(request.call_args.args[1]["sandboxPolicy"]["type"], "workspaceWrite")

    def test_workspace_write_followup_updates_cwd_and_reapplies_policy(self) -> None:
        new_cwd = Path(self.tmp) / "new"
        new_cwd.mkdir()
        self.client._threads["shared"] = {"sandbox": "workspaceWrite", "cwd": self.tmp}

        def start_turn(method, params, *, timeout_sec):
            self.assertEqual(method, "turn/start")
            events = self.client._thread_queues["shared"]
            events.put({"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": "done"}}})
            events.put({"method": "turn/completed", "params": {"turn": {"id": "turn", "status": "completed"}}})
            return {"turn": {"id": "turn"}}

        with (
            mock.patch.object(self.client, "ensure_started"),
            mock.patch.object(self.client, "_request", side_effect=start_turn) as request,
            mock.patch.object(codex_mcp_client, "get_git_status_map"),
            mock.patch.object(codex_mcp_client, "compute_git_delta", return_value={}),
        ):
            for _ in range(2):
                result = self.client.run_task(prompt="write", cwd=str(new_cwd), thread_id="shared", sync_wait_sec=2)
                self.assertEqual(result["cwd"], str(new_cwd))
                params = request.call_args.args[1]
                self.assertEqual(params["cwd"], str(new_cwd))
                self.assertEqual(params["approvalPolicy"], "never")
                self.assertEqual(params["sandboxPolicy"], {
                    "type": "workspaceWrite", "networkAccess": False, "writableRoots": [],
                    "excludeTmpdirEnvVar": False, "excludeSlashTmp": False,
                })
                self.assertEqual(self.client._threads["shared"]["cwd"], str(new_cwd))
                self.assertEqual(self.client._threads["shared"]["sandbox"], "workspaceWrite")

    def test_cancel_during_initialization_or_resume_does_not_start_turn(self) -> None:
        for phase in ("ensure_started", "_start_or_resume_thread"):
            with self.subTest(phase=phase):
                entered = threading.Event()
                release = threading.Event()
                exited = threading.Event()
                release_lock = self.client._thread_turn_lock

                def pause():
                    entered.set()
                    self.assertTrue(release.wait(3))

                @contextmanager
                def observe_lock(thread_id):
                    with release_lock(thread_id):
                        try:
                            yield
                        finally:
                            exited.set()

                def resume(**kwargs):
                    if phase == "_start_or_resume_thread":
                        pause()
                    return "shared", {"sandbox": "readOnly", "cwd": self.tmp}

                with (
                    mock.patch.object(self.client, "_thread_turn_lock", side_effect=observe_lock),
                    mock.patch.object(self.client, "ensure_started", side_effect=pause if phase == "ensure_started" else None),
                    mock.patch.object(self.client, "_start_or_resume_thread", side_effect=resume) as start_thread,
                    mock.patch.object(self.client, "_request") as request,
                    mock.patch.object(self.client.telemetry, "finish_call", wraps=self.client.telemetry.finish_call) as finish,
                ):
                    job_id = self.client.ask(prompt="cancel", cwd=self.tmp, thread_id="shared", sync_wait_sec=0)["job_id"]
                    try:
                        self.assertTrue(entered.wait(1))
                        self.assertEqual(self.client.cancel_task(job_id)["status"], "cancelling")
                    finally:
                        release.set()
                    self.assertTrue(exited.wait(1))
                    self.assertEqual(self.client.task_status(job_id, wait_sec=2)["status"], "cancelled")
                    request.assert_not_called()
                    self.assertEqual(start_thread.call_count, int(phase == "_start_or_resume_thread"))
                    finish.assert_called_once()
                    self.assertEqual(finish.call_args.kwargs["status"], "cancelled")

    def test_telemetry_failure_does_not_delay_terminal_state_or_eviction(self) -> None:
        turn_release = threading.Event()
        waiting = threading.Event()
        flush_entered = threading.Event()
        flush_release = threading.Event()
        flush_exited = threading.Event()

        def execute(*, prompt, **kwargs):
            if prompt == "second":
                self.assertTrue(turn_release.wait(3))
            return {"status": "completed", "text": prompt}

        def broken_finish(**payload):
            if payload["summary_preview"] == "second":
                flush_entered.set()
                self.assertTrue(flush_release.wait(3))
                raise UnicodeEncodeError("utf-8", "\ud800", 0, 1, "unpaired surrogate")

        flush = self.client._flush_telemetry_finish

        def observe_flush(payload):
            flush(payload)
            if payload["summary_preview"] == "second":
                flush_exited.set()

        with (
            mock.patch.object(codex_mcp_client, "MAX_FINISHED_JOBS", 1),
            mock.patch.object(self.client, "_execute_turn", side_effect=execute),
            mock.patch.object(self.client, "_flush_telemetry_finish", side_effect=observe_flush),
            mock.patch.object(self.client.telemetry, "finish_call", side_effect=broken_finish),
            ThreadPoolExecutor(1) as pool,
        ):
            self.client.ask(prompt="first", cwd=self.tmp, sync_wait_sec=2)
            first_id = next(reversed(self.client._jobs))
            second_id = self.client.ask(prompt="second", cwd=self.tmp, sync_wait_sec=0)["job_id"]
            event = self.client._job_events[second_id]
            wait = event.wait

            def observe_wait(timeout):
                waiting.set()
                return wait(timeout)

            with mock.patch.object(event, "wait", side_effect=observe_wait):
                future = pool.submit(self.client.task_status, second_id, wait_sec=2)
                try:
                    self.assertTrue(waiting.wait(1))
                    turn_release.set()
                    self.assertTrue(flush_entered.wait(1))
                    snapshot = future.result(timeout=1)
                    self.assertEqual(snapshot["status"], "completed")
                    self.assertEqual(snapshot["result"]["text"], "second")
                    self.assertTrue(event.is_set())
                    self.assertEqual(list(self.client._finished_jobs), [second_id])
                    self.assertNotIn(first_id, self.client._jobs)
                    self.assertNotIn(first_id, self.client._job_events)
                    self.assertNotIn(second_id, self.client._job_progress_sinks)
                finally:
                    turn_release.set()
                    flush_release.set()
                self.assertTrue(flush_exited.wait(1))

    def test_concurrent_default_ask_cwd_is_created_once(self) -> None:
        creating = threading.Event()
        release = threading.Event()
        second_entered = threading.Event()

        def create(**kwargs):
            creating.set()
            self.assertTrue(release.wait(3))
            return self.tmp

        def second():
            second_entered.set()
            return self.client._get_ask_cwd()

        with (
            mock.patch.object(codex_mcp_client.tempfile, "mkdtemp", side_effect=create) as mkdtemp,
            ThreadPoolExecutor(2) as pool,
        ):
            first = pool.submit(self.client._get_ask_cwd)
            try:
                self.assertTrue(creating.wait(1))
                self.assertTrue(self.client._state_lock.locked())
                other = pool.submit(second)
                self.assertTrue(second_entered.wait(1))
            finally:
                release.set()
            self.assertEqual(first.result(timeout=1), self.tmp)
            self.assertEqual(other.result(timeout=1), self.tmp)
            mkdtemp.assert_called_once_with(prefix="codex-mcp-ask-")
            self.client._ask_cwd = None

    def test_terminal_job_retention_uses_completion_order(self) -> None:
        release = threading.Event()

        def execute(*, prompt, **kwargs):
            if prompt == "slow":
                self.assertTrue(release.wait(3))
            return {"status": "completed", "text": prompt}

        with (
            mock.patch.object(codex_mcp_client, "MAX_FINISHED_JOBS", 2),
            mock.patch.object(self.client, "_execute_turn", side_effect=execute),
        ):
            slow_id = self.client.ask(prompt="slow", cwd=self.tmp, sync_wait_sec=0)["job_id"]
            try:
                for prompt in ("first finished", "second finished"):
                    self.client.ask(prompt=prompt, cwd=self.tmp, sync_wait_sec=2, progress_hook=mock.Mock())
                    if prompt == "first finished":
                        first_id = next(reversed(self.client._jobs))
                self.assertEqual(self.client.task_status(slow_id)["status"], "running")
                self.assertIn(first_id, self.client._job_events)
            finally:
                release.set()
            self.assertEqual(self.client.task_status(slow_id, wait_sec=2)["status"], "completed")
            self.assertEqual(len(self.client._jobs), 2)
            self.assertNotIn(first_id, self.client._jobs)
            self.assertNotIn(first_id, self.client._job_events)
            self.assertEqual(self.client._job_progress_sinks, {})

    def test_followup_turns_serialize_and_close_and_reset_release_idle_locks(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        waiting = threading.Event()
        second_entered = threading.Event()

        def execute(*, prompt, thread_id, **kwargs):
            if prompt == "first":
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("Test did not release the first turn")
            else:
                second_entered.set()
            return {"thread_id": thread_id}

        start_call = self.client.telemetry.start_call

        def track_call(**kwargs):
            call_id = start_call(**kwargs)
            if kwargs["prompt"] == "second":
                waiting.set()
            return call_id

        with (
            mock.patch.object(self.client, "_execute_turn", side_effect=execute),
            mock.patch.object(self.client.telemetry, "start_call", side_effect=track_call),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            self.client._threads["th-1"] = {"thread_id": "th-1"}
            first = pool.submit(self.client.ask, prompt="first", cwd=self.tmp, thread_id="th-1")
            try:
                self.assertTrue(entered.wait(5))
                second = pool.submit(self.client.ask, prompt="second", cwd=self.tmp, thread_id="th-1")
                self.assertTrue(waiting.wait(5))
                self.assertFalse(second_entered.wait(0.1))
            finally:
                release.set()
            first.result(timeout=5)
            second.result(timeout=5)
        self.assertTrue(second_entered.is_set())
        self.assertTrue(self.client.manage_threads("close", "th-1")["closed"])
        self.assertEqual(self.client._thread_locks, {})
        self.client._threads["th-2"] = {"thread_id": "th-2"}
        with self.client._thread_turn_lock("th-2"):
            pass
        self.assertEqual(self.client.manage_threads("reset")["cleared_threads"], 1)
        self.assertEqual(self.client._thread_locks, {})

    def test_failed_start_reports_last_60_stderr_lines_and_clears_stale_threads(self) -> None:
        popen = subprocess.Popen
        script = "import sys\nfor i in range(80): print(f'diagnostic {i:02}', file=sys.stderr)"
        self.client._threads["stale"] = {"thread_id": "stale"}
        with mock.patch.object(codex_mcp_client.subprocess, "Popen",
                               side_effect=lambda args, **kwargs: popen([sys.executable, "-c", script], **kwargs)):
            with self.assertRaises(RuntimeError) as error:
                self.client.ensure_started()
        self.assertEqual(self.client.manage_threads("list")["count"], 0)
        lines = str(error.exception).splitlines()
        self.assertEqual(lines[-60:], [f"diagnostic {i:02}" for i in range(20, 80)])
        self.assertNotIn("diagnostic 19", lines)

    def test_doctor_reports_bundle_health_and_model_metadata(self) -> None:
        dist = Path(self.tmp) / "ui" / "dist"
        dist.mkdir(parents=True)
        (dist / "sidebar.html").write_bytes(b"side")
        models = {
            "user_agent": "codex/test", "account": {"type": "chatgpt"},
            "configured_default_model": "test-model", "configured_default_reasoning_effort": "high",
            "models": [{"id": "test-model"}],
        }
        with (
            mock.patch.object(codex_mcp_client, "_PROJECT_ROOT", Path(self.tmp)),
            mock.patch.object(self.client, "ensure_started") as ensure_started,
            mock.patch.object(self.client, "list_models", return_value=models) as list_models,
        ):
            missing = self.client.run_doctor()
            self.assertFalse(missing["ok"])
            self.assertFalse(missing["ui_bundles"]["dashboard"]["exists"])
            (dist / "dashboard.html").write_bytes(b"dashboard")
            report = self.client.run_doctor()

        self.assertEqual(ensure_started.call_count, 2)
        self.assertEqual(list_models.call_count, 2)
        self.assertTrue(report["ok"])
        self.assertEqual(report["python_version"], sys.version.split()[0])
        self.assertEqual(report["codex_exe"], os.path.normpath(sys.executable))
        self.assertEqual(report["account"], {"type": "chatgpt"})
        self.assertEqual(report["user_agent"], "codex/test")
        self.assertEqual(report["configured_default_model"], "test-model")
        self.assertEqual(report["configured_default_reasoning_effort"], "high")
        self.assertEqual(report["model_count"], 1)
        self.assertEqual(report["ui_bundles"]["sidebar"]["size_bytes"], 4)
        self.assertEqual(report["ui_bundles"]["dashboard"]["size_bytes"], 9)
        self.assertEqual(report["protocol"], "codex app-server --stdio")
        self.assertTrue(report["official_binary"])
        self.assertFalse(report["external_proxy"])
        self.assertEqual(report["auth_mode"], "chatgpt_official")

    def test_idle_timeout_extends_on_activity_and_reports_thread_id(self) -> None:
        from codex_mcp.client import _resolve_timeout

        with mock.patch.dict(os.environ, {"CODEX_DEFAULT_TIMEOUT_SEC": "1200"}):
            self.assertEqual(_resolve_timeout(None, 600.0), 1200.0)
            self.assertEqual(_resolve_timeout(45.0, 600.0), 45.0)
        with mock.patch.dict(os.environ, {"CODEX_DEFAULT_TIMEOUT_SEC": ""}):
            self.assertEqual(_resolve_timeout(None, 600.0), 600.0)

        # Simulate active progress events keeping a short idle timeout alive, then completing cleanly.
        orig_max = max

        def _request(method: str, params: dict, timeout_sec: float = 30.0) -> dict:
            if method == "turn/start":
                tid = params["threadId"]
                q = self.client._thread_queues[tid]

                def _emit() -> None:
                    time.sleep(0.08)
                    q.put({"method": "item/started", "params": {"turnId": "t1", "item": {"type": "reasoning"}}})
                    time.sleep(0.08)
                    q.put({"method": "item/completed", "params": {"turnId": "t1", "item": {"type": "agentMessage", "phase": "final_answer", "text": "done"}}})
                    q.put({"method": "turn/completed", "params": {"turnId": "t1", "turn": {"id": "t1", "status": "completed"}}})

                threading.Thread(target=_emit, daemon=True).start()
                return {"turn": {"id": "t1"}}
            return {}

        with (
            mock.patch.object(self.client, "_request", side_effect=_request),
            mock.patch.object(codex_mcp_client, "max", create=True, side_effect=lambda a, b: b if a == 10.0 and b < 1.0 else orig_max(a, b)),
        ):
            res = self.client._run_turn(
                "th-idle",
                {"model": "gpt-6.2-astra", "reasoning_effort": "high", "sandbox": "readOnly"},
                "prompt",
                self.tmp,
                "read-only",
                "gpt-6.2-astra",
                "high",
                0.12,
                time.monotonic(),
                None,
                None,
            )
            self.assertEqual(res["text"], "done")

            # Now simulate no events at all -> idle timeout error must include thread_id & last_step.
            with mock.patch.object(self.client, "_request", return_value={"turn": {"id": "t2"}}):
                with self.assertRaises(RuntimeError) as ctx:
                    self.client._run_turn(
                        "th-stuck",
                        {"model": "gpt-6.2-astra", "reasoning_effort": "high", "sandbox": "readOnly"},
                        "prompt",
                        self.tmp,
                        "read-only",
                        "gpt-6.2-astra",
                        "high",
                        0.08,
                        time.monotonic(),
                        None,
                        None,
                    )
            self.assertIn("th-stuck", str(ctx.exception))
            self.assertIn("without progress", str(ctx.exception))

    def test_quota_disk_cache_and_swr_instant_return(self) -> None:
        cache_path = Path(self.tmp) / "codex-mcp-quota-cache.json"
        cached = {
            "available": True,
            "mode": "chatgpt_official",
            "plan_type": "plus",
            "primary": {"used_percent": 10, "remaining_percent": 90, "window_minutes": 300, "resets_at": 1800000000},
            "secondary": {"used_percent": 40, "remaining_percent": 60, "window_minutes": 10080, "resets_at": 1800500000},
            "reset_credits_available": 1,
            "fetched_at": int(time.time()) - 10,
        }
        cache_path.write_text(json.dumps(cached), encoding="utf-8")
        self.client._quota_cache_path = cache_path
        self.client._quota_cache = None
        self.client._load_quota_disk_cache()

        # Fresh disk cache returns immediately without calling live RPC.
        with mock.patch.object(self.client, "_fetch_rate_limits_live") as live_fetch:
            q = self.client.get_rate_limits(force=False)
            self.assertEqual(q["primary"]["remaining_percent"], 90)
            self.assertEqual(q["secondary"]["remaining_percent"], 60)
            live_fetch.assert_not_called()

        # Telemetry snapshot includes cached quota for zero-CLS instant rendering.
        snap = self.client.get_telemetry(limit=5)
        self.assertEqual(snap["quota"]["primary"]["remaining_percent"], 90)


class TestMcpFramingAndApps(unittest.TestCase):
    @staticmethod
    def tool_request(request_id, name, arguments):
        return {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": {
            "name": name, "arguments": arguments,
        }}

    def test_nested_result_truncation_preserves_source_and_metadata(self) -> None:
        result = {"text": "a" * 9000, "diff_stat": "b" * 4001, "thread_id": "thread"}
        data = {"status": "completed", "result": result}
        self.assertEqual(run_server._bound_structured_content(data), data)
        # Multibyte characters put the entire response over the byte threshold.
        data["other"] = "字" * (run_server.MAX_STRUCTURED_BYTES // 3)
        bounded = run_server._bound_structured_content(data)
        self.assertEqual(bounded["result"], {
            "text": "a" * 8000 + "\n...[truncated for UI]",
            "diff_stat": "b" * 4000 + "\n...[truncated]",
            "thread_id": "thread",
        })
        self.assertEqual(len(result["text"]), 9000)
        self.assertEqual(len(result["diff_stat"]), 4001)

    def test_progress_notifications_are_throttled_and_stop_before_response(self) -> None:
        messages = []
        saved_hook = None

        def ask(*, progress_hook, **kwargs):
            nonlocal saved_hook
            saved_hook = progress_hook
            progress_hook("first update")
            progress_hook("throttled update")
            return {"status": "running", "job_id": "pending", "next_action": "poll pending", "handoff": True}

        def write(message):
            messages.append(message)
            if "id" in message:
                saved_hook("too late")

        request = self.tool_request(7, "codex_ask", {"prompt": "progress"})
        request["params"]["_meta"] = {"progressToken": 0}
        client = mock.Mock()
        client.ask.side_effect = ask
        with (
            mock.patch.object(run_server, "_write_stdout", side_effect=write),
            mock.patch.object(run_server.time, "monotonic", side_effect=[10, 10.1, 12]),
        ):
            run_server._dispatch_request(client, request)

        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0], {
            "jsonrpc": "2.0", "method": "notifications/progress",
            "params": {"progressToken": 0, "progress": 1, "message": "first update"},
        })
        self.assertEqual(messages[1]["id"], 7)
        header, compact = messages[1]["result"]["content"][0]["text"].splitlines()
        for value in ("job_id=pending", "status=running", "next_action=poll pending"):
            self.assertIn(value, header)
        self.assertEqual(json.loads(compact)["next_action"], "poll pending")

    def test_request_deadline_includes_queue_and_job_launch_time(self) -> None:
        client = mock.Mock()
        client.ask.return_value = client.task_status.return_value = {"status": "completed"}
        ask = self.tool_request(1, "codex_ask", {"prompt": "queued", "sync_wait_sec": 150})
        status = self.tool_request(2, "codex_task_status", {"job_id": "queued", "wait_sec": 2})
        run_server.handle_message(client, ask, received_at=91)
        run_server.handle_message(client, status, received_at=91)
        self.assertEqual(client.ask.call_args.kwargs["deadline"], 241.0)
        self.assertEqual(client.task_status.call_args.kwargs["deadline"], 93.0)

        real_client = codex_mcp_client.CodexAppServerClient()
        self.addCleanup(real_client.shutdown)
        event = mock.Mock()
        result = {"status": "completed"}
        clock = mock.Mock()
        clock.monotonic.return_value = 100

        def launch(**kwargs):
            clock.monotonic.return_value = 105
            return {"job_id": "queued", "status": "completed", "result": result}, event, object()

        with (
            mock.patch.object(real_client, "_get_ask_cwd", return_value=str(MCP_DIR)),
            mock.patch.object(real_client, "_launch_job", side_effect=launch),
            mock.patch.object(codex_mcp_client, "time", clock),
        ):
            response = run_server.handle_message(real_client, ask, received_at=91)
            self.assertEqual(response["structuredContent"], result)
            event.wait.assert_called_once_with(timeout=136.0)

    def test_explicit_null_wait_fields_are_tool_errors(self) -> None:
        client = mock.Mock()
        for name, args, key in (
            ("codex_ask", {"prompt": "read"}, "sync_wait_sec"),
            ("codex_run_task", {"prompt": "write", "cwd": str(MCP_DIR)}, "sync_wait_sec"),
            ("codex_task_status", {"job_id": "job"}, "wait_sec"),
        ):
            with self.subTest(tool=name):
                args[key] = json.loads("null")
                with self.assertRaisesRegex(ValueError, key):
                    run_server._call_tool(client, name, args, can_wait=False)
                result = run_server.handle_message(client, self.tool_request(1, name, args))
                self.assertTrue(result["isError"])
                self.assertIn(key, result["content"][0]["text"])
        self.assertEqual(client.mock_calls, [])

    def test_saturated_wait_slots_degrade_and_leave_control_requests_responsive(self) -> None:
        release = threading.Event()
        entered = [threading.Event() for _ in range(run_server.MAX_CONCURRENT_WAITS)]
        extra_threads_entered = [threading.Event() for _ in range(8 - len(entered))]
        slot_released = threading.Event()
        fast_ids = ("cancel", "poll", "default-poll", "overflow-ask", "overflow-status", "zero-ask", "zero-run", "start")
        replies_ready = {request_id: threading.Event() for request_id in fast_ids}
        replies = {}
        client = mock.Mock()

        def task_status(*, job_id, wait_sec, **kwargs):
            if job_id == "restored":
                self.assertGreater(wait_sec, 0.0)
                self.assertTrue(threading.current_thread().name.startswith("mcp-wait"))
            elif job_id.isdecimal():
                if wait_sec <= 0:
                    raise AssertionError("Expected a reserved wait slot")
                entered[int(job_id)].set()
                if not release.wait(5):
                    raise AssertionError("Test did not release waiting calls")
            else:
                self.assertEqual(wait_sec, 0.0)
                self.assertTrue(threading.current_thread().name.startswith("mcp-ctrl"))
            return {"job_id": job_id, "status": "running", "next_action": "poll"}

        def ask(*, sync_wait_sec, **kwargs):
            self.assertEqual(sync_wait_sec, 0.0)
            self.assertTrue(threading.current_thread().name.startswith("mcp-ctrl"))
            return {"job_id": "new", "status": "running", "handoff": True, "next_action": "poll"}

        def cancel_task(*, job_id):
            self.assertTrue(threading.current_thread().name.startswith("mcp-ctrl"))
            return {"job_id": job_id, "status": "cancelled"}

        def start_task(**kwargs):
            self.assertTrue(threading.current_thread().name.startswith("mcp-ctrl"))
            return {"job_id": "started", "status": "running"}

        def block_worker(event):
            event.set()
            return release.wait(5)

        dispatch = run_server._dispatch_request

        def dispatch_and_observe_release(client, message, **kwargs):
            dispatch(client, message, **kwargs)
            if message["id"] == 0:
                slot_released.set()

        def make_pool(*, max_workers, thread_name_prefix):
            pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=thread_name_prefix)
            if thread_name_prefix == "mcp-wait":
                for event in extra_threads_entered:
                    pool.submit(block_worker, event)
            return pool

        def write(reply):
            replies[reply["id"]] = reply
            if reply["id"] in replies_ready:
                replies_ready[reply["id"]].set()

        def input_lines():
            requests = (
                ("cancel", "codex_cancel_task", {"job_id": "existing"}),
                ("poll", "codex_task_status", {"job_id": "existing", "wait_sec": 0}),
                ("default-poll", "codex_task_status", {"job_id": "existing"}),
                ("overflow-ask", "codex_ask", {"prompt": "next", "sync_wait_sec": 120}),
                ("overflow-status", "codex_task_status", {"job_id": "overflow", "wait_sec": 120}),
                ("zero-ask", "codex_ask", {"prompt": "next", "sync_wait_sec": 0}),
                ("zero-run", "codex_run_task", {"prompt": "next", "cwd": str(MCP_DIR), "sync_wait_sec": 0}),
                ("start", "codex_start_task", {"prompt": "next", "sandbox": "read-only"}),
            )
            try:
                for index in range(len(entered)):
                    yield json.dumps(self.tool_request(index, "codex_task_status", {
                        "job_id": str(index), "wait_sec": 120,
                    })).encode()
                for event in entered + extra_threads_entered:
                    self.assertTrue(event.wait(2))
                for request in requests:
                    yield json.dumps(self.tool_request(*request)).encode()
                for event in replies_ready.values():
                    self.assertTrue(event.wait(2))
                self.assertEqual(set(replies), set(fast_ids))
            finally:
                release.set()
            self.assertTrue(slot_released.wait(2))
            yield json.dumps(self.tool_request("restored", "codex_task_status", {
                "job_id": "restored", "wait_sec": 120,
            })).encode()

        client.task_status.side_effect = task_status
        client.ask.side_effect = ask
        client.run_task.side_effect = ask
        client.start_task.side_effect = start_task
        client.cancel_task.side_effect = cancel_task
        with (
            mock.patch.object(sys, "stdin", mock.Mock(buffer=input_lines())),
            mock.patch.object(run_server, "CodexAppServerClient", return_value=client),
            mock.patch.object(run_server, "_write_stdout", side_effect=write),
            mock.patch.object(run_server, "ThreadPoolExecutor", side_effect=make_pool),
            mock.patch.object(run_server, "_dispatch_request", side_effect=dispatch_and_observe_release),
        ):
            self.assertEqual(run_server.main([]), 0)
        fast_results = {request_id: replies[request_id]["result"]["structuredContent"] for request_id in fast_ids}
        self.assertEqual(fast_results["cancel"]["status"], "cancelled")
        self.assertEqual(fast_results["poll"]["status"], "running")
        self.assertTrue(fast_results["overflow-ask"]["handoff"])
        self.assertEqual(fast_results["overflow-status"]["status"], "running")
        self.assertEqual(fast_results["start"]["job_id"], "started")
        self.assertEqual(replies["restored"]["result"]["structuredContent"]["job_id"], "restored")

    def test_wait_slot_is_released_if_pool_submission_fails(self) -> None:
        request = self.tool_request(1, "codex_task_status", {"job_id": "job", "wait_sec": 120})
        slots = threading.BoundedSemaphore(1)
        wait_pool = mock.MagicMock()
        wait_pool.__enter__.return_value = wait_pool
        wait_pool.submit.side_effect = RuntimeError("submission rejected")
        with (
            mock.patch.object(sys, "stdin", mock.Mock(buffer=[json.dumps(request).encode()])),
            mock.patch.object(run_server, "CodexAppServerClient"),
            mock.patch.object(run_server, "ThreadPoolExecutor", side_effect=[mock.MagicMock(), wait_pool]),
            mock.patch.object(run_server.threading, "BoundedSemaphore", return_value=slots),
        ):
            with self.assertRaisesRegex(RuntimeError, "submission rejected"):
                run_server.main([])
        self.assertTrue(slots.acquire(blocking=False))

    def test_initialize_tools_and_resources(self) -> None:
        dummy_client = mock.MagicMock()
        init_res = run_server.handle_message(
            dummy_client,
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        )
        self.assertEqual(init_res["protocolVersion"], "2025-03-26")
        self.assertEqual(init_res["serverInfo"]["version"], codex_client.__version__)
        self.assertEqual(init_res["capabilities"], {"tools": {}, "resources": {}})

        tools_res = run_server.handle_message(
            dummy_client,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        by_name = {tool["name"]: tool for tool in tools_res["tools"]}
        self.assertEqual(
            list(by_name),
            [
                "codex_list_models",
                "codex_ask",
                "codex_run_task",
                "codex_start_task",
                "codex_task_status",
                "codex_cancel_task",
                "codex_manage_threads",
                "codex_open_monitor",
                "codex_open_status",
                "codex_get_telemetry",
                "codex_clear_telemetry",
                "codex_app_health",
                "codex_app_quota",
                "codex_app_models",
                "codex_app_threads",
            ],
        )
        self.assertNotIn("_meta", by_name["codex_ask"])
        self.assertNotIn("_meta", by_name["codex_run_task"])
        self.assertNotIn("_meta", by_name["codex_start_task"])
        self.assertNotIn("_meta", by_name["codex_task_status"])
        self.assertEqual(by_name["codex_open_monitor"]["_meta"]["ui"]["resourceUri"], run_server.DASHBOARD_URI)
        self.assertEqual(
            [ep["type"] for ep in by_name["codex_open_monitor"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]],
            ["global"],
        )
        self.assertEqual(by_name["codex_open_status"]["_meta"]["ui"]["resourceUri"], run_server.SIDEBAR_URI)
        self.assertEqual(
            [ep["type"] for ep in by_name["codex_open_status"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]],
            ["aux_pane"],
        )
        self.assertEqual(by_name["codex_get_telemetry"]["_meta"]["ui"]["visibility"], ["app"])
        self.assertEqual(by_name["codex_clear_telemetry"]["_meta"]["ui"]["visibility"], ["app"])
        self.assertEqual(by_name["codex_app_quota"]["_meta"]["ui"]["visibility"], ["app"])
        for app_name, public_name in (("codex_app_models", "codex_list_models"), ("codex_app_threads", "codex_manage_threads")):
            self.assertEqual(by_name[app_name]["_meta"]["ui"]["visibility"], ["app"])
            self.assertEqual(by_name[app_name]["inputSchema"], by_name[public_name]["inputSchema"])

        res_list = run_server.handle_message(
            dummy_client,
            {"jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {}},
        )
        uris = [r["uri"] for r in res_list["resources"]]
        self.assertEqual(uris, [run_server.SIDEBAR_URI, run_server.DASHBOARD_URI])

    def test_app_tools_dispatch_and_format_output(self) -> None:
        client = mock.Mock()
        client.list_models.return_value = {"models": [], "configured_default_model": "test-model"}
        client.manage_threads.return_value = {"action": "close", "closed": True}
        client.run_doctor.return_value = {"ok": True, "protocol": "codex app-server --stdio", "auth_mode": "chatgpt_official"}
        client.get_rate_limits.return_value = {
            "available": True,
            "primary": {"remaining_percent": 95, "used_percent": 5, "window_minutes": 300},
            "secondary": {"remaining_percent": 66, "used_percent": 34, "window_minutes": 10080},
        }
        for name, arguments, data, header in (
            ("codex_app_models", {}, client.list_models.return_value, "[Codex Default Model: test-model"),
            ("codex_app_threads", {"action": "close", "thread_id": "th-1"}, client.manage_threads.return_value,
             "[Codex Threads Action: close]"),
            ("codex_app_health", {}, client.run_doctor.return_value, "[Codex Health: OK | Protocol: codex app-server --stdio"),
            ("codex_app_quota", {"force": True}, client.get_rate_limits.return_value, "[Codex Quota | 5h Remaining: 95% | Weekly Remaining: 66%]"),
        ):
            with self.subTest(name=name):
                result = run_server.handle_message(client, {
                    "method": "tools/call", "params": {"name": name, "arguments": arguments},
                })
                self.assertEqual(result["structuredContent"], data)
                self.assertTrue(result["content"][0]["text"].startswith(header))
        client.list_models.assert_called_once_with()
        client.manage_threads.assert_called_once_with(action="close", thread_id="th-1")
        client.run_doctor.assert_called_once_with()
        client.get_rate_limits.assert_called_once_with(force=True)

    def test_doctor_cli_prints_json_and_returns_health_status(self) -> None:
        for ok in (True, False):
            with (
                self.subTest(ok=ok),
                mock.patch.object(sys, "argv", ["run_server.py", "--doctor"]),
                mock.patch.object(run_server, "CodexAppServerClient") as client_class,
                redirect_stdout(StringIO()) as output,
            ):
                report = {"ok": ok, "model_count": int(ok)}
                client_class.return_value.run_doctor.return_value = report
                self.assertEqual(run_server.main(), 0 if ok else 1)
                self.assertEqual(json.loads(output.getvalue()), report)
                client_class.return_value.run_doctor.assert_called_once_with()

    def test_resources_read_and_structured_content(self) -> None:
        dummy_client = mock.MagicMock()
        dummy_client.ask.return_value = {
            "status": "completed",
            "thread_id": "th-9",
            "model": "gpt-6.1-sol",
            "reasoning_effort": "low",
            "sandbox": "readOnly",
            "text": "OK",
        }

        call_res = run_server.handle_message(
            dummy_client,
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "codex_ask", "arguments": {"prompt": "hi"}}},
        )
        self.assertIn("structuredContent", call_res)
        self.assertEqual(call_res["structuredContent"]["model"], "gpt-6.1-sol")
        self.assertIn("gpt-6.1-sol", call_res["content"][0]["text"].splitlines()[0])

        card_read = run_server.handle_message(
            dummy_client,
            {"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": run_server.CARD_URI}},
        )
        self.assertEqual(card_read["contents"][0]["mimeType"], run_server.MIME_MCP_APP)
        self.assertIn("<!doctype html>", card_read["contents"][0]["text"].lower())


if __name__ == "__main__":
    unittest.main()
