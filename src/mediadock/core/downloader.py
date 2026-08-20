"""Single-download QProcess controller with resumable pause semantics."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping
from typing import Any, Sequence

from .error_classifier import ErrorClassifier
from .progress_aggregator import TaskProgressAggregator
from .process_manager import QObject, ProcessManager, ProcessSpec, Signal
from .progress_parser import InfoEvent, ProgressParser, ProgressSnapshot


@dataclass(frozen=True, slots=True)
class DownloadRun:
    task_id: str
    url: str
    spec: ProcessSpec


class Downloader(QObject):
    """Own one yt-dlp child and expose stable task-oriented Qt signals.

    Pause terminates yt-dlp without deleting ``.part`` files.  ``resume`` starts
    the exact same ProcessSpec, allowing yt-dlp's normal continuation logic to
    reuse those files.
    """

    downloadStarted = Signal(str)
    progressUpdated = Signal(str, dict)
    infoReceived = Signal(str, dict)
    statusChanged = Signal(str, str)
    logLine = Signal(str, str)
    downloadCompleted = Signal(str, str)
    downloadFailed = Signal(str, str, str, str)
    downloadPaused = Signal(str)
    downloadCancelled = Signal(str)
    downloadSkipped = Signal(str)

    def __init__(
        self,
        yt_dlp_path: str = "yt-dlp",
        *,
        process_manager: ProcessManager | None = None,
        command_builder: Any | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.yt_dlp_path = yt_dlp_path
        self._process = process_manager or ProcessManager(self)
        self._parser = ProgressParser()
        self._progress_aggregator = TaskProgressAggregator()
        self._classifier = ErrorClassifier()
        self._command_builder = command_builder
        self._run: DownloadRun | None = None
        self._stop_action = ""
        self._stderr: list[str] = []
        self._final_path = ""
        self._after_move_seen = False
        self._successful_download_seen = False
        self._skipped = False
        self._timed_out = False
        self._state = "pending"

        self._process.started.connect(self._on_started)
        self._process.rawStdoutLine.connect(self._on_machine_line)
        self._process.rawStderrLine.connect(self._on_machine_line)
        self._process.stderrLine.connect(self._remember_stderr)
        self._process.logLine.connect(self._on_log_line)
        self._process.finished.connect(self._on_finished)
        self._process.failedToStart.connect(self._on_failed_to_start)
        self._process.timedOut.connect(self._on_timeout)

    @property
    def is_running(self) -> bool:
        return self._process.is_running

    @property
    def state(self) -> str:
        return self._state

    @property
    def current_task_id(self) -> str:
        return self._run.task_id if self._run else ""

    @property
    def last_run(self) -> DownloadRun | None:
        return self._run

    def start(
        self,
        task_id: str,
        command: Any,
        *,
        url: str = "",
        timeout_ms: int = 0,
    ) -> None:
        if self.is_running:
            raise RuntimeError("A download is already running")
        spec = _coerce_command(command, self.yt_dlp_path, timeout_ms)
        self._run = DownloadRun(str(task_id), str(url), spec)
        self._reset_attempt()
        self._set_state("pending")
        self._process.start_spec(spec)

    def start_download(
        self,
        task_id: str,
        program: str,
        arguments: Sequence[object],
        *,
        url: str = "",
        timeout_ms: int = 0,
    ) -> None:
        self.start(
            task_id,
            ProcessSpec.create(program, arguments, timeout_ms=timeout_ms),
            url=url,
        )

    def start_task(self, task: Mapping[str, Any] | Any) -> bool:
        """TaskQueue adapter: build and start a persisted task mapping."""

        if isinstance(task, Mapping):
            task_id = str(task.get("id") or "")
            url = str(task.get("url") or "")
            from mediadock.models.task import DownloadTask

            model = DownloadTask.from_dict(dict(task))
        else:
            task_id = str(getattr(task, "id", ""))
            url = str(getattr(task, "url", ""))
            model = task
        if not task_id or not url:
            raise ValueError("task must contain id and url")
        if self._command_builder is None:
            from .command_builder import CommandBuilder

            self._command_builder = CommandBuilder()
        command = self._command_builder.build_process_command(model)
        self.start(task_id, command, url=url)
        return True

    def stop_task(self, task_id: str) -> bool:
        if str(task_id) != self.current_task_id:
            return False
        return self.pause()

    pause_task = stop_task
    terminate_task = stop_task

    def pause(self) -> bool:
        if not self.is_running:
            return False
        self._stop_action = "pause"
        return self._process.request_stop("paused")

    def resume(self) -> bool:
        if self.is_running or self._run is None or self._state != "paused":
            return False
        self._reset_attempt()
        self._set_state("pending")
        self._process.start_spec(self._run.spec)
        return True

    def cancel(self) -> bool:
        if not self.is_running:
            return False
        self._stop_action = "cancel"
        return self._process.request_stop("cancelled")

    def retry(self) -> bool:
        if self.is_running or self._run is None or self._state not in {
            "failed",
            "cancelled",
            "paused",
        }:
            return False
        self._reset_attempt()
        self._set_state("pending")
        self._process.start_spec(self._run.spec)
        return True

    def close(self) -> None:
        if self.is_running:
            self._stop_action = "pause"
        self._process.close()

    def _reset_attempt(self) -> None:
        self._stop_action = ""
        self._stderr.clear()
        self._final_path = ""
        self._after_move_seen = False
        self._successful_download_seen = False
        self._skipped = False
        self._timed_out = False
        self._progress_aggregator.reset()

    def _on_started(self) -> None:
        task_id = self.current_task_id
        self._set_state("downloading")
        self.downloadStarted.emit(task_id)

    def _on_machine_line(self, line: str) -> None:
        event = self._parser.parse_line(line)
        if isinstance(event, ProgressSnapshot):
            event = self._progress_aggregator.aggregate(event)
            if event.status == "merging":
                self._set_state("merging")
            elif event.status in {"downloading", "started"}:
                self._set_state("downloading")
            self.progressUpdated.emit(self.current_task_id, event.to_dict())
        elif isinstance(event, InfoEvent):
            self._progress_aggregator.observe_info(event)
            event_name = event.event.lower()
            if event_name in {"after_move", "after", "completed"}:
                self._after_move_seen = True
                if event.filepath:
                    self._final_path = event.filepath
                    self._successful_download_seen = True
            self.infoReceived.emit(self.current_task_id, event.to_dict())

    def _remember_stderr(self, line: str) -> None:
        # ProcessManager has already redacted cookies, auth data and signed URLs.
        self._stderr.append(line)
        if len(self._stderr) > 1000:
            del self._stderr[:200]

    def _on_log_line(self, level: str, line: str) -> None:
        # Machine records are represented by dedicated progress/info signals.
        if any(
            prefix in line
            for prefix in (
                "MEDIADOCK_PROGRESS:",
                "MEDIADOCK_INFO:",
                "MEDIADOCK_BEFORE:",
                "MEDIADOCK_AFTER:",
            )
        ):
            return

        lower = line.lower()
        if any(
            marker in lower
            for marker in (
                "[merger]",
                "[ffmpeg] merging",
                "[videoremuxer]",
                "[extractaudio]",
                "post-process",
            )
        ):
            self._set_state("merging")
        if "has already been recorded in the archive" in lower or "already in archive" in lower:
            self._skipped = True
        if "has already been downloaded" in lower:
            self._skipped = True
        self.logLine.emit(self.current_task_id, f"[{level}] {line}")

    def _on_timeout(self) -> None:
        self._timed_out = True

    def _on_failed_to_start(self, detail: str) -> None:
        task_id = self.current_task_id
        self._set_state("failed")
        classified = self._classifier.classify(detail, url=self._run.url if self._run else None)
        message = (
            "无法启动 yt-dlp，请在设置中检查可执行文件路径。"
            if classified.code.value == "unknown"
            else classified.message
        )
        self.downloadFailed.emit(
            task_id,
            "process_start_failed",
            message,
            classified.raw_detail,
        )

    def _on_finished(self, exit_code: int, _exit_status: int) -> None:
        task_id = self.current_task_id
        if self._stop_action == "pause":
            self._set_state("paused")
            self.downloadPaused.emit(task_id)
            return
        if self._stop_action == "cancel":
            self._set_state("cancelled")
            self.downloadCancelled.emit(task_id)
            return
        if self._timed_out:
            self._set_state("failed")
            self.downloadFailed.emit(
                task_id,
                "download_timeout",
                "下载进程超时，请检查网络、代理或稍后重试。",
                "\n".join(self._stderr),
            )
            return
        if exit_code == 0:
            if self._skipped:
                self._set_state("skipped")
                self.downloadSkipped.emit(task_id)
            elif (
                self._after_move_seen
                and self._successful_download_seen
                and self._final_path
            ):
                self._set_state("completed")
                self.downloadCompleted.emit(task_id, self._final_path)
            else:
                self._set_state("failed")
                self.downloadFailed.emit(
                    task_id,
                    "download_incomplete",
                    "下载进程已正常退出，但未报告最终文件路径。",
                    "\n".join(self._stderr),
                )
            return

        detail = "\n".join(self._stderr)
        classified = self._classifier.classify(
            detail,
            url=self._run.url if self._run else None,
        )
        self._set_state("failed")
        self.downloadFailed.emit(
            task_id,
            classified.code.value,
            classified.message,
            classified.raw_detail,
        )

    def _set_state(self, state: str) -> None:
        if state == self._state:
            return
        self._state = state
        self.statusChanged.emit(self.current_task_id, state)


# Semantic alias for callers that prefer the controller naming.
DownloadController = Downloader


class DownloadManager(QObject):
    """TaskQueue-compatible pool of independent Downloader instances.

    TaskQueue owns the concurrency limit; this pool merely ensures one QProcess
    per active task, so a YouTube process waiting to terminate cannot prevent a
    Bilibili task from starting.  A rapid resume is deferred until the previous
    process for the same task has actually exited, avoiding two writers using
    the same ``.part`` file.
    """

    downloadStarted = Signal(str)
    progressUpdated = Signal(str, dict)
    infoReceived = Signal(str, dict)
    statusChanged = Signal(str, str)
    logLine = Signal(str, str)
    downloadCompleted = Signal(str, str)
    downloadFailed = Signal(str, str, str, str)
    downloadPaused = Signal(str)
    downloadCancelled = Signal(str)
    downloadSkipped = Signal(str)

    def __init__(
        self,
        *,
        command_builder: Any | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        if command_builder is None:
            from .command_builder import CommandBuilder

            command_builder = CommandBuilder()
        self.command_builder = command_builder
        self._controllers: dict[str, Downloader] = {}
        self._pending_restarts: dict[str, Mapping[str, Any] | Any] = {}

    @property
    def active_task_ids(self) -> tuple[str, ...]:
        return tuple(
            task_id
            for task_id, controller in self._controllers.items()
            if controller.is_running
        )

    def controller_for(self, task_id: str) -> Downloader | None:
        return self._controllers.get(str(task_id))

    def start_task(self, task: Mapping[str, Any] | Any) -> bool:
        task_id = _task_value(task, "id")
        if not task_id:
            raise ValueError("task must contain id")
        existing = self._controllers.get(task_id)
        if existing is not None and existing.is_running:
            # request_stop is asynchronous on Windows; defer a fast resume.
            if existing._stop_action:  # internal relationship within this module
                self._pending_restarts[task_id] = task
                return True
            raise RuntimeError(f"task is already running: {task_id}")
        if existing is not None:
            self._discard_controller(task_id)

        controller = Downloader(command_builder=self.command_builder, parent=self)
        self._controllers[task_id] = controller
        # Cleanup first: downstream queue listeners may synchronously pump or
        # retry from a terminal signal, and should see an already-free slot.
        controller.downloadCompleted.connect(
            lambda completed_id, _path: self._on_controller_stopped(completed_id)
        )
        controller.downloadFailed.connect(
            lambda failed_id, *_args: self._on_controller_stopped(failed_id)
        )
        controller.downloadPaused.connect(self._on_controller_stopped)
        controller.downloadCancelled.connect(self._on_controller_stopped)
        controller.downloadSkipped.connect(self._on_controller_stopped)
        controller.downloadStarted.connect(self.downloadStarted.emit)
        controller.progressUpdated.connect(self.progressUpdated.emit)
        controller.infoReceived.connect(self.infoReceived.emit)
        controller.statusChanged.connect(self.statusChanged.emit)
        controller.logLine.connect(self.logLine.emit)
        controller.downloadCompleted.connect(self.downloadCompleted.emit)
        controller.downloadFailed.connect(self.downloadFailed.emit)
        controller.downloadPaused.connect(self.downloadPaused.emit)
        controller.downloadCancelled.connect(self.downloadCancelled.emit)
        controller.downloadSkipped.connect(self.downloadSkipped.emit)
        return controller.start_task(task)

    def stop_task(self, task_id: str) -> bool:
        controller = self._controllers.get(str(task_id))
        return controller.pause() if controller is not None else False

    pause_task = stop_task
    terminate_task = stop_task

    def shutdown(self) -> None:
        self._pending_restarts.clear()
        for controller in tuple(self._controllers.values()):
            controller.close()
        self._controllers.clear()

    close = shutdown

    def _on_controller_stopped(self, task_id: str) -> None:
        task_id = str(task_id)
        pending = self._pending_restarts.pop(task_id, None)
        self._discard_controller(task_id)
        if pending is not None:
            self.start_task(pending)

    def _discard_controller(self, task_id: str) -> None:
        controller = self._controllers.pop(str(task_id), None)
        if controller is not None and hasattr(controller, "deleteLater"):
            controller.deleteLater()


def _coerce_command(command: Any, default_program: str, timeout_ms: int) -> ProcessSpec:
    if isinstance(command, ProcessSpec):
        if command.timeout_ms or not timeout_ms:
            return command
        return ProcessSpec(
            command.program,
            command.arguments,
            command.working_directory,
            command.environment,
            timeout_ms,
        )
    if isinstance(command, (list, tuple)):
        if not command:
            raise TypeError("command list cannot be empty")
        if (
            len(command) == 2
            and isinstance(command[1], Sequence)
            and not isinstance(command[1], (str, bytes))
        ):
            return ProcessSpec.create(command[0], command[1], timeout_ms=timeout_ms)
        # CommandBuilder.build_download_command includes the executable.  An
        # args-only sequence conventionally starts with an option.
        if isinstance(command[0], str) and command[0].startswith("-"):
            return ProcessSpec.create(default_program, command, timeout_ms=timeout_ms)
        return ProcessSpec.create(command[0], command[1:], timeout_ms=timeout_ms)
    program = getattr(command, "executable", None) or getattr(command, "program", None)
    arguments = getattr(command, "args", None)
    if arguments is None:
        arguments = getattr(command, "arguments", None)
    if not program or arguments is None:
        raise TypeError(
            "command must be an argument list or provide executable/program and args/arguments"
        )
    return ProcessSpec.create(program, arguments, timeout_ms=timeout_ms)


def _task_value(task: Mapping[str, Any] | Any, name: str) -> str:
    if isinstance(task, Mapping):
        return str(task.get(name) or "")
    return str(getattr(task, name, "") or "")


DownloadProcessManager = DownloadManager


__all__ = [
    "DownloadController",
    "DownloadManager",
    "DownloadProcessManager",
    "DownloadRun",
    "Downloader",
]
