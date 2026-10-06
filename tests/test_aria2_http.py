from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import ssl
import time
import urllib.error
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from mediadock.core.file_transfer import (
    ENGINE, NAMESPACE, assert_target_available, engine_id, make_file_task,
    target_identity, validate_filename, validate_url,
)
from mediadock.services.aria2_engine import Aria2Engine
from mediadock.services.aria2_process import Aria2Process, RpcError
from mediadock.services.database import Database
from mediadock.services.download_engine_router import DownloadEngineRouter
from mediadock.services.http_file_source import FileTransferError, probe_source, ExplicitProxy
from mediadock.services.task_queue import TaskQueue
from mediadock.services.task_details import TaskDetailsService
from http_file_fixture import CONTENT_SHA256, FileFixture

ROOT = Path(__file__).resolve().parents[1]
ARIA2 = ROOT / "tools" / "aria2" / "aria2c.exe"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def until(qapp, condition, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if condition():
            return
        time.sleep(.01)
    raise AssertionError("condition timed out")


class Video:
    def __init__(self):
        self.started = []
    def set_queue(self, queue): pass
    def start_task(self, task): self.started.append(task); return True
    def stop_task(self, task_id): pass
    def prepare_stop(self, task_id, mode): pass
    def is_running(self, task_id): return False
    def close(self): pass
    has_active_processes = False


class Harness:
    def __init__(self, path, *, cap=2, binary=ARIA2):
        self.db = Database(path / "state.db")
        self.engine = Aria2Engine(str(binary), path)
        self.video = Video()
        self.router = DownloadEngineRouter(self.video, self.engine)
        self.queue = TaskQueue(self.db, self.router, max_concurrent=cap)
        self.router.set_queue(self.queue)
        self.threads = []
        self.queue.subscribe(lambda *args: self.threads.append(QThread.currentThread()))

    def add(self, url, path, *, name="result.bin", start=True, expected=CONTENT_SHA256, connections=4):
        task = make_file_task(url, str(path), name, connections=connections, expected_sha256=expected)
        return self.queue.enqueue(task, start=start)["id"]

    def state(self, task_id):
        return self.queue.get_task(task_id)

    def close(self):
        self.queue.set_scheduling_blocked(True)
        self.queue.shutdown()
        self.router.close()
        self.db.close()


@pytest.fixture
def harness(tmp_path, qapp):
    assert ARIA2.is_file(), "real official aria2 development input required"
    h = Harness(tmp_path / "data")
    yield h
    h.close()


def completed(qapp, h, task_id):
    until(qapp, lambda: h.state(task_id)["status"] in {"completed", "failed"})
    state = h.state(task_id)
    assert state["status"] == "completed", state.get("error_message")
    output = Path(state["final_filepath"])
    assert hashlib.sha256(output.read_bytes()).hexdigest() == CONTENT_SHA256
    assert not h.video.started
    assert all(thread == qapp.thread() for thread in h.threads)
    return state


@pytest.mark.parametrize("name", ["", ".", "..", "../x", "a\\b", "NUL", "CON.txt", "COM1", "LPT¹.log", "x:", "a.", "a ", "a\0b", "a?b"])
def test_filename_rejection(name):
    with pytest.raises(ValueError): validate_filename(name)


@pytest.mark.parametrize("url", ["magnet:x", "ftp://x/a", "sftp://x/a", "file:///x", "https://user:pass@x/a", "https://x/a\nX:y", "https://x/a#fragment"])
def test_url_rejection(url):
    with pytest.raises(ValueError): validate_url(url)


def test_routing_compatibility_and_unknown(tmp_path):
    video, files = Video(), Video()
    router = DownloadEngineRouter(video, files)
    router.start_task({"id": "old", "url": "https://youtube.com/watch?v=a"})
    task = make_file_task("https://youtube.com/file.bin", str(tmp_path), "x.bin")
    router.start_task(task)
    assert len(video.started) == len(files.started) == 1
    assert engine_id(video.started[0]) == "yt_dlp"
    task["raw_options"][NAMESPACE]["engine"] = "future"
    with pytest.raises(ValueError): router.start_task(task)


def test_explicit_proxy_ignores_environment_bypass(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "*")
    handler = ExplicitProxy({})
    request = urllib.request.Request("https://example.org/file")
    handler.proxy_open(request, "http://127.0.0.1:23456", "https")
    assert request.host == "127.0.0.1:23456"
    assert request._tunnel_host == "example.org"
    assert request.get_header("Proxy-authorization") is None
    with pytest.raises(ValueError):
        handler.proxy_open(request, "http://user:password@127.0.0.1:23456", "https")


def test_target_case_and_existing_conflict(tmp_path):
    q = TaskQueue(restore=False)
    first = make_file_task("http://localhost/a", str(tmp_path), "FILE.bin")
    q.enqueue(first)
    second = make_file_task("http://localhost/b", str(tmp_path), "file.BIN")
    with pytest.raises(ValueError, match="冲突"): q.enqueue(second)
    assert len(q.tasks) == 1
    assert target_identity(str(tmp_path / "a")) == target_identity(str(tmp_path / "A"))
    (tmp_path / "existing.bin").write_bytes(b"untouched")
    with pytest.raises(ValueError): q.enqueue(make_file_task("http://localhost/a", str(tmp_path), "existing.bin"))
    assert (tmp_path / "existing.bin").read_bytes() == b"untouched"


@pytest.mark.parametrize("route", ["range.bin", "ignore.bin", "unknown.bin", "redirect"])
def test_real_transfer(harness, tmp_path, qapp, route):
    with FileFixture() as fixture:
        task_id = harness.add(fixture.url + "/" + route, tmp_path / "output")
        completed(qapp, harness, task_id)
        if route in {"range.bin", "redirect"}:
            assert any(start >= 1024*1024 for _, _, start, _ in fixture.requests)
            assert fixture.peak >= 2


def test_real_pause_resume_and_other_task(harness, tmp_path, qapp, monkeypatch):
    original_rpc = harness.engine.owner.rpc
    failures = []
    def record_rpc(method, *args):
        try:
            return original_rpc(method, *args)
        except RpcError as exc:
            failures.append((method, exc.rejected))
            raise
    monkeypatch.setattr(harness.engine.owner, "rpc", record_rpc)
    with FileFixture(delay=.035) as fixture:
        a = harness.add(fixture.url + "/range.bin", tmp_path / "output", name="a.bin", connections=1)
        b = harness.add(fixture.url + "/range.bin", tmp_path / "output", name="b.bin", connections=1)
        until(qapp, lambda: harness.state(a)["downloaded_bytes"] > 800000)
        old_attempt = harness.engine.attempts[a]
        harness.queue.pause(a)
        until(qapp, lambda: not harness.engine.is_running(a))
        part = Path(harness.state(a)["raw_options"][NAMESPACE]["part"])
        signature = (part.stat().st_size, hashlib.sha256(part.read_bytes()).hexdigest())
        before_b = harness.state(b)["downloaded_bytes"]
        try:
            until(qapp, lambda: harness.state(b)["downloaded_bytes"] > before_b)
        except AssertionError as exc:
            raise AssertionError(f"Other task status={harness.state(b)['status']}; RPC outcomes: {failures}") from exc
        assert signature == (part.stat().st_size, hashlib.sha256(part.read_bytes()).hexdigest())
        assert a not in harness.queue.running_ids
        harness.queue.resume(a)
        harness.engine._apply(old_attempt, "progress", {"downloaded_bytes": 987654321})
        harness.engine._apply(old_attempt, "stopped", None)
        assert harness.state(a)["downloaded_bytes"] != 987654321
        assert harness.engine.is_running(a)
        try:
            completed(qapp, harness, a)
        except AssertionError as exc:
            raise AssertionError(f"RPC outcomes: {failures}") from exc
        completed(qapp, harness, b)


def test_db_normal_restart_paused(tmp_path, qapp):
    root = tmp_path / "state"
    with FileFixture(delay=.03) as fixture:
        h = Harness(root)
        task_id = h.add(fixture.url + "/range.bin", tmp_path / "output", connections=1)
        try:
            until(qapp, lambda: h.state(task_id)["downloaded_bytes"] > 1024*1024)
            before = deepcopy(h.state(task_id)["raw_options"][NAMESPACE])
            pid = h.engine.owner.process.pid
        finally:
            h.close()
        assert not process_alive(pid)
        h = Harness(root)
        try:
            restored = h.state(task_id)
            assert len(h.queue.tasks) == 1 and restored["status"] == "paused"
            assert restored["raw_options"][NAMESPACE] == before
            assert h.engine.owner.process is None
            h.queue.resume(task_id)
            after = completed(qapp, h, task_id)["raw_options"][NAMESPACE]
            assert after["gid"] == before["gid"] and after["attempt"] == before["attempt"]+1
        finally:
            h.close()


def process_alive(pid):
    if os.name == "nt":
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle: return False
        code = ctypes.c_ulong()
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return code.value == 259
    try: os.kill(pid, 0); return True
    except ProcessLookupError: return False


def test_forced_parent_exit_recovery(tmp_path, qapp):
    with FileFixture(delay=.04) as fixture:
        root = tmp_path / "killed-state"
        marker = tmp_path / "child-ready.json"
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src") + os.pathsep + str(ROOT / "tests"))
        command = [sys.executable, "-B", str(ROOT / "tests" / "aria2_crash_child.py"),
                   str(root), str(tmp_path / "output"), fixture.url + "/range.bin", str(marker)]
        child = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            until(qapp, lambda: marker.is_file() or child.poll() is not None)
            assert marker.is_file(), child.communicate(timeout=2)
            info = json.loads(marker.read_text())
            assert process_alive(info["aria2_pid"])
            child.kill()
            child.wait(timeout=5)
            until(qapp, lambda: not process_alive(info["aria2_pid"]), timeout=15)
            h = Harness(root)
            try:
                assert len(h.queue.tasks) == 1
                assert h.state(info["id"])["status"] == "paused"
                h.queue.resume(info["id"])
                result = completed(qapp, h, info["id"])
                assert result["raw_options"][NAMESPACE]["gid"] == info["gid"]
            finally:
                h.close()
        finally:
            if child.poll() is None: child.kill(); child.wait(timeout=5)
            child.stdout.close(); child.stderr.close()


@pytest.mark.parametrize("route", ["status/404", "status/403", "status/500", "disconnect.bin", "redirect-forbidden"])
def test_real_errors_never_complete(harness, tmp_path, qapp, route):
    with FileFixture(delay=.001) as fixture:
        task_id = harness.add(fixture.url + "/" + route, tmp_path / "output")
        until(qapp, lambda: harness.state(task_id)["status"] == "failed", timeout=70)
        assert not (tmp_path / "output" / "result.bin").exists()
        assert not harness.engine.is_running(task_id)


@pytest.mark.parametrize("damage", ["missing", "corrupt", "changed", "no-range"])
def test_resume_safety(harness, tmp_path, qapp, damage):
    route = "ignore.bin" if damage == "no-range" else "range.bin"
    with FileFixture(delay=.03) as fixture:
        task_id = harness.add(fixture.url + "/" + route, tmp_path / "output", connections=1)
        until(qapp, lambda: harness.state(task_id)["downloaded_bytes"] > 1024*1024)
        harness.queue.pause(task_id)
        until(qapp, lambda: not harness.engine.is_running(task_id))
        transfer = harness.state(task_id)["raw_options"][NAMESPACE]
        part = Path(transfer["part"])
        control = Path(str(part) + ".aria2")
        signature = hashlib.sha256(part.read_bytes()).hexdigest()
        if damage == "missing": control.unlink()
        elif damage == "corrupt": control.write_bytes(b"not a control file" * 4)
        elif damage == "changed": fixture.etag = '"fixture-v2"'
        harness.queue.resume(task_id)
        until(qapp, lambda: harness.state(task_id)["status"] == "failed")
        assert hashlib.sha256(part.read_bytes()).hexdigest() == signature
        assert not Path(transfer["target"]).exists()


def test_batch_queue_cap_and_update_gate(harness, tmp_path, qapp):
    with FileFixture(delay=.025) as fixture:
        harness.queue.set_scheduling_blocked(True)
        ids = [harness.add(fixture.url + "/range.bin", tmp_path / "output", name=f"{i}.bin") for i in range(4)]
        assert not harness.queue.running_ids and harness.engine.owner.process is None
        harness.queue.set_scheduling_blocked(False)
        harness.queue.pump()
        peak = 0
        until(qapp, lambda: len(harness.queue.running_ids) == 2)
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline and any(harness.state(i)["status"] not in {"completed", "failed"} for i in ids):
            qapp.processEvents()
            peak = max(peak, len(harness.engine.attempts))
            assert len(harness.queue.running_ids) <= 2
            if harness.engine.owner.process:
                assert len(harness.engine.owner.rpc("tellActive")) <= 2
            time.sleep(.03)
        for task_id in ids: completed(qapp, harness, task_id)
        assert peak == 2
        assert len({harness.state(i)["raw_options"][NAMESPACE]["gid"] for i in ids}) == 4


@pytest.mark.parametrize("initial", ["shared", "independent"])
def test_live_file_quotas_use_queue_and_same_daemon(tmp_path, qapp, initial):
    from mediadock.core.queue_policy import RECOMMENDED, legacy_policy
    h = Harness(tmp_path / "data", cap=1)
    try:
        h.queue.configure_policy(legacy_policy() if initial == "shared" else {**RECOMMENDED, "file": 1}, schedule=False)
        with FileFixture(delay=.06) as fixture:
            ids = [h.add(fixture.url+"/range.bin", tmp_path / "out", name=f"{i}.bin", connections=1) for i in range(3)]
            until(qapp, lambda: h.state(ids[0])["downloaded_bytes"] > 131072)
            assert h.queue.running_ids == frozenset([ids[0]])
            pid = h.engine.owner.process.pid
            h.queue.configure_policy({**RECOMMENDED, "file": 2})
            until(qapp, lambda: all(h.state(i)["downloaded_bytes"] > 262144 for i in ids[:2]))
            before = [h.state(i)["downloaded_bytes"] for i in ids[:2]]
            until(qapp, lambda: all(h.state(i)["downloaded_bytes"] > old+262144 for i, old in zip(ids[:2], before)))
            assert h.state(ids[2])["status"] == "pending"
            assert h.engine.owner.process.pid == pid
            assert len(h.engine.owner.rpc("tellActive")) == 2
            h.queue.configure_policy({**RECOMMENDED, "file": 1})
            assert h.queue.running_ids == frozenset(ids[:2])
            until(qapp, lambda: any(h.state(i)["status"] == "completed" for i in ids[:2]))
            assert h.state(ids[2])["status"] == "pending"
            for identity in ids: completed(qapp, h, identity)
            assert h.engine.owner.process.pid == pid
    finally:
        h.close()


def test_daemon_ceiling_grows_only_and_confirms_lost_reply(tmp_path):
    from types import SimpleNamespace
    owner = Aria2Process("", tmp_path)
    owner.process = SimpleNamespace(poll=lambda: None)
    owner._capacity = 8
    actual, calls = [8], []
    def rpc(method, *args):
        calls.append(method)
        if method == "changeGlobalOption":
            actual[0] = int(args[0]["max-concurrent-downloads"])
            raise RpcError()
        return {"max-concurrent-downloads": str(actual[0])}
    owner.rpc = rpc
    owner.start(12)
    assert owner._capacity == 12 and actual[0] == 12
    owner.start(1)
    assert calls == ["changeGlobalOption", "getGlobalOption"]
    owner.rpc = lambda *args: {"max-concurrent-downloads": "12"}
    with pytest.raises(RpcError): owner.start(20)
    assert owner._capacity == 12 and owner.process.poll() is None


def test_real_daemon_retains_legacy_capacity_above_eight(tmp_path):
    owner = Aria2Process(str(ARIA2), tmp_path)
    try:
        owner.start(1)
        pid = owner.process.pid
        assert int(owner.rpc("getGlobalOption")["max-concurrent-downloads"]) == 8
        owner.start(12)
        assert owner.process.pid == pid and owner._capacity == 12
        assert int(owner.rpc("getGlobalOption")["max-concurrent-downloads"]) == 12
        owner.start(2)
        assert owner.process.pid == pid and owner._capacity == 12
    finally:
        owner.close()
    assert owner.process.returncode == 0 and owner._stop_reason == "normal_shutdown"


def test_atomic_target_race_and_hash_failure(harness, tmp_path, qapp):
    with FileFixture(delay=.02) as fixture:
        task_id = harness.add(fixture.url + "/range.bin", tmp_path / "output")
        until(qapp, lambda: harness.state(task_id)["downloaded_bytes"] > 0)
        target = tmp_path / "output" / "result.bin"
        target.write_bytes(b"external winner")
        until(qapp, lambda: harness.state(task_id)["status"] == "failed")
        assert target.read_bytes() == b"external winner"
        second = harness.add(fixture.url + "/range.bin", tmp_path / "output", name="bad-hash.bin", expected="0"*64)
        until(qapp, lambda: harness.state(second)["status"] == "failed")
        assert not (target.parent / "bad-hash.bin").exists()


@pytest.mark.parametrize("broken", [False, True])
def test_missing_tool_and_engine_crash_video_independent(tmp_path, qapp, broken):
    binary = tmp_path / "absent.exe"
    if broken:
        binary.write_bytes(b"not an executable")
    h = Harness(tmp_path / "data", binary=binary)
    try:
        task_id = h.add("http://127.0.0.1:1/file", tmp_path / "output")
        until(qapp, lambda: h.state(task_id)["status"] == "failed")
        assert h.state(task_id)["error_code"] == "engine"
        h.queue.enqueue({"url": "https://example.org/video"}, start=True)
        assert len(h.video.started) == 1
    finally: h.close()


def test_rpc_reconciliation_and_privacy(tmp_path):
    owner = Aria2Process(str(ARIA2), tmp_path)
    accepted = {}
    calls = []
    def rpc(method, *args):
        calls.append(method)
        if method == "tellStatus":
            if not accepted: raise RpcError(rejected=True)
            return accepted
        accepted.update(gid=args[1]["gid"], status="paused")
        raise RpcError()
    owner.rpc = rpc
    assert owner.add_once("a"*16, "http://localhost/a", {})["gid"] == "a"*16
    assert calls.count("addUri") == 1
    task = make_file_task("https://example.org/token/path?signature=PRIVATE", str(tmp_path), "safe.bin")
    task["raw_options"][NAMESPACE]["network"]["proxy"] = "http://user:PRIVATE@127.0.0.1:1234"
    service = TaskDetailsService()
    try:
        service.open(task, "")
        diagnostics = service.diagnostic_markdown()
        assert "PRIVATE" not in diagnostics and str(tmp_path) not in diagnostics
        assert "原始最高" not in str(service.snapshot)
    finally: service.shutdown()


def test_invalid_tls_certificate_real_aria2_task(harness, tmp_path, qapp):
    with FileFixture() as fixture:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(ROOT / "tests/fixtures/aria2-http/untrusted-cert.txt"),
                                str(ROOT / "tests/fixtures/aria2-http/test-only-key.txt"))
        fixture.server.socket = context.wrap_socket(fixture.server.socket, server_side=True)
        task_id = harness.add(fixture.url.replace("http:", "https:") + "/range.bin", tmp_path / "output")
        until(qapp, lambda: harness.state(task_id)["status"] == "failed")
        assert harness.state(task_id)["error_code"] == "tls"
        assert not fixture.requests


