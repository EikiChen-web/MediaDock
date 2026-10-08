"""Deterministic shared-daemon failure amplification and safe diagnostics gates."""
import hashlib
from copy import deepcopy
import http.client
import io
import json
from pathlib import Path
from threading import current_thread
from types import SimpleNamespace

import pytest

from mediadock.core.file_transfer import NAMESPACE
from mediadock.services.aria2_diagnostics import Aria2Diagnostics
from mediadock.services.aria2_process import Aria2Process, RpcError
from mediadock.services.http_file_source import FileTransferError
from test_aria2_http import harness, qapp, until, completed
from http_file_fixture import FileFixture


@pytest.mark.parametrize("reply", [None, [], "invalid", "exception"])
def test_malformed_stop_reply_keeps_attempt_slot_and_partial(harness, qapp, tmp_path, monkeypatch, reply):
    with FileFixture(delay=.04) as fixture:
        task_id = harness.add(fixture.url + "/range.bin", tmp_path / "output", connections=1)
        until(qapp, lambda: harness.state(task_id)["downloaded_bytes"] > 500000)
        owner = harness.engine.owner
        attempt = harness.engine.attempts[task_id]
        original, kills = owner.confirm_stopped, []
        if reply == "exception":
            def malformed(gid):
                raise AttributeError("Injected confirmation failure")
            monkeypatch.setattr(owner, "confirm_stopped", malformed)
        else:
            monkeypatch.setattr(owner, "status", lambda gid: deepcopy(reply))
        monkeypatch.setattr(owner, "_terminate", lambda: kills.append(True))
        harness.queue.pause(task_id)
        until(qapp, lambda: harness.state(task_id)["error_code"] == "rpc_stop_uncertain")
        assert harness.engine.attempts[task_id] is attempt and task_id in harness.queue.running_ids
        part = Path(attempt.transfer["part"])
        assert part.is_file() and part.stat().st_size > 0 and not kills
        # Stop retries cannot admit a second writer on an ambiguous reply.
        harness.queue.resume(task_id)
        until(qapp, lambda: attempt.uncertain and not attempt.reconciling)
        assert harness.engine.attempts[task_id] is attempt and task_id in harness.queue.running_ids
        monkeypatch.undo()
        harness.queue.resume(task_id)
        completed(qapp, harness, task_id)
        assert owner.process.poll() is None


def test_rpc_timeout_code_survives_error_pending_and_positive_stop(harness, qapp, tmp_path, monkeypatch):
    with FileFixture(delay=.04) as fixture:
        task_id = harness.add(fixture.url + "/range.bin", tmp_path / "output", connections=1)
        until(qapp, lambda: harness.state(task_id)["downloaded_bytes"] > 500000)
        owner = harness.engine.owner
        original, injected = owner.status, []
        def timeout_once(gid):
            if not injected:
                injected.append(True)
                raise RpcError(code="rpc_read_timeout", method="tellStatus")
            return original(gid)
        monkeypatch.setattr(owner, "status", timeout_once)
        until(qapp, lambda: harness.state(task_id)["status"] == "failed")
        assert harness.state(task_id)["error_code"] == "rpc_read_timeout"
        assert task_id not in harness.queue.running_ids and owner.process.poll() is None


