"""Workspace separation, drafts, scoped controls and Settings scrolling."""
from copy import deepcopy
import math

import pytest
from PySide6.QtCore import QCoreApplication, QObject, QPoint, QPointF, QUrl, Qt
from PySide6.QtGui import QInputDevice, QPointingDevice, QWheelEvent
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest

from mediadock.app import dispose_qml_engine
from mediadock.core.file_transfer import make_file_task
from mediadock.models.enums import Theme
from test_aria2_ui import backend, qapp, ROOT
from test_btux_rc2_settings import new_task
from test_bt_tracker_selection_qml import settle, click


def scene(backend):
    engine = QQmlApplicationEngine(); warnings = []
    engine.warnings.connect(lambda values: warnings.extend(value.toString() for value in values))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    assert engine.rootObjects(), warnings
    return engine, engine.rootObjects()[0], warnings


def test_models_navigation_drafts_scoped_start_and_counters(backend, qapp, tmp_path, monkeypatch):
    video = backend._queue.enqueue({"id": "video", "url": "https://example.test/video", "proxy_mode": "direct"})
    http = backend._queue.enqueue(make_file_task("https://example.test/a.bin", str(tmp_path), "a.bin"))
    bt = new_task(backend, tmp_path)
    assert backend._coordinator._queue is backend._queue.queue_for("video")
    assert backend._file_engine.queue is backend._queue.queue_for("http")
    assert backend._bt_engine.queue is backend._queue.queue_for("bt")
    started = []
    monkeypatch.setattr(backend._engine_router, "start_task", lambda task: started.append(task["id"]) or True)
    monkeypatch.setattr(backend._engine_router, "is_running", lambda _identity: False)
    engine, window, warnings = scene(backend)
    try:
        urls = window.findChild(QObject, "fileDownloadUrls"); urls.setProperty("text", "https://example.test/draft?token=local")
        source = window.findChild(QObject, "btEntrySource"); source.setProperty("text", "magnet:?xt=urn:btih:" + "b" * 40)
        for kind, task, model in (("video", video, backend.videoTaskModel), ("http", http, backend.httpTaskModel), ("bt", bt, backend.btTaskModel)):
            backend.setWorkspace(kind); settle(qapp)
            assert model.rowCount() == 1 and model.task(task["id"])["queue_kind"] == kind
            assert window.findChild(QObject, kind + "TaskList").property("visible")
            assert window.findChild(QObject, "videoAnalysisButton").property("visible") == (kind == "video")
            assert not window.findChild(QObject, "videoAnalysisPanel").property("visible")
            backend.selectWorkspaceTask(kind, task["id"])
            backend.startAll()
            assert started[-1] == task["id"] and len(started) == len(backend._queue.running_ids)
        active = backend._queue.running_ids
        for kind in ("video", "http", "bt", "http"):
            click(window, window.findChild(QObject, kind + "WorkspaceEntry"), qapp)
            assert backend.workspace == kind
            assert backend._queue.running_ids == active
        assert urls.property("text").endswith("token=local")
        assert source.property("text").endswith("b" * 40)
        assert backend.workspaceSelection("bt") == bt["id"]
        assert all(backend.workspaceStats[kind]["active"] == 1 for kind in ("video", "http", "bt"))
        for task in (video, http, bt):
            backend._queue.complete(task["id"], schedule=False)
        backend.clearCompleted()
        assert not backend._queue.queue_for("http").tasks
        assert len(backend._queue.queue_for("video").tasks) == len(backend._queue.queue_for("bt").tasks) == 1
        assert backend._settings_service.get("workspace") == "http"
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
@pytest.mark.parametrize("physical", [(1366, 768), (1920, 1080)])
@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_settings_long_pages_scroll_bottom_and_footer(backend, qapp, theme, physical, scale):
    backend._settings_model.general.theme = theme
    engine, window, warnings = scene(backend)
    try:
        logical = [math.floor(value / scale) for value in physical]
        window.resize(*logical); settle(qapp)
        settings = window.findChild(QObject, "settingsDialog")
        for section, marker in (("general", "generalLastSetting"), ("bt", "btQueuePolicyLast"), ("video", "videoLastSetting"),
                                ("file", "settingsFileDefaultConnections"), ("network", "networkLastSetting")):
            backend.openSettings(section); settle(qapp)
            # Offscreen Qt has its own synthetic screen; exercise the requested
            # available area separately from the live-screen clamp test below.
            settings.setProperty("screenBounds", {"width": logical[0], "height": logical[1] - 32})
            settings.resize(min(1000, logical[0]), min(740, logical[1] - 32)); settle(qapp)
            scroll = window.findChild(QObject, section + "SettingsScroll")
            flick = scroll.property("contentItem")
            bottom = max(0, float(flick.property("contentHeight")) - float(flick.property("height")))
            flick.setProperty("contentY", bottom); settle(qapp)
            last = window.findChild(QObject, marker); footer = window.findChild(QObject, "settingsActionBar")
            point = last.mapToScene(QPointF(0, 0)); floor = footer.mapToScene(QPointF(0, 0)).y()
            assert point.y() >= scroll.mapToScene(QPointF(0, 0)).y() - 1
            assert point.y() + last.height() <= floor - 1
            assert footer.isVisible() and floor + footer.height() <= settings.height() + 1
            assert scroll.width() > 0 and scroll.height() > 120
            save = window.findChild(QObject, "settingsSave")
            save.forceActiveFocus(); QTest.keyClick(settings, Qt.Key_Tab); settle(qapp)
            assert settings.activeFocusItem() is not None
            settings.close(); settle(qapp)
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_settings_saved_geometry_clamped_to_live_available_screen(backend, qapp):
    backend.saveSettingsGeometry(-5000, -5000, 5000, 5000)
    value = backend.settingsGeometry(qapp.primaryScreen().name()); area = value["bounds"]
    assert value["x"] >= area["x"] and value["y"] >= area["y"]
    assert value["width"] <= area["width"] and value["height"] <= area["height"]
    assert value["x"] + value["width"] <= area["x"] + area["width"]
    assert value["y"] + value["height"] <= area["y"] + area["height"]


