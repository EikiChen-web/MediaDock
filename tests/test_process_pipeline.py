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
from mediadock.core.process_manager import ProcessSpec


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
