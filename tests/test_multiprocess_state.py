"""Shared-state regressions driven by independent processes and explicit gates."""

from contextlib import ExitStack, contextmanager
import io
import json
import os
from pathlib import Path
from queue import Queue
import socket
import subprocess
import sys
import threading
from weakref import WeakSet

import pytest


ROOT = Path(__file__).resolve().parent.parent
WAIT = 15
OUTPUT_LOCK = threading.Lock()


class Peer:
    def __init__(self, process):
        self.process = process
        self.messages = Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.process.stdout:
            self.messages.put(json.loads(line))
        self.messages.put(None)

    def read(self):
        message = self.messages.get(timeout=WAIT)
        assert message is not None, f"Peer exited ({self.process.poll()})"
        return message

    def send(self, *args):
        self.write(args)

    def write(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()


@pytest.fixture
def state(tmp_path):
    work = tmp_path / "workspace"
    work.mkdir()
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUTF8="1",
               CODEX_TELEMETRY_FILE=str(tmp_path / "telemetry.jsonl"), CODEX_TELEMETRY="1",
               CODEX_TELEMETRY_CONTENT="1",
               CODEX_MCP_LOCK_DIR=str(tmp_path / "locks"), CODEX_MCP_REQUIRE_GIT_WRITE="0",
               CODEX_SETTINGS_FILE=str(tmp_path / "settings.json"),
               CODEX_PROVIDERS_FILE=str(tmp_path / "providers.json"))
    return work, env


@contextmanager
def peer(env, mode, *, check=True):
    with subprocess.Popen([sys.executable, "-u", __file__, mode], env=env, text=True,
                          encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            yield Peer(proc)
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=WAIT)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=WAIT)
        if check:
            assert proc.returncode == 0, f"{mode} process exited with {proc.returncode}"


def emit(*args):
    with OUTPUT_LOCK:
        print(json.dumps(args), flush=True)


def observe_contention(kind):
    from codex_mcp import file_state

    real_try_lock = file_state._try_lock
    reported = WeakSet()

    def try_lock(file):
        acquired = real_try_lock(file)
        if not acquired and Path(file.name).name.startswith(kind) and file not in reported:
            reported.add(file)
            emit("contended")
        return acquired

    file_state._try_lock = try_lock


def job_peer():
    from codex_mcp import client as client_module

    observe_contention("workspace-")
    if "TEST_LOCK_WAIT" in os.environ:
        client_module.WORKSPACE_LOCK_WAIT_SEC = float(os.environ["TEST_LOCK_WAIT"])
    client = client_module.CodexAppServerClient()
    gates = {}
    emit("ready", os.getpid())

    def execute(*, prompt, cwd, **kwargs):
        emit("entered", prompt)
        if not gates[prompt].wait(WAIT):
            raise TimeoutError(prompt)
        assert Path(cwd).is_dir()
        if prompt == "B":
            (Path(cwd) / "B-verified.txt").write_text("B acquired the workspace", encoding="utf-8")
        return {"text": prompt}

    client._execute_turn = execute
    try:
        for line in sys.stdin:
            command, *args = json.loads(line)
            if command == "start":
                prompt, cwd = args
                gates[prompt] = threading.Event()
                job = client.start_task(prompt=prompt, cwd=cwd)
                emit("job", job["job_id"])
            elif command == "status":
                emit("status", client.task_status(*args, wait_sec=2)["status"])
            elif command == "error":
                emit("error", client.task_status(*args)["error"])
            elif command == "release":
                gates[args[0]].set()
            elif command == "cancel":
                emit("cancel", client.cancel_task(*args)["status"])
    finally:
        for gate in gates.values():
            gate.set()
        client.shutdown()


def start(worker, prompt, cwd):
    worker.send("start", prompt, str(cwd))
    observed = worker.read()
    if observed in (["entered", prompt], ["contended"]):
        observed, first = worker.read(), observed
    else:
        first = None
    assert observed[0] == "job", observed
    return observed[1], first


def expect_entered(worker, first, prompt):
    assert (first or worker.read()) == ["entered", prompt]


