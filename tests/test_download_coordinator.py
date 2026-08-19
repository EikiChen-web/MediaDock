from __future__ import annotations

from typing import Any

import pytest

import mediadock.services.download_coordinator as coordinator_module
from mediadock.models.settings import AppSettings
from mediadock.services.database import Database
from mediadock.services.download_coordinator import DownloadCoordinator
from mediadock.services.task_queue import TaskQueue


class FakeSignal:
    def __init__(self) -> None:
        self._callbacks: list[Any] = []

    def connect(self, callback: Any) -> None:
        self._callbacks.append(callback)

    def emit(self, *args: Any) -> None:
        for callback in tuple(self._callbacks):
            callback(*args)


class DeferredStopDownloader:
    """Downloader double whose pause completes only when the test requests it."""

    instances: list["DeferredStopDownloader"] = []

    def __init__(self, _program: str, *, parent: Any = None) -> None:
        del parent
        self.progressUpdated = FakeSignal()
        self.infoReceived = FakeSignal()
        self.statusChanged = FakeSignal()
        self.logLine = FakeSignal()
        self.downloadCompleted = FakeSignal()
        self.downloadFailed = FakeSignal()
        self.downloadSkipped = FakeSignal()
        self.downloadPaused = FakeSignal()
        self.downloadCancelled = FakeSignal()
        self.is_running = False
        self.task_id = ""
        self.pause_calls = 0
        self.cancel_calls = 0
        self.deleted = False
        self.__class__.instances.append(self)

    def start(self, task_id: str, _command: Any, *, url: str = "") -> None:
        del url
        self.task_id = task_id
        self.is_running = True

    def pause(self) -> bool:
        self.pause_calls += 1
        return True

    def cancel(self) -> bool:
        self.cancel_calls += 1
        return True

    def finish_pause(self) -> None:
        self.is_running = False
        self.downloadPaused.emit(self.task_id)

    def deleteLater(self) -> None:
        self.deleted = True


def make_settings(tmp_path) -> AppSettings:
    settings = AppSettings()
    settings.general.download_directory = str(tmp_path / "downloads")
    settings.advanced.archive_directory = str(tmp_path / "archives")
    return settings


def make_task(tmp_path, task_id: str = "task-1") -> dict[str, Any]:
    return {
        "id": task_id,
        "url": "https://www.bilibili.com/video/BV1xx411c7mD",
        "site": "bilibili",
        "status": "pending",
        "title": "Regression fixture",
        "output_path": str(tmp_path / "chosen download directory"),
    }


def test_download_directory_is_not_replaced_by_media_filenames(tmp_path) -> None:
    queue = TaskQueue(Database(tmp_path / "paths.db"), restore=False)
    task = make_task(tmp_path)
    output_directory = task["output_path"]
    queue.enqueue(task)
    coordinator = DownloadCoordinator(lambda: make_settings(tmp_path))
    coordinator.set_queue(queue)

    partial_file = str(tmp_path / "chosen download directory" / "video.part")
    expected_file = str(tmp_path / "chosen download directory" / "video.webm")
    moved_file = str(tmp_path / "chosen download directory" / "video.mkv")
    coordinator._progress(task["id"], {"filename": partial_file})
    coordinator._info(
        task["id"],
        {
            "event": "before_dl",
            "title": "yt-dlp 返回的真实标题",
            "filepath": expected_file,
        },
    )
    before_move = queue.get_task(task["id"])
    assert before_move is not None
    assert before_move["expected_filename"] == expected_file
    assert before_move["media_title"] == "yt-dlp 返回的真实标题"
    assert not before_move.get("final_filepath")
    coordinator._info(
        task["id"],
        {
            "event": "after_move",
            "title": "yt-dlp 返回的真实标题",
            "filepath": moved_file,
            "resolution": "1080p",
        },
    )
    coordinator._completed(task["id"], moved_file)

    saved = queue.get_task(task["id"])
    assert saved is not None
    assert saved["output_path"] == output_directory
    assert saved["filename"] == partial_file
    assert saved["expected_filename"] == expected_file
    assert saved["media_title"] == "yt-dlp 返回的真实标题"
    assert saved["final_filepath"] == moved_file
    assert saved["final_file_path"] == moved_file
    assert saved["status"] == "completed"