@pytest.mark.parametrize("kind", ["video", "http", "bt"])
def test_small_workspace_has_independent_task_viewport(backend, qapp, kind):
    engine, window, warnings = scene(backend)
    try:
        window.resize(910, 512); backend.setWorkspace(kind); settle(qapp)
        assert window.findChild(QObject, "workspaceScroll") is None
        area = window.findChild(QObject, "workspaceArea")
        entry = window.findChild(QObject, kind + "InputArea")
        task_list = window.findChild(QObject, kind + "TaskList")
        assert task_list.height() >= 140
        top = task_list.mapToScene(QPointF(0, 0)).y()
        viewport_top = area.mapToScene(QPointF(0, 0)).y()
        assert entry.height() <= 60
        assert top >= viewport_top + entry.height() and top + task_list.height() <= viewport_top + area.height() + 1
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_http_task_settings_bound_revision_stopped_writer_and_route(backend, tmp_path):
    task = backend._queue.enqueue(make_file_task("https://example.test/a.bin", str(tmp_path), "a.bin"))
    backend.openTaskSettings(task["id"]); before = backend.taskSettings
    original = deepcopy(task["raw_options"]["file_transfer"])
    options = {"connections": 8, "download_limit": 2048, "adopt_route": True, "route_revision": backend.httpRouteRevision}
    assert backend.saveHttpTaskSettings(task["id"], before["generation"], before["options_revision"], options)
    transfer = backend._queue.get_task(task["id"])["raw_options"]["file_transfer"]
    for key in ("target", "directory", "work_dir", "gid", "attempt", "validator"):
        assert transfer[key] == original[key]
    assert transfer["download_limit"] == 0 and transfer["connections"] == 8
    assert transfer["rate_policy"]["historical_requested"]["download_limit"] == 2048
    assert not backend.saveHttpTaskSettings(task["id"], before["generation"], before["options_revision"], options)
    backend.openTaskSettings(task["id"]); current = backend.taskSettings
    backend._queue.queue_for("http")._running.add(task["id"])
    assert not backend.saveHttpTaskSettings(task["id"], current["generation"], current["options_revision"], options)
    backend._queue.process_stopped(task["id"], schedule=False)
    assert not backend.saveHttpTaskSettings(task["id"], current["generation"], current["options_revision"], {**options, "route_revision": "stale"})


