"""RC8 notification pressure, stable rows, stale projections and stop evidence."""
from copy import deepcopy
from threading import Event, get_ident
import time

import pytest

from mediadock.services.aria2_process import Aria2Process
from mediadock.ui.bt_tracker_model import BtTrackerModel
from test_aria2_ui import backend, qapp
from test_aria2_http import until
from test_bt_core import metadata
from mediadock.core.bt_transfer import make_bt_task


def rows(count=167):
    return [{"id": f"{i:032x}", "label": f"Tracker {count-i:03}", "source": "original", "tier": i // 24,
             "state": "未知", "error_code": None, "next_allowed": None} for i in range(count)]


def test_tracker_runtime_changes_do_not_reset_or_move_167_rows(qapp):
    model = BtTrackerModel()
    resets, changes, moves = [], [], []
    model.modelReset.connect(lambda: resets.append(True))
    model.dataChanged.connect(lambda *args: changes.append(args))
    model.rowsMoved.connect(lambda *args: moves.append(args))
    values = rows()
    model.update(values)
    identity = values[37]["id"]
    for i in range(50):
        values[37]["state"] = f"重试 {i}"
        model.update(values)
    assert not resets and not moves and len(changes) == 50
    assert model.indexForId(identity) == 37 and model.rowCount() == 167
    model.setSorted(True)
    assert model.rowAt(model.indexForId(identity))["tier"] == 1
    model.update([row for row in values if row["id"] != identity])
    model.setSorted(False)
    assert model.indexForId(identity) == -1 and model.rowCount() == 166 and not resets


