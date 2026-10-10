"""Owned BT window, creation ACK and explicit queued consent contracts."""
from copy import deepcopy

import pytest
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtTest import QSignalSpy, QTest

from mediadock.app import dispose_qml_engine
from mediadock.core.recovery_intent import USER_START_HOLD
from mediadock.models.enums import Theme
from mediadock.services.workspace_coordinator import DownloadCoordinator
from mediadock.ui.task_model import _status_text
from test_aria2_ui import backend, qapp
from test_bt_submission_rc7 import ready, settle as finish_submission
from test_bt_tracker_selection_qml import click, settle
from test_rc9_recovery import bind_fake_engines, StoppingEngines
from test_workspace_ui import scene


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_add_window_has_own_scroll_fixed_footer_and_matching_success_ack(backend, qapp, tmp_path, theme, monkeypatch):
    backend._settings_model.general.theme = theme
    backend.setWorkspace("bt")
    engine, main, warnings = scene(backend)
    try:
        click(main, main.findChild(QObject, "btAddTask"), qapp)
        window = main.findChild(QObject, "btImportWindow")
        assert window.isVisible() and window.transientParent() is main
        assert window.minimumWidth() < window.maximumWidth()
        window.resize(680, 450); settle(qapp)
        ready(backend.btController)
        directory = main.findChild(QObject, "btDirectory")
        click(main, directory, qapp)
        qapp.clipboard().setText(str(tmp_path))
        QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClick(window, Qt.Key_V, Qt.ControlModifier); settle(qapp)
        files = main.findChild(QObject, "btPreviewFiles")
        files.setProperty("contentY", 9999); settle(qapp)
        for marker in ("btDirectory", "btBrowseDirectory", "btStart", "btEnqueue"):
            item = main.findChild(QObject, marker)
            point = item.mapToScene(QPointF(0, 0))
            assert item.window() is window and 0 <= point.y() <= window.height() - item.height()
            assert 0 <= point.x() <= window.width() - item.width()
        choices = deepcopy(backend.btController.files.choices)
        original_register = backend._queue.queue_for("bt")._register_task
        monkeypatch.setattr(backend._queue.queue_for("bt"), "_register_task", lambda _: (_ for _ in ()).throw(OSError("owned registration failure")))
        click(main, main.findChild(QObject, "btEnqueue"), qapp)
        finish_submission(qapp, backend.btController)
        assert window.isVisible() and backend.btController.files.choices == choices
        assert directory.property("text") == str(tmp_path) and not backend._queue.tasks
        backend.btController.taskCreated.emit("stale", "another-window-operation"); settle(qapp)
        assert window.isVisible()
        monkeypatch.setattr(backend._queue.queue_for("bt"), "_register_task", original_register)
        acknowledgments = QSignalSpy(backend.btController.taskCreated)
        click(main, main.findChild(QObject, "btEnqueue"), qapp)
        finish_submission(qapp, backend.btController); settle(qapp)
        task = backend._queue.queue_for("bt").tasks[0]
        assert not window.isVisible() and acknowledgments.count() == 1
        assert acknowledgments.at(0)[0] == task["id"]
        assert backend.btTaskModel.task(task["id"]) and backend._database.get_task(task["id"])
        assert task["raw_options"][USER_START_HOLD] and _status_text(task) == "尚未开始"
        assert not backend.btController.attempts
        saved = backend._settings_service.get("bt_add_window")
        assert saved["width"] == 680 and saved["height"] == 450
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_closing_add_window_invalidates_old_submission_and_returns_focus(backend, qapp, tmp_path, monkeypatch):
    from threading import Event
    import mediadock.services.bt_engine as module
    backend.setWorkspace("bt")
    engine, main, warnings = scene(backend)
    entered, release = Event(), Event()
    real_make = module.make_bt_task
    def delayed(*args):
        entered.set()
        assert release.wait(4)
        return real_make(*args)
    monkeypatch.setattr(module, "make_bt_task", delayed)
    try:
        click(main, main.findChild(QObject, "btAddTask"), qapp)
        window = main.findChild(QObject, "btImportWindow")
        ready(backend.btController)
        click(main, main.findChild(QObject, "btDirectory"), qapp)
        qapp.clipboard().setText(str(tmp_path))
        QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClick(window, Qt.Key_V, Qt.ControlModifier); settle(qapp)
        click(main, main.findChild(QObject, "btEnqueue"), qapp)
        assert entered.wait(2)
        QTest.keyClick(window, Qt.Key_Escape); settle(qapp)
        assert not window.isVisible()
        release.set(); finish_submission(qapp, backend.btController); settle(qapp)
        assert not backend._queue.tasks and not list(tmp_path.glob("MediaDock-BT-*"))
        assert not warnings, warnings
    finally:
        release.set()
        dispose_qml_engine(engine)


