from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtCore import QObject, QPointF, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWidgets import QApplication, QFileDialog

from mediadock.services.diagnostics import SystemDiagnostics
from mediadock.ui.backend import AppBackend


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def make_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppBackend:
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "用户数据"))
    backend = AppBackend()
    backend._diagnostics.run = lambda _settings: None  # type: ignore[method-assign]
    backend._tool_updates._preference_reader = (
        lambda key, default: {"check_on_startup": False}
        if key == "tool_updates"
        else default
    )
    return backend


def test_settings_folder_picker_reuses_backend_and_existing_parent(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    requested = existing / "missing" / "child"
    starts: list[str] = []
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda _parent, _title, start: starts.append(start) or str(existing),
    )

    try:
        assert backend.chooseDownloadDirectory(str(requested)) == str(existing)
        assert starts == [str(existing)]
    finally:
        backend.prepareExit()


def test_settings_folder_picker_invalid_path_has_safe_fallback(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    starts: list[str] = []
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda _parent, _title, start: starts.append(start) or "",
    )

    try:
        assert backend.chooseDownloadDirectory("\x00invalid") == ""
        assert starts == [str(Path.home())]
    finally:
        backend.prepareExit()


@pytest.mark.parametrize("kind", ["video", "file", "bt"])
def test_settings_qml_browse_updates_draft_and_cancel_does_not_save(qapp, tmp_path, monkeypatch, kind):
    from mediadock.app import dispose_qml_engine
    from test_bt_tracker_selection_qml import click, settle
    backend = make_backend(tmp_path, monkeypatch)
    chosen = str(tmp_path / 'chosen')
    Path(chosen).mkdir()
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *_: chosen)
    engine = QQmlApplicationEngine(); engine.setInitialProperties({'backend': backend})
    engine.load(QUrl.fromLocalFile(str(Path(__file__).parents[1] / 'src/mediadock/qml/Main.qml')))
    try:
        window = engine.rootObjects()[0]
        backend.openSettings(kind); settle(qapp)
        original = backend._settings_service.load_model().transfers
        click(window.findChild(QObject, 'settingsDialog'), window.findChild(QObject, 'settings' + kind + 'BrowseDirectory'), qapp)
        assert window.findChild(QObject, 'settings' + kind + 'Directory').property('text') == chosen
        window.findChild(QObject, 'settingsDialog').close(); settle(qapp)
        assert backend._settings_service.load_model().transfers == original
        assert backend._settings_service.load_model().directory_for(kind) != chosen
    finally:
        backend.prepareExit(); dispose_qml_engine(engine)


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("kind", ["video", "file", "bt"])
def test_settings_download_directory_controls_align_in_both_themes(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    theme: str,
    kind: str,
) -> None:
    from mediadock.app import dispose_qml_engine

    backend = make_backend(tmp_path, monkeypatch)
    if theme == "light":
        backend.toggleTheme()
    engine = QQmlApplicationEngine()
    engine.setInitialProperties({"backend": backend})
    qml = Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "Main.qml"

    def settle() -> None:
        qapp.processEvents()

    def find_text_field(item: object) -> object | None:
        if "TextField" in item.metaObject().className():  # type: ignore[attr-defined]
            return item
        for child in item.childItems():  # type: ignore[attr-defined]
            found = find_text_field(child)
            if found is not None:
                return found
        return None

    try:
        engine.load(QUrl.fromLocalFile(str(qml)))
        settle()
        root = engine.rootObjects()[0]
        dialog = root.findChild(QObject, "settingsDialog")
        navigation = root.findChild(QObject, "settingsNavigation")
        field_container = root.findChild(QObject, "settings" + kind + "Directory")
        browse_button = root.findChild(QObject, "settings" + kind + "BrowseDirectory")
        content_item = root.property("contentItem")
        assert dialog is not None
        assert navigation is not None
        assert field_container is not None
        assert browse_button is not None
        assert content_item is not None
        backend.openSettings(kind)
        settle()
        text_field = find_text_field(field_container)
        assert text_field is not None

        field_top_left = text_field.mapToItem(content_item, QPointF(0, 0))  # type: ignore[attr-defined]
        button_top_left = browse_button.mapToItem(content_item, QPointF(0, 0))  # type: ignore[attr-defined]
        field_y = float(field_top_left.y())
        button_y = float(button_top_left.y())
        field_height = float(text_field.property("height"))
        button_height = float(browse_button.property("height"))
        assert abs(field_y - button_y) <= 1
        assert abs(field_height - button_height) <= 1
        assert abs(
            field_y + field_height / 2 - (button_y + button_height / 2)
        ) <= 1
    finally:
        backend.prepareExit()
        dispose_qml_engine(engine)