def large_task(backend, tmp_path, hash_char="a"):
    meta = metadata()
    meta.update(private=False, hashes={"v1": hash_char * 40},
                trackers=[{"url": f"http://127.0.0.1:8181/announce/{i}", "tier": i // 24} for i in range(167)])
    return backend._queue.enqueue(make_bt_task(meta, str(tmp_path), [4, 4], "loopback"))


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_tracker_virtual_rows_keep_mouse_selection_through_scroll_sort_and_reopen(backend, qapp, tmp_path, theme):
    from PySide6.QtCore import QObject, QUrl
    from PySide6.QtQml import QQmlApplicationEngine
    from mediadock.app import dispose_qml_engine
    from mediadock.models.enums import Theme
    from test_aria2_ui import ROOT
    from test_bt_tracker_selection_qml import click, settle

    backend._settings_model.general.theme = Theme(theme)
    task = large_task(backend, tmp_path)
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda values: warnings.extend(value.toString() for value in values))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        window = engine.rootObjects()[0]
        window.setWidth(1366)
        window.setHeight(768)
        backend.setWorkspace("bt")
        settle(qapp)
        dialog = window.findChild(QObject, "taskSettingsDialog")
        panel = window.findChild(QObject, "btTrackersPanel")
        view = window.findChild(QObject, "trackerList")
        for cycle in range(12):
            backend.openTaskSettings(task["id"])
            settle(qapp)
            window.findChild(QObject, "taskSettingsTabs").setProperty("currentIndex", 2)
            until(qapp, lambda: backend.taskTrackerModel.rowCount() == 167)
            settle(qapp)
            travel = max(0, view.property("contentHeight") - view.height())
            view.setProperty("contentY", travel * (cycle % 3) / 2)
            settle(qapp)
            candidates = [item for item in view.property("contentItem").childItems()
                          if item.objectName().startswith("trackerRow_") and item.isVisible()
                          and item.y() >= view.property("contentY")
                          and item.y() + item.height() <= view.property("contentY") + view.height()]
            assert candidates, "A real uncut virtual delegate is required"
            item = min(candidates, key=lambda row: row.y())
            identity = item.objectName().removeprefix("trackerRow_")
            click(window, item, qapp)
            assert panel.property("selectedTrackerId") == identity
            assert window.findChild(QObject, "trackerEdit").property("enabled")
            values = [backend.taskTrackerModel.rowAt(i) for i in range(167)]
            values[backend.taskTrackerModel.indexForId(identity)]["state"] = f"运行更新 {cycle}"
            backend.taskTrackerModel.update(values)
            panel.setProperty("sortByUrl", not panel.property("sortByUrl"))
            settle(qapp)
            assert panel.property("selectedTrackerId") == identity
            assert window.findChild(QObject, "trackerEdit").property("enabled")
            window.findChild(QObject, "taskSettingsTabs").setProperty("currentIndex", 0)
            settle(qapp)
            window.findChild(QObject, "taskSettingsTabs").setProperty("currentIndex", 2)
            settle(qapp)
            # Leaving the page deliberately closes editors and clears selection.
            assert panel.property("selectedTrackerId") == ""
            assert not window.findChild(QObject, "trackerEdit").property("enabled")
            dialog.close()
            settle(qapp)
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_tracker_projection_is_off_thread_and_hidden_progress_does_not_refresh(backend, qapp, tmp_path, monkeypatch):
    task = large_task(backend, tmp_path)
    owner, threads = get_ident(), []
    original = backend._bt_engine.project_trackers
    def project(*args):
        threads.append(get_ident())
        return original(*args)
    monkeypatch.setattr(backend._bt_engine, "project_trackers", project)
    # Backend uses the pure static implementation, rather than a Qt getter.
    monkeypatch.setattr(type(backend._bt_engine), "project_trackers", staticmethod(project))
    backend.openTaskSettings(task["id"])
    generation = backend.taskSettings["generation"]
    backend.setTaskTrackerVisible(task["id"], generation, True)
    until(qapp, lambda: backend.taskTrackerModel.rowCount() == 167)
    assert threads and all(identity != owner for identity in threads)
    backend.setTaskTrackerVisible(task["id"], generation, False)
    count = len(threads)
    for i in range(30):
        backend._queue.update_progress(task["id"], downloaded_bytes=i, speed=123)
    qapp.processEvents()
    assert len(threads) == count
    assert backend.taskTrackerModel.rowCount() == 167


def test_close_and_task_switch_discard_late_tracker_projection(backend, qapp, tmp_path, monkeypatch):
    first = large_task(backend, tmp_path)
    other = large_task(backend, tmp_path, "b")
    entered, release = Event(), Event()
    original = type(backend._bt_engine).project_trackers
    def delayed(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(type(backend._bt_engine), "project_trackers", staticmethod(delayed))
    backend.openTaskSettings(first["id"])
    generation = backend.taskSettings["generation"]
    backend.setTaskTrackerVisible(first["id"], generation, True)
    assert entered.wait(2)
    backend.closeTaskSettings(first["id"], generation)
    backend.openTaskSettings(other["id"])
    release.set()
    until(qapp, lambda: not backend._task_tracker_running)
    assert backend.taskSettings["task_id"] == other["id"]
    assert backend.taskTrackerModel.rowCount() == 0 and backend.taskTrackers == {}


@pytest.mark.parametrize("value,confirmed", [
    ({"gid": "1" * 16, "status": "paused"}, True),
    ({"gid": "1" * 16, "status": "complete"}, True),
    ({"gid": "2" * 16, "status": "paused"}, False),
    ({"gid": "1" * 16, "status": "unknown"}, False),
    ({"status": "paused"}, False),
    (None, False), ([], False), ("invalid", False),
])
def test_stop_confirmation_requires_same_gid_and_known_inactive_status(tmp_path, value, confirmed):
    from types import SimpleNamespace
    owner = Aria2Process("", tmp_path)
    owner.process = SimpleNamespace(poll=lambda: None)
    owner.status = lambda gid: deepcopy(value)
    assert owner.confirm_stopped("1" * 16) is confirmed


def test_slow_projection_accepts_same_revision_progress_once(backend, qapp, tmp_path, monkeypatch):
    task = large_task(backend, tmp_path)
    entered, release = Event(), Event()
    calls = []
    original = type(backend._bt_engine).project_trackers
    def delayed(*args):
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(type(backend._bt_engine), "project_trackers", staticmethod(delayed))
    backend.openTaskSettings(task["id"])
    backend.setTaskTrackerVisible(task["id"], backend.taskSettings["generation"], True)
    assert entered.wait(2)
    job = backend._task_tracker_job
    for i in range(60):
        bt = deepcopy(task["raw_options"]["bt"])
        bt["downloaded_bytes"] = i
        backend._queue.update_bt(task["id"], bt)
        qapp.processEvents()
    assert job == backend._task_tracker_job and len(calls) == 1
    release.set()
    until(qapp, lambda: backend.taskTrackerModel.rowCount() == 167)
    assert len(calls) == 1


@pytest.mark.parametrize("change", ["stop", "new_attempt"])
def test_same_revision_late_projection_cannot_restore_old_ack(backend, qapp, tmp_path, monkeypatch, change):
    from mediadock.services.bt_engine import BtAttempt
    task = large_task(backend, tmp_path)
    identity = task["id"]
    bt = deepcopy(task["raw_options"]["bt"])
    bt["trackers"]["applied_revision"] = bt["trackers"]["revision"]
    backend._queue.update_bt(identity, bt)
    attempt = BtAttempt(identity, 1, bt)
    backend._bt_engine.attempts[identity] = attempt
    entered, release = Event(), Event()
    original = type(backend._bt_engine).project_trackers
    def delayed(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(type(backend._bt_engine), "project_trackers", staticmethod(delayed))
    backend.openTaskSettings(identity)
    backend.setTaskTrackerVisible(identity, backend.taskSettings["generation"], True)
    try:
        assert entered.wait(2)
        if change == "stop":
            attempt.stop.set()
        else:
            backend._bt_engine.attempts[identity] = BtAttempt(identity, 2, bt)
        backend._task_tracker_timer.stop()  # Inspect the rejected result first.
        release.set()
        until(qapp, lambda: not backend._task_tracker_running)
        assert backend.taskTrackerModel.rowCount() == 0
        assert not backend.taskTrackers.get("can_announce", False)
        backend._refresh_task_trackers()
        until(qapp, lambda: backend.taskTrackerModel.rowCount() == 167)
        assert backend.taskTrackers["can_announce"] == (change != "stop")
    finally:
        release.set()
        backend._bt_engine.attempts.pop(identity, None)


def test_window_exit_does_not_wait_for_native_cleanup(backend, qapp, monkeypatch):
    release = Event()
    original = backend._file_engine.owner.close
    def slow_close():
        assert release.wait(5)
        original()
    monkeypatch.setattr(backend._file_engine.owner, "close", slow_close)
    ready = []
    backend.exitReady.connect(lambda: ready.append(True))
    began = time.monotonic()
    assert backend.requestExit() is False
    assert time.monotonic() - began < .1
    until(qapp, lambda: backend._exit_async_phase == "cleanup")
    assert backend.requestExit() is False and not backend._exit_prepared
    # A queued callback must still run while the owner close is unresolved.
    from PySide6.QtCore import QTimer
    ticks = []
    QTimer.singleShot(0, lambda: ticks.append(True))
    until(qapp, lambda: ticks)
    assert not ready and backend._queue.scheduling_blocked
    release.set()
    until(qapp, lambda: ready)
    assert backend.requestExit() is True and not backend._exit_draining


def test_window_exit_uncertain_gate_retains_reservation_and_responds(backend, qapp, monkeypatch):
    monkeypatch.setattr(type(backend._queue), "safe", property(lambda self: False))
    assert backend.requestExit() is False
    backend._exit_deadline = time.monotonic() - 1
    backend._poll_exit()
    assert not backend._exit_prepared and not backend._exit_draining
    assert backend._lifecycle_gate and "尚未确认" in backend.statusMessage
    assert not backend._file_engine.closed
    # Test teardown uses the regular positively-safe cleanup path.
    monkeypatch.undo()


@pytest.mark.parametrize("step", ["checkpoint", "native"])
def test_window_exit_retries_only_finished_failed_cleanup(backend, qapp, monkeypatch, step):
    target, method = (backend._database, "pause_active_tasks") if step == "checkpoint" else (backend._file_engine.owner, "close")
    original, calls = getattr(target, method), []
    def fail_once():
        calls.append(True)
        if len(calls) == 1:
            raise OSError("Injected temporary cleanup error")
        return original()
    monkeypatch.setattr(target, method, fail_once)
    assert backend.requestExit() is False
    until(qapp, lambda: backend._exit_async_phase == "cleanup" and not any(t.is_alive() for t in backend._exit_cleanup_threads))
    assert not backend._exit_prepared and len(calls) == 1
    backend._exit_deadline = time.monotonic() - 1
    backend._poll_exit()
    assert not backend._exit_draining
    assert backend.requestExit() is False
    until(qapp, lambda: backend._exit_prepared)
    assert len(calls) == 2 and not backend._exit_draining


def test_cleanup_gate_blocks_analysis_and_late_pending_callbacks(backend, qapp, monkeypatch):
    from mediadock.ui.backend import _AnalysisRequest, _PlaylistRequest
    release = Event()
    original = backend._file_engine.owner.close
    def delayed():
        assert release.wait(5)
        original()
    starts = []
    monkeypatch.setattr(backend._file_engine.owner, "close", delayed)
    monkeypatch.setattr(backend._analyzer, "analyze", lambda *a, **k: starts.append("single"))
    monkeypatch.setattr(backend._playlist_analyzer, "analyze", lambda *a, **k: starts.append("playlist"))
    request = _AnalysisRequest("https://example.test/owned", "", ("owned", ""), 1)
    playlist = _PlaylistRequest("https://www.youtube.com/playlist?list=owned", "owned", ("owned", ""), 1)
    backend._pending_analysis_request = backend._desired_analysis_request = request
    backend._playlist_pending_request = backend._playlist_desired_request = playlist
    backend._auto_analysis_timer.start()
    try:
        assert backend.requestExit() is False
        until(qapp, lambda: backend._exit_async_phase == "cleanup")
        assert not backend._auto_analysis_timer.isActive()
        assert backend._pending_analysis_request is None and backend._playlist_pending_request is None
        backend._launch_analysis(request)
        backend._launch_playlist_analysis(playlist)
        backend._pending_analysis_request = request
        backend._playlist_pending_request = playlist
        backend._launch_pending_analysis()
        backend._launch_pending_playlist_analysis()
        assert not starts and not backend._exit_prepared
        release.set()
        until(qapp, lambda: backend._exit_prepared)
        assert not starts
    finally:
        release.set()


def test_native_owners_allow_cleanup_retry_after_partial_failure(tmp_path):
    from types import SimpleNamespace
    from mediadock.services.bt_process import BtProcess
    calls = []
    def close_once():
        calls.append(True)
        if len(calls) == 1:
            raise OSError("Injected cleanup failure")
    owner = Aria2Process("", tmp_path)
    owner.lock_file = SimpleNamespace(close=close_once)
    with pytest.raises(OSError):
        owner.close()
    assert owner.closed
    owner.close()
    assert len(calls) == 2 and owner.lock_file is None
    calls.clear()
    bt = BtProcess([], tmp_path)
    bt.job = SimpleNamespace(close=close_once)
    with pytest.raises(OSError):
        bt.close()
    assert bt.closed
    bt.close()
    assert len(calls) == 2


def test_exit_retry_keeps_live_checkpoint_and_waits_for_it(backend, qapp, monkeypatch):
    entered, release = Event(), Event()
    calls = []
    original = backend._database.pause_active_tasks
    def blocked():
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return original()
    monkeypatch.setattr(backend._database, "pause_active_tasks", blocked)
    ready = []
    backend.exitReady.connect(lambda: ready.append(True))
    try:
        assert backend.requestExit() is False
        until(qapp, lambda: backend._exit_async_phase == "cleanup")
        assert entered.wait(2)
        first = backend._exit_checkpoint_thread
        backend._exit_deadline = time.monotonic() - 1
        backend._poll_exit()
        assert not backend._exit_draining and first.is_alive()
        assert backend.requestExit() is False
        backend._poll_exit()
        assert backend._exit_checkpoint_thread is first and first in backend._exit_cleanup_threads
        assert len(calls) == 1 and not ready
        release.set()
        until(qapp, lambda: ready)
        assert not first.is_alive() and len(calls) == 1
    finally:
        release.set()


@pytest.mark.parametrize("code,category,label", [
    ("rpc_stop_uncertain", "rpc_read_timeout", "停止确认中"),
    ("rpc_read_timeout", "rpc_read_timeout", "RPC 通信失败"),
    ("engine_process_exited", "engine", "引擎进程不可用"),
    ("http", "http", "HTTP 传输失败"),
])
def test_file_error_details_keep_transport_cause_separate_from_stop(qapp, tmp_path, code, category, label):
    from mediadock.core.file_transfer import make_file_task, NAMESPACE
    from mediadock.services.task_details import TaskDetailsService
    task = make_file_task("https://example.test/owned", str(tmp_path), "owned.bin")
    task.update(status="failed", error_code=code)
    task['raw_options'][NAMESPACE]['last_failure'] = {'category':category,'code':'http_403'}
    service = TaskDetailsService()
    try:
        service.open(task, "")
        text = service.diagnostic_markdown()
        values = {r['label']:r['value'] for r in service.snapshot['basic']}
        assert label in text and values['上次错误码'] == 'http_403' and values['错误码'] == code
        task['raw_options'][NAMESPACE]['last_failure']['code'] = 'https://secret.test/?token=PRIVATE'
        service.open(task, "")
        assert "PRIVATE" not in service.diagnostic_markdown() and "unknown" in service.diagnostic_markdown()
    finally:
        service.shutdown()