def test_only_queue_survives_automatic_pumps_reopen_and_scoped_explicit_start(backend, qapp, tmp_path):
    engines = bind_fake_engines(backend)
    backend._file_tool_status["available"] = True
    assert backend.addDownload("https://example.test/video", False, "", "", str(tmp_path), True, "direct", "")
    assert backend.addFileDownloads("https://example.test/http.bin", str(tmp_path), "http.bin", 4, False, False)
    ready(backend.btController)
    assert backend.btController.enqueue(str(tmp_path), False, 0, 0)
    finish_submission(qapp, backend.btController)
    tasks = backend._queue.tasks
    assert len(tasks) == 3 and all(t["raw_options"].get(USER_START_HOLD) for t in tasks)
    backend._queue.set_scheduling_blocked(True)
    backend._queue.set_scheduling_blocked(False)
    backend._queue.set_proxy_available(True)
    backend._queue.configure_policy(backend._queue.policy)
    backend._queue.pump()
    assert not engines.active
    restored_engines = StoppingEngines()
    reopened = DownloadCoordinator(backend._database, restored_engines, auto_resume=True)
    reopened.pump()
    assert not restored_engines.active
    assert all(t["status"] == "pending" and t["raw_options"].get(USER_START_HOLD) for t in reopened.tasks)
    reopened.start_all(kind="http")
    http = next(t for t in reopened.tasks if t["queue_kind"] == "http")
    assert restored_engines.active == {http["id"]}
    assert not reopened.get_task(http["id"])["raw_options"].get(USER_START_HOLD)
    for kind in ("bt", "video"):
        task = next(t for t in reopened.tasks if t["queue_kind"] == kind)
        reopened.start(task["id"])
        assert not reopened.get_task(task["id"])["raw_options"].get(USER_START_HOLD)
    assert len(restored_engines.active) == 3
    reopened.request_safe_stop(for_exit=True)


def test_admission_persistence_failure_keeps_only_queue_hold(backend, qapp, tmp_path, monkeypatch):
    engines = bind_fake_engines(backend)
    assert backend.addDownload("https://example.test/held", False, "", "", str(tmp_path), True, "direct", "")
    task = backend._queue.tasks[0]
    queue = backend._queue.queue_for("video")
    monkeypatch.setattr(queue, "_persist", lambda _: (_ for _ in ()).throw(OSError("owned disk failure")))
    with pytest.raises(OSError):
        queue.start(task["id"])
    assert queue.get_task(task["id"])["raw_options"][USER_START_HOLD]
    queue.pump()
    assert not engines.active


def test_bt_geometry_clamps_invalid_saved_monitor_coordinates(backend, qapp):
    backend._settings_service.set("bt_add_window", {"x": -99999, "y": 99999, "width": 99999, "height": 99999})
    geometry = backend.btWindowGeometry("add", "missing-test-monitor")
    b = geometry["bounds"]
    assert b["x"] <= geometry["x"] <= b["x"] + b["width"] - geometry["width"]
    assert b["y"] <= geometry["y"] <= b["y"] + b["height"] - geometry["height"]
    assert geometry["width"] <= b["width"] and geometry["height"] <= b["height"]


@pytest.mark.parametrize("action", ["resume", "retry"])
def test_explicit_resume_or_retry_releases_held_row_through_queue(backend, qapp, tmp_path, action):
    engines = bind_fake_engines(backend)
    assert backend.addDownload("https://example.test/held", False, "", "", str(tmp_path), True, "direct", "")
    task = backend._queue.tasks[0]
    if action == "resume":
        backend._queue.pause(task["id"])
    else:
        backend._queue.fail(task["id"], code="owned_test_error", message="owned synthetic error")
    assert backend._queue.get_task(task["id"])["raw_options"][USER_START_HOLD]
    getattr(backend._queue, action)(task["id"])
    assert engines.active == {task["id"]}
    assert not backend._queue.get_task(task["id"])["raw_options"].get(USER_START_HOLD)


def test_playlist_only_queue_is_persisted_and_does_not_pump(backend, qapp, tmp_path):
    from test_playlist_records_ui import payload
    engines = bind_fake_engines(backend)
    value = payload()
    backend._playlist_result = value
    backend._playlist_model.set_result(value)
    backend._playlist_model.selectAll()
    backend.enqueuePlaylistSelection(False, "", "", str(tmp_path), True, "direct", "")
    tasks = backend._queue.tasks
    assert tasks and all(t["raw_options"].get(USER_START_HOLD) for t in tasks)
    assert all(backend._database.get_task(t["id"])["raw_options"][USER_START_HOLD] for t in tasks)
    backend._queue.set_proxy_available(True)
    backend._queue.pump()
    assert not engines.active