@pytest.mark.parametrize("failures", [2, 100])
def test_stop_rpc_failure_is_local_and_retains_uncertain_slot(harness, qapp, tmp_path, monkeypatch, failures):
    with FileFixture(delay=.025) as fixture:
        a = harness.add(fixture.url + "/range.bin", tmp_path / "output", name="a.bin", connections=1)
        b = harness.add(fixture.url + "/range.bin", tmp_path / "output", name="b.bin", connections=1)
        until(qapp, lambda: all(harness.state(t)["downloaded_bytes"] > 800000 for t in (a, b)))
        owner = harness.engine.owner
        original = owner.rpc
        pid, job = owner.process.pid, owner.job.handle
        calls, kills, closes = [], [], []
        gid = harness.state(a)["raw_options"][NAMESPACE]["gid"]
        remaining = [failures]
        def rpc(method, *args):
            if method == "tellStatus" and args[0] == gid and remaining[0] and harness.engine.attempts[a].stopped.is_set():
                remaining[0] -= 1
                calls.append(method)
                # Exercise the generic transport FileTransferError contract too.
                raise FileTransferError("rpc", "Injected local control timeout")
            return original(method, *args)
        monkeypatch.setattr(owner, "rpc", rpc)
        monkeypatch.setattr(owner, "_terminate", lambda: kills.append(current_thread().name))
        original_job_close = owner.job.close
        monkeypatch.setattr(owner.job, "close", lambda: (closes.append(True), original_job_close()))
        harness.queue.pause(a)
        until(qapp, lambda: not harness.engine.is_running(a) or harness.engine.attempts[a].uncertain)
        assert calls and not kills and not closes
        assert owner.process.pid == pid and owner.process.poll() is None and owner.job.handle == job
        if failures > 2:
            # uncertain is worker-side; Queue.error_code needs queued Qt delivery
            # to converge on the owner thread before asserting its state.
            until(qapp, lambda: harness.state(a)["error_code"] == "rpc_stop_uncertain")
            assert a in harness.queue.running_ids
            assert harness.state(a)["error_code"] == "rpc_stop_uncertain"
            attempt = harness.engine.attempts[a]
            harness.queue.resume(a)
            until(qapp, lambda: attempt.uncertain)
            assert harness.engine.attempts[a] is attempt
            assert a in harness.queue.running_ids and harness.state(a)["status"] == "paused"
            remaining[0] = 0
            from mediadock.ui.backend import AppBackend
            context = SimpleNamespace(_tool_updates=SimpleNamespace(updating=False),
                                      _engine_router=harness.router, _queue=harness.queue)
            AppBackend.resumeTask(context, a)
            until(qapp, lambda: harness.engine.attempts.get(a) is not attempt)
            assert harness.state(a)["raw_options"][NAMESPACE]["attempt"] > attempt.generation
        completed(qapp, harness, b)
        assert owner.process.poll() is None and not kills and not closes
        if failures <= 2:
            harness.queue.resume(a)
        completed(qapp, harness, a)
        assert harness.state(a)["raw_options"][NAMESPACE]["gid"] == gid


def test_process_death_converges_all_tasks_without_worker_termination(harness, qapp, tmp_path, monkeypatch):
    with FileFixture(delay=.04) as fixture:
        ids = [harness.add(fixture.url + "/range.bin", tmp_path / "output", name=name, connections=1)
               for name in ("a.bin", "b.bin")]
        until(qapp, lambda: all(harness.state(t)["downloaded_bytes"] > 500000 for t in ids))
        owner = harness.engine.owner
        kills = []
        monkeypatch.setattr(owner, "_terminate", lambda: kills.append(current_thread().name))
        owner.process.kill()
        owner.process.wait(timeout=3)
        until(qapp, lambda: all(harness.state(t)["status"] == "failed" for t in ids))
        assert {harness.state(t)["error_code"] for t in ids} == {"engine_process_exited"}
        assert not kills and not harness.queue.running_ids
        owner._supervisor.join(timeout=2)
        events = [json.loads(line) for line in owner.diagnostics.path.read_text().splitlines()]
        exits = [r for r in events if r["event"] == "process_exit"]
        assert len(exits) == 1 and exits[0]["stop_reason"] == "unexpected_exit"


def test_accepted_unpause_lost_reply_reconciles_without_replay(harness, qapp, tmp_path, monkeypatch):
    owner = harness.engine.owner
    original, calls = owner.rpc, []
    def rpc(method, *args):
        value = original(method, *args)
        if method == "unpause":
            calls.append(args[0])
            raise RpcError(code="rpc_read_timeout", method=method)
        return value
    monkeypatch.setattr(owner, "rpc", rpc)
    with FileFixture(delay=.025) as fixture:
        task_id = harness.add(fixture.url + "/range.bin", tmp_path / "output", connections=1)
        completed(qapp, harness, task_id)
        assert calls == [harness.state(task_id)["raw_options"][NAMESPACE]["gid"]]
        assert owner.process.poll() is None and not owner.failure_code


