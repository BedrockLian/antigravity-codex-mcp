"""Regression checks for task boundaries and lifecycle."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from codex_mcp.client import CodexAppServerClient
from codex_mcp.git_audit import get_git_status_map, compute_git_delta
from codex_mcp.telemetry import TelemetryStore


class TaskSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        self.client = CodexAppServerClient()
        self.client._jobs_path = Path(self.tmp) / 'jobs.json'
        self.client._jobs.clear()
        self.client._finished_jobs.clear()
        self.client._job_events.clear()
        self.client.telemetry = TelemetryStore(Path(self.tmp) / 'telemetry.jsonl')
        self.addCleanup(self.client.shutdown)

    def wait_done(self, job_id):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            job = self.client.task_status(job_id)
            if job['status'] in {'cancelled', 'completed', 'failed'}:
                return job
            time.sleep(.01)
        self.fail('task failed to terminate')

    def test_cancel_while_waiting_for_workspace_never_executes(self):
        with patch.object(self.client, '_execute_turn') as execute:
            with self.client._workspace_lock(self.tmp, True):
                job = self.client.start_task(prompt='test', cwd=self.tmp)
                self.assertEqual(self.client.cancel_task(job['job_id'])['status'], 'cancelling')
            self.assertEqual(self.wait_done(job['job_id'])['status'], 'cancelled')
            execute.assert_not_called()

    def test_cancelled_request_does_not_misreport_completion(self):
        entered, release = threading.Event(), threading.Event()
        def execute(**kwargs):
            entered.set()
            release.wait(3)
            return {'status': 'completed', 'text': 'done'}
        with patch.object(self.client, '_execute_turn', side_effect=execute):
            job = self.client.start_task(prompt='test', cwd=self.tmp)
            self.assertTrue(entered.wait(2))
            self.client.cancel_task(job['job_id'])
            release.set()
            self.assertEqual(self.wait_done(job['job_id'])['status'], 'completed')

    def test_capacity_rejects_more_work(self):
        for _ in range(16):
            self.client._job_slots.acquire()
        with self.assertRaisesRegex(RuntimeError, 'capacity'):
            self.client.start_task(prompt='test', cwd=self.tmp)

    def test_restart_preserves_legacy_unfinished_job_with_unknown_owner(self):
        self.client._jobs_path.write_text(json.dumps([{'job_id': 'j', 'status': 'running', 'model': None, 'reasoning_effort': None, 'sandbox': 'read-only', 'thread_id': None, 'turn_id': None, 'cwd': self.tmp, 'progress_note': '', 'result': None, 'error': None, 'steps': []}]))
        self.client._restore_jobs()
        self.assertEqual(self.client.task_status('j')['status'], 'running')

    def test_telemetry_can_disable_content_and_persistence(self):
        with patch.dict(os.environ, {'CODEX_TELEMETRY_CONTENT': '0'}):
            store = TelemetryStore(Path(self.tmp) / 'private.jsonl')
        call = store.start_call(tool='test', model=None, reasoning_effort=None,
                                sandbox='read-only', cwd=self.tmp, prompt='secret')
        store.record_step(call, 'reasoning', 'secret')
        store.finish_call(call, status='completed', summary_preview='secret')
        self.assertNotIn('secret', store.path.read_text())
        store.enabled = False
        before = store.path.read_bytes()
        store.finish_call('next', status='completed')
        self.assertEqual(before, store.path.read_bytes())

    def test_committed_and_staged_changes_are_audited(self):
        def git(*args):
            return subprocess.run(['git', '-C', self.tmp, *args], check=True,
                                  capture_output=True)
        git('init'); git('config', 'user.name', 'Test'); git('config', 'user.email', 'test@example.com')
        file = Path(self.tmp) / 'a.txt'
        file.write_text('before\n'); git('add', '.'); git('commit', '-m', 'initial')
        before = get_git_status_map(self.tmp)
        file.write_text('committed\n'); git('add', '.'); git('commit', '-m', 'change')
        result = compute_git_delta(self.tmp, before)
        self.assertIn({'path': 'a.txt', 'status': 'committed'}, result['changed_files'])
        self.assertIn('a.txt', result['diff_stat'])
        before = get_git_status_map(self.tmp)
        file.write_text('staged\n'); git('add', '.')
        self.assertIn('a.txt', compute_git_delta(self.tmp, before)['diff_stat'])

    def test_subdirectories_share_repository_lock(self):
        subprocess.run(['git', 'init', self.tmp], check=True, capture_output=True)
        sub = Path(self.tmp) / 'sub'; sub.mkdir()
        entered = threading.Event()
        def waiter():
            with self.client._workspace_lock(str(sub), True):
                entered.set()
        with self.client._workspace_lock(self.tmp, True):
            thread = threading.Thread(target=waiter); thread.start()
            self.assertFalse(entered.wait(.1))
        thread.join(2)
        self.assertTrue(entered.is_set())
        self.assertEqual(self.client._workspace_locks, {})

    def test_interrupted_turn_confirms_cancellation(self):
        def request(method, params, **kwargs):
            if method == 'thread/start':
                return {'thread': {'id': 't'}, 'cwd': self.tmp, 'sandbox': {'type': 'workspace-write'}}
            if method == 'turn/start':
                self.client._thread_queues['t'].put({'method': 'turn/completed',
                    'params': {'threadId': 't', 'turn': {'id': 'turn', 'status': 'interrupted'}}})
                return {'turn': {'id': 'turn'}}
            return {}
        with patch.object(self.client, 'ensure_started'), patch.object(self.client, '_request', side_effect=request):
            job = self.client.start_task(prompt='test', cwd=self.tmp)
            self.assertEqual(self.wait_done(job['job_id'])['status'], 'cancelled')
        deadline = time.monotonic() + 2.0
        history = self.client.telemetry.get_snapshot()['history']
        while not history and time.monotonic() < deadline:
            time.sleep(0.01)
            history = self.client.telemetry.get_snapshot()['history']
        self.assertTrue(history, 'telemetry history did not flush in time')
        record = history[0]
        self.assertEqual(record['status'], 'cancelled')

    def test_completed_job_survives_restart_and_supports_long_poll(self):
        with patch.object(self.client, '_execute_turn', return_value={'text': 'saved result'}):
            job = self.client.start_task(prompt='test', cwd=self.tmp)
            self.client.task_status(job['job_id'], wait_sec=2)
        # Read the actual persisted record, including exception sanitization.
        self.client._jobs.clear()
        self.client._job_events.clear()
        self.client._finished_jobs.clear()
        self.client._restore_jobs()
        restored = self.client.task_status(job['job_id'], wait_sec=1)
        self.assertEqual(restored['status'], 'completed')
        self.assertEqual(restored['result']['text'], 'saved result')

    def test_failed_interrupt_keeps_task_cancelling_until_execution_finishes(self):
        entered, release = threading.Event(), threading.Event()
        def execute(**kwargs):
            kwargs['progress_cb']('thread', 'turn', None, None, 'inProgress', 'running')
            entered.set()
            release.wait(3)
            return {'text': 'finished before interruption'}
        with patch.object(self.client, '_execute_turn', side_effect=execute), patch.object(
                self.client, '_request', side_effect=RuntimeError('transport unavailable')):
            job = self.client.start_task(prompt='test', cwd=self.tmp)
            try:
                self.assertTrue(entered.wait(2))
                snapshot = self.client.cancel_task(job['job_id'])
                self.assertEqual(snapshot['status'], 'cancelling')
                self.assertIn('not confirmed', snapshot['error'])
                self.assertFalse(self.client._job_events[job['job_id']].is_set())
            finally:
                release.set()
            self.assertEqual(self.wait_done(job['job_id'])['status'], 'completed')