def test_http_task_settings_real_pointer_saves_qml_numbers(backend, qapp, tmp_path):
    task = backend._queue.enqueue(make_file_task("http://127.0.0.1:8181/a.bin", str(tmp_path), "a.bin"))
    engine, window, warnings = scene(backend)
    try:
        backend.openTaskSettings(task["id"]); settle(qapp)
        window.findChild(QObject, "httpTaskConnections").setProperty("currentIndex", 2)
        assert window.findChild(QObject, "httpTaskDownloadLimit") is None
        click(window, window.findChild(QObject, "httpTaskSettingsSave"), qapp)
        transfer = backend._queue.get_task(task["id"])["raw_options"]["file_transfer"]
        assert transfer["connections"] == 8 and transfer.get("download_limit", 0) == 0
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


@pytest.mark.parametrize("url,mode", [("http://127.0.0.1/a.bin", "direct"), ("http://localhost/a.bin", "direct"), ("https://example.test/a.bin", "proxy")])
def test_http_adoption_resolves_task_url_and_preserves_global_revision(backend, tmp_path, url, mode):
    from mediadock.models.enums import ProxyMode
    backend._settings_model.network.default_route = ProxyMode.PROXY
    backend._settings_model.network.proxy_url = "http://127.0.0.1:7890"
    task = backend._queue.enqueue(make_file_task(url, str(tmp_path), "a.bin"))
    backend.openTaskSettings(task["id"]); snapshot = backend.taskSettings
    assert backend.saveHttpTaskSettings(task["id"], snapshot["generation"], snapshot["options_revision"],
        {"connections": 4.0, "download_limit": 0.0, "adopt_route": True, "route_revision": backend.httpRouteRevision})
    network = backend._queue.get_task(task["id"])["raw_options"]["file_transfer"]["network"]
    assert network == {"mode": mode, "proxy": "http://127.0.0.1:7890" if mode == "proxy" else ""}


@pytest.mark.parametrize("value", [True, "4", 4.5, float("nan"), float("inf")])
def test_http_settings_reject_non_integral_qvariant_values(backend, tmp_path, value):
    task = backend._queue.enqueue(make_file_task("https://example.test/a.bin", str(tmp_path), "a.bin"))
    backend.openTaskSettings(task["id"]); snapshot = backend.taskSettings
    assert not backend.saveHttpTaskSettings(task["id"], snapshot["generation"], snapshot["options_revision"],
        {"connections": value, "download_limit": 0})


@pytest.mark.parametrize("safe", [False, True])
def test_exit_reentry_rejects_close_until_all_queues_confirm(backend, monkeypatch, safe):
    def shutdown(**kwargs):
        kwargs["process_events"]()
        assert backend.prepareExit() is False
        assert not backend._exit_prepared
        return safe
    monkeypatch.setattr(backend._queue, "shutdown", shutdown)
    assert backend.prepareExit() is safe
    assert backend._exit_prepared is safe and not backend._exit_draining
    if not safe:
        assert backend._lifecycle_gate


@pytest.mark.parametrize("kind", ["http", "video"])
def test_immediate_import_does_not_pump_other_workspaces(backend, tmp_path, monkeypatch, kind):
    from test_playlist_records_ui import payload
    pending_video = backend._queue.enqueue({"id": "unrelated-video", "url": "https://example.test/video", "proxy_mode": "direct"})
    pending_http = backend._queue.enqueue(make_file_task("https://example.test/other.bin", str(tmp_path), "other.bin"))
    pending_bt = new_task(backend, tmp_path)
    started = []
    monkeypatch.setattr(backend._engine_router, "start_task", lambda task: started.append(task["id"]) or True)
    if kind == "http":
        backend._file_tool_status["available"] = True
        assert backend.addFileDownloads("https://example.test/a.bin", str(tmp_path), "a.bin", 4, False, True)
    else:
        backend._playlist_result = payload(); backend._playlist_model.set_result(payload())
        backend._playlist_model.setSelected("0", True)
        backend.enqueuePlaylistSelection(True, "", "", str(tmp_path), False, "auto", "")
    assert started and all(backend._queue.get_task(identity)["queue_kind"] == kind for identity in started)
    for task in (pending_video, pending_http, pending_bt):
        if task["queue_kind"] != kind:
            assert backend._queue.get_task(task["id"])["status"] == "pending"
            assert task["id"] not in backend._queue.running_ids