def test_workspace_wait_is_cancellable_across_processes_and_aliases(state, tmp_path):
    # A enters the Git worktree and waits at its execution gate. B uses three
    # aliases and must finish cancellation while A is still at that gate.
    work, env = state
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    subprocess.run(["git", "-C", str(work), "-c", "user.name=Test", "-c", "user.email=test@example.test",
                    "commit", "--allow-empty", "-qm", "Initial commit"], check=True)
    alias = work / "subdir"
    alias.mkdir()
    aliases = [alias]
    if os.name == "nt":
        junction = tmp_path / "junction"
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(junction), str(work)],
                       check=True, capture_output=True)
        aliases.extend([alias.with_name("SUBDIR"), junction / "subdir"])
    other = tmp_path / "other"
    subprocess.run(["git", "-C", str(work), "worktree", "add", "--detach", "-q", str(other)], check=True)
    with peer(env, "jobs") as a, peer(env, "jobs") as b:
        assert a.read()[0] == b.read()[0] == "ready"
        job_a, first = start(a, "A", work)
        expect_entered(a, first, "A")
        for idx, path in enumerate(aliases):
            job_b, first = start(b, str(idx), path)
            assert (first or b.read()) == ["contended"], "Another process entered A's worktree while A was writing"
            b.send("cancel", job_b)
            assert b.read()[0] == "cancel"
            b.send("status", job_b)
            assert b.read() == ["status", "cancelled"]
        job_other, first = start(b, "other", other)
        expect_entered(b, first, "other")
        b.send("release", "other")
        b.send("status", job_other)
        assert b.read() == ["status", "completed"]
        a.send("release", "A")
        a.send("status", job_a)
        assert a.read() == ["status", "completed"]


def test_workspace_lock_timeout_does_not_start_the_writer(state):
    work, env = state
    with peer(env, "jobs") as a, peer(dict(env, TEST_LOCK_WAIT="0.5"), "jobs") as b:
        assert a.read()[0] == b.read()[0] == "ready"
        job_a, first = start(a, "A", work)
        expect_entered(a, first, "A")
        job_b, first = start(b, "B", work)
        assert (first or b.read()) == ["contended"]
        b.send("status", job_b)
        assert b.read() == ["status", "failed"]
        b.send("error", job_b)
        label, error = b.read()
        assert label == "error" and "Timed out waiting for lock" in error
        a.send("release", "A")
        a.send("status", job_a)
        assert a.read() == ["status", "completed"]
        job_retry, first = start(b, "retry", work)
        expect_entered(b, first, "retry")
        b.send("release", "retry")
        b.send("status", job_retry)
        assert b.read() == ["status", "completed"]


def test_workspace_lock_io_error_does_not_start_a_writer(state, monkeypatch):
    from codex_mcp.file_state import lock_path
    from codex_mcp.workspace_guard import canonical_workspace_root

    work, env = state
    monkeypatch.setenv("CODEX_MCP_LOCK_DIR", env["CODEX_MCP_LOCK_DIR"])
    lock_path("workspace", canonical_workspace_root(str(work))).mkdir(parents=True)
    with peer(env, "jobs") as worker:
        assert worker.read()[0] == "ready"
        job, first = start(worker, "A", work)
        assert first is None
        worker.send("status", job)
        assert worker.read() == ["status", "failed"]
        worker.send("error", job)
        error = worker.read()
        assert error[0] == "error" and "Timed out waiting" not in error[1]


def test_jobs_preserve_live_owner_and_merge_terminal_updates(state):
    # Start both clients before either write. B has a stale in-memory snapshot
    # when A writes. C then observes A while it is genuinely alive.
    work, env = state
    other = work / "other"
    other.mkdir()
    with peer(env, "jobs") as a, peer(env, "jobs") as b:
        assert a.read()[0] == b.read()[0] == "ready"
        job_a, first = start(a, "A", work)
        expect_entered(a, first, "A")
        with peer(env, "jobs") as c:
            assert c.read()[0] == "ready"
            c.send("status", job_a)
            assert c.read() == ["status", "running"]
            job_b, first = start(b, "B", other)
            expect_entered(b, first, "B")
            b.send("release", "B")
            b.send("status", job_b)
            assert b.read() == ["status", "completed"]
            a.send("release", "A")
            a.send("status", job_a)
            assert a.read() == ["status", "completed"]
            for job in (job_a, job_b):
                c.send("status", job)
                assert c.read() == ["status", "completed"]
    records = json.loads(Path(env["CODEX_TELEMETRY_FILE"]).with_name("codex-mcp-jobs.json").read_text(encoding="utf-8"))
    assert {record["job_id"]: record["status"] for record in records} == {job_a: "completed", job_b: "completed"}


