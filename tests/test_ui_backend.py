from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWidgets import QApplication

from mediadock.ui.backend import AppBackend


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def make_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppBackend:
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "用户数据"))
    backend = AppBackend()
    # UI tests validate the bridge itself; executable probing has its own tests.
    backend._diagnostics.run = lambda _settings: None  # type: ignore[method-assign]
    return backend


def test_backend_adds_pending_generic_task_without_starting_process(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    backend.addDownload(
        "https://example.com/watch/abc",
        False,
        "原始最高",
        "MKV",
        str(tmp_path / "中文 下载"),
        False,
        "direct",
        "",
    )
    qapp.processEvents()
    assert backend.taskModel.rowCount() == 1
    assert backend.waitingCount == 1
    assert backend.taskModel.task(backend._queue.tasks[0]["id"])["proxy_mode"] == "direct"
    backend.prepareExit()


def test_qml_scene_loads_and_renders_a_task_delegate(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    engine = QQmlApplicationEngine()
    warnings: list[str] = []
    engine.warnings.connect(
        lambda items: warnings.extend(item.toString() for item in items)
    )
    engine.rootContext().setContextProperty("backend", backend)
    qml = Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "Main.qml"
    engine.load(QUrl.fromLocalFile(str(qml)))
    qapp.processEvents()
    assert engine.rootObjects(), "Main.qml did not create an ApplicationWindow"

    backend.addDownload(
        "https://www.bilibili.com/video/BV1xx411c7mD",
        False,
        "最高 1080p",
        "MKV",
        str(tmp_path / "视频"),
        False,
        "auto",
        "",
    )
    qapp.processEvents()
    assert backend.taskModel.rowCount() == 1
    critical_markers = (
        "TypeError",
        "ReferenceError",
        "Cannot assign",
        "Unable to assign",
        "unavailable",
    )
    assert not [message for message in warnings if any(marker in message for marker in critical_markers)]
    backend.prepareExit()
    engine.deleteLater()
    qapp.processEvents()


def test_failed_settings_validation_does_not_mutate_live_model(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    before = backend._settings_model.to_dict()

    saved = backend.saveSettings(
        {
            "theme": "light",
            "youtubeProxy": "http://127.0.0.1:9999",
            "customArgs": "--proxy http://example.com:8080",
        }
    )

    assert saved is False
    assert backend._settings_model.to_dict() == before
    backend.prepareExit()


def test_failed_or_cancelled_analysis_clears_previous_metadata(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    backend._analysis_url = "https://example.com/old"
    backend._analysis_result = {"title": "old"}

    backend._analysis_failed("test", "失败", "raw")
    assert backend._analysis_url == ""
    assert backend._analysis_result == {}

    backend._analysis_url = "https://example.com/old"
    backend._analysis_result = {"title": "old"}
    backend._analysis_cancelled()
    assert backend._analysis_url == ""
    assert backend._analysis_result == {}
    backend.prepareExit()