def test_remove_retains_row_and_slot_until_stop_is_confirmed(harness, qapp, tmp_path, monkeypatch):
    with FileFixture(delay=.03) as fixture:
        task_id = harness.add(fixture.url + "/range.bin", tmp_path / "output", connections=1)
        until(qapp, lambda: harness.state(task_id)["downloaded_bytes"] > 500000)
        owner, blocked = harness.engine.owner, [True]
        original = owner.rpc
        def rpc(method, *args):
            if method == "tellStatus" and blocked[0] and harness.engine.attempts[task_id].stopped.is_set():
                raise RpcError(code="rpc_read_timeout", method=method)
            return original(method, *args)
        monkeypatch.setattr(owner, "rpc", rpc)
        assert harness.queue.remove(task_id)
        until(qapp, lambda: harness.engine.attempts[task_id].uncertain)
        assert harness.state(task_id) is not None and task_id in harness.queue.running_ids
        assert owner.process.poll() is None
        blocked[0] = False
        harness.queue.remove(task_id)
        until(qapp, lambda: harness.state(task_id) is None)
        assert task_id not in harness.queue.running_ids and not harness.engine.is_running(task_id)
        assert owner.process.poll() is None


def test_unhealthy_control_plane_preserves_daemon_and_reconciles_same_gid(harness, qapp, tmp_path, monkeypatch):
    with FileFixture(delay=.04) as fixture:
        ids = [harness.add(fixture.url + "/range.bin", tmp_path / "output", name=name, connections=1)
               for name in ("a.bin", "b.bin")]
        until(qapp, lambda: all(harness.state(t)["downloaded_bytes"] > 500000 for t in ids))
        owner = harness.engine.owner
        original, kills, health = owner.rpc, [], []
        def kill():
            kills.append(current_thread().name)
        def rpc(method, *args):
            if method == "getSessionInfo":
                health.append(True)
            raise RpcError(code="rpc_read_timeout", method=method)
        monkeypatch.setattr(owner, "_terminate", kill)
        monkeypatch.setattr(owner, "rpc", rpc)
        until(qapp, lambda: all(harness.state(t)["error_code"] == "rpc_stop_uncertain" for t in ids))
        assert health and not kills and not owner.failure_code and owner.process.poll() is None
        assert harness.queue.running_ids == frozenset(ids)
        attempts = dict(harness.engine.attempts)
        gids = {t: harness.state(t)["raw_options"][NAMESPACE]["gid"] for t in ids}
        for _ in range(10):
            harness.queue.resume(ids[0])
        assert harness.engine.attempts[ids[0]] is attempts[ids[0]]
        monkeypatch.setattr(owner, "rpc", original)
        for identity in ids:
            harness.queue.resume(identity)
        for identity in ids:
            completed(qapp, harness, identity)
            assert harness.state(identity)["raw_options"][NAMESPACE]["gid"] == gids[identity]
        assert not kills and owner.process.poll() is None
        assert not harness.queue.running_ids


def test_relay_error_does_not_end_healthy_task(harness, qapp, tmp_path):
    with FileFixture(delay=.015) as fixture:
        good = harness.add(fixture.url + "/range.bin", tmp_path / "output", name="good.bin", connections=1)
        bad = harness.add(fixture.url + "/disconnect.bin", tmp_path / "output", name="bad.bin", connections=1)
        until(qapp, lambda: harness.state(bad)["status"] == "failed", timeout=70)
        owner = harness.engine.owner
        pid, job = owner.process.pid, owner.job.handle
        completed(qapp, harness, good)
        assert harness.state(bad)["error_code"] == "http"
        assert owner.process.pid == pid and owner.process.poll() is None and owner.job.handle == job


@pytest.mark.parametrize("owner_notified", [False, True])
def test_late_uncertain_after_owner_death_does_not_park_slot(harness, tmp_path, owner_notified):
    from mediadock.services.aria2_engine import Attempt
    task_id = harness.add("http://127.0.0.1:1/file", tmp_path / "output", start=False)
    owner = harness.engine.owner
    owner.process = SimpleNamespace(poll=lambda: 1)
    owner.failure_code = "engine_process_exited" if owner_notified else ""
    attempt = Attempt(task_id, 1, owner.session, harness.state(task_id)["raw_options"][NAMESPACE], 2)
    harness.engine.attempts[task_id] = attempt
    harness.queue._running.add(task_id)
    if owner_notified:
        harness.engine._engine_unavailable(owner.failure_code)
    harness.engine._apply(attempt, "uncertain", None)
    assert task_id not in harness.queue.running_ids
    assert not harness.engine.is_running(task_id)
    assert harness.state(task_id)["error_code"] == "engine_process_exited"