def test_job_owner_exit_is_persisted(state):
    work, env = state
    with peer(env, "jobs", check=False) as a:
        assert a.read()[0] == "ready"
        job, first = start(a, "A", work)
        expect_entered(a, first, "A")
        a.process.kill()
        assert a.process.wait(timeout=WAIT) != 0
        with peer(env, "jobs") as b:
            assert b.read()[0] == "ready"
            b.send("status", job)
            assert b.read() == ["status", "interrupted"]
    records = json.loads(Path(env["CODEX_TELEMETRY_FILE"]).with_name("codex-mcp-jobs.json").read_text(encoding="utf-8"))
    assert records[0]["status"] == "interrupted"


def test_job_merge_without_shared_memory(state):
    work, env = state
    other = work / "other"
    other.mkdir()
    with peer(env, "jobs") as a, peer(env, "jobs") as b:
        assert a.read()[0] == b.read()[0] == "ready"
        jobs = []
        for worker, prompt, cwd in ((a, "A", work), (b, "B", other)):
            job, first = start(worker, prompt, cwd)
            jobs.append(job)
            expect_entered(worker, first, prompt)
        for worker, prompt, job in ((a, "A", jobs[0]), (b, "B", jobs[1])):
            worker.send("release", prompt)
            worker.send("status", job)
            assert worker.read() == ["status", "completed"]
    records = json.loads(Path(env["CODEX_TELEMETRY_FILE"]).with_name("codex-mcp-jobs.json").read_text(encoding="utf-8"))
    assert {record["job_id"] for record in records} == set(jobs)


def test_job_recovery_preserves_unknown_and_rejects_a_reused_pid(state, monkeypatch):
    from codex_mcp.client import CodexAppServerClient

    _, env = state
    for key in ("CODEX_TELEMETRY_FILE", "CODEX_MCP_LOCK_DIR", "CODEX_SETTINGS_FILE", "CODEX_PROVIDERS_FILE"):
        monkeypatch.setenv(key, env[key])
    path = Path(env["CODEX_TELEMETRY_FILE"]).with_name("codex-mcp-jobs.json")
    record = dict(status="running", model=None, reasoning_effort=None, sandbox="read-only", thread_id=None,
                  turn_id=None, cwd="", progress_note="", result=None, error=None, steps=[])
    path.write_text(json.dumps([
        dict(record, job_id="legacy"),
        dict(record, job_id="live", owner_pid=101, owner_created_at=10),
        dict(record, job_id="reused", owner_pid=102, owner_created_at=10),
        dict(record, job_id="uncertain", owner_pid=103, owner_created_at=10),
    ]), encoding="utf-8")

    def process_creation_time(pid):
        if pid == 103:
            raise PermissionError("query denied")
        return {101: 10, 102: 11}[pid]

    monkeypatch.setattr("codex_mcp.jobs.process_creation_time", process_creation_time)
    client = CodexAppServerClient()
    try:
        statuses = {job: client.task_status(job)["status"] for job in ("legacy", "live", "reused", "uncertain")}
        assert statuses == dict(legacy="running", live="running", reused="interrupted", uncertain="running")
    finally:
        client.shutdown()


def test_job_retention_preserves_active_and_terminal_state(state):
    from codex_mcp.jobs import update_job_records

    _, env = state
    path = Path(env["CODEX_TELEMETRY_FILE"]).with_name("codex-mcp-jobs.json")
    path.write_text(json.dumps([{"job_id": "active", "status": "running"}] + [
        {"job_id": str(i), "status": "completed"} for i in range(200)
    ]), encoding="utf-8")
    records = update_job_records(path, {"job_id": "new", "status": "cancelled"})
    assert len(records) == 201 and "active" in records and "0" not in records
    assert update_job_records(path, {"job_id": "new", "status": "running"})["new"]["status"] == "cancelled"


