from __future__ import annotations

import os
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from mediadock.core.analyzer import MediaAnalyzer
from mediadock.core.downloader import Downloader
from mediadock.core.process_manager import ProcessManager, ProcessSpec
from mediadock.core.command_builder import ProcessCommand
from mediadock.models.settings import AppSettings
from mediadock.services.download_coordinator import DownloadCoordinator
from mediadock.services.task_queue import TaskQueue
from mediadock.ui.task_model import TaskListModel


HELPER = Path(__file__).parent / "helpers" / "fake_ytdlp.py"


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def wait_for_signal(start, connect, timeout_ms: int = 5000):
    loop = QEventLoop()
    received: list[tuple] = []

    def done(*args):
        received.append(args)
        loop.quit()

    connect(done)
    QTimer.singleShot(timeout_ms, loop.quit)
    start()
    loop.exec()
    return received


@pytest.mark.parametrize(
    ("mode", "expected_items"),
    [("single", 1), ("playlist", 2)],
)
def test_actual_qprocess_download_simulation(
    qapp: QApplication, mode: str, expected_items: int
) -> None:
    downloader = Downloader(sys.executable)
    progress: list[dict] = []
    info: list[dict] = []
    failures: list[tuple] = []
    downloader.progressUpdated.connect(lambda _task_id, value: progress.append(value))
    downloader.infoReceived.connect(lambda _task_id, value: info.append(value))
    downloader.downloadFailed.connect(lambda *args: failures.append(args))

    completed = wait_for_signal(
        lambda: downloader.start_download(
            f"task-{mode}",
            sys.executable,
            [str(HELPER), mode],
            url="https://example.com/demo",
        ),
        downloader.downloadCompleted.connect,
    )
    assert completed
    assert not failures
    assert len([item for item in info if item.get("event") == "after_move"]) == expected_items
    assert any(item.get("percent") == pytest.approx(50.0) for item in progress)
    assert completed[0][1].endswith(".mkv")


def test_actual_qprocess_streams_mixed_delimiters_and_partial_progress(
    qapp: QApplication,
) -> None:
    downloader = Downloader(sys.executable)
    progress: list[dict] = []
    failures: list[tuple] = []
    downloader.progressUpdated.connect(lambda _task_id, value: progress.append(value))
    downloader.downloadFailed.connect(lambda *args: failures.append(args))

    completed = wait_for_signal(
        lambda: downloader.start_download(
            "task-stream-progress",
            sys.executable,
            [str(HELPER), "stream-progress"],
            url="https://example.com/stream-progress",
        ),
        downloader.downloadCompleted.connect,
    )

    assert completed
    assert not failures
    assert [item["percent"] for item in progress] == pytest.approx(
        [10.0, 25.0, 50.0, 75.0, 100.0]
    )
    assert progress[0]["raw"]["channel"] == "stdout"
    assert progress[1]["raw"]["channel"] == "stderr"
    assert progress[2]["effective_total_bytes"] == 1000
    assert progress[2]["speed"] is None
    assert progress[2]["eta"] is None
    assert progress[3]["raw"]["channel"] == "stderr"
    assert progress[-1]["percent"] == pytest.approx(100.0)


def _wait_for_terminal_downloader(downloader: Downloader, start) -> list[tuple]:
    loop = QEventLoop()
    terminal: list[tuple] = []

    def done(kind: str, *args) -> None:
        terminal.append((kind, *args))
        loop.quit()

    downloader.downloadSkipped.connect(lambda *args: done("skipped", *args))
    downloader.downloadCompleted.connect(lambda *args: done("completed", *args))
    downloader.downloadFailed.connect(lambda *args: done("failed", *args))
    QTimer.singleShot(5000, loop.quit)
    start()
    loop.exec()
    return terminal


def test_archive_skip_exit_zero_maps_to_skipped(
    qapp: QApplication,
) -> None:
    downloader = Downloader(sys.executable)
    terminal = _wait_for_terminal_downloader(
        downloader,
        lambda: downloader.start_download(
            "task-archive-skip",
            sys.executable,
            [str(HELPER), "archive-skip"],
            url="https://example.com/archive-skip",
        ),
    )

    assert terminal == [("skipped", "task-archive-skip")]
    assert downloader.state == "skipped"