def test_real_rpc_secret_rejects_missing_and_wrong(harness, tmp_path, qapp):
    with FileFixture(delay=.04) as fixture:
        task_id = harness.add(fixture.url + "/range.bin", tmp_path / "output", connections=1)
        until(qapp, lambda: harness.state(task_id)["downloaded_bytes"] > 0)
        owner = harness.engine.owner
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for params in ([], ["token:wrong"]):
            payload = json.dumps({"jsonrpc":"2.0", "id":"test", "method":"aria2.tellActive", "params":params}).encode()
            request = urllib.request.Request(f"http://127.0.0.1:{owner.port}/jsonrpc", payload, {"Content-Type":"application/json"})
            with pytest.raises(urllib.error.HTTPError) as rejected:
                opener.open(request, timeout=3)
            with rejected.value as response:
                result = json.load(response)
                assert response.code == 400
                assert result["error"]["message"] == "Unauthorized"
        assert owner.rpc("getVersion")["version"] == "1.37.0"
        assert owner.secret not in json.dumps(harness.state(task_id))


def test_actual_engine_crash_does_not_break_video(harness, tmp_path, qapp):
    with FileFixture(delay=.04) as fixture:
        task_id = harness.add(fixture.url + "/range.bin", tmp_path / "output", connections=1)
        until(qapp, lambda: harness.state(task_id)["downloaded_bytes"] > 0)
        harness.engine.owner.process.kill()
        harness.engine.owner.process.wait(timeout=3)
        until(qapp, lambda: harness.state(task_id)["status"] == "failed")
        assert harness.state(task_id)["speed"] is None
        harness.queue.enqueue({"url":"https://example.org/video"}, start=True)
        assert len(harness.video.started) == 1