def telemetry_peer():
    from codex_mcp.telemetry import TelemetryStore

    store = TelemetryStore()
    if not os.environ.get("TEST_TELEMETRY_BULK"):
        observe_contention("telemetry-")
        store.MAX_RECORDS, store.TRIM_THRESHOLD = 3, 5
    emit("ready")
    for line in sys.stdin:
        command, *args = json.loads(line)
        if command == "arm_trim":
            original_read = store.path.__class__.read_text

            def gated_read(path, *args, **kwargs):
                content = original_read(path, *args, **kwargs)
                if path == store.path:
                    emit("trim_snapshot")
                    assert json.loads(sys.stdin.readline()) == ["resume"]
                return content

            store.path.__class__.read_text = gated_read
            emit("armed")
        elif command == "arm_commit":
            original_replace = os.replace

            def gated_replace(source, dest):
                if Path(dest) == store.path:
                    emit("committing")
                    assert json.loads(sys.stdin.readline()) == ["resume"]
                return original_replace(source, dest)

            os.replace = gated_replace
            emit("armed")
        elif command == "append":
            for call_id in args:
                store.finish_call(call_id, status="completed", summary_preview="begin\u2028end")
            emit("appended")
        elif command == "clear":
            emit("cleared", store.clear())
        elif command == "read":
            emit("history", [r["call_id"] for r in store.get_snapshot()["history"]])


def config_peer():
    from codex_mcp.providers import ProviderStore
    from codex_mcp.settings import SettingsStore

    kind = os.environ["TEST_CONFIG_KIND"]
    store = SettingsStore() if kind == "settings" else ProviderStore()
    emit("ready")
    for line in sys.stdin:
        command, *args = json.loads(line)
        if command == "arm":
            original_replace = os.replace

            def gated_replace(source, dest):
                if Path(dest) == store.path:
                    emit("committing")
                    assert json.loads(sys.stdin.readline()) == ["resume"]
                return original_replace(source, dest)

            os.replace = gated_replace
            emit("armed")
        elif command == "save":
            try:
                if kind == "settings":
                    store.update({"require_git_for_write": args[0] == "a"})
                else:
                    store.upsert({"id": args[0], "base_url": "https://example.test/v1", "models": ["mock"],
                                  "api_key": "env:PHASE2_TEST_KEY"})
            except OSError as exc:
                emit("error", str(exc))
            else:
                emit("saved")


@pytest.mark.parametrize("kind", ["settings", "providers"])
def test_config_both_writers_can_replace_their_own_snapshot(state, kind):
    _, env = state
    env = dict(env, TEST_CONFIG_KIND=kind)
    path = Path(env[f"CODEX_{kind.upper()}_FILE"])
    with peer(env, "config") as a, peer(env, "config") as b:
        assert a.read() == b.read() == ["ready"]
        a.send("arm")
        assert a.read() == ["armed"]
        a.send("save", "a")
        assert a.read() == ["committing"]
        b.send("save", "b")
        assert b.read() == ["saved"]
        a.send("resume")
        assert a.read() == ["saved"]
    data = json.loads(path.read_text(encoding="utf-8"))
    if kind == "settings":
        assert data["values"]["require_git_for_write"] is True
    else:
        assert [p["id"] for p in data["providers"]] == ["a"]
    assert not list(path.parent.glob("*.tmp"))


def test_telemetry_trim_commits_before_other_process_appends(state):
    # A reads the file into a trim snapshot. If B appends before A commits,
    # B's line can be lost. Once A commits, B can append without trimming.
    _, env = state
    path = Path(env["CODEX_TELEMETRY_FILE"])
    path.write_text("".join(json.dumps({"call_id": str(i)}) + "\n" for i in range(5)), encoding="utf-8")
    with peer(env, "telemetry") as a, peer(env, "telemetry") as b:
        assert a.read() == b.read() == ["ready"]
        a.send("arm_trim")
        assert a.read() == ["armed"]
        a.send("append", "A")
        assert a.read() == ["trim_snapshot"]
        b.send("append", "B")
        assert b.read() == ["contended"]
        a.send("resume")
        assert a.read() == ["appended"]
        assert b.read() == ["appended"]
    ids = [json.loads(line)["call_id"] for line in io.StringIO(path.read_text(encoding="utf-8"))]
    assert ids == ["3", "4", "A", "B"]


