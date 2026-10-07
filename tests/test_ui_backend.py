from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QObject,
    QPointF,
    QtMsgType,
    QUrl,
    qInstallMessageHandler,
)
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mediadock.ui.backend import AppBackend
from mediadock.core.command_builder import CommandBuilder
from mediadock.core.tool_resolver import ToolSource
from mediadock.models.enums import SiteType, TaskKind, TaskStatus
from mediadock.models.task import DownloadTask
from mediadock.models.tool_update import ToolUpdateStatus


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def settle_qt_events(qapp: QApplication, iterations: int = 6) -> None:
    for _ in range(iterations):
        qapp.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QTest.qWait(5)


def make_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppBackend:
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "用户数据"))
    backend = AppBackend()
    # UI tests validate the bridge itself; executable probing has its own tests.
    backend._diagnostics.run = lambda _settings: None  # type: ignore[method-assign]
    # These bridge tests must not resolve or fetch remote thumbnail fixtures.
    monkeypatch.setattr(backend._thumbnail_cache, "fetch", lambda _url: None)
    backend._tool_updates._preference_reader = (
        lambda key, default: {"check_on_startup": False}
        if key == "tool_updates"
        else default
    )
    return backend


def create_user_local_tools(data_root: Path) -> dict[str, Path]:
    paths = {
        "yt-dlp": data_root / "tools" / "yt-dlp" / "yt-dlp.exe",
        "ffmpeg": data_root / "tools" / "ffmpeg" / "ffmpeg.exe",
        "ffprobe": data_root / "tools" / "ffmpeg" / "ffprobe.exe",
        "deno": data_root / "tools" / "deno" / "deno.exe",
    }
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    return paths