def test_playlist_counters_are_mapped_to_queue_item_fields(tmp_path) -> None:
    queue = TaskQueue(Database(tmp_path / "playlist.db"), restore=False)
    task = make_task(tmp_path, "playlist-task")
    queue.enqueue(task)
    coordinator = DownloadCoordinator(lambda: make_settings(tmp_path))
    coordinator.set_queue(queue)

    coordinator._progress(
        task["id"],
        {"percent": 25.0, "playlist_index": 2, "playlist_count": 8},
    )

    saved = queue.get_task(task["id"])
    assert saved is not None
    assert saved["current_item"] == 2
    assert saved["total_items"] == 8
    assert saved["progress"] == pytest.approx(25.0)


def test_download_metadata_backfills_without_empty_regression_and_final_wins(
    tmp_path,
) -> None:
    database_path = tmp_path / "metadata.db"
    queue = TaskQueue(Database(database_path), restore=False)
    task = make_task(tmp_path, "metadata-task")
    task.update(
        {
            "url": "https://example.com/watch/fallback",
            "site": "generic",
            "title": "example.com",
            "media_title": "example.com",
            "author": "",
            "thumbnail_url": "",
            "raw_options": {"metadata": {"webpage_url": task["url"]}},
        }
    )
    queue.enqueue(task)
    coordinator = DownloadCoordinator(lambda: make_settings(tmp_path))
    coordinator.set_queue(queue)

    coordinator._info(
        task["id"],
        {
            "event": "before_dl",
            "title": "BEFORE title",
            "thumbnail_url": "https://images.example.test/before.jpg",
            "uploader": "BEFORE uploader",
            "uploader_id": "before-channel",
            "media_id": "before-id",
            "webpage_url": "https://example.com/watch/before-id",
            "site": "Generic",
        },
    )
    before = queue.get_task(task["id"])
    assert before is not None
    assert before["title"] == "BEFORE title"
    assert before["thumbnail_url"].endswith("before.jpg")
    assert before["author"] == "BEFORE uploader"
    assert before["raw_options"]["metadata"]["media_id"] == "before-id"

    coordinator._info(
        task["id"],
        {
            "event": "before_dl",
            "title": None,
            "thumbnail_url": "",
            "uploader": None,
            "media_id": "",
        },
    )
    unchanged = queue.get_task(task["id"])
    assert unchanged is not None
    assert unchanged["title"] == "BEFORE title"
    assert unchanged["thumbnail_url"].endswith("before.jpg")
    assert unchanged["author"] == "BEFORE uploader"

    coordinator._info(
        task["id"],
        {
            "event": "after_move",
            "title": "Final yt-dlp title",
            "thumbnail_url": "https://images.example.test/final.jpg",
            "uploader": "Final uploader",
            "uploader_id": "final-channel",
            "media_id": "final-id",
            "webpage_url": "https://example.com/watch/final-id",
            "site": "generic",
        },
    )
    final = queue.get_task(task["id"])
    assert final is not None
    assert final["title"] == "Final yt-dlp title"
    assert final["thumbnail_url"].endswith("final.jpg")
    assert final["author"] == "Final uploader"
    assert final["raw_options"]["metadata"]["media_id"] == "final-id"

    restarted = TaskQueue(Database(database_path), restore=True)
    persisted = restarted.get_task(task["id"])
    assert persisted is not None
    assert persisted["title"] == "Final yt-dlp title"
    assert persisted["thumbnail_url"].endswith("final.jpg")
    assert persisted["author"] == "Final uploader"
    assert persisted["site"] == "generic"
    assert persisted["raw_options"]["metadata"]["media_id"] == "final-id"


def test_fast_resume_waits_for_asynchronous_old_process_stop(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    DeferredStopDownloader.instances.clear()
    monkeypatch.setattr(coordinator_module, "Downloader", DeferredStopDownloader)
    coordinator = DownloadCoordinator(lambda: make_settings(tmp_path))
    task = make_task(tmp_path, "resume-task")

    assert coordinator.start_task(task)
    first = DeferredStopDownloader.instances[0]
    coordinator.prepare_stop(task["id"], "pause")
    coordinator.stop_task(task["id"])

    # QProcess termination is asynchronous on Windows.  A rapid resume must
    # be queued, not started beside the still-running old process.
    assert first.is_running
    assert first.pause_calls == 1
    assert coordinator.start_task(task)
    assert DeferredStopDownloader.instances == [first]

    first.finish_pause()

    assert first.deleted
    assert len(DeferredStopDownloader.instances) == 2
    replacement = DeferredStopDownloader.instances[1]
    assert replacement.is_running
    assert replacement.task_id == task["id"]
    assert coordinator.is_running(task["id"])