@pytest.mark.parametrize("command", ["clear", "read"])
def test_telemetry_clear_and_read_serialize_with_trim(state, command):
    _, env = state
    path = Path(env["CODEX_TELEMETRY_FILE"])
    path.write_text("".join(json.dumps({"call_id": str(i)}) + "\n" for i in range(5)), encoding="utf-8")
    with peer(env, "telemetry") as a, peer(env, "telemetry") as b:
        assert a.read() == b.read() == ["ready"]
        a.send("arm_trim" if command == "clear" else "arm_commit")
        assert a.read() == ["armed"]
        a.send("append", "A")
        assert a.read() == (["trim_snapshot"] if command == "clear" else ["committing"])
        b.send(command)
        assert b.read() == ["contended"]
        a.send("resume")
        assert a.read() == ["appended"]
        result = b.read()
        if command == "clear":
            assert result == ["cleared", {"cleared": True}]
            assert path.read_text(encoding="utf-8") == ""
        else:
            assert result == ["history", ["A", "4", "3"]]


def test_telemetry_concurrent_append_preserves_complete_records(state):
    _, env = state
    env = dict(env, TEST_TELEMETRY_BULK="1")
    path = Path(env["CODEX_TELEMETRY_FILE"])
    path.write_bytes(b'{"call_id":"old"}\n{"call_id":"incomplete')
    expected = {"old"}
    with ExitStack() as stack:
        workers = [stack.enter_context(peer(env, "telemetry")) for _ in range(4)]
        for worker in workers:
            assert worker.read() == ["ready"]
        for n, worker in enumerate(workers):
            ids = [f"{n}-{i}" for i in range(30)]
            expected.update(ids)
            worker.send("append", *ids)
        for worker in workers:
            assert worker.read() == ["appended"]
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]
    assert len(records) == len(expected)
    assert {record["call_id"] for record in records} == expected


def mcp_peer():
    import run_server

    popen = subprocess.Popen

    def app_server_popen(args, *rest, **kwargs):
        if args[1:] == ["app-server", "--stdio"]:
            args = [sys.executable, "-u", __file__, "fake-app-server"]
        return popen(args, *rest, **kwargs)

    subprocess.Popen = app_server_popen
    run_server.CodexAppServerClient.codex_exe = property(lambda _: sys.executable)
    raise SystemExit(run_server.main())


def fake_app_server():
    with socket.create_connection(("127.0.0.1", int(os.environ["TEST_EVENT_PORT"]))) as event:
        with event.makefile("rw", encoding="utf-8") as gate:
            cwd = None
            writer = None
            interrupted = threading.Event()

            def notify(method, **params):
                with OUTPUT_LOCK:
                    print(json.dumps({"method": method, "params": {"threadId": "t", "turnId": "turn", **params}}), flush=True)

            def write_and_complete():
                gate.write(json.dumps(["entered", os.getpid()]) + "\n")
                gate.flush()
                command = gate.readline().strip()
                if command == "complete":
                    if not interrupted.is_set():
                        (Path(cwd) / "A-delayed.txt").write_text("A completed its write", encoding="utf-8")
                    gate.write('["stopped"]\n')
                    gate.flush()
                    notify("turn/completed", turn={"id": "turn", "status": "interrupted" if interrupted.is_set() else "completed"})
                elif command == "disconnect":
                    os.close(sys.stdout.fileno())
                    gate.readline()

            for line in sys.stdin:
                message = json.loads(line)
                if "id" not in message:
                    continue
                method = message["method"]
                result = {}
                if method == "account/read":
                    result = {"account": {"type": "chatgpt"}}
                elif method == "thread/start":
                    cwd = message["params"]["cwd"]
                    result = {"thread": {"id": "t"}, "cwd": cwd, "sandbox": {"type": "workspace-write"}}
                elif method == "turn/start":
                    writer = threading.Thread(target=write_and_complete)
                    result = {"turn": {"id": "turn"}}
                elif method == "turn/interrupt":
                    interrupted.set()
                    gate.write('["interrupt"]\n')
                    gate.flush()
                with OUTPUT_LOCK:
                    print(json.dumps({"id": message["id"], "result": result}), flush=True)
                if method == "turn/start":
                    writer.start()
            if writer is not None:
                writer.join()