def test_download_settings_use_resolved_user_local_tools(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = create_user_local_tools(tmp_path / "用户数据")
    backend = make_backend(tmp_path, monkeypatch)

    settings = backend._coordinator._settings_provider()
    resolved = backend._resolve_current_tools()

    assert Path(settings.advanced.yt_dlp_path) == paths["yt-dlp"].resolve()
    assert Path(settings.advanced.ffmpeg_path) == paths["ffmpeg"].resolve()
    assert Path(settings.advanced.deno_path) == paths["deno"].resolve()
    assert all(item is not None for item in resolved.values())
    assert all(item.source is ToolSource.USER_LOCAL for item in resolved.values())
    assert backend._diagnostics._tool_resolver is backend._tool_resolver
    backend.prepareExit()


def test_analysis_uses_same_resolved_user_local_tools_as_download(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = create_user_local_tools(tmp_path / "用户数据")
    backend = make_backend(tmp_path, monkeypatch)
    commands = []
    monkeypatch.setattr(
        backend._analyzer,
        "analyze",
        lambda _url, *, command, timeout_ms: commands.append((command, timeout_ms)),
    )

    backend.analyze("https://example.com/watch/resolved-tools", "")

    assert len(commands) == 1
    command, timeout_ms = commands[0]
    assert Path(command.program) == paths["yt-dlp"].resolve()
    deno_index = command.arguments.index("--js-runtimes")
    assert command.arguments[deno_index + 1] == f"deno:{paths['deno'].resolve()}"
    assert timeout_ms == 90_000
    assert backend._coordinator._settings_provider().advanced.yt_dlp_path == command.program
    backend.prepareExit()


def test_development_data_override_contains_all_runtime_state(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    data = tmp_path / "用户数据"

    assert backend._settings_service.path == data / "settings.json"
    assert backend._database.path == data / "mediadock.db"
    assert backend._settings_model.general.download_directory == str(data / "downloads")
    assert backend._settings_model.advanced.archive_directory == str(data / "archives")
    assert all((data / name).is_dir() for name in ("archives", "cache", "downloads"))
    assert (data / "settings.json").is_file()
    backend.prepareExit()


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


@pytest.mark.parametrize("status", [TaskStatus.COMPLETED, TaskStatus.SKIPPED])
def test_redownload_creates_forced_copy_without_mutating_terminal_task(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: TaskStatus,
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    old_output_directory = tmp_path / "旧下载目录"
    current_output_directory = tmp_path / "当前下载目录"
    old_output_directory.mkdir()
    current_output_directory.mkdir()
    backend.setCurrentDownloadDirectory(str(current_output_directory))
    original_options = {
        "archive_enabled": True,
        "archive_path": str(tmp_path / "archives" / "archive_youtube.txt"),
        "custom_format": "bv*+ba/b",
        "metadata": {"title": "原始标题", "uploader": "作者",
                     "selected_formats": {"format_id": "137+140", "height": 1080}},
    }
    backend._queue.enqueue(
        DownloadTask(
            id="terminal-redownload",
            url="https://www.youtube.com/watch?v=redownload",
            site=SiteType.YOUTUBE,
            title="原始标题",
            media_title="原始标题",
            thumbnail_url="https://example.test/thumb.jpg",
            author="作者",
            quality="2160p",
            container="mp4",
            proxy_mode="direct",
            cookie_mode="firefox",
            cookie_file="",
            kind=TaskKind.SINGLE,
            total_items=1,
            resolution="2160p",
            output_path=str(old_output_directory),
            final_filepath=str(old_output_directory / "old.mkv"),
            expected_filename=str(old_output_directory / "old.part"),
            status=status,
            raw_options=original_options,
        )
    )
    # Keep this regression test at the queue boundary; the real scheduler still
    # starts the new task through the same ``enqueue(start=True)`` path.
    monkeypatch.setattr(backend._queue.queue_for("video"), "pump", lambda: [])

    backend.redownloadTask("terminal-redownload")

    tasks = backend._queue.tasks
    assert len(tasks) == 2
    original = next(task for task in tasks if task["id"] == "terminal-redownload")
    redownload = next(task for task in tasks if task["id"] != "terminal-redownload")
    assert original["status"] == status.value
    assert original["final_filepath"].endswith("old.mkv")
    assert redownload["status"] == "pending"
    assert redownload["id"] != original["id"]
    assert redownload["url"] == original["url"]
    for key in (
        "site",
        "title",
        "media_title",
        "thumbnail_url",
        "author",
        "quality",
        "container",
        "proxy_mode",
        "cookie_mode",
        "kind",
        "total_items",
        "resolution",
    ):
        assert redownload[key] == original[key]
    assert original["output_path"] == str(old_output_directory)
    assert redownload["output_path"] == str(current_output_directory)
    assert redownload["raw_options"]["metadata"] == {"title": "原始标题", "uploader": "作者"}
    assert original["raw_options"]["metadata"]["selected_formats"]["height"] == 1080
    assert redownload["raw_options"]["force_redownload"] is True
    assert redownload["final_filepath"] == ""
    assert redownload["expected_filename"] == ""

    command = CommandBuilder(backend._current_settings()).build(
        DownloadTask.from_dict(redownload)
    )
    output_argument = command[command.index("-P") + 1]
    assert output_argument == str(current_output_directory)
    assert "--no-download-archive" in command
    assert "--download-archive" not in command
    backend.prepareExit()


def test_redownload_start_failure_keeps_error_toast_visible(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    try:
        old_output_directory = tmp_path / "旧下载目录"
        old_output_directory.mkdir()
        blocking_file = tmp_path / "current-download-path-is-a-file"
        blocking_file.touch()
        backend.setCurrentDownloadDirectory(str(blocking_file / "downloads"))
        backend._queue.enqueue(
            DownloadTask(
                id="terminal-redownload-start-failure",
                url="https://example.com/redownload-start-failure",
                site=SiteType.GENERIC,
                title="重新下载目录失败",
                output_path=str(old_output_directory),
                status=TaskStatus.COMPLETED,
            )
        )
        toasts: list[tuple[str, str]] = []
        backend.toastRequested.connect(lambda message, kind: toasts.append((message, kind)))

        backend.redownloadTask("terminal-redownload-start-failure")

        copy = backend._queue.tasks[-1]
        assert copy["id"] != "terminal-redownload-start-failure"
        assert copy["status"] == "failed"
        assert toasts and toasts[-1][1] == "error"
        assert all(kind != "info" for _message, kind in toasts)
        assert backend.statusMessage == toasts[-1][0]
    finally:
        backend.prepareExit()


def test_redownload_keeps_distinct_qml_delegate_identity_and_progress(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mediadock.app import dispose_qml_engine

    def delegate_for(item: QObject) -> QObject | None:
        current: QObject | None = item
        while current is not None:
            if current.property("taskId") is not None:
                return current
            current = current.parent()
        return None

    def visual_items(item: QObject) -> list[QObject]:
        items = [item]
        for child in item.childItems():  # type: ignore[attr-defined]
            items.extend(visual_items(child))
        return items

    backend = make_backend(tmp_path, monkeypatch)
    engine = QQmlApplicationEngine()
    engine.setInitialProperties({"backend": backend})
    qml = Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "Main.qml"
    old_id = "qml-redownload-old"
    try:
        backend._queue.enqueue(
            DownloadTask(
                id=old_id,
                url="https://example.com/qml-redownload",
                media_title="旧任务",
                status=TaskStatus.COMPLETED,
                progress=100.0,
            )
        )
        backend._coordinator.start_task = lambda _task: True  # type: ignore[method-assign]
        engine.load(QUrl.fromLocalFile(str(qml)))
        settle_qt_events(qapp)

        list_views = [
            item
            for item in visual_items(engine.rootObjects()[0].property("contentItem"))
            if item.objectName() == "videoTaskList"
        ]
        assert len(list_views) == 1
        list_views[0].setProperty("reuseItems", True)

        old_delegate = next(
            delegate
            for delegate in (
                delegate_for(item)
                for item in visual_items(engine.rootObjects()[0].property("contentItem"))
                if item.objectName() == "taskMediaTitle"
            )
            if delegate is not None and str(delegate.property("taskId")) == old_id
        )
        old_delegate.findChild(QObject, "taskMoreButton").click()
        settle_qt_events(qapp)
        redownload_button = old_delegate.findChild(QObject, "taskRedownloadButton")
        redownload_button.click()
        settle_qt_events(qapp)
        new_id = next(
            str(task["id"])
            for task in backend._queue.tasks
            if str(task["id"]) != old_id
        )
        delegates_after_insert: dict[str, QObject] = {}
        for title in visual_items(engine.rootObjects()[0].property("contentItem")):
            if title.objectName() != "taskMediaTitle":
                continue
            delegate = delegate_for(title)
            if delegate is not None:
                delegates_after_insert[str(delegate.property("taskId"))] = delegate
        assert set(delegates_after_insert) == {old_id, new_id}
        assert float(delegates_after_insert[old_id].property("progress")) == pytest.approx(100.0)
        assert float(delegates_after_insert[new_id].property("progress")) == pytest.approx(0.0)
        backend._queue.update_progress(new_id, progress=37.0)
        settle_qt_events(qapp)

        visual_root = engine.rootObjects()[0].property("contentItem")
        delegates: dict[str, QObject] = {}
        for title in visual_items(visual_root):
            if title.objectName() != "taskMediaTitle":
                continue
            delegate = delegate_for(title)
            if delegate is not None:
                delegates[str(delegate.property("taskId"))] = delegate

        assert set(delegates) == {old_id, new_id}
        assert float(delegates[new_id].property("y")) < float(
            delegates[old_id].property("y")
        )
        assert float(delegates[old_id].property("progress")) == pytest.approx(100.0)
        assert float(delegates[new_id].property("progress")) == pytest.approx(37.0)
        assert str(delegates[new_id].property("status")) == "downloading"
        for task_id, expected in ((old_id, 100.0), (new_id, 37.0)):
            progress_bars = [
                item
                for item in visual_items(delegates[task_id])
                if item.property("from") == 0 and item.property("to") == 100
            ]
            assert len(progress_bars) == 1
            assert float(progress_bars[0].property("value")) == pytest.approx(expected)
    finally:
        backend.prepareExit()
        dispose_qml_engine(engine)


def test_open_task_file_and_folder_use_exact_final_filepath(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    output_directory = tmp_path / "下载目录"
    output_directory.mkdir()
    final_file = output_directory / "FFmpeg 清理后的文件名 (2).mkv"
    final_file.write_bytes(b"fixture")
    guessed_file = output_directory / "媒体标题.mkv"
    opened: list[QUrl] = []
    monkeypatch.setattr(
        QDesktopServices,
        "openUrl",
        lambda url: opened.append(url) or True,
    )
    backend._queue.enqueue(
        DownloadTask(
            id="open-final",
            url="https://example.com/video",
            media_title="媒体标题",
            expected_filename=str(guessed_file),
            final_filepath=str(final_file),
            output_path=str(output_directory),
            status=TaskStatus.COMPLETED,
        )
    )

    backend.openTaskFile("open-final")
    backend.openTaskFolder("open-final")
    qapp.processEvents()

    assert [Path(url.toLocalFile()) for url in opened] == [
        final_file,
        final_file.parent,
    ]
    assert guessed_file not in [Path(url.toLocalFile()) for url in opened]
    backend.prepareExit()


def test_completed_task_file_state_refreshes_without_persisting(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    present = tmp_path / "present.mkv"
    missing = tmp_path / "missing.mkv"
    present.write_bytes(b"present")
    try:
        backend._queue.enqueue(
            DownloadTask(
                id="present-file",
                url="https://example.com/present",
                status=TaskStatus.COMPLETED,
                final_filepath=str(present),
            )
        )
        backend._queue.enqueue(
            DownloadTask(
                id="missing-file",
                url="https://example.com/missing",
                status=TaskStatus.COMPLETED,
                final_filepath=str(missing),
            )
        )
        qapp.processEvents()
        assert backend.taskModel.task("present-file")["file_exists"] is True
        assert backend.taskModel.task("missing-file")["file_exists"] is False
        assert "file_exists" not in backend._queue.get_task("present-file")

        missing.write_bytes(b"restored")
        backend.refreshTaskFileStates()
        assert backend.taskModel.task("present-file")["file_exists"] is True
        assert backend.taskModel.task("missing-file")["file_exists"] is True
    finally:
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
        settle_qt_events(qapp)
        assert engine.rootObjects(), "Main.qml did not create an ApplicationWindow"

        root = engine.rootObjects()[0]
        settings_dialog = root.findChild(QObject, "settingsDialog")
        assert settings_dialog is not None
        settings_navigation = root.findChild(QObject, "settingsNavigation")
        tool_updates_page = root.findChild(QObject, "toolUpdatesPage")
        assert settings_navigation is not None
        assert tool_updates_page is not None
        settings_dialog.open()
        settings_dialog.setProperty("screenBounds", {"width": 800, "height": 650})
        settings_dialog.resize(800, 650)
        settings_navigation.setProperty("currentIndex", 5)
        backend.toggleTheme()
        settle_qt_events(qapp)
        assert tool_updates_page.property("visible") is True
        settings_dialog.close()

        final_path = tmp_path / "视频" / "清理后的真实文件名 (1).mkv"
        backend._queue.enqueue(
            DownloadTask(
                id="completed-card",
                url="https://www.bilibili.com/video/BV1xx411c7mD",
                media_title="yt-dlp 返回的视频真实标题",
                thumbnail_url=QUrl.fromLocalFile(
                    str(tmp_path / "不存在的缩略图.jpg")
                ).toString(),
                expected_filename=str(tmp_path / "视频" / "预期文件.webm"),
                final_filepath=str(final_path),
                status=TaskStatus.COMPLETED,
                output_path=str(tmp_path / "视频"),
            )
        )
        settle_qt_events(qapp)
        assert backend.taskModel.rowCount() == 1
        visual_root = root.property("contentItem")

        def find_visual(item: QObject, name: str) -> QObject | None:
            if item.objectName() == name:
                return item
            for child in item.childItems():  # type: ignore[attr-defined]
                found = find_visual(child, name)
                if found is not None:
                    return found
            return None

        title_item = find_visual(visual_root, "taskMediaTitle")
        filename_item = find_visual(visual_root, "taskFilenameText")
        thumbnail_item = find_visual(visual_root, "taskThumbnailImage")
        placeholder_item = find_visual(visual_root, "taskThumbnailPlaceholder")
        more_button = find_visual(visual_root, "taskMoreButton")
        more_button.click()
        settle_qt_events(qapp)
        open_file_button = more_button.findChild(QObject, "taskOpenFileButton")
        redownload_button = more_button.findChild(QObject, "taskRedownloadButton")
        missing_warning = find_visual(visual_root, "taskFileMissingWarning")
        assert title_item is not None
        assert title_item.property("text") == "yt-dlp 返回的视频真实标题"
        assert filename_item is not None
        assert filename_item.property("text") == final_path.name
        assert thumbnail_item is not None
        assert Path(thumbnail_item.property("source").toLocalFile()).name == (
            "不存在的缩略图.jpg"
        )
        assert placeholder_item is not None and placeholder_item.property("visible")
        assert open_file_button is not None and open_file_button.property("visible")
        assert not bool(open_file_button.property("enabled"))
        assert redownload_button is not None and redownload_button.property("visible")
        assert redownload_button.property("enabled")
        assert missing_warning is not None and missing_warning.property("visible")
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


def test_main_footer_omits_total_speed_and_keeps_activity_and_disk_bindings() -> None:
    main_qml = (
        Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "Main.qml"
    ).read_text(encoding="utf-8")

    assert "总速度" not in main_qml
    assert "backend.totalSpeed" not in main_qml
    assert "backend.activeCount" in main_qml
    assert "backend.diskFreeText" in main_qml


def test_tool_updates_page_layout_scrolls_at_small_size_and_stays_stable(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mediadock.app import dispose_qml_engine

    def settle() -> None:
        settle_qt_events(qapp)

    def geometry_in(item: QObject, target: QObject) -> tuple[float, float, float, float]:
        point = item.mapToItem(target, QPointF(0, 0))  # type: ignore[attr-defined]
        return (
            float(point.x()),
            float(point.y()),
            float(item.property("width")),
            float(item.property("height")),
        )

    def find_visual_item(item: QObject, object_name: str) -> QObject | None:
        if item.objectName() == object_name:
            return item
        for child in item.childItems():  # type: ignore[attr-defined]
            found = find_visual_item(child, object_name)
            if found is not None:
                return found
        return None

    def overlaps(first: tuple[float, float, float, float], second: tuple[float, float, float, float]) -> bool:
        left, top, width, height = first
        other_left, other_top, other_width, other_height = second
        return (
            max(left, other_left) < min(left + width, other_left + other_width) - 1
            and max(top, other_top) < min(top + height, other_top + other_height) - 1
        )

    backend = make_backend(tmp_path, monkeypatch)
    engine = QQmlApplicationEngine()
    warnings: list[str] = []
    qt_messages: list[str] = []
    previous_handler = qInstallMessageHandler(
        lambda kind, _context, message: qt_messages.append(message)
        if kind in {QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg}
        else None
    )
    engine.warnings.connect(lambda items: warnings.extend(item.toString() for item in items))
    original_font = QFont(qapp.font())
    scaled_font = QFont(original_font)
    if original_font.pointSizeF() > 0:
        scaled_font.setPointSizeF(original_font.pointSizeF() * 1.25)
    elif original_font.pixelSize() > 0:
        scaled_font.setPixelSize(round(original_font.pixelSize() * 1.25))
    qapp.setFont(scaled_font)
    engine.setInitialProperties({"backend": backend})
    qml = Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "Main.qml"

    try:
        engine.load(QUrl.fromLocalFile(str(qml)))
        settle()
        assert engine.rootObjects(), "Main.qml did not create an ApplicationWindow"
        window = engine.rootObjects()[0]
        window.setProperty("width", 800)
        window.setProperty("height", 650)

        settings_dialog = window.findChild(QObject, "settingsDialog")
        navigation = window.findChild(QObject, "settingsNavigation")
        assert settings_dialog is not None
        assert navigation is not None
        settings_dialog.open()
        navigation.setProperty("currentIndex", 5)
        settle()

        page = window.findChild(QObject, "toolUpdatesPage")
        preferences = window.findChild(QObject, "toolUpdatePreferences")
        scroll = window.findChild(QObject, "toolUpdatesScroll")
        content = window.findChild(QObject, "toolUpdatesContent")
        footer = window.findChild(QObject, "settingsActionBar")
        body = window.findChild(QObject, "settingsBody")
        assert all(item is not None for item in (page, preferences, scroll, content, footer, body))
        assert float(content.property("width")) <= float(scroll.property("availableWidth")) + 1
        assert float(scroll.property("width")) <= float(page.property("width")) + 1

        groups = [
            window.findChild(QObject, "toolStartupCheck"),
            window.findChild(QObject, "toolAutoInstallCheck"),
            window.findChild(QObject, "toolChannelGroup"),
        ]
        assert all(group is not None for group in groups)
        narrow_rects = [geometry_in(group, preferences) for group in groups]
        assert len({round(rect[1]) for rect in narrow_rects}) == 2
        for rect in narrow_rects:
            assert rect[0] >= -1
            assert rect[0] + rect[2] <= float(preferences.property("width")) + 1
        assert not any(
            overlaps(first, second)
            for index, first in enumerate(narrow_rects)
            for second in narrow_rects[index + 1 :]
        )
        channel_combo = window.findChild(QObject, "toolChannelCombo")
        assert channel_combo is not None and float(channel_combo.property("width")) >= 112

        window.setProperty("width", 1360)
        window.setProperty("height", 860)
        settings_dialog.setProperty("screenBounds", {"width": 1360, "height": 860})
        settings_dialog.resize(1360, 860)
        settle()
        wide_rects = [geometry_in(group, preferences) for group in groups]
        assert len({round(rect[1]) for rect in wide_rects}) == 1

        window.setProperty("width", 800)
        window.setProperty("height", 650)
        settings_dialog.setProperty("screenBounds", {"width": 800, "height": 650})
        settings_dialog.resize(800, 650)
        settle()
        deno_card = find_visual_item(content, "toolCard_deno")
        assert deno_card is not None
        flickable = scroll.property("contentItem")
        assert flickable is not None
        content_height = float(flickable.property("contentHeight"))
        viewport_height = float(flickable.property("height"))
        maximum_y = max(0.0, content_height - viewport_height)
        assert maximum_y > 0
        flickable.setProperty("contentY", maximum_y)
        settle()
        assert abs(float(flickable.property("contentY")) - maximum_y) <= 2

        deno_y = geometry_in(deno_card, content)[1]
        deno_height = float(deno_card.property("height"))
        target_y = min(maximum_y, max(0.0, deno_y + deno_height - viewport_height + 6))
        flickable.setProperty("contentY", target_y)
        settle()
        deno_in_view = geometry_in(deno_card, scroll)
        assert deno_in_view[1] >= -1
        assert deno_in_view[1] + deno_in_view[3] <= float(scroll.property("height")) - 16 + 1

        window_content = settings_dialog.property("contentItem")
        assert window_content is not None
        scroll_in_dialog = geometry_in(scroll, window_content)
        footer_in_dialog = geometry_in(footer, window_content)
        body_in_dialog = geometry_in(body, window_content)
        assert scroll_in_dialog[1] + scroll_in_dialog[3] <= footer_in_dialog[1] + 1
        assert body_in_dialog[1] + body_in_dialog[3] <= footer_in_dialog[1] + 1
        assert float(scroll.property("bottomPadding")) >= 16

        service = backend._tool_updates
        record = service._records["yt-dlp"]
        record.path = "C:/Users/example/" + "very-long-directory/" * 8 + "yt-dlp.exe"
        snapshots: list[tuple[float, float, float]] = []
        progress_opacity: list[float] = []
        for status, message in (
            (ToolUpdateStatus.CHECKING, "正在检查版本"),
            (ToolUpdateStatus.UP_TO_DATE, "当前版本已是最新"),
            (ToolUpdateStatus.NOT_INSTALLED, "未找到可执行文件"),
            (ToolUpdateStatus.UPDATE_FAILED, "更新失败：" + "较长的错误说明" * 12),
        ):
            record.status = status
            record.message = message
            service._operation = "check" if status is ToolUpdateStatus.CHECKING else ""
            service.stateChanged.emit()
            service.toolsChanged.emit()
            settle()
            settle()
            card = find_visual_item(content, "toolCard_yt-dlp")
            actions = find_visual_item(card, "toolActions_yt-dlp") if card is not None else None
            progress_area = find_visual_item(card, "toolProgressArea_yt-dlp") if card is not None else None
            progress = find_visual_item(card, "toolProgress_yt-dlp") if card is not None else None
            assert all(item is not None for item in (card, actions, progress_area, progress))
            action_rect = geometry_in(actions, card)
            progress_rect = geometry_in(progress_area, card)
            snapshots.append((float(card.property("height")), action_rect[1], progress_rect[1]))
            progress_opacity.append(float(progress.property("opacity")))

        for component in range(3):
            values = [snapshot[component] for snapshot in snapshots]
            assert max(values) - min(values) <= 1
        assert progress_opacity[0] == pytest.approx(1)
        assert progress_opacity[1:] == pytest.approx([0, 0, 0])
    finally:
        qapp.setFont(original_font)
        backend.prepareExit()
        dispose_qml_engine(engine)
        settle()
        qInstallMessageHandler(previous_handler)

    critical_markers = (
        "TypeError",
        "ReferenceError",
        "Cannot read property",
        "Cannot call method",
        "Cannot assign",
        "Unable to assign",
        "Binding loop",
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


def test_save_settings_preserves_unset_bilibili_override_when_global_changes(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    try:
        assert backend._settings_model.cookies.bilibili_mode is None
        assert backend.saveSettings(
            {
                "youtubeCookie": "none",
                # The dialog still contains the previously inherited Firefox
                # value while the global setting is changed to none.
                "bilibiliCookie": "firefox",
            }
        ) is True
        model = backend._settings_service.load_model()
        assert model.cookies.bilibili_mode is None
        assert model.cookies.mode_for(SiteType.BILIBILI).value == "none"
    finally:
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


def _capture_analysis_calls(
    backend: AppBackend, monkeypatch: pytest.MonkeyPatch
) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(backend, "_proxy_available_now", lambda: True)
    monkeypatch.setattr(
        backend._analyzer,
        "analyze",
        lambda url, **_kwargs: calls.append(url),
    )
    return calls


def _complete_analysis(backend: AppBackend, title: str, media_id: str) -> None:
    backend._analysis_completed(
        {
            "title": title,
            "media_id": media_id,
            "video_id": media_id,
            "thumbnail_url": f"https://images.example.test/{media_id}.jpg",
            "thumbnail": f"https://images.example.test/{media_id}.jpg",
            "uploader": f"Uploader {media_id}",
            "author": f"Uploader {media_id}",
            "uploader_id": f"channel-{media_id}",
            "duration": 62,
            "webpage_url": f"https://example.com/watch/{media_id}",
            "site": "generic",
            "media_type": "video",
            "video_count": 1,
        }
    )


def test_valid_url_auto_analyzes_once_after_exact_debounce(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    calls = _capture_analysis_calls(backend, monkeypatch)

    backend.scheduleAnalysis("https://example.com/watch/a", "")
    QTest.qWait(450)
    qapp.processEvents()
    assert calls == []
    QTest.qWait(100)
    qapp.processEvents()

    assert calls == ["https://example.com/watch/a"]
    assert backend.autoAnalyzeDebounceMs == 500
    backend.prepareExit()


def test_auto_analysis_debounce_only_starts_the_final_url(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    calls = _capture_analysis_calls(backend, monkeypatch)

    backend.scheduleAnalysis("https://example.com/watch/a", "")
    QTest.qWait(180)
    backend.scheduleAnalysis("https://example.com/watch/b", "")
    QTest.qWait(180)
    backend.scheduleAnalysis("https://example.com/watch/c", "")
    QTest.qWait(550)
    qapp.processEvents()

    assert calls == ["https://example.com/watch/c"]
    backend.prepareExit()


def test_stale_analysis_result_is_ignored_and_latest_url_controls_ui(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(backend._thumbnail_cache, "fetch", lambda _url: None)
    calls = _capture_analysis_calls(backend, monkeypatch)
    url_a = "https://example.com/watch/a"
    url_b = "https://example.com/watch/b"

    backend.scheduleAnalysis(url_a, "")
    QTest.qWait(550)
    backend.scheduleAnalysis(url_b, "")
    QTest.qWait(550)
    assert calls == [url_a]

    _complete_analysis(backend, "Title A", "a")
    assert calls == [url_a, url_b]
    assert backend.analysisResult == {}

    _complete_analysis(backend, "Title B", "b")
    assert backend.analysisResult["title"] == "Title B"
    assert backend.analysisResult["sourceUrl"] == url_b
    backend.prepareExit()


def test_same_successful_url_does_not_repeat_auto_analysis_but_manual_can_force(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(backend._thumbnail_cache, "fetch", lambda _url: None)
    calls = _capture_analysis_calls(backend, monkeypatch)
    url = "https://example.com/watch/same"

    backend.scheduleAnalysis(url, "")
    QTest.qWait(550)
    _complete_analysis(backend, "Same", "same")
    backend.scheduleAnalysis(url, "")
    QTest.qWait(550)
    assert calls == [url]

    backend.analyze(url, "")
    assert calls == [url, url]
    backend.prepareExit()


@pytest.mark.parametrize("url", ["", "https://youtu"])
def test_empty_or_incomplete_url_does_not_auto_analyze(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    url: str,
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    calls = _capture_analysis_calls(backend, monkeypatch)

    backend.scheduleAnalysis(url, "")
    QTest.qWait(550)
    qapp.processEvents()

    assert calls == []
    backend.prepareExit()


def test_clearing_url_resets_successful_analysis_ui_immediately(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(backend._thumbnail_cache, "fetch", lambda _url: None)
    _capture_analysis_calls(backend, monkeypatch)
    url = "https://example.com/watch/reset"
    backend.analyze(url, "")
    _complete_analysis(backend, "Reset me", "reset")
    assert backend.analysisResult["title"] == "Reset me"

    backend.scheduleAnalysis("", "")

    assert backend.analysisResult == {}
    assert backend.analysisBusy is False
    backend.prepareExit()


def test_matching_analysis_metadata_is_present_on_the_initial_task_row(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(backend._thumbnail_cache, "fetch", lambda _url: None)
    _capture_analysis_calls(backend, monkeypatch)
    url = "https://example.com/watch/metadata"
    backend.analyze(url, "")
    _complete_analysis(backend, "Analyzed title", "metadata")

    backend.addDownload(
        url,
        False,
        "原始最高",
        "MKV",
        str(tmp_path / "视频"),
        False,
        "direct",
        "",
    )
    qapp.processEvents()

    task = backend._queue.tasks[0]
    metadata = task["raw_options"]["metadata"]
    assert task["title"] == "Analyzed title"
    assert task["thumbnail_url"] == "https://images.example.test/metadata.jpg"
    assert task["author"] == "Uploader metadata"
    assert task["site"] == "generic"
    assert metadata["media_id"] == "metadata"
    assert metadata["uploader_id"] == "channel-metadata"
    assert metadata["webpage_url"] == "https://example.com/watch/metadata"
    cached_thumbnail = QUrl.fromLocalFile(
        str(tmp_path / "用户数据" / "cache" / "metadata.jpg")
    ).toString()
    backend._thumbnail_ready(
        "https://images.example.test/metadata.jpg", cached_thumbnail
    )
    cached_task = backend._queue.tasks[0]
    assert cached_task["thumbnail"] == cached_thumbnail
    assert cached_task["thumbnail_url"] == "https://images.example.test/metadata.jpg"
    backend.prepareExit()


def test_analysis_metadata_identity_never_crosses_to_another_url(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(backend._thumbnail_cache, "fetch", lambda _url: None)
    _capture_analysis_calls(backend, monkeypatch)
    url_a = "https://example.com/watch/a"
    url_b = "https://example.com/watch/b"
    backend.analyze(url_a, "")
    _complete_analysis(backend, "Title A", "a")

    backend.addDownload(
        url_b,
        False,
        "原始最高",
        "MKV",
        str(tmp_path / "视频"),
        False,
        "direct",
        "",
    )

    task = backend._queue.tasks[0]
    assert task["title"] == "example.com"
    assert task["author"] == ""
    assert task["raw_options"]["metadata"].get("media_id") in {None, ""}
    backend.prepareExit()


def test_direct_download_before_analysis_keeps_fallback_available(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = make_backend(tmp_path, monkeypatch)
    url = "https://example.com/watch/direct"

    backend.addDownload(
        url,
        False,
        "原始最高",
        "MKV",
        str(tmp_path / "视频"),
        False,
        "direct",
        "",
    )

    assert backend.taskModel.rowCount() == 1
    assert backend._queue.tasks[0]["title"] == "example.com"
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
