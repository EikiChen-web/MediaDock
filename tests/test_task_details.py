from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, QProcess, QTimer, Signal
from PySide6.QtWidgets import QApplication

from mediadock.core.command_builder import BEFORE_DOWNLOAD_TEMPLATE
from mediadock.core.format_metadata import measured_rows, number, selected_format_metadata
from mediadock.core.media_metadata import canonical_media_metadata, merge_nonempty_metadata
from mediadock.core.progress_parser import parse_info_line
from mediadock.services import task_details
from mediadock.services.task_details import TaskDetailsService


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait(app, predicate, seconds=2):
    end = time.monotonic() + seconds
    while not predicate() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)
    assert predicate()


class FakeProcess(QObject):
    readyReadStandardOutput = Signal()
    readyReadStandardError = Signal()
    finished = Signal(int, object)
    errorOccurred = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.calls = []
        self.running = False
        self.output = b""
        self.killed = 0

    def state(self):
        return QProcess.ProcessState.Running if self.running else QProcess.ProcessState.NotRunning

    def start(self, program, arguments):
        assert not self.running
        self.running = True
        self.calls.append((program, arguments))

    def readAllStandardOutput(self):
        result, self.output = self.output, b""
        return result

    def readAllStandardError(self):
        return b""

    def complete(self, payload=None, code=0):
        self.output = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
        self.readyReadStandardOutput.emit()
        self.running = False
        self.finished.emit(code, QProcess.ExitStatus.NormalExit)

    def kill(self):
        self.killed += 1
        if self.running:
            QTimer.singleShot(0, lambda: self.complete({}, -1))

    def waitForFinished(self, timeout):
        self.running = False
        return True


@pytest.fixture
def service(app):
    result = TaskDetailsService(process_factory=FakeProcess, timeout_ms=1000)
    yield result
    result.shutdown()
    app.processEvents()


@pytest.fixture
def task(tmp_path):
    path = tmp_path / "sample.mkv"
    path.write_bytes(b"synthetic media; fake probe only")
    return {"id": "task-A", "status": "completed", "quality": "original", "container": "mkv",
            "output_path": str(tmp_path), "final_filepath": str(path),
            "url": "https://www.youtube.com/watch?v=abcdefghijk&list=private-list",
            "raw_options": {"metadata": {"media_id": "abcdefghijk"}}}


def video(height=1080):
    return {"format": {"format_name": "matroska,webm", "size": "12345", "duration": "1.2"},
            "streams": [{"codec_type": "video", "codec_name": "av1", "height": height,
                         "width": height * 16 // 9, "avg_frame_rate": "30000/1001",
                         "pix_fmt": "yuv420p10le", "color_transfer": "bt709"}]}


def tool(tmp_path):
    # A fake QProcess receives this absolute project-resolved path; never executed.
    return str(tmp_path / "tools" / "ffprobe.exe")


@pytest.mark.parametrize("value,expected", [("30000/1001", 30000 / 1001), ("0/0", None),
    ("N/A", None), (None, None), ("NaN", None), ("inf", None), ({}, None), (True, None)])
def test_rationals(value, expected):
    assert number(value) == expected


@pytest.mark.parametrize("height", [1080, 2160])
def test_measured_white_list_hdr_and_cover(height):
    payload = video(height)
    payload["streams"].insert(0, {"codec_type": "video", "width": 9999, "height": 9999,
                                  "disposition": {"attached_pic": 1}})
    payload["format"]["tags"] = {"secret": "do-not-export"}
    rows = measured_rows(payload)
    text = str(rows)
    assert str(float(height)) in text
    assert "9999" not in text and "do-not-export" not in text
    assert {"label": "视频 1 · HDR", "value": "未知"} in rows
    payload["streams"][1]["color_transfer"] = "smpte2084"
    assert {"label": "视频 1 · HDR", "value": "PQ"} in measured_rows(payload)
    payload["streams"][1]["color_transfer"] = []
    assert measured_rows(payload)


def test_audio_missing_fields():
    rows = measured_rows({"streams": [{"codec_type": "audio", "codec_name": "aac",
                                         "channels": 2, "sample_rate": "48000"}]})
    assert {"label": "媒体类型", "value": "仅音频"} in rows
    assert measured_rows({"streams": None}) == []