@contextmanager
def mcp_listener(env):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(WAIT)
        yield listener, dict(env, TEST_EVENT_PORT=str(listener.getsockname()[1]))


def mcp_call(worker, request_id, tool, **kwargs):
    worker.write({"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                  "params": {"name": tool, "arguments": kwargs}})
    response = worker.read()
    assert response["id"] == request_id
    return response["result"]["structuredContent"]


@pytest.mark.parametrize("stop", ["cancel", "cancel_unconfirmed", "timeout", "disconnect", "eof"])
def test_mcp_workspace_lock_covers_app_server_stop(state, stop):
    from codex_mcp.jobs import process_creation_time

    # The fake app server acknowledges interrupt but can still execute until
    # it sends completion. It can also lose stdout while still running.
    work, env = state
    with mcp_listener(env) as (listener, env), peer(env, "mcp") as a, peer(env, "jobs") as b:
        assert b.read()[0] == "ready"
        job_a = mcp_call(a, 1, "codex_start_task", prompt="A", cwd=str(work), timeout_sec=10)["job_id"]
        event, _ = listener.accept()
        with event, event.makefile("rw", encoding="utf-8") as gate:
            entered, writer_pid = json.loads(gate.readline())
            assert entered == "entered"
            process_creation_time(writer_pid)
            if stop.startswith("cancel"):
                assert mcp_call(a, 2, "codex_cancel_task", job_id=job_a)["status"] == "cancelling"
            if stop in {"cancel", "cancel_unconfirmed", "timeout"}:
                assert json.loads(gate.readline()) == ["interrupt"]
                status = mcp_call(a, 3, "codex_task_status", job_id=job_a, wait_sec=0.25)["status"]
                assert status in {"running", "cancelling"}
            job_b, first = start(b, "B", work)
            assert (first or b.read()) == ["contended"], "B entered before the app server stopped writing"
            if stop in {"cancel", "timeout"}:
                gate.write("complete\n")
            elif stop == "disconnect":
                gate.write("disconnect\n")
            elif stop == "eof":
                a.process.stdin.close()
            gate.flush()
            if stop in {"cancel", "timeout"}:
                assert json.loads(gate.readline()) == ["stopped"]
            else:
                try:
                    assert gate.readline() == ""
                except ConnectionResetError:
                    pass  # TerminateProcess can reset a Windows socket instead of sending EOF.
            expect_entered(b, None, "B")
            if stop in {"cancel_unconfirmed", "disconnect", "eof"}:
                with pytest.raises(ProcessLookupError):
                    process_creation_time(writer_pid)
            b.send("release", "B")
            b.send("status", job_b)
            assert b.read() == ["status", "completed"]
            assert not (work / "A-delayed.txt").exists()
            assert (work / "B-verified.txt").read_text(encoding="utf-8") == "B acquired the workspace"
            if stop != "eof":
                status = mcp_call(a, 4, "codex_task_status", job_id=job_a, wait_sec=2)["status"]
                assert status == ("cancelled" if stop.startswith("cancel") else "failed")
        if stop == "eof":
            assert a.process.wait(timeout=WAIT) == 0
            records = Path(env["CODEX_TELEMETRY_FILE"]).read_text(encoding="utf-8")
            assert any(json.loads(line).get("job_id") == job_a and json.loads(line)["status"] == "failed"
                       for line in records.splitlines())


if __name__ == "__main__":
    {"jobs": job_peer, "telemetry": telemetry_peer, "config": config_peer,
     "mcp": mcp_peer, "fake-app-server": fake_app_server}[sys.argv[1]]()
