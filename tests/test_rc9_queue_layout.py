"""Source QML layout and preference contracts; physical packaged QA is separate."""
from copy import deepcopy
import math

import pytest
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtTest import QSignalSpy, QTest

from mediadock.app import dispose_qml_engine
from mediadock.core.file_transfer import make_file_task
from mediadock.models.enums import Theme
from mediadock.services.settings_service import SettingsService
from test_aria2_ui import backend, qapp
from test_btux_rc2_settings import new_task
from test_bt_tracker_selection_qml import click, settle
from test_workspace_ui import scene


def visual_items(item):
    yield item
    for child in item.childItems():
        yield from visual_items(child)


def fill_queues(backend, tmp_path):
    # This is a geometry fixture, not transfer authorization. Hold all queues
    # through the existing lifecycle gate while startup services report state.
    backend._lifecycle_gate = True
    backend._diagnostics_ok = True
    backend._queue.set_scheduling_blocked(True)
    for index in range(16):
        title = f"{index:02d} 很长的中文 日本語ファイル名 English filename"
        video = backend._queue.enqueue({"id": f"video-{index}", "url": f"https://example.test/{index}", "title": title, "proxy_mode": "direct"})
        http = backend._queue.enqueue(make_file_task(f"https://example.test/{index}.bin", str(tmp_path / "files"), f"{index}.bin"))
        tasks = [video, http]
        if index < 12:
            directory = tmp_path / str(index)
            directory.mkdir()
            tasks.append(new_task(backend, directory, format(index + 1, "x")))
        for task in tasks:
            backend._queue.update_metadata(task["id"], title=title)


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
@pytest.mark.parametrize("physical", [(1366, 768), (1920, 1080)])
@pytest.mark.parametrize("scale", [1, 1.25, 1.5])
def test_queue_fills_remaining_area_without_scrolling_import_form(backend, qapp, tmp_path, theme, physical, scale, record_property):
    backend._settings_model.general.theme = theme
    fill_queues(backend, tmp_path)
    engine, window, warnings = scene(backend)
    record_property("source_synthetic_area", {"physical": physical, "scale": scale})
    try:
        window.resize(*(math.floor(value / scale) for value in physical)); settle(qapp)
        assert window.findChild(QObject, "workspaceScroll") is None
        assert window.findChild(QObject, "concurrencySummary") is None
        for kind in ("video", "http", "bt"):
            backend.setWorkspace(kind); settle(qapp)
            entry = window.findChild(QObject, kind + "InputArea")
            viewport = window.findChild(QObject, kind + "TaskList")
            assert entry.height() <= 60 and viewport.height() > 180
            top = viewport.mapToScene(QPointF(0, 0)).y()
            assert top >= entry.mapToScene(QPointF(0, 0)).y() + entry.height()
            assert top + viewport.height() <= window.height()
            counts = {}
            for mode in ("cards", "list"):
                assert backend.setTaskView(kind, mode); settle(qapp)
                assert viewport.property("viewMode") == mode and viewport.property("reuseItems")
                content = viewport.property("contentItem")
                visible = [item for item in visual_items(content) if item.objectName() == "taskDelegate"
                           and item.y() >= viewport.property("contentY")
                           and item.y() + item.height() <= viewport.property("contentY") + viewport.height()]
                counts[mode] = len(visible)
                assert len(visible) >= (2 if mode == "cards" else 3)
                for row in visible:
                    progress = row.findChild(QObject, "taskProgress")
                    assert 10 <= progress.height() <= 14
                    for marker in ("taskPrimaryAction", "taskFilesButton", "taskMoreButton"):
                        button = row.findChild(QObject, marker)
                        if not button.property('visible'):
                            continue
                        point = button.mapToItem(row, QPointF(0, 0))
                        assert point.x() >= 0 and point.x() + button.width() <= row.width()
                        assert point.y() >= 0 and point.y() + button.height() <= row.height()
                viewport.setProperty("contentY", max(0, viewport.property("contentHeight") - viewport.height())); settle(qapp)
                assert viewport.property("contentY") > 0
                assert entry.mapToScene(QPointF(0, 0)).y() < top
                viewport.setProperty("contentY", 0); settle(qapp)
            if physical == (1366, 768) and scale == 1:
                record_property(kind + "_layout", {"window_height": window.height(), "input_height": entry.height(), "viewport_height": viewport.height(), "visible": counts})
                assert counts["cards"] >= 4, (kind, window.height(), entry.height(), viewport.height(), counts)
                if kind != "bt":
                    assert counts["list"] >= 8, (kind, viewport.height(), counts)
        assert not warnings, warnings
        assert not backend._queue.running_ids
    finally:
        dispose_qml_engine(engine)


