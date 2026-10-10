"""RC2 authority boundaries, task sessions, configuration ACK and persistence."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest
from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_transfer import make_bt_task
from mediadock.models.enums import Theme
from mediadock.services.bt_engine import BtAttempt
from mediadock.services.database import Database
from test_aria2_ui import backend, qapp, ROOT
from test_bt_core import metadata
from test_bt_tracker_selection_qml import settle, click


def new_task(backend, tmp_path, digest="a", private=False):
    value = metadata()
    value.update(hashes={"v1": digest * 40}, private=private,
                 trackers=[{"url": "http://127.0.0.1:8181/private-path?passkey=Exact%2F", "tier": 4}])
    return backend._queue.enqueue(make_bt_task(value, str(tmp_path), [4, 0], "loopback"))


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_global_authority_navigation_import_and_readonly_details(backend, qapp, tmp_path, theme):
    backend._settings_model.general.theme = theme
    engine = QQmlApplicationEngine(); warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.setInitialProperties({"backend": backend}); engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        window = engine.rootObjects()[0]
        assert len(window.findChildren(QObject, "concurrencySettingsPane")) == 1
        assert len(window.findChildren(QObject, "btSettingsPane")) == 1
        assert len(window.findChildren(QObject, "trackerSourcesPane")) == 1
        dialog = window.findChild(QObject, "settingsDialog")
        for section in ("downloads", "network", "bt", "video", "components", "general"):
            backend.openSettings(section); settle(qapp)
            assert dialog.property("currentSection") == ("general" if section == "downloads" else section) and dialog.property("visible")
        dialog.close(); settle(qapp)
        imports = window.findChild(QObject, "btInputArea")
        backend.setWorkspace("bt"); settle(qapp)
        assert not imports.findChild(QObject, "btNetwork")
        assert not imports.findChild(QObject, "trackerSourceUrl")
        assert not imports.findChild(QObject, "btConcurrency")
        click(window, window.findChild(QObject, "btAddTask"), qapp)
        click(window, window.findChild(QObject, "btGlobalSettingsLink"), qapp)
        assert dialog.property("currentSection") == "bt"
        dialog.close(); settle(qapp)
        window.findChild(QObject, "btImportWindow").close(); settle(qapp)
        files = window.findChild(QObject, "httpInputArea")
        backend.setWorkspace("http"); settle(qapp)
        assert not files.findChild(QObject, "fileHttpProxy")
        click(window, window.findChild(QObject, "fileOptions"), qapp)
        click(window, files.findChild(QObject, "fileGlobalSettingsLink"), qapp)
        assert dialog.property("currentSection") == "file"
        dialog.close(); settle(qapp)
        task = new_task(backend, tmp_path)
        backend.openTaskDetails(task["id"]); settle(qapp)
        details = window.findChild(QObject, "btDetailsDialog")
        assert not details.findChild(QObject, "btTrackersPanel")
        assert not details.findChild(QObject, "taskAdoptProfile")
        assert not any(o.metaObject().className().startswith(("SpinBox", "CheckBox", "TextField")) for o in details.findChildren(QObject))
        backend.copyBtDiagnostics(); copied = qapp.clipboard().text()
        assert "passkey" not in copied and "Exact" not in copied and str(tmp_path) not in copied
        details.close()
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_task_save_never_crosses_session_and_preserves_contract(backend, tmp_path):
    first = new_task(backend, tmp_path)
    second = new_task(backend, tmp_path, "b")
    backend.openTaskSettings(first["id"]); snapshot = backend.taskSettings
    backend.openTaskSettings(second["id"])
    options = {"priorities": [4, 4], "download_limit": 2048, "upload_limit": 1024}
    assert not backend.saveTaskSettings(first["id"], snapshot["generation"], snapshot["options_revision"], options)
    assert backend._queue.get_task(first["id"])["raw_options"]["bt"]["download_limit"] == 0
    backend.openTaskSettings(first["id"]); snapshot = backend.taskSettings
    assert backend.saveTaskSettings(first["id"], snapshot["generation"], snapshot["options_revision"], options)
    adopted = backend._queue.get_task(first["id"])["raw_options"]["bt"]
    assert adopted["download_limit"] == 0 and adopted["upload_limit"] == 0
    assert adopted["rate_policy"]["historical_requested"] == {"download_limit": 2048, "upload_limit": 1024}
    assert backend._queue.get_task(first["id"])["total_bytes"] == 300
    assert not backend.saveTaskSettings(first["id"], snapshot["generation"], snapshot["options_revision"], options)
    assert backend._queue.get_task(second["id"])["raw_options"]["bt"]["download_limit"] == 0
    bt = deepcopy(backend._queue.get_task(first["id"])["raw_options"]["bt"]); bt["attempt"] = 1
    backend._queue.update_bt(first["id"], bt)
    assert not backend.taskSettings["files_editable"]
    assert not backend.btController.saveTaskOptions(first["id"], {**options, "priorities": [4, 0]})
    assert backend.btController.saveTaskOptions(first["id"], {**options, "download_limit": 4096})


def test_task_settings_save_reports_its_own_success_and_failure(backend, qapp, tmp_path):
    task = new_task(backend, tmp_path)
    engine = QQmlApplicationEngine(); engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    messages = []
    backend.toastRequested.connect(lambda text, severity: messages.append((text, severity)))
    try:
        window = engine.rootObjects()[0]
        backend.openTaskSettings(task["id"]); settle(qapp)
        dialog = window.findChild(QObject, "taskSettingsDialog")
        dialog.setProperty("choices", [0, 0])
        click(window, window.findChild(QObject, "taskSettingsSave"), qapp)
        assert messages and messages[-1][1] == "error" and "任务设置未保存" in messages[-1][0]
        assert "选择" in messages[-1][0] and "torrent" not in messages[-1][0]
        assert backend._queue.get_task(task["id"])["raw_options"]["bt"]["priorities"] == [4, 0]
        dialog.setProperty("choices", [4, 4])
        click(window, window.findChild(QObject, "taskSettingsSave"), qapp)
        assert messages[-1][1] == "info" and "任务设置已保存" in messages[-1][0]
        assert backend._queue.get_task(task["id"])["raw_options"]["bt"]["priorities"] == [4, 4]
    finally:
        dispose_qml_engine(engine)


def test_edit_revision_and_ack_cannot_reuse_old_rows(backend, qapp, tmp_path):
    from test_aria2_http import until
    task = new_task(backend, tmp_path); identity = task["id"]
    backend.openTaskSettings(identity); session = backend.taskSettings
    backend.setTaskTrackerVisible(identity, session["generation"], True)
    until(qapp, lambda: bool(backend.taskTrackers.get("rows")))
    tracker = backend.taskTrackers["rows"][0]["id"]
    assert backend.taskTrackerUrl(identity, session["generation"], 0, tracker).endswith("passkey=Exact%2F")
    attempt = BtAttempt(identity, 1, task["raw_options"]["bt"])
    backend.btController.attempts[identity] = attempt
    try:
        assert backend.editTaskTracker(identity, session["generation"], 0, "edit", tracker, "http://127.0.0.1:9090/new")
        assert not backend.editTaskTracker(identity, session["generation"], 0, "delete", tracker, "")
        bt = deepcopy(backend._queue.get_task(identity)["raw_options"]["bt"])
        bt.update(tracker_status=[{"id": tracker, "state": "old-success", "error_code": 99, "next_allowed": 123}], tracker_status_revision=0)
        backend._queue.update_bt(identity, bt)
        until(qapp, lambda: backend.taskTrackers.get("revision") == 1)
        assert backend.taskTrackers["applied_revision"] is None
        backend.btController._apply(attempt, "tracker_applied", {"applied": True, "revision": 0})
        assert backend.taskTrackers["applied_revision"] is None
        backend.btController._apply(attempt, "tracker_applied", {"applied": True, "revision": 1})
        until(qapp, lambda: backend.taskTrackers.get("applied_revision") == 1)
        assert backend.taskTrackers["applied_revision"] == 1
        assert backend.taskTrackers["rows"][0]["state"] == "未知"
        assert backend.taskTrackers["rows"][0]["id"] == tracker
        assert backend.taskTrackers["can_announce"]
    finally:
        backend.btController.attempts.pop(identity)


@pytest.mark.parametrize("private", [True, None])
def test_private_and_unknown_mutation_paths_fail_closed(backend, qapp, tmp_path, private):
    from test_aria2_http import until
    task = new_task(backend, tmp_path, private=private)
    bt = deepcopy(task["raw_options"]["bt"]); bt["private"] = private
    backend._queue.update_bt(task["id"], bt)
    backend.openTaskSettings(task["id"]); session = backend.taskSettings
    backend.setTaskTrackerVisible(task["id"], session["generation"], True)
    until(qapp, lambda: bool(backend.taskTrackers.get("rows")))
    tracker = backend.taskTrackers["rows"][0]["id"]
    assert not backend.taskTrackers["editable"]
    assert not backend.taskTrackerUrl(task["id"], session["generation"], 0, tracker)
    for action in ("add", "edit", "delete", "restore"):
        assert not backend.editTaskTracker(task["id"], session["generation"], 0, action, tracker, "http://127.0.0.1/new")


def test_tracker_and_limits_reload_from_database(backend, tmp_path):
    task = new_task(backend, tmp_path); identity = task["id"]
    assert backend.btController.editTracker(identity, "add", "", "http://127.0.0.1:7777/new")
    added = backend.btController.tracker_snapshot(identity)["rows"][-1]["id"]
    assert backend.btController.editTracker(identity, "edit", added, "http://127.0.0.1:8888/new?passkey=Exact%2f")
    assert backend.btController.saveTaskOptions(identity, {"priorities": [4, 0], "download_limit": 1024, "upload_limit": 2048})
    expected = backend._queue.get_task(identity)["raw_options"]["bt"]
    # Fresh database connection reads canonical persisted bytes, not the UI model.
    import sqlite3
    with sqlite3.connect(backend._database.path) as connection:
        raw = json.loads(connection.execute("SELECT raw_options_json FROM tasks WHERE id=?", (identity,)).fetchone()[0])
    assert raw["bt"]["trackers"] == expected["trackers"]
    assert raw["bt"]["trackers"]["effective"][-1]["id"] == added
    assert raw["bt"]["download_limit"] == raw["bt"]["upload_limit"] == 0
    assert raw["bt"]["rate_policy"]["historical_requested"] == {"download_limit": 1024, "upload_limit": 2048}


def test_profile_adoption_needs_explicit_per_task_consent(backend, tmp_path):
    from mediadock.core.bt_network import new_profile
    task = new_task(backend, tmp_path); original = deepcopy(task["raw_options"]["bt"]["profile"])
    backend.openTaskSettings(task["id"]); session = backend.taskSettings
    backend.btController._profile = new_profile("loopback", consent=False)
    current_generation = backend.btController.networkProfile["generation"]
    assert not backend.adoptTaskProfile(task["id"], session["generation"], current_generation, False)
    assert not backend.adoptTaskProfile(task["id"], session["generation"], original["generation"], True)
    assert backend._queue.get_task(task["id"])["raw_options"]["bt"]["profile"] == original
    assert backend.adoptTaskProfile(task["id"], session["generation"], current_generation, True)
    assert backend.taskSettings["creation_profile"] == original
    assert backend.taskSettings["profile_matches"]


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
@pytest.mark.parametrize("size", [(1366, 768), (1920, 1080), (1093, 614), (910, 512), (1536, 864), (1280, 720)])
def test_settings_and_tracker_fit_resolution_scaling_matrix(backend, qapp, tmp_path, theme, size):
    from PySide6.QtCore import QPointF
    backend._settings_model.general.theme = theme
    task = new_task(backend, tmp_path)
    engine = QQmlApplicationEngine(); warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.setInitialProperties({"backend": backend}); engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        window = engine.rootObjects()[0]; window.setWidth(size[0]); window.setHeight(size[1]); settle(qapp)
        for section in ("general", "downloads", "network", "bt", "video", "components"):
            backend.openSettings(section); settle(qapp)
            footer = window.findChild(QObject, "settingsActionBar")
            position = footer.mapToScene(QPointF(0, 0))
            assert position.y() >= 0 and position.y() + footer.height() <= footer.window().height()
            assert window.findChild(QObject, "settingsPages").property("height") > 120
        window.findChild(QObject, "settingsDialog").close(); settle(qapp)
        backend.openTaskSettings(task["id"]); settle(qapp)
        window.findChild(QObject, "taskSettingsTabs").setProperty("currentIndex", 2); settle(qapp)
        tracker_list = window.findChild(QObject, "trackerList")
        assert tracker_list.property("height") >= 120
        button = window.findChild(QObject, "trackerEdit")
        position = button.mapToScene(QPointF(0, 0))
        assert 0 <= position.y() < window.height() and position.x() + button.width() <= window.width()
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_source_apply_requires_task_consent_and_never_targets_private(backend, qapp, tmp_path):
    from test_aria2_http import until
    task = new_task(backend, tmp_path)
    private = new_task(backend, tmp_path, "c", True)
    service = backend.btImports
    service.sources_data = [{"id": "owned-source", "valid": 1, "invalid": 0, "urls": ["http://127.0.0.1:9999/announce"]}]
    backend.openTaskSettings(task["id"]); session = backend.taskSettings
    backend.setTaskTrackerVisible(task["id"], session["generation"], True)
    assert not backend.applyTaskTrackerSource(task["id"], session["generation"], "owned-source", False)
    assert backend.applyTaskTrackerSource(task["id"], session["generation"], "owned-source", True)
    until(qapp, lambda: len(backend.taskTrackers.get("rows", [])) == 2)
    assert backend.taskTrackers["rows"][-1]["source"] == "imported"
    backend.openTaskSettings(private["id"]); session = backend.taskSettings
    backend.setTaskTrackerVisible(private["id"], session["generation"], True)
    assert not backend.applyTaskTrackerSource(private["id"], session["generation"], "owned-source", True)
    until(qapp, lambda: len(backend.taskTrackers.get("rows", [])) == 1)
    assert len(backend.taskTrackers["rows"]) == 1


def test_settings_save_is_the_only_queue_mutation_and_cancel_discards_draft(backend, qapp):
    engine = QQmlApplicationEngine(); engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        window = engine.rootObjects()[0]
        backend.openSettings("downloads"); settle(qapp)
        value = window.findChild(QObject, "btConcurrency")
        value.setProperty("value", 3)
        assert backend.concurrencySettings["bt"] == 4
        click(window, window.findChild(QObject, "settingsSave"), qapp)
        assert backend.concurrencySettings["bt"] == 3 and backend._queue.policy["bt"] == 3
        backend.openSettings("downloads"); settle(qapp)
        value.setProperty("value", 4)
        window.findChild(QObject, "settingsDialog").close(); settle(qapp)
        assert backend.concurrencySettings["bt"] == 3
        backend.openSettings("downloads"); settle(qapp)
        assert value.property("value") == 3
        value.setProperty("value", 4)
        click(window, window.findChild(QObject, "settingsSave"), qapp)
        assert backend.concurrencySettings["bt"] == 4
    finally:
        dispose_qml_engine(engine)


def test_file_import_cannot_change_global_defaults_even_on_failure(backend, qapp, tmp_path):
    engine = QQmlApplicationEngine(); engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        window = engine.rootObjects()[0]
        before = deepcopy(backend._settings_model.to_dict())
        dialog = window.findChild(QObject, "httpInputArea")
        backend.setWorkspace("http"); settle(qapp)
        click(window, window.findChild(QObject, "fileOptions"), qapp)
        window.findChild(QObject, "fileDownloadDirectory").setProperty("text", str(tmp_path / "files"))
        window.findChild(QObject, "fileDownloadName").setProperty("text", "owned.bin")
        window.findChild(QObject, "fileConnections").setProperty("currentIndex", 2)
        window.findChild(QObject, "fileProxyMode").setProperty("currentIndex", 0)
        urls = window.findChild(QObject, "fileDownloadUrls")
        urls.setProperty("text", "ftp://example.test/owned.bin")
        click(window, window.findChild(QObject, "fileEnqueue"), qapp)
        assert dialog.property("visible") and not backend._queue.tasks
        assert backend._settings_model.to_dict() == before
        urls.setProperty("text", "https://example.test/owned.bin")
        click(window, window.findChild(QObject, "fileEnqueue"), qapp)
        assert len(backend._queue.tasks) == 1
        assert backend._queue.tasks[0]["raw_options"]["file_transfer"]["connections"] == 8
        assert backend._settings_model.to_dict() == before
        backend.openSettings("downloads"); settle(qapp)
        window.findChild(QObject, "settingsFileDefaultConnections").setProperty("currentIndex", 0)
        click(window, window.findChild(QObject, "settingsSave"), qapp)
        assert backend.fileDownloadSettings["default_connections"] == 1
        assert backend._queue.tasks[0]["raw_options"]["file_transfer"]["connections"] == 8
    finally:
        dispose_qml_engine(engine)


def test_task_card_pending_start_and_paused_resume(backend, qapp, tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(backend._engine_router, "start_task", lambda task: started.append(task["id"]) or True)
    monkeypatch.setattr(backend._engine_router, "is_running", lambda task_id: False)
    first = new_task(backend, tmp_path)
    second = new_task(backend, tmp_path, "b")
    backend.setWorkspace("bt")
    engine = QQmlApplicationEngine(); engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        window = engine.rootObjects()[0]; settle(qapp)
        def visual_items(item):
            yield item
            for child in item.childItems():
                yield from visual_items(child)
        cards = [o for o in visual_items(window.contentItem()) if o.objectName() == "taskDelegate" and o.property("taskId") == second["id"]]
        assert len(cards) == 1
        action = cards[0].findChild(QObject, "taskPrimaryAction")
        assert action.property("text") == "开始"
        click(window, action, qapp)
        assert started == [second["id"]]
        assert backend._queue.get_task(second["id"])["status"] == "checking"
        assert backend._queue.get_task(first["id"])["status"] == "pending"
        # Remove the unrelated pending fixture before exercising the existing resume order.
        backend._queue.remove(first["id"])
        click(window, action, qapp)
        assert backend._queue.get_task(second["id"])["status"] == "paused"
        assert action.property("text") == "恢复"
        click(window, action, qapp)
        assert started == [second["id"], second["id"]]
        assert backend._queue.get_task(second["id"])["status"] == "checking"
    finally:
        dispose_qml_engine(engine)


def test_task_remove_confirmation_stays_bound_after_delegate_change(backend, qapp, tmp_path):
    first = new_task(backend, tmp_path)
    second = new_task(backend, tmp_path, "b")
    backend.setWorkspace("bt")
    engine = QQmlApplicationEngine(); warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.setInitialProperties({"backend": backend}); engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        window = engine.rootObjects()[0]; window.resize(1366, 1000); settle(qapp)
        def items(item):
            yield item
            for child in item.childItems():
                yield from items(child)
        card = next(o for o in items(window.contentItem()) if o.objectName() == "taskDelegate" and o.property("taskId") == first["id"])
        confirmation = card.findChild(QObject, "taskRemoveConfirmation")
        click(window, card.findChild(QObject, "taskMoreButton"), qapp)
        click(window, card.findChild(QObject, "taskRemoveMenuItem"), qapp)
        assert confirmation.property("visible") and confirmation.property("boundTaskId") == first["id"]
        confirmation.reject(); settle(qapp)
        assert backend._queue.get_task(first["id"])
        click(window, card.findChild(QObject, "taskMoreButton"), qapp)
        click(window, card.findChild(QObject, "taskRemoveMenuItem"), qapp)
        card.setProperty("taskId", second["id"])
        confirmation.accept(); settle(qapp)
        assert backend._queue.get_task(first["id"]) is None
        assert backend._queue.get_task(second["id"]) is not None
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)