def test_settings_save_persists_directory_with_existing_path_semantics(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    selected = str(tmp_path / "saved")
    try:
        old_shared = backend._settings_service.load_model().general.download_directory
        assert backend.saveSettings({"videoDirectory": selected}) is True
        assert backend.downloadDirectory == selected
        assert backend._settings_service.load_model().directory_for('video') == selected
        assert backend._settings_service.load_model().general.download_directory == old_shared
        assert backend.fileDownloadDirectory == backend.btDownloadDirectory == old_shared
        assert backend.currentDownloadDirectory == selected
    finally:
        backend.prepareExit()


def test_free_space_uses_nearest_existing_parent_and_formats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing = tmp_path / "volume"
    existing.mkdir()
    requested = existing / "missing" / "child"
    calls: list[Path] = []
    monkeypatch.setattr(
        "mediadock.services.diagnostics.shutil.disk_usage",
        lambda path: calls.append(Path(path)) or SimpleNamespace(free=1536 * 1024**3),
    )

    assert SystemDiagnostics.free_space_text(str(requested)) == "1.5 TiB"
    assert calls == [existing]


@pytest.mark.parametrize("raw_path", ["", "\x00invalid", "\\\\unavailable.example\\share"])
def test_free_space_invalid_or_empty_path_returns_stable_fallback(
    raw_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_if_called(_path: object) -> object:
        raise AssertionError("disk_usage must not run for an invalid path")

    monkeypatch.setattr("mediadock.services.diagnostics.shutil.disk_usage", fail_if_called)
    assert SystemDiagnostics.free_space_text(raw_path) == "未知"


def test_current_path_is_capacity_source_and_refreshes_for_manual_and_browse_changes(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fake_free_space(path: str) -> str:
        calls.append(path)
        return {"A": "10 GB", "B": "20 GB"}.get(path, "未知")

    monkeypatch.setattr(SystemDiagnostics, "free_space_text", staticmethod(fake_free_space))
    backend = make_backend(tmp_path, monkeypatch)
    try:
        calls.clear()
        backend._settings_model.general.download_directory = "A"
        backend.setCurrentDownloadDirectory("B")
        assert backend.currentDownloadDirectory == "B"
        assert backend.diskFreeText == "剩余 20 GB"
        assert calls == ["B"]

        backend.setCurrentDownloadDirectory("A")
        assert backend.diskFreeText == "剩余 10 GB"
        backend.setCurrentDownloadDirectory("")
        assert backend.diskFreeText == "剩余 未知"
    finally:
        backend.prepareExit()


def test_unavailable_current_directory_uses_toast_for_open_and_failed_event(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    blocking_file = tmp_path / "download-path-is-a-file"
    blocking_file.touch()
    unavailable = blocking_file / "downloads"
    backend.setCurrentDownloadDirectory(str(unavailable))
    toasts: list[tuple[str, str]] = []
    backend.toastRequested.connect(lambda message, kind: toasts.append((message, kind)))
    try:
        backend.openDirectory("")
        backend.openDirectory(backend.currentDownloadDirectory)
        assert toasts == [
            ("目录不存在，请先在设置中选择有效路径", "warning"),
            ("目录不存在，请先在设置中选择有效路径", "warning")
        ]

        toast_count = len(toasts)
        backend.addDownload(
            "https://example.com/directory-failure",
            True,
            "原始最高",
            "MKV",
            backend.currentDownloadDirectory,
            False,
            "direct",
            "",
        )
        start_toasts = toasts[toast_count:]
        assert backend._queue.tasks[-1]["status"] == "failed"
        assert start_toasts and start_toasts[-1][1] == "error"
        assert all(kind != "info" for _message, kind in start_toasts)
        assert backend.statusMessage == start_toasts[-1][0]
    finally:
        backend.prepareExit()


def test_main_qml_refreshes_capacity_from_current_path_field() -> None:
    qml = (
        Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "Main.qml"
    ).read_text(encoding="utf-8")

    assert 'objectName: "mainDownloadDirectoryField"' in qml
    assert "text: backend.currentDownloadDirectory" in qml
    assert "onTextChanged: backend.setCurrentDownloadDirectory(text)" in qml
    assert "backend.chooseDownloadDirectory(pathField.text)" in qml
    assert "if (chosen) pathField.text = chosen" in qml
    assert "backend.openDirectory(pathField.text)" in qml
    assert "downloadDirectoryAvailable" not in qml
    assert "downloadDirectoryWarning" not in qml