def test_archive_skip_updates_task_status(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = AppSettings()
    settings.general.download_directory = str(tmp_path / "downloads")
    settings.network.youtube_require_proxy = False
    settings.advanced.archive_enabled = False

    class ArchiveSkipBuilder:
        def __init__(self, _settings: AppSettings) -> None:
            pass

        def build_process_command(self, _task) -> ProcessCommand:
            return ProcessCommand(
                program=sys.executable,
                arguments=(str(HELPER), "archive-skip"),
            )

    monkeypatch.setattr(
        "mediadock.services.download_coordinator.CommandBuilder",
        ArchiveSkipBuilder,
    )

    coordinator = DownloadCoordinator(lambda: settings)
    queue = TaskQueue(process_manager=coordinator, restore=False)
    coordinator.set_queue(queue)
    terminal: list[tuple[str, str]] = []
    loop = QEventLoop()

    def on_queue_event(event: str, task: dict) -> None:
        if event in {"skipped", "completed", "failed"}:
            terminal.append((event, str(task.get("status"))))
            loop.quit()

    queue.subscribe(on_queue_event)
    try:
        queue.enqueue(
            {
                "id": "task-archive-status",
                "url": "https://example.com/archive-status",
                "site": "generic",
                "title": "Archive status fixture",
                "output_path": str(tmp_path / "downloads"),
                "proxy_mode": "direct",
                "cookie_mode": "none",
            },
            start=True,
        )
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        assert terminal == [("skipped", "skipped")]
        assert queue.get_task("task-archive-status")["status"] == "skipped"
    finally:
        coordinator.close()


def test_exit_zero_without_after_move_is_not_completed(
    qapp: QApplication,
) -> None:
    downloader = Downloader(sys.executable)
    terminal = _wait_for_terminal_downloader(
        downloader,
        lambda: downloader.start_download(
            "task-silent-success",
            sys.executable,
            [str(HELPER), "silent-success"],
            url="https://example.com/silent-success",
        ),
    )

    assert terminal and terminal[0][0] == "failed"
    assert terminal[0][1] == "task-silent-success"
    assert terminal[0][2] == "download_incomplete"
    assert downloader.state == "failed"


def test_real_bare_na_progress_reaches_model_before_process_finishes(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise QProcess -> Downloader -> coordinator -> queue -> model live.

    The command-builder seam only substitutes the test helper executable; all
    process, framing, parser, coordinator and model code remains real.  The
    assertion deliberately runs after the third timed record, before the child
    emits its finished record.
    """

    settings = AppSettings()
    settings.general.download_directory = str(tmp_path / "downloads")
    settings.network.youtube_require_proxy = False
    settings.advanced.archive_enabled = False

    class TimedHelperBuilder:
        def __init__(self, _settings: AppSettings) -> None:
            pass

        def build_process_command(self, _task) -> ProcessCommand:
            return ProcessCommand(
                program=sys.executable,
                arguments=(str(HELPER), "timed-bare-na"),
            )

    monkeypatch.setattr(
        "mediadock.services.download_coordinator.CommandBuilder",
        TimedHelperBuilder,
    )

    coordinator = DownloadCoordinator(lambda: settings)
    queue = TaskQueue(process_manager=coordinator, restore=False)
    coordinator.set_queue(queue)
    model = TaskListModel()
    completed = False
    model_values: list[tuple[float, str, str]] = []
    reached_pre_finish = False
    loop = QEventLoop()

    def on_queue_event(event: str, task: dict) -> None:
        nonlocal completed
        model.apply_event(event, task)
        if event == "completed":
            completed = True

    queue.subscribe(on_queue_event)

    def on_model_changed(*_args) -> None:
        nonlocal reached_pre_finish
        if model.rowCount() != 1:
            return
        index = model.index(0, 0)
        values = (
            float(model.data(index, model.ProgressRole) or 0.0),
            str(model.data(index, model.SpeedRole) or ""),
            str(model.data(index, model.EtaRole) or ""),
        )
        if values[0] <= 0.0:
            return
        model_values.append(values)
        if len(set(model_values)) >= 3:
            reached_pre_finish = not completed and coordinator.is_running("timed-bare-na")
            loop.quit()

    model.dataChanged.connect(on_model_changed)
    queue.enqueue(
        {
            "id": "timed-bare-na",
            "url": "https://example.com/timed-bare-na",
            "site": "generic",
            "title": "Timed bare NA fixture",
            "media_title": "Timed bare NA fixture",
            "output_path": str(tmp_path / "downloads"),
            "status": "pending",
            "proxy_mode": "direct",
            "cookie_mode": "none",
        }
    )

    try:
        queue.pump()
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        assert reached_pre_finish, (model_values, queue.tasks, completed)
        assert not completed
        assert len(set(model_values)) >= 3
        assert coordinator.is_running("timed-bare-na")

        # Let the child finish normally so the test leaves no live QProcess.
        finish_loop = QEventLoop()
        queue.subscribe(
            lambda event, _task: finish_loop.quit() if event == "completed" else None
        )
        QTimer.singleShot(5000, finish_loop.quit)
        finish_loop.exec()
        assert completed
    finally:
        coordinator.close()


def test_two_stage_video_audio_progress_is_aggregated_before_reaching_model(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A completed video component must not make the whole task 100 percent."""

    settings = AppSettings()
    settings.general.download_directory = str(tmp_path / "downloads")
    settings.network.youtube_require_proxy = False
    settings.advanced.archive_enabled = False

    class TwoStageBuilder:
        def __init__(self, _settings: AppSettings) -> None:
            pass

        def build_process_command(self, _task) -> ProcessCommand:
            return ProcessCommand(
                program=sys.executable,
                arguments=(str(HELPER), "two-stage-components"),
            )

    monkeypatch.setattr(
        "mediadock.services.download_coordinator.CommandBuilder",
        TwoStageBuilder,
    )

    coordinator = DownloadCoordinator(lambda: settings)
    queue = TaskQueue(process_manager=coordinator, restore=False)
    coordinator.set_queue(queue)
    model = TaskListModel()
    downloader_progress: list[dict] = []
    completed = False
    loop = QEventLoop()

    def on_queue_event(event: str, task: dict) -> None:
        nonlocal completed
        model.apply_event(event, task)
        if event == "completed":
            completed = True
            loop.quit()

    queue.subscribe(on_queue_event)
    queue.enqueue(
        {
            "id": "two-stage-components",
            "url": "https://example.com/two-stage-components",
            "site": "generic",
            "title": "Two-stage component fixture",
            "media_title": "Two-stage component fixture",
            "output_path": str(tmp_path / "downloads"),
            "status": "pending",
            "proxy_mode": "direct",
            "cookie_mode": "none",
        }
    )

    try:
        queue.pump()
        coordinator._downloads["two-stage-components"].progressUpdated.connect(
            lambda _task_id, progress: downloader_progress.append(progress)
        )
        QTimer.singleShot(5000, loop.quit)
        loop.exec()

        assert completed
        progress_values = [float(item["percent"]) for item in downloader_progress]
        assert len(progress_values) == 6
        assert progress_values == sorted(progress_values)
        # Video is 1000 / 1200 bytes.  Its finished record is task-level 83.3%,
        # and the following audio 0% record must not reset the bar.
        assert progress_values[2] == pytest.approx(1000 / 1200 * 100)
        assert progress_values[3] == pytest.approx(progress_values[2])
        assert progress_values[2] < 100.0
        assert progress_values[-1] == pytest.approx(100.0)
        assert downloader_progress[2]["status"] == "downloading"
        assert downloader_progress[-1]["status"] == "merging"
        assert [item["downloaded_bytes"] for item in downloader_progress] == [
            0,
            500,
            1_000,
            1_000,
            1_100,
            1_200,
        ]

        index = model.index(0, 0)
        assert model.data(index, TaskListModel.ProgressRole) == pytest.approx(100.0)
        assert model.data(index, TaskListModel.StatusRole) == "completed"
    finally:
        coordinator.close()


def test_process_manager_frames_cr_lf_and_crlf_across_chunks(
    qapp: QApplication,
) -> None:
    manager = ProcessManager()
    stdout: list[str] = []
    stderr: list[str] = []
    manager.rawStdoutLine.connect(stdout.append)
    manager.rawStderrLine.connect(stderr.append)

    stdout_tail = manager._consume_lines("one\rtwo\nthree\r\npartial", "stdout")
    stdout_tail = manager._consume_lines(stdout_tail + "-line\r", "stdout")
    stderr_tail = manager._consume_lines("alpha\r", "stderr")
    stderr_tail = manager._consume_lines(stderr_tail + "beta\n", "stderr")

    assert stdout == ["one", "two", "three", "partial-line"]
    assert stderr == ["alpha", "beta"]
    assert stdout_tail == ""
    assert stderr_tail == ""


@pytest.mark.parametrize(
    ("mode", "expected_count"),
    [("analysis-single", 1), ("analysis-playlist", 2)],
)
def test_actual_qprocess_analysis_simulation(
    qapp: QApplication, mode: str, expected_count: int
) -> None:
    analyzer = MediaAnalyzer(sys.executable)
    failures: list[tuple] = []
    analyzer.analysisFailed.connect(lambda *args: failures.append(args))
    completed = wait_for_signal(
        lambda: analyzer.analyze(
            "https://example.com/demo",
            command=ProcessSpec.create(sys.executable, [str(HELPER), mode]),
        ),
        analyzer.analysisCompleted.connect,
    )
    assert completed
    assert not failures
    result = completed[0][0]
    assert result["video_count"] == expected_count
    assert result["max_resolution"] == 1080
    assert result["title"]
    assert result["media_id"] == "demo"
    assert result["uploader"] == "MediaDock Test"
    assert result["thumbnail_url"] == ""
    assert result["webpage_url"] == "https://example.com/demo"
    assert result["site"] == "Generic"
    assert result["is_playlist"] is (expected_count > 1)


def test_close_stops_a_long_running_qprocess(qapp: QApplication) -> None:
    downloader = Downloader(sys.executable)
    started = wait_for_signal(
        lambda: downloader.start_download(
            "task-long",
            sys.executable,
            [str(HELPER), "long"],
            url="https://example.com/long-running-fixture",
        ),
        downloader.downloadStarted.connect,
    )

    assert started
    assert downloader.is_running

    downloader.close()

    assert not downloader.is_running
