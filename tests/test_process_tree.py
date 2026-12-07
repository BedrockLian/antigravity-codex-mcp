"""Windows Job Object process-tree isolation, orphan-writer kill, and host hard-exit tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from codex_mcp.client import CodexAppServerClient
from codex_mcp.file_state import (
    IpcLockHandle,
    _RETAINED_LOCK_FILES,
    lock_path,
    read_workspace_taint,
    workspace_taint_path,
)
from codex_mcp.jobs import process_creation_time
from codex_mcp.process_tree import WindowsProcessJob, spawn_in_job
from codex_mcp.telemetry import TelemetryStore
from codex_mcp.workspace_guard import canonical_workspace_root


def _pid_alive(pid: int) -> bool:
    try:
        process_creation_time(pid)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _fake_orphan_app_server() -> None:
    """Protocol double that spawns a sleeping descendant writer and immediately acks turn/interrupt."""
    mode = os.environ.get("FAKE_APP_SERVER_MODE", "delayed_writer")
    delay_sec = float(os.environ.get("FAKE_DELAY_SEC", "3.0"))
    marker_dir = Path(os.environ["FAKE_MARKER_DIR"])
    out_lock = threading.Lock()
    active_turns: dict[str, dict[str, object]] = {}

    def emit(payload: dict) -> None:
        with out_lock:
            sys.stdout.write(json.dumps(payload) + "\n")
            sys.stdout.flush()

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line)
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        if method == "initialize":
            emit({"id": req_id, "result": {"userAgent": "fake-app-server/1.0"}})
        elif method == "account/read":
            emit({"id": req_id, "result": {"account": {"type": "chatgpt"}}})
        elif method == "thread/start":
            tid = f"th-{req_id}"
            emit({"id": req_id, "result": {"thread": {"id": tid}, "cwd": params.get("cwd"), "sandbox": {"type": params.get("sandbox", "read-only")}}})
        elif method == "turn/start":
            tid = params["threadId"]
            turn_id = f"turn-{req_id}"
            emit({"id": req_id, "result": {"turn": {"id": turn_id}}})
            prompt_text = ((params.get("input") or [{}])[0]).get("text", "")

            if prompt_text == "WAIT_READONLY":
                active_turns[tid] = {"turn_id": turn_id}
            elif prompt_text == "QUICK_READONLY":
                emit({"method": "item/completed", "params": {"threadId": tid, "turnId": turn_id, "item": {"type": "agentMessage", "phase": "final_answer", "text": "RO_OK"}}})
                emit({"method": "turn/completed", "params": {"threadId": tid, "turn": {"id": turn_id, "status": "completed"}}})
            elif prompt_text == "QUICK_WRITE":
                (marker_dir / "after_cancel.txt").write_text(f"PID={os.getpid()}", encoding="utf-8")
                emit({"method": "item/completed", "params": {"threadId": tid, "turnId": turn_id, "item": {"type": "agentMessage", "phase": "final_answer", "text": f"WROTE:{os.getpid()}"}}})
                emit({"method": "turn/completed", "params": {"threadId": tid, "turn": {"id": turn_id, "status": "completed"}}})
            elif prompt_text == "SPAWN_DELAYED_WRITER":
                child_code = (
                    "import os, pathlib, time; "
                    f"d = pathlib.Path({str(marker_dir)!r}); "
                    "(d / 'child_pid.txt').write_text(str(os.getpid()), encoding='utf-8'); "
                    "(d / 'started.txt').write_text('STARTED', encoding='utf-8'); "
                    f"time.sleep({delay_sec!r}); "
                    "(d / 'delayed_marker.txt').write_text('ORPHAN_WROTE', encoding='utf-8')"
                )
                child = subprocess.Popen(
                    [sys.executable, "-c", child_code],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                active_turns[tid] = {"turn_id": turn_id, "child": child}
                if mode == "complete_after_delay":
                    def _finish(c=child, t=tid, tu=turn_id):
                        c.wait()
                        emit({"method": "item/completed", "params": {"threadId": t, "turnId": tu, "item": {"type": "agentMessage", "phase": "final_answer", "text": "DONE"}}})
                        emit({"method": "turn/completed", "params": {"threadId": t, "turn": {"id": tu, "status": "completed"}}})
                    threading.Thread(target=_finish, daemon=True).start()
        elif method == "turn/interrupt":
            tid = params["threadId"]
            turn_id = params["turnId"]
            emit({"id": req_id, "result": {}})
            # Intentionally simulate Windows codex-cli 0.174.0 behavior:
            # immediately ack interrupted WITHOUT killing the spawned child writer!
            emit({"method": "turn/completed", "params": {"threadId": tid, "turn": {"id": turn_id, "status": "interrupted"}}})


def _host_peer_runner() -> None:
    """Run a real CodexAppServerClient with the fake app-server inside a child host process."""
    repo = os.environ["TEST_REPO"]
    state_dir = Path(os.environ["TEST_STATE_DIR"])
    os.environ["CODEX_MCP_LOCK_DIR"] = str(state_dir / "locks")
    popen = subprocess.Popen

    def patched_popen(args, *rest, **kwargs):
        if len(args) >= 3 and args[1:3] == ["app-server", "--stdio"]:
            args = [sys.executable, "-u", __file__, "--fake-app-server"]
        return popen(args, *rest, **kwargs)

    with mock.patch("codex_mcp.client.subprocess.Popen", side_effect=patched_popen):
        client = CodexAppServerClient(codex_exe=sys.executable)
        client._jobs_path = state_dir / "jobs.json"
        client.telemetry = TelemetryStore(state_dir / "telemetry.jsonl")
        prompt = os.environ["TEST_PROMPT"]
        lock_wait = os.environ.get("TEST_LOCK_WAIT_SEC")
        patch_ctx = (
            mock.patch("codex_mcp.client.WORKSPACE_LOCK_WAIT_SEC", float(lock_wait))
            if lock_wait
            else mock.MagicMock(__enter__=lambda s: None, __exit__=lambda s, *a: None)
        )
        try:
            with patch_ctx:
                res = client.run_task(prompt=prompt, cwd=repo, sandbox="workspace-write", sync_wait_sec=30)
            print(json.dumps(res), flush=True)
        except Exception as exc:
            print(json.dumps({"error": str(exc)}), flush=True)
            sys.exit(2)
        finally:
            client.shutdown()


@unittest.skipUnless(os.name == "nt", "Windows Job Object process-tree tests are Windows-specific")
class TestWindowsProcessTreeIsolation(unittest.TestCase):
    def test_nested_job_non_inheritable_and_kills_grandchild_tree(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            marker_dir = Path(tmp)
            grandchild_script = (
                "import os, pathlib, time; "
                f"d = pathlib.Path({str(marker_dir)!r}); "
                "(d / 'gc_pid.txt').write_text(str(os.getpid()), encoding='utf-8'); "
                "time.sleep(15); "
                "(d / 'gc_late.txt').write_text('LATE', encoding='utf-8')"
            )
            parent_script = (
                "import subprocess, sys, time; "
                f"subprocess.Popen([sys.executable, '-c', {grandchild_script!r}], "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
                "time.sleep(15)"
            )
            proc, job, err = spawn_in_job(
                [sys.executable, "-c", parent_script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                self.assertIsNone(err)
                assert job is not None
                self.assertFalse(job.is_inheritable())

                gc_pid_file = marker_dir / "gc_pid.txt"
                deadline = time.monotonic() + 5.0
                while not gc_pid_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(gc_pid_file.exists(), "grandchild did not start")
                gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
                self.assertGreaterEqual(job.active_process_count(), 2)
                self.assertIn(gc_pid, job.active_pids())

                job.terminate_and_wait(timeout_sec=5.0)
                proc.wait(timeout=5.0)
                self.assertEqual(job.active_process_count(), 0)
                self.assertFalse(_pid_alive(gc_pid))
                self.assertFalse((marker_dir / "gc_late.txt").exists())
            finally:
                if job is not None:
                    job.close()

    def test_workspace_write_refused_when_job_assignment_fails(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            popen = subprocess.Popen

            def fake_spawn(cmd, *, popen_fn=subprocess.Popen, **kwargs):
                proc = popen([sys.executable, "-u", __file__, "--fake-app-server"], **kwargs)
                return proc, None, "simulated nested job restriction"

            with (
                mock.patch.dict(os.environ, {"FAKE_MARKER_DIR": tmp, "CODEX_MCP_LOCK_DIR": str(Path(tmp) / "locks")}),
                mock.patch("codex_mcp.client.spawn_in_job", side_effect=fake_spawn),
            ):
                client = CodexAppServerClient(codex_exe=sys.executable)
                client._jobs_path = Path(tmp) / "jobs.json"
                client.telemetry = TelemetryStore(Path(tmp) / "telemetry.jsonl")
                self.addCleanup(client.shutdown)

                with self.assertRaisesRegex(RuntimeError, "without an isolated Job Object"):
                    client.run_task(prompt="QUICK_WRITE", cwd=str(repo), sandbox="workspace-write", sync_wait_sec=5)
                self.assertFalse((Path(tmp) / "after_cancel.txt").exists())

                # On the same degraded instance, read-only calls still succeed.
                ro = client.run_task(prompt="QUICK_READONLY", cwd=str(repo), sandbox="read-only", sync_wait_sec=5)
                self.assertEqual(ro["text"], "RO_OK")

    def test_spawn_in_job_closes_job_handle_when_popen_fails(self) -> None:
        created_jobs: list[WindowsProcessJob] = []
        real_job_cls = WindowsProcessJob

        class TrackingJob(real_job_cls):
            def __init__(self) -> None:
                super().__init__()
                created_jobs.append(self)

        def failing_popen(*args, **kwargs):
            raise FileNotFoundError("missing executable")

        with mock.patch("codex_mcp.process_tree.WindowsProcessJob", TrackingJob):
            with self.assertRaises(FileNotFoundError):
                spawn_in_job(["nonexistent.exe"], popen_fn=failing_popen)

        self.assertEqual(len(created_jobs), 1)
        self.assertFalse(created_jobs[0].is_open)

    def test_unconfirmed_tree_shutdown_blocks_queued_same_process_and_independent_peer(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            marker_dir = Path(tmp) / "markers"
            marker_dir.mkdir()
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            lock_dir = state_dir / "locks"
            popen = subprocess.Popen

            def patched_popen(args, *rest, **kwargs):
                if len(args) >= 3 and args[1:3] == ["app-server", "--stdio"]:
                    args = [sys.executable, "-u", __file__, "--fake-app-server"]
                return popen(args, *rest, **kwargs)

            env_patch = {
                "FAKE_MARKER_DIR": str(marker_dir),
                "FAKE_DELAY_SEC": "2.0",
                "CODEX_MCP_LOCK_DIR": str(lock_dir),
            }
            peer_b = None
            with (
                mock.patch.dict(os.environ, env_patch),
                mock.patch("codex_mcp.client.subprocess.Popen", side_effect=patched_popen),
            ):
                client = CodexAppServerClient(codex_exe=sys.executable)
                client._jobs_path = state_dir / "jobs.json"
                client.telemetry = TelemetryStore(state_dir / "telemetry.jsonl")
                self.addCleanup(client.shutdown)

                job_a = client.start_task(prompt="SPAWN_DELAYED_WRITER", cwd=str(repo), sandbox="workspace-write")
                started_file = marker_dir / "started.txt"
                deadline = time.monotonic() + 8.0
                while not started_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(started_file.exists())

                # 1) Queue an in-process Task B BEFORE Task A fails so Task B is already waiting on the lock.
                job_b = client.start_task(prompt="QUICK_WRITE", cwd=str(repo), sandbox="workspace-write")
                key = canonical_workspace_root(str(repo))
                q_deadline = time.monotonic() + 5.0
                while time.monotonic() < q_deadline:
                    with client._state_lock:
                        users = client._workspace_locks.get(key, (None, 0))[1]
                    if users >= 2:
                        break
                    time.sleep(0.02)
                self.assertGreaterEqual(users, 2, "Queued same-process Task B did not reach workspace lock")

                # 2) Also launch an independent MCP subprocess Peer B waiting on the same IPC lock.
                peer_env = dict(os.environ, **{
                    "FAKE_MARKER_DIR": str(marker_dir),
                    "FAKE_DELAY_SEC": "2.0",
                    "TEST_REPO": str(repo),
                    "TEST_STATE_DIR": str(state_dir),
                    "TEST_PROMPT": "QUICK_WRITE",
                })
                peer_b = subprocess.Popen(
                    [sys.executable, "-u", __file__, "--host-peer"],
                    env=peer_env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                )
                time.sleep(0.35)
                self.assertFalse((marker_dir / "after_cancel.txt").exists())

                # Trigger Task A cancellation while Job exit verification fails -> must persist shared taint file.
                real_job = client._proc_job
                assert real_job is not None
                try:
                    with mock.patch.object(real_job, "terminate_and_wait", side_effect=TimeoutError("simulated stuck child")):
                        client.cancel_task(job_a["job_id"])
                        final_a = client.task_status(job_a["job_id"], wait_sec=10)
                        self.assertEqual(final_a["status"], "failed")
                        self.assertIn("Could not verify Codex process-tree shutdown", final_a["error"] or "")

                    # Shared taint marker must exist on disk.
                    taint_record = read_workspace_taint(key)
                    self.assertIsNotNone(taint_record)

                    # Queued same-process Task B must be blocked upon acquiring the lock without writing.
                    final_b = client.task_status(job_b["job_id"], wait_sec=10)
                    self.assertEqual(final_b["status"], "failed")
                    self.assertIn("Workspace write is blocked after unconfirmed process-tree shutdown", final_b["error"] or "")

                    # Independent waiting MCP subprocess Peer B must also be blocked without writing.
                    out_b, err_b = peer_b.communicate(timeout=15)
                    self.assertEqual(peer_b.returncode, 2, f"Peer B unexpectedly succeeded: out={out_b} err={err_b}")
                    payload_b = json.loads(out_b.strip().splitlines()[-1])
                    self.assertIn("Workspace write is blocked after unconfirmed process-tree shutdown", payload_b["error"])
                    self.assertFalse((marker_dir / "after_cancel.txt").exists())

                    # After operator clears the taint marker, writes resume cleanly.
                    workspace_taint_path(key).unlink()
                    resumed = client.run_task(prompt="QUICK_WRITE", cwd=str(repo), sandbox="workspace-write", sync_wait_sec=10)
                    self.assertEqual(resumed["status"], "completed")
                    self.assertTrue((marker_dir / "after_cancel.txt").exists())
                finally:
                    if peer_b is not None and peer_b.poll() is None:
                        peer_b.kill()
                        peer_b.wait(timeout=5)

    def test_replaced_proc_still_verifies_old_generation_job_or_taints(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            marker_dir = Path(tmp) / "markers"
            marker_dir.mkdir()
            lock_dir = Path(tmp) / "locks"
            popen = subprocess.Popen

            def patched_popen(args, *rest, **kwargs):
                if len(args) >= 3 and args[1:3] == ["app-server", "--stdio"]:
                    args = [sys.executable, "-u", __file__, "--fake-app-server"]
                return popen(args, *rest, **kwargs)

            env_patch = {
                "FAKE_MARKER_DIR": str(marker_dir),
                "FAKE_DELAY_SEC": "2.5",
                "CODEX_MCP_LOCK_DIR": str(lock_dir),
            }
            with (
                mock.patch.dict(os.environ, env_patch),
                mock.patch("codex_mcp.client.subprocess.Popen", side_effect=patched_popen),
            ):
                client = CodexAppServerClient(codex_exe=sys.executable)
                client._jobs_path = Path(tmp) / "jobs.json"
                client.telemetry = TelemetryStore(Path(tmp) / "telemetry.jsonl")
                self.addCleanup(client.shutdown)

                # Subcase A: self._proc is replaced before finally, but old_job is still open -> old_job is terminated & verified directly.
                job_a = client.start_task(prompt="SPAWN_DELAYED_WRITER", cwd=str(repo), sandbox="workspace-write")
                started_file = marker_dir / "started.txt"
                deadline = time.monotonic() + 8.0
                while not started_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(started_file.exists())
                child_pid = int((marker_dir / "child_pid.txt").read_text(encoding="utf-8").strip())
                old_job = client._proc_job
                assert old_job is not None

                # Simulate client._proc pointing to a different generation while old_job is still open.
                with client._state_lock:
                    client._proc = None
                    client._proc_job = None
                    client._notify_disconnected_locked()

                final_a = client.task_status(job_a["job_id"], wait_sec=10)
                self.assertEqual(final_a["status"], "failed")
                self.assertTrue(old_job.verified_exited)
                self.assertFalse(_pid_alive(child_pid))
                self.assertIsNone(read_workspace_taint(canonical_workspace_root(str(repo))))

                # Subcase B: self._proc is replaced AND old_job handle was closed without verified exit -> must taint workspace on disk.
                started_file.unlink()
                job_b = client.start_task(prompt="SPAWN_DELAYED_WRITER", cwd=str(repo), sandbox="workspace-write")
                deadline = time.monotonic() + 8.0
                while not started_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(started_file.exists())
                old_job_b = client._proc_job
                assert old_job_b is not None
                old_job_b.close()  # Closed without verified_exited!
                with client._state_lock:
                    client._proc = None
                    client._proc_job = None
                    client._notify_disconnected_locked()

                final_b = client.task_status(job_b["job_id"], wait_sec=10)
                self.assertEqual(final_b["status"], "failed")
                self.assertIn("Could not verify Codex process-tree shutdown", final_b["error"] or "")
                self.assertIsNotNone(read_workspace_taint(canonical_workspace_root(str(repo))))
                with self.assertRaisesRegex(RuntimeError, "Workspace write is blocked after unconfirmed process-tree shutdown"):
                    client.run_task(prompt="QUICK_WRITE", cwd=str(repo), sandbox="workspace-write", sync_wait_sec=5)

    def test_taint_sidecar_write_failure_falls_back_to_inline_lock_taint_across_processes(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            marker_dir = Path(tmp) / "markers"
            marker_dir.mkdir()
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            lock_dir = state_dir / "locks"
            popen = subprocess.Popen

            def patched_popen(args, *rest, **kwargs):
                if len(args) >= 3 and args[1:3] == ["app-server", "--stdio"]:
                    args = [sys.executable, "-u", __file__, "--fake-app-server"]
                return popen(args, *rest, **kwargs)

            env_patch = {
                "FAKE_MARKER_DIR": str(marker_dir),
                "FAKE_DELAY_SEC": "2.0",
                "CODEX_MCP_LOCK_DIR": str(lock_dir),
            }
            peer_b = None
            with (
                mock.patch.dict(os.environ, env_patch),
                mock.patch("codex_mcp.client.subprocess.Popen", side_effect=patched_popen),
            ):
                client = CodexAppServerClient(codex_exe=sys.executable)
                client._jobs_path = state_dir / "jobs.json"
                client.telemetry = TelemetryStore(state_dir / "telemetry.jsonl")
                self.addCleanup(client.shutdown)

                job_a = client.start_task(prompt="SPAWN_DELAYED_WRITER", cwd=str(repo), sandbox="workspace-write")
                started_file = marker_dir / "started.txt"
                deadline = time.monotonic() + 8.0
                while not started_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(started_file.exists())

                key = canonical_workspace_root(str(repo))
                job_b = client.start_task(prompt="QUICK_WRITE", cwd=str(repo), sandbox="workspace-write")
                q_deadline = time.monotonic() + 5.0
                while time.monotonic() < q_deadline:
                    with client._state_lock:
                        users = client._workspace_locks.get(key, (None, 0))[1]
                    if users >= 2:
                        break
                    time.sleep(0.02)
                self.assertGreaterEqual(users, 2)

                peer_env = dict(os.environ, **{
                    "FAKE_MARKER_DIR": str(marker_dir),
                    "FAKE_DELAY_SEC": "2.0",
                    "TEST_REPO": str(repo),
                    "TEST_STATE_DIR": str(state_dir),
                    "TEST_PROMPT": "QUICK_WRITE",
                })
                peer_b = subprocess.Popen(
                    [sys.executable, "-u", __file__, "--host-peer"],
                    env=peer_env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                )
                time.sleep(0.35)

                real_job = client._proc_job
                assert real_job is not None
                try:
                    with (
                        mock.patch.object(real_job, "terminate_and_wait", side_effect=TimeoutError("simulated stuck child")),
                        mock.patch("codex_mcp.client.write_workspace_taint", side_effect=PermissionError("cannot create new file")),
                    ):
                        client.cancel_task(job_a["job_id"])
                        final_a = client.task_status(job_a["job_id"], wait_sec=10)
                        self.assertEqual(final_a["status"], "failed")

                    # Both queued same-process Task B and independent Peer B must be blocked without writing.
                    final_b = client.task_status(job_b["job_id"], wait_sec=10)
                    self.assertEqual(final_b["status"], "failed")
                    self.assertIn("Workspace write is blocked after unconfirmed process-tree shutdown", final_b["error"] or "")

                    out_b, err_b = peer_b.communicate(timeout=15)
                    self.assertEqual(peer_b.returncode, 2, f"Peer B unexpectedly succeeded: out={out_b} err={err_b}")
                    payload_b = json.loads(out_b.strip().splitlines()[-1])
                    self.assertIn("Workspace write is blocked after unconfirmed process-tree shutdown", payload_b["error"])
                    self.assertFalse((marker_dir / "after_cancel.txt").exists())

                    # Sidecar .taint.json was NOT created, and the already-open .lock file holds inline TAINT:.
                    self.assertFalse(workspace_taint_path(key).exists())
                    self.assertIn(b"TAINT:", lock_path("workspace", key).read_bytes())
                finally:
                    if peer_b is not None and peer_b.poll() is None:
                        peer_b.kill()
                        peer_b.wait(timeout=5)

    def test_total_taint_write_failure_retains_lock_for_queued_and_cross_process_waiters(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            marker_dir = Path(tmp) / "markers"
            marker_dir.mkdir()
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            lock_dir = state_dir / "locks"
            popen = subprocess.Popen

            def patched_popen(args, *rest, **kwargs):
                if len(args) >= 3 and args[1:3] == ["app-server", "--stdio"]:
                    args = [sys.executable, "-u", __file__, "--fake-app-server"]
                return popen(args, *rest, **kwargs)

            env_patch = {
                "FAKE_MARKER_DIR": str(marker_dir),
                "FAKE_DELAY_SEC": "2.0",
                "CODEX_MCP_LOCK_DIR": str(lock_dir),
            }
            retained_before = len(_RETAINED_LOCK_FILES)
            peer_b = None
            with (
                mock.patch.dict(os.environ, env_patch),
                mock.patch("codex_mcp.client.subprocess.Popen", side_effect=patched_popen),
            ):
                client = CodexAppServerClient(codex_exe=sys.executable)
                client._jobs_path = state_dir / "jobs.json"
                client.telemetry = TelemetryStore(state_dir / "telemetry.jsonl")
                self.addCleanup(client.shutdown)

                job_a = client.start_task(prompt="SPAWN_DELAYED_WRITER", cwd=str(repo), sandbox="workspace-write")
                started_file = marker_dir / "started.txt"
                deadline = time.monotonic() + 8.0
                while not started_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(started_file.exists())

                key = canonical_workspace_root(str(repo))
                # Queue same-process Task B with short lock wait so it times out cleanly if lock stays retained.
                with mock.patch("codex_mcp.client.WORKSPACE_LOCK_WAIT_SEC", 0.8):
                    job_b = client.start_task(prompt="QUICK_WRITE", cwd=str(repo), sandbox="workspace-write")
                    q_deadline = time.monotonic() + 5.0
                    while time.monotonic() < q_deadline:
                        with client._state_lock:
                            users = client._workspace_locks.get(key, (None, 0))[1]
                        if users >= 2:
                            break
                        time.sleep(0.02)
                    self.assertGreaterEqual(users, 2)

                real_job = client._proc_job
                assert real_job is not None
                try:
                    with (
                        mock.patch.object(real_job, "terminate_and_wait", side_effect=TimeoutError("simulated stuck child")),
                        mock.patch("codex_mcp.client.write_workspace_taint", side_effect=OSError("disk full")),
                        mock.patch.object(IpcLockHandle, "write_inline_taint", side_effect=OSError("disk full")),
                    ):
                        client.cancel_task(job_a["job_id"])
                        final_a = client.task_status(job_a["job_id"], wait_sec=10)
                        self.assertEqual(final_a["status"], "failed")

                    # OS lock handle must have been retained instead of unlocked.
                    self.assertGreater(len(_RETAINED_LOCK_FILES), retained_before)

                    # Queued same-process Task B must time out waiting for the retained lock, never writing.
                    final_b = client.task_status(job_b["job_id"], wait_sec=5)
                    self.assertEqual(final_b["status"], "failed")
                    self.assertIn("Timed out waiting for the workspace write lock", final_b["error"] or "")

                    # Independent MCP subprocess Peer B must also fail to acquire the retained OS lock.
                    peer_env = dict(os.environ, **{
                        "FAKE_MARKER_DIR": str(marker_dir),
                        "FAKE_DELAY_SEC": "2.0",
                        "TEST_REPO": str(repo),
                        "TEST_STATE_DIR": str(state_dir),
                        "TEST_PROMPT": "QUICK_WRITE",
                        "TEST_LOCK_WAIT_SEC": "0.6",
                    })
                    peer_b = subprocess.Popen(
                        [sys.executable, "-u", __file__, "--host-peer"],
                        env=peer_env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                    )
                    out_b, err_b = peer_b.communicate(timeout=15)
                    self.assertEqual(peer_b.returncode, 2, f"Peer B unexpectedly succeeded: out={out_b} err={err_b}")
                    payload_b = json.loads(out_b.strip().splitlines()[-1])
                    self.assertIn("Timed out waiting for lock", payload_b["error"])
                    self.assertFalse((marker_dir / "after_cancel.txt").exists())
                finally:
                    if peer_b is not None and peer_b.poll() is None:
                        peer_b.kill()
                        peer_b.wait(timeout=5)
                    # Clean up test-retained handles so TemporaryDirectory can remove files on Windows.
                    while len(_RETAINED_LOCK_FILES) > retained_before:
                        fh = _RETAINED_LOCK_FILES.pop()
                        try:
                            fh.close()
                        except OSError:
                            pass

    def test_cleanup_uses_originally_locked_key_when_git_root_changes_mid_turn(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "repo"
            sub = repo / "sub"
            sub.mkdir(parents=True)
            for args in (
                ["init"],
                ["config", "user.name", "Test"],
                ["config", "user.email", "test@example.com"],
            ):
                subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, stdin=subprocess.DEVNULL)
            (repo / "README.md").write_text("hi\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True, stdin=subprocess.DEVNULL)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True, stdin=subprocess.DEVNULL)

            marker_dir = Path(tmp) / "markers"
            marker_dir.mkdir()
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            lock_dir = state_dir / "locks"
            popen = subprocess.Popen

            def patched_popen(args, *rest, **kwargs):
                if len(args) >= 3 and args[1:3] == ["app-server", "--stdio"]:
                    args = [sys.executable, "-u", __file__, "--fake-app-server"]
                return popen(args, *rest, **kwargs)

            env_patch = {
                "FAKE_MARKER_DIR": str(marker_dir),
                "FAKE_DELAY_SEC": "2.0",
                "CODEX_MCP_LOCK_DIR": str(lock_dir),
            }
            with (
                mock.patch.dict(os.environ, env_patch),
                mock.patch("codex_mcp.client.subprocess.Popen", side_effect=patched_popen),
            ):
                client = CodexAppServerClient(codex_exe=sys.executable)
                client._jobs_path = state_dir / "jobs.json"
                client.telemetry = TelemetryStore(state_dir / "telemetry.jsonl")
                self.addCleanup(client.shutdown)

                original_repo_key = canonical_workspace_root(str(repo))
                # Start Task A from subdirectory `repo/sub` (locked under repo root key).
                job_a = client.start_task(prompt="SPAWN_DELAYED_WRITER", cwd=str(sub), sandbox="workspace-write")
                started_file = marker_dir / "started.txt"
                deadline = time.monotonic() + 8.0
                while not started_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(started_file.exists())

                real_job = client._proc_job
                assert real_job is not None
                # Simulate git root resolution failing/changing mid-turn so recomputing key(sub) would drift to `sub`.
                with (
                    mock.patch("codex_mcp.workspace_guard._git_root", return_value=None),
                    mock.patch.object(real_job, "terminate_and_wait", side_effect=TimeoutError("simulated stuck child")),
                ):
                    drifted_key = canonical_workspace_root(str(sub))
                    self.assertNotEqual(drifted_key, original_repo_key)
                    client.cancel_task(job_a["job_id"])
                    final_a = client.task_status(job_a["job_id"], wait_sec=10)
                    self.assertEqual(final_a["status"], "failed")

                # Taint marker MUST have been written under the originally locked `repo` key, NOT `sub`.
                self.assertIsNotNone(read_workspace_taint(original_repo_key))
                self.assertIsNone(read_workspace_taint(drifted_key))

                # Independent Peer B targeting `repo` must be blocked without writing.
                peer_env = dict(os.environ, **{
                    "FAKE_MARKER_DIR": str(marker_dir),
                    "FAKE_DELAY_SEC": "2.0",
                    "TEST_REPO": str(repo),
                    "TEST_STATE_DIR": str(state_dir),
                    "TEST_PROMPT": "QUICK_WRITE",
                })
                peer_b = subprocess.Popen(
                    [sys.executable, "-u", __file__, "--host-peer"],
                    env=peer_env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                )
                out_b, err_b = peer_b.communicate(timeout=15)
                self.assertEqual(peer_b.returncode, 2, f"Peer B unexpectedly succeeded: out={out_b} err={err_b}")
                payload_b = json.loads(out_b.strip().splitlines()[-1])
                self.assertIn("Workspace write is blocked after unconfirmed process-tree shutdown", payload_b["error"])
                self.assertFalse((marker_dir / "after_cancel.txt").exists())

    def test_interrupted_write_kills_descendant_interrupts_sibling_and_restarts_cleanly(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            marker_dir = Path(tmp) / "markers"
            marker_dir.mkdir()
            popen = subprocess.Popen

            def patched_popen(args, *rest, **kwargs):
                if len(args) >= 3 and args[1:3] == ["app-server", "--stdio"]:
                    args = [sys.executable, "-u", __file__, "--fake-app-server"]
                return popen(args, *rest, **kwargs)

            env_patch = {
                "FAKE_MARKER_DIR": str(marker_dir),
                "FAKE_DELAY_SEC": "2.0",
                "CODEX_MCP_LOCK_DIR": str(Path(tmp) / "locks"),
            }
            with (
                mock.patch.dict(os.environ, env_patch),
                mock.patch("codex_mcp.client.subprocess.Popen", side_effect=patched_popen),
            ):
                client = CodexAppServerClient(codex_exe=sys.executable)
                client._jobs_path = Path(tmp) / "jobs.json"
                client.telemetry = TelemetryStore(Path(tmp) / "telemetry.jsonl")
                self.addCleanup(client.shutdown)

                # Start Task A (workspace-write spawning a 2s delayed descendant writer)
                job_a = client.start_task(prompt="SPAWN_DELAYED_WRITER", cwd=str(repo), sandbox="workspace-write")
                started_file = marker_dir / "started.txt"
                deadline = time.monotonic() + 8.0
                while not started_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(started_file.exists(), "Task A descendant did not start")
                child_pid = int((marker_dir / "child_pid.txt").read_text(encoding="utf-8").strip())
                old_app_pid = client._proc.pid if client._proc is not None else None
                self.assertIsNotNone(old_app_pid)

                # Start a concurrent read-only turn on the SAME app-server instance
                sibling_job = client.start_task(prompt="WAIT_READONLY", cwd=str(repo), sandbox="read-only")
                time.sleep(0.25)

                # Cancel Task A -> app-server immediately acks interrupted without killing child,
                # so client MUST terminate the Windows Job Object and verify ActiveProcesses == 0.
                client.cancel_task(job_a["job_id"])
                final_a = client.task_status(job_a["job_id"], wait_sec=10)
                self.assertEqual(final_a["status"], "cancelled")
                self.assertFalse(_pid_alive(child_pid), "descendant writer survived cancellation")

                # Sibling read-only turn on the same app-server receives explicit disconnection failure.
                final_sibling = client.task_status(sibling_job["job_id"], wait_sec=5)
                self.assertEqual(final_sibling["status"], "failed")
                self.assertIn("connection closed", (final_sibling.get("error") or "").lower())

                # Next workspace-write task launches a fresh app-server and writes cleanly.
                next_res = client.run_task(prompt="QUICK_WRITE", cwd=str(repo), sandbox="workspace-write", sync_wait_sec=10)
                self.assertEqual(next_res["status"], "completed")
                new_app_pid = int(next_res["text"].split(":")[1])
                self.assertNotEqual(new_app_pid, old_app_pid)
                self.assertTrue((marker_dir / "after_cancel.txt").exists())

                # Wait past the full original 2.0s delay window to guarantee delayed_marker never lands.
                time.sleep(2.3)
                self.assertFalse((marker_dir / "delayed_marker.txt").exists())

    def test_host_hard_kill_triggers_kill_on_job_close_and_lets_peer_proceed(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            marker_dir = Path(tmp) / "markers"
            marker_dir.mkdir()
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()

            base_env = dict(os.environ)
            base_env.update({
                "FAKE_MARKER_DIR": str(marker_dir),
                "FAKE_DELAY_SEC": "2.5",
                "TEST_REPO": str(repo),
                "TEST_STATE_DIR": str(state_dir),
            })

            env_a = dict(base_env, TEST_PROMPT="SPAWN_DELAYED_WRITER")
            peer_a = subprocess.Popen(
                [sys.executable, "-u", __file__, "--host-peer"],
                env=env_a,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            peer_b = None
            try:
                started_file = marker_dir / "started.txt"
                deadline = time.monotonic() + 10.0
                while not started_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(started_file.exists(), "Host peer A descendant did not start")
                child_pid = int((marker_dir / "child_pid.txt").read_text(encoding="utf-8").strip())

                # Launch peer B waiting on the same workspace lock.
                env_b = dict(base_env, TEST_PROMPT="QUICK_WRITE")
                peer_b = subprocess.Popen(
                    [sys.executable, "-u", __file__, "--host-peer"],
                    env=env_b,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                )
                time.sleep(0.3)
                self.assertFalse((marker_dir / "after_cancel.txt").exists(), "Peer B bypassed workspace lock")

                # Hard-kill MCP host peer A (TerminateProcess): OS closes handles -> releases lock & triggers KILL_ON_JOB_CLOSE.
                peer_a.kill()
                peer_a.wait(timeout=5)

                out_b, err_b = peer_b.communicate(timeout=15)
                self.assertEqual(peer_b.returncode, 0, f"Peer B failed: {err_b}")
                res_b = json.loads(out_b.strip().splitlines()[-1])
                self.assertEqual(res_b["status"], "completed")
                self.assertTrue((marker_dir / "after_cancel.txt").exists())

                # Descendant must be terminated by KILL_ON_JOB_CLOSE and never write delayed_marker.txt.
                kill_deadline = time.monotonic() + 3.0
                while _pid_alive(child_pid) and time.monotonic() < kill_deadline:
                    time.sleep(0.05)
                self.assertFalse(_pid_alive(child_pid), "Descendant survived host hard kill")
                time.sleep(2.7)
                self.assertFalse((marker_dir / "delayed_marker.txt").exists())
            finally:
                for p in (peer_a, peer_b):
                    if p is not None and p.poll() is None:
                        p.kill()
                        p.wait(timeout=5)


if __name__ == "__main__":
    if "--fake-app-server" in sys.argv:
        _fake_orphan_app_server()
    elif "--host-peer" in sys.argv:
        _host_peer_runner()
    else:
        unittest.main()