def test_machine_projection_survives_existing_parser_and_merge():
    data = {"id": "abcdefghijk", "format_id": "137+140", "height": 1080,
            "requested_formats": [{"format_id": "137", "vcodec": "avc1", "fps": 30,
                                    "url": "https://signed/secret", "http_headers": {"Cookie": "secret"}},
                                   {"format_id": "140", "acodec": "mp4a.40.2"}],
            "formats": [{"url": "https://catalog/secret"}]}
    event = parse_info_line("MEDIADOCK_BEFORE:" + json.dumps(data))
    canonical = canonical_media_metadata(event.to_dict())
    selected = canonical["selected_formats"]
    assert selected["height"] == 1080
    assert selected["components"][1]["format_id"] == "140"
    assert "url" not in json.dumps(selected) and "secret" not in json.dumps(selected)
    merged = merge_nonempty_metadata(canonical, canonical_media_metadata({"event": "after_move", "format_id": "137+140", "fps": 30}))
    assert merged["selected_formats"]["height"] == 1080
    assert merged["selected_formats"]["fps"] == 30
    assert canonical_media_metadata(merged)["selected_formats"] == merged["selected_formats"]
    assert selected_format_metadata({"height": 1080, "formats": data["formats"]}) == {}
    assert "%(height|null)j" in BEFORE_DOWNLOAD_TEMPLATE
    assert "%(requested_formats)j" not in BEFORE_DOWNLOAD_TEMPLATE
    assert "%(formats)j" not in BEFORE_DOWNLOAD_TEMPLATE
    assert "selected_formats" not in canonical_media_metadata(data)  # preliminary analysis


def test_selected_metadata_persists_through_coordinator_queue_database(tmp_path, app):
    from mediadock.models.settings import AppSettings
    from mediadock.services.database import Database
    from mediadock.services.download_coordinator import DownloadCoordinator
    from mediadock.services.task_queue import TaskQueue
    database = Database(tmp_path / "details.db")
    try:
        queue = TaskQueue(database)
        coordinator = DownloadCoordinator(lambda: AppSettings())
        coordinator.set_queue(queue)
        task = queue.enqueue({"id": "format-task", "url": "https://www.youtube.com/watch?v=abcdefghijk"})
        event = parse_info_line('MEDIADOCK_BEFORE:{"id":"abcdefghijk","format_id":"137+140","fps":30,"requested_formats":[{"format_id":"137","vcodec":"avc1","fps":30,"resolution":"1920x1080","url":"https://signed.example/video?token=secret","http_headers":{"Cookie":"private-cookie"}},{"format_id":"140","acodec":"mp4a.40.2","protocol":"https","filesize_approx":1234}]}')
        # This is the exact InfoEvent.to_dict payload emitted by Downloader.
        coordinator._info(task["id"], event.to_dict())
        after = parse_info_line('MEDIADOCK_AFTER:{"id":"abcdefghijk","format_id":"137+140","requested_formats":[{"format_id":"137","fps":null},{"format_id":"140","filesize":1200}]}')
        coordinator._info(task["id"], after.to_dict())
        saved = database.get_task(task["id"])
        summary = saved["raw_options"]["metadata"]["selected_formats"]
        assert summary["fps"] == 30
        assert summary["components"][0] == {"format_id": "137", "vcodec": "avc1", "fps": 30,
                                               "resolution": "1920x1080"}
        assert summary["components"][1] == {"format_id": "140", "acodec": "mp4a.40.2",
                                               "protocol": "https", "filesize_approx": 1234,
                                               "filesize": 1200}
        encoded = json.dumps(saved["raw_options"])
        assert "signed.example" not in encoded and "private-cookie" not in encoded
        assert "secret" not in encoded and "http_headers" not in encoded
        assert json.loads(saved["raw_options_json"])["metadata"]["selected_formats"] == summary
    finally:
        database.close()


def test_no_relative_tool_fallback(service, task, app):
    service.open(task, "ffprobe")
    wait(app, lambda: "ToolResolver" in service.snapshot["probe_status"])
    assert not service._process.calls


def test_live_target_change_invalidates_probe(service, task, tmp_path, app):
    service.open(task, tool(tmp_path))
    wait(app, lambda: service._process.running)
    task["final_filepath"] = str(tmp_path / "other.mkv")
    service.update_task(task)
    wait(app, lambda: not service._process.running)
    assert not service.snapshot["measured"]
    assert len(service._process.calls) == 1
    assert "重新打开" in service.snapshot["probe_status"]


def test_stat_timeout_ignores_late_delivery(service, task, tmp_path, app, monkeypatch):
    release = threading.Event()
    original = task_details._file_signature
    def slow(path):
        release.wait(1)
        return original(path)
    monkeypatch.setattr(task_details, "_file_signature", slow)
    service._stat_timer.setInterval(15)
    service.open(task, tool(tmp_path))
    wait(app, lambda: "超时" in service.snapshot["probe_status"])
    release.set()
    wait(app, lambda: service._jobs.empty())
    app.processEvents()
    assert not service._process.calls


