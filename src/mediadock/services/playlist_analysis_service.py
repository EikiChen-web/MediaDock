"""Asynchronous flat-playlist discovery built on the existing QProcess layer."""

from __future__ import annotations

from collections.abc import Sequence
import json
from typing import Any, Mapping
from urllib.parse import urlsplit

from mediadock.core.error_classifier import ErrorClassifier
from mediadock.core.playlist import normalize_playlist_payload
from mediadock.core.process_manager import QObject, ProcessManager, ProcessSpec, Signal


class PlaylistAnalysisService(QObject):
    """Run exactly one cheap playlist extraction at a time.

    The service only parses the one playlist JSON document.  It never starts a
    process per entry and it never performs format extraction for an entry.
    """

    analysisStarted = Signal()
    analysisCompleted = Signal(dict)
    analysisFailed = Signal(str, str, str)
    analysisCancelled = Signal()
    analysisTimedOut = Signal()
    logLine = Signal(str)

    def __init__(
        self,
        yt_dlp_path: str = "yt-dlp",
        *,
        process_manager: ProcessManager | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.yt_dlp_path = yt_dlp_path
        self._process = process_manager or ProcessManager(self)
        self._classifier = ErrorClassifier()
        self._stdout: list[str] = []
        self._stderr: list[str] = []
        self._url = ""
        self._cancelled = False
        self._timed_out = False

        self._process.started.connect(self.analysisStarted.emit)
        self._process.rawStdoutLine.connect(self._on_stdout)
        self._process.stderrLine.connect(self._on_stderr)
        self._process.finished.connect(self._on_finished)
        self._process.failedToStart.connect(self._on_failed_to_start)
        self._process.timedOut.connect(self._on_timeout)

    @property
    def is_running(self) -> bool:
        return self._process.is_running

    def analyze(
        self,
        url: str,
        *,
        command: Any | None = None,
        arguments: Sequence[object] | None = None,
        timeout_ms: int = 90_000,
    ) -> None:
        _validate_url(url)
        if self.is_running:
            raise RuntimeError("A playlist analysis is already running")
        spec = _coerce_process_spec(command, timeout_ms) if command is not None else ProcessSpec.create(
            self.yt_dlp_path,
            [str(value) for value in (arguments or ())],
            timeout_ms=timeout_ms,
        )
        self._stdout.clear()
        self._stderr.clear()
        self._url = url
        self._cancelled = False
        self._timed_out = False
        self._process.start_spec(spec)

    def cancel(self) -> bool:
        if not self.is_running:
            return False
        previous_cancelled = self._cancelled
        self._cancelled = True
        try:
            accepted = self._process.request_stop("playlist_analysis_cancelled")
        except Exception:
            self._cancelled = previous_cancelled
            raise
        if not accepted:
            self._cancelled = previous_cancelled
        return accepted

    def close(self) -> None:
        self._cancelled = True
        self._process.close()

    def _on_stdout(self, line: str) -> None:
        self._stdout.append(line)

    def _on_stderr(self, line: str) -> None:
        self._stderr.append(line)
        self.logLine.emit(line)

    def _on_timeout(self) -> None:
        self._timed_out = True

    def _on_failed_to_start(self, detail: str) -> None:
        self._stderr.append(detail)
        classified = self._classifier.classify(detail, url=self._url)
        message = (
            "无法启动 yt-dlp，请在设置中检查可执行文件路径。"
            if classified.code.value == "unknown"
            else classified.message
        )
        self.analysisFailed.emit("process_start_failed", message, classified.raw_detail)

    def _on_finished(self, exit_code: int, _exit_status: int) -> None:
        if self._cancelled:
            self.analysisCancelled.emit()
            return
        if self._timed_out:
            detail = "\n".join(self._stderr)
            self.analysisTimedOut.emit()
            self.analysisFailed.emit(
                "analysis_timeout",
                "播放列表分析超时，请检查网络、代理或稍后重试。",
                detail,
            )
            return
        if exit_code != 0:
            detail = "\n".join(self._stderr)
            code, message, raw_detail = self._classify_failure(detail)
            self.analysisFailed.emit(
                code,
                message,
                raw_detail,
            )
            return
        try:
            payload = _find_json_document(self._stdout)
            result = normalize_playlist_payload(payload, source_url=self._url)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            detail = f"yt-dlp 返回了无法解析的播放列表结果：{exc}"
            self.analysisFailed.emit("invalid_playlist_json", detail, detail)
            return
        self.analysisCompleted.emit(result.to_dict())

    def _classify_failure(self, detail: str) -> tuple[str, str, str]:
        classified = self._classifier.classify(detail, url=self._url)
        if _is_playlist_authcheck_error(detail):
            return (
                "playlist_authcheck",
                "播放列表读取失败：yt-dlp 的 YouTube 播放列表认证检查未通过，请展开错误详情查看 yt-dlp 输出。",
                classified.raw_detail,
            )
        return classified.code.value, classified.message, classified.raw_detail


def _find_json_document(lines: Sequence[str]) -> Mapping[str, Any]:
    combined = "\n".join(lines).strip()
    if combined:
        try:
            parsed = json.loads(combined)
            if isinstance(parsed, Mapping):
                return parsed
        except json.JSONDecodeError:
            pass
    for line in reversed(lines):
        candidate = line.strip()
        if not candidate.startswith("{"):
            continue
        parsed = json.loads(candidate)
        if isinstance(parsed, Mapping):
            return parsed
    raise ValueError("未找到播放列表 JSON 对象")


def _is_playlist_authcheck_error(detail: str) -> bool:
    normalized = str(detail or "").casefold()
    return "authcheck" in normalized and (
        "youtube:tab" in normalized
        or "playlists that require authentication" in normalized
    )


def _coerce_process_spec(command: Any, timeout_ms: int) -> ProcessSpec:
    if isinstance(command, ProcessSpec):
        return command
    if isinstance(command, (list, tuple)):
        if not command:
            raise TypeError("command list cannot be empty")
        if (
            len(command) == 2
            and isinstance(command[1], Sequence)
            and not isinstance(command[1], (str, bytes))
        ):
            return ProcessSpec.create(command[0], command[1], timeout_ms=timeout_ms)
        return ProcessSpec.create(command[0], command[1:], timeout_ms=timeout_ms)
    program = getattr(command, "executable", None) or getattr(command, "program", None)
    args = getattr(command, "args", None)
    if args is None:
        args = getattr(command, "arguments", None)
    if not program or args is None:
        raise TypeError("command must provide executable/program and args/arguments")
    return ProcessSpec.create(program, args, timeout_ms=timeout_ms)


def _validate_url(url: str) -> None:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("请输入完整的 HTTP(S) 播放列表链接")


__all__ = ["PlaylistAnalysisService"]
