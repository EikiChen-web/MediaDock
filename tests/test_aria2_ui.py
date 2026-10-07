from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine

from mediadock.app import dispose_qml_engine
from mediadock.core.tool_resolver import ToolResolver
from mediadock.models.enums import Theme
from mediadock.ui.backend import AppBackend
from mediadock.services.download_records import media_identity
from test_aria2_http import qapp, until, ROOT, NAMESPACE
from http_file_fixture import FileFixture, CONTENT_SHA256


@pytest.fixture
def backend(tmp_path, monkeypatch, qapp):
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "data"))
    resolver = ToolResolver(application_dir=tmp_path / "bundle", user_data_dir=tmp_path / "data",
                            project_root=ROOT, path_resolver=lambda _name: None)
    result = AppBackend(tool_resolver=resolver)
    result._diagnostics.run = lambda _settings: None
    result._tool_updates._preference_reader = lambda key, default: {"check_on_startup": False} if key == "tool_updates" else default
    result._thumbnail_cache.fetch = lambda _url: None
    yield result
    result.prepareExit()


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_file_dialog_and_details_both_themes(backend, qapp, tmp_path, theme):
    backend._settings_model.general.theme = theme
    engine = QQmlApplicationEngine()
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        assert engine.rootObjects()
        window = engine.rootObjects()[0]
        dialog = window.findChild(QObject, "httpInputArea")
        assert dialog is not None
        backend.setWorkspace("http")
        qapp.processEvents()
        assert dialog.property("visible")
        assert backend.addFileDownloads("https://www.youtube.com/watch?v=AAAAAAAAAAA&token=PRIVATE", str(tmp_path / "files"), "ordinary.bin", 4, False, False)
        task = backend._queue.tasks[0]
        assert not media_identity(task)
        assert not backend.analysisBusy
        backend.openTaskDetails(task["id"])
        assert backend.taskDetails["is_file"]
        assert "PRIVATE" not in str(backend.taskDetails)
        assert backend.taskDetails["selected"] == []
        assert backend.taskDetails["measured"] == []
        assert not backend._task_details._process.isOpen()
        backend.setWorkspace("video")
        backend.closeTaskDetails()
    finally:
        dispose_qml_engine(engine)


def test_production_wiring_file_never_video(backend, qapp, tmp_path, monkeypatch):
    def forbidden(_task):
        pytest.fail("file task entered video DownloadCoordinator")
    monkeypatch.setattr(backend._coordinator, "start_task", forbidden)
    with FileFixture(delay=.01) as fixture:
        assert backend.addFileDownloads(fixture.url + "/range.bin", str(tmp_path / "files"), "file.bin", 4, False, True)
        task_id = backend._queue.tasks[0]["id"]
        until(qapp, lambda: backend._queue.get_task(task_id)["status"] in {"completed", "failed"})
        state = backend._queue.get_task(task_id)
        assert state["status"] == "completed", state["error_message"]
        assert state["raw_options"][NAMESPACE]["sha256"] == CONTENT_SHA256
        assert state["raw_options"][NAMESPACE]["integrity"] == "下载完成（未验证内容真实性）"


def test_backend_batch_and_updater_gate(backend, tmp_path):
    backend._queue.set_scheduling_blocked(True)
    assert backend.addFileDownloads("http://127.0.0.1/a.bin\nhttp://127.0.0.1/b.bin", str(tmp_path / "files"), "", 8, False, True)
    tasks = backend._queue.tasks
    assert len(tasks) == 2 and not backend._queue.running_ids
    assert len({task["raw_options"][NAMESPACE]["gid"] for task in tasks}) == 2
    assert backend._file_engine.owner.process is None


def test_shutdown_gate_cannot_be_reopened_by_updater(backend, tmp_path):
    assert backend.addFileDownloads("http://127.0.0.1/a.bin", str(tmp_path / "files"), "a.bin", 4, False, False)
    backend.prepareExit()
    backend._sync_tool_update_scheduling()
    assert backend._queue.scheduling_blocked
    assert backend._file_engine.owner.process is None
