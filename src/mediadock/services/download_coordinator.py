"""Bridge TaskQueue jobs to isolated QProcess download controllers."""

from __future__ import annotations

from pathlib import Path
from copy import deepcopy
from typing import Any, Callable, Mapping

from PySide6.QtCore import QObject, Signal

from mediadock.core.command_builder import CommandBuilder
from mediadock.core.downloader import Downloader
from mediadock.core.media_metadata import canonical_media_metadata
from mediadock.models.settings import AppSettings
from mediadock.models.task import DownloadTask


class DownloadCoordinator(QObject):
    logLine = Signal(str, str)

    def __init__(
        self,
        settings_provider: Callable[[], AppSettings],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings_provider = settings_provider
        self._queue: Any | None = None
        self._downloads: dict[str, Downloader] = {}
        self._stop_modes: dict[str, str] = {}
        self._stopping: set[str] = set()
        self._pending_restarts: dict[str, dict[str, Any]] = {}

    def set_queue(self, queue: Any) -> None:
        self._queue = queue

    def start_task(self, task: Mapping[str, Any]) -> bool:
        task_id = str(task["id"])
        existing = self._downloads.get(task_id)
        if existing is not None and existing.is_running:
            if task_id in self._stopping:
                # QProcess termination is asynchronous on Windows.  A resume
                # requested during that short window must wait for the old
                # process, otherwise two yt-dlp instances can share one .part.
                self._pending_restarts[task_id] = deepcopy(dict(task))
                return True
            raise RuntimeError("任务进程仍在结束，请稍后恢复")

        settings = self._settings_provider()
        task_model = DownloadTask.from_dict(task)
        output = Path(task_model.output_path or settings.general.download_directory)
        output.mkdir(parents=True, exist_ok=True)
        if settings.advanced.archive_enabled:
            Path(settings.advanced.archive_path(task_model.site)).parent.mkdir(parents=True, exist_ok=True)
        command = CommandBuilder(settings).build_process_command(task_model)

        downloader = Downloader(command.program, parent=self)
        self._downloads[task_id] = downloader
        downloader.progressUpdated.connect(self._progress)
        downloader.infoReceived.connect(self._info)
        downloader.statusChanged.connect(self._status)
        downloader.logLine.connect(self.logLine.emit)
        downloader.downloadCompleted.connect(self._completed)
        downloader.downloadFailed.connect(self._failed)
        downloader.downloadSkipped.connect(self._skipped)
        downloader.downloadPaused.connect(self._stopped)
        downloader.downloadCancelled.connect(self._stopped)
        downloader.start(task_id, command, url=str(task.get("url", "")))
        return True

    def prepare_stop(self, task_id: str, mode: str) -> None:
        task_id = str(task_id)
        self._stop_modes[task_id] = mode
        if mode == "cancel":
            self._pending_restarts.pop(task_id, None)

    def stop_task(self, task_id: str) -> None:
        task_id = str(task_id)
        downloader = self._downloads.get(task_id)
        if downloader is None:
            return
        self._stopping.add(task_id)
        mode = self._stop_modes.pop(task_id, "pause")
        if mode == "cancel":
            downloader.cancel()
        else:
            downloader.pause()

    def is_running(self, task_id: str) -> bool:
        item = self._downloads.get(str(task_id))
        return bool(item and item.is_running)

    @property
    def has_active_processes(self) -> bool:
        """Include asynchronous pause/cancel teardown windows."""

        return bool(
            self._stopping
            or any(downloader.is_running for downloader in self._downloads.values())
        )

    def _progress(self, task_id: str, progress: dict[str, Any]) -> None:
        if self._queue is None:
            return
        changes = dict(progress)
        if "playlist_index" in changes:
            changes["current_item"] = changes.pop("playlist_index")
        if "playlist_count" in changes:
            changes["total_items"] = changes.pop("playlist_count")
        try:
            self._queue.update_progress(task_id, **changes)
        except (KeyError, ValueError):
            pass

    def _info(self, task_id: str, info: dict[str, Any]) -> None:
        if self._queue is None:
            return
        event = str(info.get("event") or "").lower()
        metadata = canonical_media_metadata(info)
        if metadata:
            try:
                self._queue.update_metadata(task_id, metadata)
            except (KeyError, ValueError):
                pass
        changes = {
            "resolution": info.get("resolution"),
            "current_item": info.get("playlist_index"),
            "total_items": info.get("playlist_count", info.get("n_entries")),
        }
        filepath = info.get("filepath")
        if filepath and event in {"before_dl", "before"}:
            changes["expected_filename"] = filepath
        elif filepath and event in {"after_move", "after", "completed"}:
            changes["final_filepath"] = filepath
        try:
            self._queue.update_progress(task_id, **{k: v for k, v in changes.items() if v is not None})
        except (KeyError, ValueError):
            pass

    def _status(self, task_id: str, status: str) -> None:
        if status == "merging" and self._queue is not None:
            try:
                self._queue.mark_merging(task_id)
            except (KeyError, ValueError):
                pass

    def _completed(self, task_id: str, path: str) -> None:
        if self._queue is not None:
            try:
                self._queue.complete(task_id, final_filepath=path or None)
            except (KeyError, ValueError):
                pass
        self._cleanup(task_id)

    def _failed(self, task_id: str, code: str, message: str, raw: str) -> None:
        self.logLine.emit(task_id, raw)
        if self._queue is not None:
            try:
                self._queue.fail(task_id, code=code, message=message)
            except (KeyError, ValueError):
                pass
        self._cleanup(task_id)

    def _skipped(self, task_id: str) -> None:
        if self._queue is not None:
            try:
                self._queue.skip(task_id)
            except (KeyError, ValueError):
                pass
        self._cleanup(task_id)

    def _stopped(self, task_id: str) -> None:
        task_id = str(task_id)
        pending = self._pending_restarts.pop(task_id, None)
        self._stopping.discard(task_id)
        self._cleanup(task_id)
        if pending is not None:
            try:
                self.start_task(pending)
            except Exception as exc:
                if self._queue is not None:
                    try:
                        self._queue.fail(
                            task_id,
                            code="process_start_failed",
                            message=str(exc),
                        )
                    except (KeyError, ValueError):
                        pass
        elif self._queue is not None and hasattr(self._queue, "process_stopped"):
            self._queue.process_stopped(task_id)

    def _cleanup(self, task_id: str) -> None:
        downloader = self._downloads.pop(str(task_id), None)
        if downloader is not None:
            downloader.deleteLater()

    def close(self) -> None:
        self._pending_restarts.clear()
        self._stopping.clear()
        for downloader in tuple(self._downloads.values()):
            downloader.close()
        self._downloads.clear()


__all__ = ["DownloadCoordinator"]
