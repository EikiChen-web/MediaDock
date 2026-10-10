import hashlib
import http.client
import json
from pathlib import Path
import socket
import ssl
from types import SimpleNamespace

import pytest

from mediadock.core.file_transfer import NAMESPACE, HTTP_RETRY_POLICY
from mediadock.services.aria2_engine import Attempt, transient_result
from mediadock.services.file_resume import inspect_control
from mediadock.services.http_file_source import FileTransferError, io_failure, retry_after_seconds
from mediadock.ui.task_model import TaskListModel
from test_aria2_http import harness, qapp, until
from http_recovery_fixture import RecoveryFixture


def finish(h, qapp, task_id, timeout=100):
    until(qapp, lambda: h.state(task_id)["status"] in {"completed", "failed"}, timeout=timeout)
    return h.state(task_id)


@pytest.mark.parametrize("scenario", ["once", "multiple", "503", "429", "app"])
def test_transient_recovery_keeps_pieces_and_identity(harness, qapp, tmp_path, scenario):
    with RecoveryFixture(scenario) as fixture:
        events = []
        harness.queue.subscribe(lambda event, task: events.append((event, task)))
        task_id = harness.add(fixture.url, tmp_path / "out", expected=fixture.sha256, connections=4)
        original = harness.state(task_id)["raw_options"][NAMESPACE]
        task = finish(harness, qapp, task_id)
        assert task["status"] == "completed", task.get("error_message")
        transfer = task["raw_options"][NAMESPACE]
        assert (transfer["gid"], transfer["target"], transfer["part"]) == (original["gid"], original["target"], original["part"])
        assert hashlib.sha256(Path(task["final_filepath"]).read_bytes()).hexdigest() == fixture.sha256
        assert harness.engine.owner.process.poll() is None and harness.engine.owner._rpc_errors == 0
        assert not any(t["status"] == "failed" for _, t in events if t["id"] == task_id)
        if scenario == "app":
            assert transfer["recovery_count"] == 1 and transfer["attempt"] == 2
        else:
            assert transfer["recovery_count"] == 0
        records = [r for r in fixture.records if not r["probe"]]
        if scenario in {"once", "multiple", "app"}:
            faults = [r for r in records if r["reset"] and r["bytes"] >= 2*1024*1024]
            assert faults
            for fault in faults:
                assert any(r["number"] > fault["number"] and r["start"] >= fault["start"]+1024*1024
                           and r["start"] <= fault["start"]+fault["bytes"] for r in records)
            assert not any(r["range"] and r["start"] == 0 for r in records)
            # aria2 fetches headers without Range on each GID registration,
            # discards that response, then requests only missing pieces.
            bootstrap = [r for r in records if not r["range"]]
            assert len(bootstrap) == transfer["attempt"]
            assert all(r["bytes"] < len(fixture.content)//4 for r in bootstrap[1:])
        (tmp_path / (scenario+"-requests.json")).write_text(json.dumps(fixture.records, indent=2))


def test_exhaustion_preserves_control_and_other_task(harness, qapp, tmp_path):
    with RecoveryFixture("forever") as fixture:
        task_id = harness.add(fixture.url, tmp_path / "out", name="bad.bin", expected=fixture.sha256)
        good = harness.add(fixture.url.replace("/file.bin", "/good.bin"), tmp_path / "out", name="good.bin", expected=fixture.sha256)
        until(qapp, lambda: harness.state(task_id)["downloaded_bytes"] > 0)
        pid = harness.engine.owner.process.pid
        task = finish(harness, qapp, task_id)
        transfer = task["raw_options"][NAMESPACE]
        assert task["status"] == "failed" and "自动续传失败" in task["error_message"]
        assert transfer["recovery_count"] == 2
        part = Path(transfer["part"])
        control = inspect_control(part, len(fixture.content))
        assert control["completed_piece_bytes"] >= 2*1024*1024
        assert task["downloaded_bytes"] < len(fixture.content) and not Path(transfer["target"]).exists()
        assert finish(harness, qapp, good)["status"] == "completed"
        assert harness.engine.owner.process.pid == pid and harness.engine.owner.process.poll() is None
        before = [r for r in fixture.records if not r["probe"] and not r["good"]]
        assert not any(r["range"] and r["start"] == 0 for r in before)
        assert len([r for r in before if not r["range"]]) == 3
        assert len(before) < 150
        (tmp_path / "exhausted-requests.json").write_text(json.dumps(fixture.records, indent=2))
        with fixture.lock:
            fixture.scenario = "good"
        harness.queue.retry(task_id)
        resumed = finish(harness, qapp, task_id)
        assert resumed["status"] == "completed" and resumed["raw_options"][NAMESPACE]["gid"] == transfer["gid"]
        assert hashlib.sha256(Path(resumed["final_filepath"]).read_bytes()).hexdigest() == fixture.sha256
        assert not any(r["range"] and r["start"] == 0 for r in fixture.records if not r["probe"] and not r["good"])


@pytest.mark.parametrize("trusted_hash", [False, True])
@pytest.mark.parametrize("scenario", ["unvalidated", "weak"])
def test_native_retry_requires_resource_identity(harness, qapp, tmp_path, trusted_hash, scenario):
    with RecoveryFixture(scenario) as fixture:
        task_id = harness.add(fixture.url, tmp_path / "out", expected=fixture.sha256 if trusted_hash else "", connections=1)
        task = finish(harness, qapp, task_id)
        transfer = task["raw_options"][NAMESPACE]
        if trusted_hash:
            assert task["status"] == "completed"
            assert hashlib.sha256(Path(task["final_filepath"]).read_bytes()).hexdigest() == fixture.sha256
        else:
            assert task["status"] == "failed" and task["error_code"] == "resume"
            assert transfer["recovery_count"] == 0 and not Path(transfer["target"]).exists()
            assert Path(transfer["part"]).is_file() and Path(transfer["part"]+".aria2").is_file()
            fault = next(r for r in fixture.records if r["reset"])
            assert not any(r["started"] > fault["finished"] for r in fixture.records)


@pytest.mark.parametrize("scenario", ["etag", "size", "403", "404"])
def test_terminal_failure_never_recovers(harness, qapp, tmp_path, scenario):
    with RecoveryFixture(scenario) as fixture:
        task_id = harness.add(fixture.url, tmp_path / "out", expected=fixture.sha256)
        task = finish(harness, qapp, task_id)
        assert task["status"] == "failed"
        transfer = task["raw_options"][NAMESPACE]
        assert transfer["recovery_count"] == 0 and not Path(transfer["target"]).exists()
        assert harness.engine.owner.process.poll() is None
        if scenario in {"403", "404"}:
            assert len(fixture.records) == 1
        else:
            assert task["error_code"] == "resume"
            assert Path(transfer["part"]).is_file() and Path(transfer["part"]+".aria2").is_file()


def test_sparse_part_is_not_progress_and_stale_recovery_event_ignored(harness, qapp, tmp_path):
    task_id = harness.add("http://127.0.0.1:1/file", tmp_path / "out", start=False)
    task = harness.state(task_id)
    transfer = task["raw_options"][NAMESPACE]
    part = Path(transfer["part"])
    part.parent.mkdir(parents=True)
    with part.open("wb") as stream:
        stream.truncate(100*1024*1024)
    harness.queue.update_progress(task_id, downloaded_bytes=12345, total_bytes=200*1024*1024)
    model = TaskListModel(harness.queue.tasks)
    assert model.data(model.index(0), model.SizeTextRole).startswith("12.1 KiB")
    attempt = Attempt(task_id, 1, harness.engine.owner.session, transfer, 2)
    attempt.epoch = 1
    harness.engine.attempts[task_id] = attempt
    harness.engine._apply((attempt, 0), "error_pending", ("http", "stale"))
    harness.engine._apply((attempt, 0), "progress", {"downloaded_bytes": 0})
    assert not hasattr(attempt, "error") and harness.state(task_id)["downloaded_bytes"] == 12345
    harness.engine.attempts.clear()


def test_pause_during_app_recovery_keeps_partial_and_slot_until_stopped(harness, qapp, tmp_path):
    with RecoveryFixture("app") as fixture:
        task_id = harness.add(fixture.url, tmp_path / "out", expected=fixture.sha256)
        until(qapp, lambda: harness.state(task_id)["raw_options"][NAMESPACE].get("recovery_count") == 1, timeout=60)
        task = harness.state(task_id)
        assert task["status"] == "downloading" and task_id in harness.queue.running_ids
        model = TaskListModel(harness.queue.tasks)
        assert "1/2" in model.data(model.index(0), model.RecoveryTextRole)
        harness.queue.pause(task_id)
        until(qapp, lambda: not harness.engine.is_running(task_id))
        assert task_id not in harness.queue.running_ids and harness.state(task_id)["status"] == "paused"
        transfer = task["raw_options"][NAMESPACE]
        assert inspect_control(Path(transfer["part"]), len(fixture.content))["completed_piece_bytes"] > 0
        assert harness.engine.owner.process.poll() is None


@pytest.mark.parametrize("damage", ["truncated", "version", "length", "bitmap", "trailing", "part_short"])
def test_control_parser_rejects_invalid_resume_maps(tmp_path, damage):
    import struct
    part = tmp_path / "payload.part"
    part.write_bytes(b"x" * 1048576)
    data = bytearray(struct.pack(">HIIIQQI", 1, 0, 0, 1048576, 2*1048576, 0, 1) + b"\x80" + struct.pack(">I", 0))
    if damage == "truncated": data = data[:-1]
    elif damage == "version": data[1] = 2
    elif damage == "length": data[33] = 2
    elif damage == "bitmap": data[34] = 255
    elif damage == "trailing": data += b"x"
    elif damage == "part_short": part.write_bytes(b"short")
    Path(str(part)+".aria2").write_bytes(data)
    with pytest.raises(FileTransferError, match="控制文件无效"):
        inspect_control(part, 2*1048576)


@pytest.mark.parametrize("error,transient", [
    (http.client.IncompleteRead(b"", 5), True), (ConnectionResetError(), True),
    (ConnectionAbortedError(), True), (TimeoutError(), True), (ssl.SSLEOFError(), True),
    (ssl.SSLCertVerificationError(), False), (ssl.SSLError(), False), (OSError(), False),
    (socket.gaierror(socket.EAI_AGAIN, "private"), True),
])
def test_io_classification_is_explicit_and_private(error, transient):
    result = io_failure(error)
    assert result.transient is transient and "private" not in str(result)


@pytest.mark.parametrize("value,expected", [("1", 1), ("0", 0), ("600", None), ("nonsense", None), ("-1", None)])
def test_retry_after_is_bounded(value, expected):
    assert retry_after_seconds(value) == expected


def test_initial_probe_budget_does_not_report_missing_control(harness, qapp, tmp_path, monkeypatch):
    from mediadock.services import aria2_engine
    calls = []
    def unavailable(*args):
        calls.append(True)
        raise FileTransferError("http", "transient", transient=True, code="read_timeout")
    monkeypatch.setattr(aria2_engine, "probe_source", unavailable)
    task_id = harness.add("http://127.0.0.1:1/file", tmp_path / "out")
    task = finish(harness, qapp, task_id)
    assert task["status"] == "failed" and task["error_code"] == "http"
    assert "控制文件" not in task["error_message"]
    assert len(calls) == HTTP_RETRY_POLICY["max_tries"]
    assert task["raw_options"][NAMESPACE]["recovery_count"] == 0


@pytest.mark.parametrize("code,message,has_transient,expected", [
    (1, "Got EOF from the server.", True, True),
    (1, "Got EOF from the server.", False, False),
    (1, "No URI available.", True, True),
    (1, "No URI available.", False, False),
    (1, "Unknown error", True, False),
    (1, "Got EOF from the server. token=private", True, False),
    (9, "Got EOF from the server.", True, False),
    (22, "HTTP error", False, False),
])
def test_unknown_aria2_error_is_not_retried(code, message, has_transient, expected):
    failure = io_failure(ConnectionResetError()) if has_transient else None
    assert transient_result({"errorCode": str(code), "errorMessage": message}, failure) is expected