def test_sources_and_live_update_no_reprobe(service, task, tmp_path, app):
    task["raw_options"]["metadata"]["selected_formats"] = {"format_id": "137", "height": 1080}
    service.open(task, tool(tmp_path))
    wait(app, lambda: len(service._process.calls) == 1)
    service._process.complete(video(2160))
    wait(app, lambda: bool(service.snapshot["measured"]))
    assert {"label": "画质", "value": "original"} in service.snapshot["requested"]
    assert {"label": "高", "value": "1080.0"} in service.snapshot["selected"]
    assert {"label": "视频 1 · 高", "value": "2160.0"} in service.snapshot["measured"]
    task["title"] = "Live title"
    service.update_task(task)
    assert len(service._process.calls) == 1
    assert "Live title" in str(service.snapshot)
    service.update_task({"id": "other"})
    assert service.snapshot["task_id"] == "task-A"
    program, args = service._process.calls[0]
    assert program == tool(tmp_path)
    assert args[args.index("-protocol_whitelist") + 1] == "file"
    assert "-show_frames" not in args and "-show_packets" not in args


@pytest.mark.parametrize("status", ["pending", "downloading", "skipped", "failed", "cancelled"])
def test_noncompleted_old_task_no_probe(service, status):
    service.open({"id": status, "status": status}, "ffprobe")
    assert not service._process.calls
    assert "未记录" in str(service.snapshot["requested"])
    assert "未获取" in str(service.snapshot["selected"])


@pytest.mark.parametrize("path", ["https://host/file", "\\\\server\\media\\file", "relative.mkv"])
def test_remote_path_never_stat_or_probe(service, task, path, monkeypatch):
    def unexpected(path):
        pytest.fail("stat called for a forbidden path")
    monkeypatch.setattr(task_details, "_file_signature", unexpected)
    task["final_filepath"] = path
    service.open(task, "ffprobe")
    assert "无法检查" in service.snapshot["probe_status"]
    assert not service._process.calls


def test_missing_and_permission_error(service, task, tmp_path, app, monkeypatch):
    task["final_filepath"] = str(tmp_path / "missing.mkv")
    service.open(task, tool(tmp_path))
    wait(app, lambda: service.snapshot["probe_status"] == "文件缺失")
    monkeypatch.setattr(task_details, "_file_signature", lambda path: {"state": "无法检查"})
    service.open(task, tool(tmp_path))
    wait(app, lambda: service.snapshot["probe_status"] == "无法检查")
    assert not service._process.calls


def test_stat_is_background_and_delivery_is_owner_thread(service, task, tmp_path, app, monkeypatch):
    thread_ids = []
    updates = []
    original = task_details._file_signature
    def checked(path):
        thread_ids.append(threading.get_ident())
        return original(path)
    monkeypatch.setattr(task_details, "_file_signature", checked)
    service.updated.connect(lambda: updates.append(threading.get_ident()))
    service.open(task, tool(tmp_path))
    wait(app, lambda: bool(service._process.calls))
    assert all(value != threading.get_ident() for value in thread_ids)
    assert set(updates) == {threading.get_ident()}


def test_cancel_switch_and_reusable_close(service, task, tmp_path, app):
    service.open(task, tool(tmp_path))
    wait(app, lambda: len(service._process.calls) == 1)
    task_b = {**task, "id": "task-B", "title": "B"}
    service.open(task_b, tool(tmp_path))
    wait(app, lambda: len(service._process.calls) == 2)
    assert not service.snapshot["measured"]
    assert service.snapshot["task_id"] == "task-B"
    service._process.complete(video())
    wait(app, lambda: bool(service.snapshot["measured"]))
    service.close()
    assert service.snapshot == {}
    service.open(task, tool(tmp_path))
    wait(app, lambda: bool(service.snapshot["measured"]))
    assert service.snapshot["task_id"] == "task-A"


def test_cache_reopen_and_file_change(service, task, tmp_path, app):
    service.open(task, tool(tmp_path))
    wait(app, lambda: bool(service._process.calls))
    service._process.complete(video())
    wait(app, lambda: bool(service.snapshot["measured"]))
    service.open(task, tool(tmp_path))
    wait(app, lambda: "缓存" in service.snapshot["probe_status"])
    assert len(service._process.calls) == 1
    Path(task["final_filepath"]).write_bytes(b"changed size")
    service.open(task, tool(tmp_path))
    wait(app, lambda: len(service._process.calls) == 2)
    Path(task["final_filepath"]).write_bytes(b"changed during the probe")
    service._process.complete(video())
    wait(app, lambda: "文件已变化" in service.snapshot["probe_status"])
    assert not service.snapshot["measured"]