def test_view_preferences_persist_without_model_reset_and_failed_save_rolls_back(backend, qapp, tmp_path, monkeypatch):
    fill_queues(backend, tmp_path)
    spies = {kind: QSignalSpy(model.modelReset) for kind, model in backend._workspace_models.items()}
    before = deepcopy(backend.taskViews)
    assert not backend.setTaskView("unknown", "list")
    assert not backend.setTaskView("bt", "huge")
    assert backend.setTaskView("http", "list")
    saved = SettingsService(backend._settings_service.path).get("task_views")
    assert saved == {**before, "http": "list"}
    assert all(spy.count() == 0 for spy in spies.values())
    original = backend._settings_service.path.read_bytes()
    monkeypatch.setattr(backend._settings_service, "save", lambda: (_ for _ in ()).throw(OSError("test-only disk failure")))
    assert not backend.setTaskView("bt", "list")
    assert backend.taskViews == saved and backend._settings_service.path.read_bytes() == original
    assert all(spy.count() == 0 for spy in spies.values())


def test_compact_http_options_failure_preserves_input_and_batch_is_retained(backend, qapp, monkeypatch):
    backend._file_tool_status["available"] = True
    backend.setWorkspace("http")
    calls = []
    monkeypatch.setattr(backend, "addFileDownloads", lambda *args: calls.append(args) or False)
    engine, window, warnings = scene(backend)
    try:
        window.resize(910, 512); settle(qapp)
        urls = window.findChild(QObject, "fileDownloadUrls")
        urls.setProperty("text", "https://example.test/long%20name.bin")
        assert window.findChild(QObject, "fileDownloadName").property("text") == "long name.bin"
        click(window, window.findChild(QObject, "fileOptions"), qapp)
        options = window.findChild(QObject, "fileOptionsDialog")
        window.findChild(QObject, "fileDownloadName").setProperty("text", "chosen.bin")
        click(window, window.findChild(QObject, "fileEnqueue"), qapp)
        assert options.property("visible") and calls[-1][2] == "chosen.bin"
        assert urls.property("text").endswith("long%20name.bin")
        options.close(); settle(qapp)
        click(window, window.findChild(QObject, "fileBatch"), qapp)
        batch = window.findChild(QObject, "fileBatchDialog")
        batch_urls = window.findChild(QObject, "fileBatchUrls")
        batch_urls.setProperty("text", "https://example.test/a.bin\nhttps://example.test/b.bin")
        assert batch.property("visible") and batch_urls.property("text").count("\n") == 1
        assert not warnings, warnings
        batch.close()
    finally:
        dispose_qml_engine(engine)


def test_video_options_scroll_and_footer_fit_small_window(backend, qapp):
    engine, window, warnings = scene(backend)
    try:
        window.resize(910, 512); settle(qapp)
        click(window, window.findChild(QObject, "videoOptions"), qapp)
        options = window.findChild(QObject, "videoOptionsDialog")
        assert options.property("visible")
        window.findChild(QObject, "mainQualityCombo").setProperty("currentIndex", 6); settle(qapp)
        scroll = window.findChild(QObject, "videoOptionsScroll")
        flick = scroll.property("contentItem")
        flick.setProperty("contentY", max(0, flick.property("contentHeight") - flick.height())); settle(qapp)
        enqueue = window.findChild(QObject, "videoEnqueue")
        point = enqueue.mapToScene(QPointF(0, 0))
        assert 0 <= point.x() and point.x() + enqueue.width() <= window.width()
        assert 0 <= point.y() and point.y() + enqueue.height() <= window.height()
        assert not warnings, warnings
        options.close()
    finally:
        dispose_qml_engine(engine)