def test_settings_mousewheel_touchpad_and_keyboard_reveal(backend, qapp):
    engine, window, warnings = scene(backend)
    try:
        backend.openSettings("video"); settle(qapp)
        settings = window.findChild(QObject, "settingsDialog")
        settings.setProperty("screenBounds", {"width": 900, "height": 480})
        settings.resize(900, 480); settle(qapp)
        scroll = window.findChild(QObject, "videoSettingsScroll"); flick = scroll.property("contentItem")
        pad = QPointingDevice("RC3 test touchpad", 10703, QInputDevice.DeviceType.TouchPad,
                              QPointingDevice.PointerType.Finger, QInputDevice.Capability.Position | QInputDevice.Capability.Scroll | QInputDevice.Capability.PixelScroll, 2, 0)
        for pixel, angle, phase in ((QPoint(), QPoint(0, -120), Qt.NoScrollPhase),
                                    (QPoint(0, -80), QPoint(0, -120), Qt.ScrollUpdate)):
            flick.setProperty("contentY", 0); settle(qapp)
            pos = scroll.mapToScene(QPointF(scroll.width() - 18, 40))
            global_pos = QPointF(settings.mapToGlobal(pos.toPoint()))
            device = pad if not pixel.isNull() else QPointingDevice.primaryPointingDevice()
            if not pixel.isNull():
                begin = QWheelEvent(pos, global_pos, QPoint(), QPoint(), Qt.NoButton, Qt.NoModifier,
                                    Qt.ScrollBegin, False, Qt.MouseEventSynthesizedBySystem, device)
                QCoreApplication.sendEvent(settings, begin)
            event = QWheelEvent(pos, global_pos, pixel, angle,
                                Qt.NoButton, Qt.NoModifier, phase, False, Qt.MouseEventSynthesizedBySystem, device)
            QCoreApplication.sendEvent(settings, event); settle(qapp)
            assert flick.property("contentY") > 0, (pixel, angle, phase, event.isAccepted(), flick.property("contentHeight"), settings.activeFocusItem())
            if not pixel.isNull():
                assert abs(flick.property("contentY") - 80) < 1
        window.findChild(QObject, "settingsQualityCombo").forceActiveFocus()
        for _ in range(15):
            QTest.keyClick(settings, Qt.Key_Tab); settle(qapp)
            focus = settings.activeFocusItem()
            if focus is not None and focus.height() > 0:
                point = focus.mapToScene(QPointF(0, 0))
                assert 0 <= point.y() and point.y() + focus.height() <= settings.height() + 1
        assert not warnings, warnings
        settings.close()
    finally:
        dispose_qml_engine(engine)


@pytest.mark.parametrize("uncertain", [False, True])
def test_updater_requires_three_safe_queues_and_retains_uncertain_gate(backend, tmp_path, monkeypatch, uncertain):
    from types import SimpleNamespace
    monkeypatch.setattr(backend._engine_router, "start_task", lambda _task: True)
    monkeypatch.setattr(backend._engine_router, "stop_task", lambda _identity: None)
    monkeypatch.setattr(backend._engine_router, "is_running", lambda _identity: uncertain)
    for task in ({"id": "video", "url": "https://example.test/video", "proxy_mode": "direct"},
                 make_file_task("https://example.test/a.bin", str(tmp_path), "a.bin")):
        backend._queue.enqueue(task, start=True)
    bt = new_task(backend, tmp_path); backend._queue.start(bt["id"])
    real_drain = backend._queue.drain
    monkeypatch.setattr(backend._queue, "drain", lambda **kwargs: real_drain(timeout=0, **kwargs))
    service = backend._tool_updates; service._background = False
    record = service._records["yt-dlp"]; record.can_update = True
    service._releases["yt-dlp"] = SimpleNamespace(version="fixture")
    writes = []
    def replace_only_when_safe(*_):
        assert backend._queue.safe and backend._queue.scheduling_blocked
        writes.append(True)
    monkeypatch.setattr(service, "_transactional_update", replace_only_when_safe)
    service._run_updates(["yt-dlp"], "update")
    assert bool(writes) is not uncertain
    assert backend._queue.scheduling_blocked is uncertain
    if uncertain:
        assert len(backend._queue.running_ids) == 3
        for identity in backend._queue.running_ids:
            backend._queue.process_stopped(identity, schedule=False)
