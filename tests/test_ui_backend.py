from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtCore import QObject, QtMsgType, QUrl, qInstallMessageHandler
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWidgets import QApplication

from mediadock.ui.backend import AppBackend
from mediadock.core.command_builder import CommandBuilder
from mediadock.models.enums import TaskKind
from mediadock.models.task import DownloadTask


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
    from mediadock.app import dispose_qml_engine

    backend = make_backend(tmp_path, monkeypatch)
    engine = QQmlApplicationEngine()
    warnings: list[str] = []
    qt_messages: list[str] = []
    previous_handler = qInstallMessageHandler(
        lambda kind, _context, message: qt_messages.append(message)
        if kind in {QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg}
        else None
    )
    engine.warnings.connect(
        lambda items: warnings.extend(item.toString() for item in items)
    )
    engine.setInitialProperties({"backend": backend})
    qml = Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "Main.qml"
    try:
        engine.load(QUrl.fromLocalFile(str(qml)))
        qapp.processEvents()
        assert engine.rootObjects(), "Main.qml did not create an ApplicationWindow"

        root = engine.rootObjects()[0]
        settings_dialog = root.findChild(QObject, "settingsDialog")
        assert settings_dialog is not None
        settings_navigation = root.findChild(QObject, "settingsNavigation")
        tool_updates_page = root.findChild(QObject, "toolUpdatesPage")
        assert settings_navigation is not None
        assert tool_updates_page is not None
        settings_dialog.open()
        settings_navigation.setProperty("currentIndex", 4)
        backend.toggleTheme()
        qapp.processEvents()
        assert tool_updates_page.property("visible") is True
        settings_dialog.close()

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
        backend.prepareExit()
        dispose_qml_engine(engine)
        qapp.processEvents()
    finally:
        qInstallMessageHandler(previous_handler)

    critical_markers = (
        "TypeError",
        "ReferenceError",
        "Cannot read property",
        "Cannot call method",
        "Cannot assign",
        "Unable to assign",
        "Binding loop",
        "unavailable",
    )
    all_messages = warnings + qt_messages
    assert not [
        message
        for message in all_messages
        if any(marker in message for marker in critical_markers)
    ]


def test_offscreen_application_smoke_has_no_qml_null_errors(
    tmp_path: Path,
) -> None:
    root = Path(__file__).parents[1]
    environment = os.environ.copy()
    environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["QT_QUICK_CONTROLS_STYLE"] = "Basic"
    environment["MEDIADOCK_DATA_DIR"] = str(tmp_path / "smoke-data")
    environment["PYTHONPATH"] = str(root / "src")

    completed = subprocess.run(
        [sys.executable, "-m", "mediadock.main", "--smoke-test"],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    forbidden = ("TypeError", "ReferenceError", "Cannot read property", "Cannot call method")
    assert not [marker for marker in forbidden if marker in completed.stderr]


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


def test_youtube_video_with_mix_defaults_to_one_current_video_task(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    url = "https://youtu.be/QJHqqXpmH_I?list=RDQJHqqXpmH_I"
    backend._analysis_url = url
    backend._analysis_scope = "current_video"
    backend._analysis_result = {
        "title": "当前视频",
        "media_type": "playlist",
        "video_count": 426,
    }

    backend.addDownload(
        url,
        False,
        "原始最高",
        "MKV",
        str(tmp_path / "视频"),
        False,
        "auto",
        "",
        "",
    )
    qapp.processEvents()

    snapshot = backend._queue.tasks[0]
    task = DownloadTask.from_dict(snapshot)
    assert task.kind is TaskKind.SINGLE
    assert task.total_items == 1
    assert task.raw_options["download_scope"] == "current_video"
    assert "--no-playlist" in CommandBuilder(backend._settings_model).build(task)
    backend.prepareExit()


def test_user_can_explicitly_download_complete_youtube_mix(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    url = "https://youtu.be/QJHqqXpmH_I?list=RDQJHqqXpmH_I"
    backend._analysis_url = url
    backend._analysis_scope = "playlist"
    backend._analysis_result = {
        "title": "动态合辑",
        "media_type": "playlist",
        "video_count": 426,
    }
    toasts: list[tuple[str, str]] = []
    backend.toastRequested.connect(lambda message, kind: toasts.append((message, kind)))

    backend.addDownload(
        url,
        False,
        "原始最高",
        "MKV",
        str(tmp_path / "视频"),
        False,
        "auto",
        "",
        "playlist",
    )
    qapp.processEvents()

    snapshot = backend._queue.tasks[0]
    task = DownloadTask.from_dict(snapshot)
    assert task.kind is TaskKind.PLAYLIST
    assert task.total_items == 426
    assert task.raw_options["download_scope"] == "playlist"
    assert "--no-playlist" not in CommandBuilder(backend._settings_model).build(task)
    assert any("YouTube 自动生成的动态合辑" in message for message, _kind in toasts)
    backend.prepareExit()


def test_whole_playlist_requires_matching_scope_analysis(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    url = "https://youtu.be/QJHqqXpmH_I?list=RDQJHqqXpmH_I"
    backend._analysis_url = url
    backend._analysis_scope = "current_video"
    backend._analysis_result = {
        "title": "当前视频",
        "media_type": "single",
        "video_count": 1,
    }

    backend.addDownload(
        url,
        True,
        "原始最高",
        "MKV",
        str(tmp_path / "视频"),
        False,
        "auto",
        "",
        "playlist",
    )
    qapp.processEvents()

    assert backend.taskModel.rowCount() == 0
    assert "请先按当前下载范围完成分析" in backend.statusMessage
    backend.prepareExit()


def test_media_task_cannot_start_during_tool_update(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    backend._tool_updates._operation = "update"

    backend.addDownload(
        "https://example.com/video",
        True,
        "原始最高",
        "MKV",
        str(tmp_path / "视频"),
        False,
        "direct",
        "",
    )
    qapp.processEvents()

    assert backend.taskModel.rowCount() == 0
    assert "媒体工具正在更新" in backend.statusMessage
    backend._tool_updates._operation = ""
    backend.prepareExit()