@pytest.mark.parametrize("payload,code,expected", [(b"invalid", 0, "未返回有效"),
    ({}, 0, "未返回有效"), (video(), 1, "读取失败"), ([], 0, "未返回有效")])
def test_probe_failures(service, task, tmp_path, app, payload, code, expected):
    service.open(task, tool(tmp_path))
    wait(app, lambda: bool(service._process.calls))
    service._process.complete(payload, code)
    assert expected in service.snapshot["probe_status"]
    assert task["status"] == "completed"


def test_timeout_and_failed_start(service, task, tmp_path, app):
    service._timer.setInterval(15)
    service.open(task, tool(tmp_path))
    wait(app, lambda: "超时" in service.snapshot["probe_status"])
    assert service._process.killed
    service.open(task, tool(tmp_path))
    wait(app, lambda: service._process.running)
    service._process.running = False
    service._process.errorOccurred.emit(QProcess.ProcessError.FailedToStart)
    assert "启动失败" in service.snapshot["probe_status"]


def test_real_qprocess_missing_resolved_tool_does_not_fallback(task, tmp_path, app):
    service = TaskDetailsService(timeout_ms=1000)
    try:
        service.open(task, str(tmp_path / "missing-project-ffprobe.exe"))
        wait(app, lambda: "启动失败" in service.snapshot["probe_status"])
        assert service.snapshot["measured"] == []
        assert task["status"] == "completed"
    finally:
        service.shutdown()


def test_permission_and_network_check_semantics(tmp_path, monkeypatch):
    path = str(tmp_path / "private.mkv")
    def denied(value):
        raise PermissionError("denied")
    monkeypatch.setattr(task_details.os, "stat", denied)
    assert task_details._file_signature(path)["state"] == "无法检查"
    assert "无法检查" in task_details._file_signature(r"\\server\offline\file.mkv")["state"]


def test_stat_switch_a_to_b_drops_a(service, task, tmp_path, app, monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    original = task_details._file_signature
    original_path = task["final_filepath"]
    def slow(path):
        if path == original_path:
            entered.set()
            release.wait(1)
        return original(path)
    monkeypatch.setattr(task_details, "_file_signature", slow)
    service.open(task, tool(tmp_path))
    wait(app, entered.is_set)
    task_b = {**task, "id": "task-B", "final_filepath": str(tmp_path / "B-missing.mkv")}
    service.open(task_b, tool(tmp_path))
    release.set()
    wait(app, lambda: service.snapshot["probe_status"] == "文件缺失")
    assert service.snapshot["task_id"] == "task-B"
    assert not service._process.calls


def test_late_stat_and_close_discard(service, task, tmp_path, app, monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    original = task_details._file_signature
    def slow(path):
        entered.set()
        release.wait(1)
        return original(path)
    monkeypatch.setattr(task_details, "_file_signature", slow)
    service.open(task, tool(tmp_path))
    wait(app, entered.is_set)
    service.close()
    release.set()
    wait(app, lambda: service._jobs.empty())
    app.processEvents()
    assert service.snapshot == {} and not service._process.calls


def test_diagnostic_redaction_and_public_url(service, task):
    task["status"] = "failed"
    task["title"] = '<img src="https://host/private?auth=sensitive">'
    task["error_message"] = "Authorization: Bearer hidden1\nCookie: hidden2\npassword=hidden3\n" + r"C:\Users\Secret Name\file.mkv"
    task["proxy_mode"] = "proxy"
    task["cookie_mode"] = "firefox"
    task["raw_options"]["nested"] = {"metadata": {"token": "hidden4"}}
    task["raw_options"]["proxy_url"] = "https://user:hidden5@proxy"
    task["raw_options"]["metadata"]["selected_formats"] = {"format_id": "137", "url": "hidden6"}
    service.open(task, "")
    text = service.diagnostic_markdown()
    for value in ("hidden1", "hidden2", "hidden3", "hidden4", "hidden5", "hidden6", "Secret Name", "private-list", "<img"):
        assert value not in text
    assert "Firefox" in text and "代理模式：启用" in text
    assert "watch?v=" not in text
    task["raw_options"]["metadata"]["availability"] = "public"
    service.update_task(task)
    text = service.diagnostic_markdown()
    assert "https://www.youtube.com/watch?v=abcdefghijk" in text
    assert "list=" not in text
    task["raw_options"]["metadata"]["is_private"] = True
    service.update_task(task)
    assert "watch?v=" not in service.diagnostic_markdown()