@pytest.mark.parametrize("kind,expected", [
    ("refused", "rpc_connect_refused"), ("reset", "rpc_connection_reset"),
    ("connect_timeout", "rpc_connect_timeout"), ("read_timeout", "rpc_read_timeout"),
    ("http", "rpc_http_error"), ("json", "rpc_json_invalid"),
    ("jsonrpc", "rpc_jsonrpc_error"), ("auth", "rpc_auth_error"),
    ("dead", "engine_process_exited"), ("unknown", "unknown_rpc_error"),
])
def test_rpc_categories_and_no_secret_logging(tmp_path, monkeypatch, kind, expected):
    from mediadock.services import aria2_process
    owner = Aria2Process("unused", tmp_path)
    owner.process = SimpleNamespace(poll=lambda: 7 if kind == "dead" else None)
    secret = "PRIVATE_SECRET_https://example.org/path?token=PRIVATE"
    owner.secret = secret
    class Connection:
        def __init__(self, *args, **kwargs): pass
        def connect(self):
            if kind == "refused": raise ConnectionRefusedError(10061, secret)
            if kind == "connect_timeout": raise TimeoutError(secret)
            if kind == "dead": raise ConnectionRefusedError(10061, secret)
            if kind == "unknown": raise OSError(secret)
        def request(self, *args): pass
        def getresponse(self):
            if kind == "reset": raise ConnectionResetError(10054, secret)
            if kind == "read_timeout": raise TimeoutError(secret)
            payload = {"result": {}}
            if kind in {"jsonrpc", "auth"}:
                payload = {"error": {"code": 1, "message": "Unauthorized" if kind == "auth" else secret}}
            return SimpleNamespace(status=500 if kind == "http" else 400 if kind in {"auth", "jsonrpc"} else 200,
                read=lambda size: b"invalid PRIVATE" if kind == "json" else json.dumps(payload).encode())
        def close(self): pass
    monkeypatch.setattr(aria2_process.http.client, "HTTPConnection", Connection)
    with pytest.raises(RpcError) as failure:
        owner.rpc("tellStatus", secret)
    assert failure.value.category == expected
    text = owner.diagnostics.path.read_text()
    assert "PRIVATE" not in text and "example.org" not in text
    row = json.loads(text.splitlines()[-1])
    assert row["code"] == expected and row["method"] == "tellStatus"


def test_output_drain_is_bounded_and_drops_all_free_text(tmp_path):
    diagnostic = Aria2Diagnostics(tmp_path, "safe-session")
    raw = (b"ERROR errorCode=7 https://host/path?sig=PRIVATE Cookie: PRIVATE Authorization: PRIVATE C:\\Users\\PRIVATE\\x\n" * 4000)
    diagnostic.drain(io.BytesIO(raw), "stderr")
    assert len(diagnostic.tail) == 32
    diagnostic.record("tail", safe_tail=diagnostic.output_tail())
    text = diagnostic.path.read_text()
    assert "PRIVATE" not in text and "https:" not in text and "Users" not in text
    assert all(row["aria2_error_code"] == 7 for row in diagnostic.tail)


def test_file_diagnostic_omits_ytdlp_section_but_video_keeps_it(tmp_path, qapp):
    from mediadock.core.file_transfer import make_file_task
    from mediadock.services.task_details import TaskDetailsService
    service = TaskDetailsService()
    try:
        service.open(make_file_task("https://example.org/file", str(tmp_path), "a.bin"), "")
        assert "## 本次 yt-dlp 选择" not in service.diagnostic_markdown()
        service.open({"id": "video", "url": "https://example.org/video", "raw_options": {}}, "")
        assert "## 本次 yt-dlp 选择" in service.diagnostic_markdown()
    finally:
        service.shutdown()