@pytest.mark.parametrize("manual_name", [False, True])
def test_single_url_batch_replacement_uses_its_own_name(backend, qapp, monkeypatch, manual_name):
    backend._file_tool_status["available"] = True
    backend.setWorkspace("http")
    calls = []
    monkeypatch.setattr(backend, "addFileDownloads", lambda *args: calls.append(args) or False)
    engine, window, warnings = scene(backend)
    try:
        settle(qapp)
        urls = window.findChild(QObject, "fileDownloadUrls")
        urls.setProperty("text", "https://example.test/old.bin"); settle(qapp)
        if manual_name:
            click(window, window.findChild(QObject, "fileOptions"), qapp)
            field = window.findChild(QObject, "fileDownloadName")
            click(window, field, qapp)
            QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
            for character in "chosen.bin":
                QTest.keyClick(window, ord(character))
            settle(qapp)
            window.findChild(QObject, "fileOptionsDialog").close(); settle(qapp)
        click(window, window.findChild(QObject, "fileStart"), qapp)
        assert calls[-1][2] == ("chosen.bin" if manual_name else "old.bin")
        click(window, window.findChild(QObject, "fileBatch"), qapp)
        batch = window.findChild(QObject, "fileBatchDialog")
        batch_urls = window.findChild(QObject, "fileBatchUrls")
        batch_urls.setProperty("text", "https://example.test/new.bin"); settle(qapp)
        click(window, window.findChild(QObject, "fileBatchStart"), qapp)
        assert calls[-1][0] == "https://example.test/new.bin" and calls[-1][2] == "new.bin"
        assert batch.property("visible") and batch_urls.property("text").endswith("new.bin")
        assert urls.property("text").endswith("old.bin")
        batch_urls.setProperty("text", "https://example.test/new.bin\nhttps://example.test/next.bin")
        click(window, window.findChild(QObject, "fileBatchEnqueue"), qapp)
        assert calls[-1][2] == "" and calls[-1][-1] is False
        assert not warnings, warnings
        batch.close()
    finally:
        dispose_qml_engine(engine)


def test_view_selector_failure_rolls_back_and_keeps_binding(backend, qapp, tmp_path, monkeypatch):
    fill_queues(backend, tmp_path)
    engine, window, warnings = scene(backend)
    real_save = backend._settings_service.save
    try:
        settle(qapp)
        selector = window.findChild(QObject, "taskViewChoice")
        assert selector.property("currentIndex") == 0
        monkeypatch.setattr(backend._settings_service, "save", lambda: (_ for _ in ()).throw(OSError("test-only disk failure")))
        selector.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Down); settle(qapp)
        assert selector.property("currentIndex") == 0
        assert window.findChild(QObject, "videoTaskList").property("viewMode") == "cards"
        monkeypatch.setattr(backend._settings_service, "save", real_save)
        assert backend.setTaskView("video", "list"); settle(qapp)
        assert selector.property("currentIndex") == 1
        backend.setWorkspace("http"); settle(qapp)
        assert selector.property("currentIndex") == 0
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_route_badge_has_one_explicit_route_and_bt_keeps_its_profile(backend, qapp):
    assert backend.saveSettings({"defaultRoute": "direct"})
    backend._proxy_available = False
    engine, window, warnings = scene(backend)
    try:
        badge = window.findChild(QObject, "httpProxyStatus")
        for kind in ("video", "http"):
            backend.setWorkspace(kind); settle(qapp)
            assert badge.property("visible") and not badge.property("needsProxy")
            assert "Direct" in badge.property("text") and "代理不可用" not in badge.property("text")
        backend.setWorkspace("bt"); settle(qapp)
        assert not badge.property("visible")
        assert backend.btController.networkProfile["mode"] == "loopback"
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)
