"""Unit tests for event-driven MCP native background mode, cancellation, and UI long-polling."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import run_server
from codex_mcp import client as codex_mcp_client, discovery, git_audit
from codex_mcp.telemetry import CancellationToken, TelemetryStore


class TestEventDrivenUpgrades(unittest.TestCase):
    def test_telemetry_long_poll_wakes_on_event_and_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = TelemetryStore(Path(tmp) / "telemetry.jsonl")
            seq0 = store.get_snapshot()["seq"]
            self.assertGreaterEqual(seq0, 1)

            def _mutate() -> None:
                time.sleep(0.05)
                cid = store.start_call(
                    tool="codex_run_task",
                    model="gpt-6.2-sol",
                    reasoning_effort="medium",
                    sandbox="workspace-write",
                    cwd=tmp,
                    prompt="test",
                )
                store.record_step(cid, "commandExecution", "pytest -q")

            t = threading.Thread(target=_mutate, daemon=True)
            t.start()
            t0 = time.monotonic()
            seq1 = store.wait_for_change(seq0, timeout_sec=5.0)
            elapsed = time.monotonic() - t0
            t.join(timeout=1.0)
            self.assertGreater(seq1, seq0)
            self.assertLess(elapsed, 1.0)

            token = CancellationToken()

            def _cancel() -> None:
                time.sleep(0.05)
                token.cancel()

            tc = threading.Thread(target=_cancel, daemon=True)
            tc.start()
            t0 = time.monotonic()
            seq2 = store.wait_for_change(store.seq, timeout_sec=5.0, cancel_token=token)
            elapsed_cancel = time.monotonic() - t0
            tc.join(timeout=1.0)
            self.assertEqual(seq2, store.seq)
            self.assertLess(elapsed_cancel, 1.0)

    def test_native_background_env_skips_150s_handoff_clamp(self) -> None:
        dummy_client = mock.MagicMock()
        dummy_client.run_task.return_value = {
            "status": "completed",
            "thread_id": "th-native",
            "model": "gpt-6.2-sol",
            "reasoning_effort": "high",
            "sandbox": "workspace-write",
            "text": "ok",
            "changed_files": [],
            "diff_stat": "",
        }
        with mock.patch.dict(os.environ, {"CODEX_MCP_NATIVE_BACKGROUND": "1"}):
            res = run_server.handle_message(
                dummy_client,
                {
                    "jsonrpc": "2.0",
                    "id": 101,
                    "method": "tools/call",
                    "params": {
                        "name": "codex_run_task",
                        "arguments": {"prompt": "hi", "cwd": os.getcwd()},
                    },
                },
                received_at=10.0,
                can_wait=True,
            )
        self.assertFalse(res.get("isError", False))
        _, kwargs = dummy_client.run_task.call_args
        self.assertIsNone(kwargs["sync_wait_sec"])
        self.assertIsNone(kwargs["deadline"])

    def test_native_background_env_keeps_soft_handoff_for_codex_ask(self) -> None:
        dummy_client = mock.MagicMock()
        dummy_client.ask.return_value = {
            "status": "completed",
            "thread_id": "th-ask",
            "model": "gpt-6.2-sol",
            "reasoning_effort": "medium",
            "sandbox": "read-only",
            "text": "ok",
        }
        with mock.patch.dict(os.environ, {"CODEX_MCP_NATIVE_BACKGROUND": "1"}):
            res = run_server.handle_message(
                dummy_client,
                {
                    "jsonrpc": "2.0",
                    "id": 102,
                    "method": "tools/call",
                    "params": {
                        "name": "codex_ask",
                        "arguments": {"prompt": "quick question"},
                    },
                },
                received_at=10.0,
                can_wait=True,
            )
        self.assertFalse(res.get("isError", False))
        _, kwargs = dummy_client.ask.call_args
        self.assertEqual(kwargs["sync_wait_sec"], codex_mcp_client.DEFAULT_SYNC_WAIT_SEC)
        self.assertEqual(kwargs["deadline"], 10.0 + codex_mcp_client.DEFAULT_SYNC_WAIT_SEC)

    def test_get_telemetry_degrades_wait_ms_when_can_wait_false(self) -> None:
        dummy_client = mock.MagicMock()
        dummy_client.get_telemetry.return_value = {
            "seq": 3, "active_calls": [], "stats": {}, "history": [], "defaults": {},
        }
        res = run_server.handle_message(
            dummy_client,
            {
                "jsonrpc": "2.0",
                "id": 103,
                "method": "tools/call",
                "params": {
                    "name": "codex_get_telemetry",
                    "arguments": {"limit": 10, "since_seq": 3, "wait_ms": 25000},
                },
            },
            can_wait=False,
        )
        self.assertFalse(res.get("isError", False))
        _, kwargs = dummy_client.get_telemetry.call_args
        self.assertEqual(kwargs["wait_ms"], 0)

    def test_notifications_cancelled_suppresses_reply_and_cancels_wait(self) -> None:
        emitted: list[dict] = []
        started = threading.Event()
        released = threading.Event()
        dummy_client = mock.MagicMock()

        def _blocking_telemetry(limit=60, *, since_seq=None, wait_ms=0, cancel_token: CancellationToken | None = None):
            assert cancel_token is not None
            cancel_token.on_cancel(released.set)
            started.set()
            released.wait(timeout=5.0)
            return {"seq": 1, "active_calls": [], "stats": {}, "history": [], "defaults": {}}

        dummy_client.get_telemetry.side_effect = _blocking_telemetry
        with mock.patch.object(run_server, "_write_stdout", side_effect=emitted.append):
            worker = threading.Thread(
                target=run_server._dispatch_request,
                args=(
                    dummy_client,
                    {
                        "jsonrpc": "2.0",
                        "id": "req-cancel-lp",
                        "method": "tools/call",
                        "params": {
                            "name": "codex_get_telemetry",
                            "arguments": {"limit": 5, "since_seq": 1, "wait_ms": 25000},
                        },
                    },
                ),
                daemon=True,
            )
            worker.start()
            self.assertTrue(started.wait(timeout=2.0))
            self.assertTrue(run_server._cancel_inflight("req-cancel-lp"))
            worker.join(timeout=2.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(emitted, [])

    def test_wait_for_job_cancellation_triggers_cancel_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = codex_mcp_client.CodexAppServerClient()
            client.telemetry = TelemetryStore(Path(tmp) / "telemetry.jsonl")
            job = {
                "job_id": "job-c1",
                "tool": "codex_run_task",
                "status": "running",
                "cwd": tmp,
                "sandbox": "workspace-write",
                "model": "gpt-6.2-sol",
                "reasoning_effort": "low",
                "thread_id": "th-1",
                "turn_id": "turn-1",
                "started_at": time.monotonic(),
                "progress_note": "running",
                "steps": [],
                "result": None,
                "error": None,
            }
            ev = threading.Event()
            client._jobs["job-c1"] = job
            client._job_events["job-c1"] = ev
            token = CancellationToken()

            with mock.patch.object(client, "cancel_task") as mock_cancel:
                def _fire() -> None:
                    time.sleep(0.05)
                    token.cancel()

                threading.Thread(target=_fire, daemon=True).start()
                t0 = time.monotonic()
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    client._wait_for_job(
                        job, ev, object(), None, None,
                        handoff=True, cancel_token=token, cancel_job_on_cancel=True,
                    )
                self.assertLess(time.monotonic() - t0, 0.2)
                mock_cancel.assert_called_once_with("job-c1")

    def test_get_telemetry_validates_long_poll_args(self) -> None:
        dummy_client = mock.MagicMock()
        bad_wait = run_server.handle_message(
            dummy_client,
            {
                "jsonrpc": "2.0",
                "id": 21,
                "method": "tools/call",
                "params": {"name": "codex_get_telemetry", "arguments": {"wait_ms": 999999}},
            },
        )
        self.assertTrue(bad_wait.get("isError"))
        bad_seq = run_server.handle_message(
            dummy_client,
            {
                "jsonrpc": "2.0",
                "id": 22,
                "method": "tools/call",
                "params": {"name": "codex_get_telemetry", "arguments": {"since_seq": -1}},
            },
        )
        self.assertTrue(bad_seq.get("isError"))

    def test_subprocess_helpers_detach_stdin(self) -> None:
        with mock.patch("codex_mcp.git_audit.subprocess.run") as mock_git:
            mock_git.return_value = subprocess.CompletedProcess(["git"], 0, stdout="", stderr="")
            git_audit._run_git(os.getcwd(), ["rev-parse", "--show-toplevel"])
            _, kwargs = mock_git.call_args
            self.assertEqual(kwargs.get("stdin"), subprocess.DEVNULL)
            self.assertEqual((kwargs.get("env") or {}).get("GIT_TERMINAL_PROMPT"), "0")

        with mock.patch("codex_mcp.discovery.subprocess.run") as mock_ps:
            mock_ps.return_value = subprocess.CompletedProcess(["powershell"], 0, stdout="", stderr="")
            discovery._query_appx_install_location()
            _, kwargs = mock_ps.call_args
            self.assertEqual(kwargs.get("stdin"), subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
