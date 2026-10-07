from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine
import pytest

from mediadock.app import dispose_qml_engine
from mediadock.core.queue_policy import RECOMMENDED, legacy_policy
from mediadock.models.enums import Theme
from test_aria2_ui import backend, qapp, ROOT


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_main_entry_and_same_settings_dialog_live_policy(backend, qapp, theme):
    backend._settings_model.general.theme = theme
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        root = engine.rootObjects()[0]
        assert root.findChild(QObject, "concurrencySummary")
        assert root.findChild(QObject, "concurrencyEntry") is None
        dialog = root.findChild(QObject, "settingsDialog")
        backend.openSettings("downloads"); qapp.processEvents()
        assert dialog.property("visible")
        assert root.findChild(QObject, "btConcurrency").property("value") == 4
        assert "BT 0/4" in backend.concurrencyUsage
        assert backend.saveConcurrency({**RECOMMENDED, "bt": 3, "shared": 2}, False)
        assert backend.concurrencySettings["bt"] == 3
        assert backend._settings_service.load_model().queue["bt"] == 3
        dialog.close()
        settings = root.findChild(QObject, "settingsDialog")
        settings.open(); qapp.processEvents()
        nav = root.findChild(QObject, "settingsNavigation")
        nav.setProperty("currentIndex", 1); qapp.processEvents()
        assert settings.property("visible")
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_legacy_shared_input_is_migrated_without_a_second_ui_mode(backend):
    backend._settings_model.queue = legacy_policy()
    backend._settings_model.advanced.concurrent_downloads = 2
    backend._queue.configure_policy(legacy_policy(), shared_limit=2, schedule=False)
    assert backend.saveConcurrency({**RECOMMENDED, "shared": 2}, False)
    assert backend.concurrencySettings["mode"] == "independent"
    assert backend.concurrencySettings["shared"] == 2
    assert backend.saveConcurrency({**RECOMMENDED, "shared": 2}, True)
    assert backend._queue.policy["mode"] == "independent"
    assert backend._settings_service.load_model().advanced.concurrent_downloads == 2
    assert not backend.saveConcurrency({**RECOMMENDED, "bt": 8, "file": 8, "video": 1, "shared": 2}, True)


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_tracker_views_private_and_invalid_source_controls(backend, qapp, tmp_path, theme):
    from mediadock.core.bt_transfer import make_bt_task
    from test_bt_core import metadata
    backend._settings_model.general.theme = theme
    public = backend._queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback"))
    private = metadata(); private.update(private=True, hashes={"v1": "c"*40})
    private_task = backend._queue.enqueue(make_bt_task(private, str(tmp_path), [4, 0], "loopback"))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        root = engine.rootObjects()[0]
        backend.openTaskSettings(public["id"]); qapp.processEvents()
        details = root.findChild(QObject, "taskSettingsDialog")
        root.findChild(QObject, "taskSettingsTabs").setProperty("currentIndex", 2); qapp.processEvents()
        field = root.findChild(QObject, "trackerAdd")
        assert field.property("visible") and field.property("enabled")
        assert backend.btController.editTracker(public["id"], "add", "", "http://127.0.0.1/secret?passkey=private")
        qapp.processEvents()
        assert backend.taskTrackers["revision"] == 1
        assert "passkey" not in str(backend.taskTrackers["rows"])
        assert backend._bt_engine.owner.process is None
        details.close()
        backend.openTaskSettings(private_task["id"]); qapp.processEvents()
        root.findChild(QObject, "taskSettingsTabs").setProperty("currentIndex", 2); qapp.processEvents()
        assert not field.property("enabled")
        details.close()
        sources = root.findChild(QObject, "settingsDialog")
        backend.btImports._source_preview = {"valid": 1, "duplicate": 1, "invalid": 1, "unavailable": 0}
        backend.btImports.stateChanged.emit()
        backend.openSettings("bt"); qapp.processEvents()
        assert not backend.btImports.saveSource()
        assert not root.findChild(QObject, "globalManualTrackersEnabled").property("checked")
        assert not root.findChild(QObject, "globalUrlTrackersEnabled").property("checked")
        assert not warnings, warnings
        sources.close()
    finally:
        dispose_qml_engine(engine)