def test_qobject_destroyed_while_waiting_for_ui_checkpoint(tmp_path, qapp):
    import shiboken6
    h = Harness(tmp_path / "state")
    with FileFixture() as fixture:
        try:
            for name in ("a.bin", "b.bin"):
                h.add(fixture.url + "/range.bin", tmp_path / "output", name=name)
            # Intentionally withhold Qt event delivery: prepared signals can be
            # queued while workers wait for the GUI's persistence acknowledgement.
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and len(fixture.requests) < 2:
                time.sleep(.02)
            assert len(fixture.requests) >= 2
            attempts = tuple(h.engine.attempts.values())
            process = h.engine.owner.process
            shiboken6.delete(h.engine)
            until(qapp, lambda: all(not a.thread.is_alive() for a in attempts))
            until(qapp, lambda: process.poll() is not None)
        finally:
            h.close()


def test_real_accepted_add_timeout_reconciles_without_duplicate(harness, tmp_path, qapp, monkeypatch):
    original = harness.engine.owner.rpc
    submissions = []
    def lose_reply(method, *args):
        result = original(method, *args)
        if method == "addUri":
            submissions.append(args[1]["gid"])
            raise RpcError()
        return result
    monkeypatch.setattr(harness.engine.owner, "rpc", lose_reply)
    with FileFixture(delay=.005) as fixture:
        task_id = harness.add(fixture.url + "/range.bin", tmp_path / "output")
        completed(qapp, harness, task_id)
        assert submissions == [harness.state(task_id)["raw_options"][NAMESPACE]["gid"]]
