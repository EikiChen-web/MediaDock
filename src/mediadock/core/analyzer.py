"""Asynchronous yt-dlp metadata analysis built on :class:`QProcess`."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import re
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from .error_classifier import ErrorClassifier
from .process_manager import QObject, ProcessManager, ProcessSpec, Signal


@dataclass(frozen=True, slots=True)
class AnalysisOptions:
    site: str = "generic"
    proxy_url: str | None = None
    direct: bool = False
    cookie_mode: str = "none"
    cookie_file: str = ""
    flat_playlist: bool = True
    socket_timeout: int = 60
    timeout_ms: int = 90_000


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    title: str
    video_id: str
    site: str
    extractor: str
    author: str
    uploader_id: str
    thumbnail: str
    duration: float | None
    video_count: int
    media_type: str
    playlist_title: str
    max_resolution: int | None
    requires_login: bool
    webpage_url: str
    playlist_id: str
    playlist_index: int | None
    is_playlist: bool
    formats: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["formats"] = [dict(item) for item in self.formats]
        # Preserve the older attribute names while exposing the canonical
        # contract shared with BEFORE/AFTER download metadata.
        result.update(
            {
                "media_id": self.video_id,
                "thumbnail_url": self.thumbnail,
                "uploader": self.author,
            }
        )
        return result


class MediaAnalyzer(QObject):
    """Run one cancellable, timed metadata analysis at a time."""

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
        options: AnalysisOptions | None = None,
        command: Any | None = None,
        arguments: Sequence[object] | None = None,
        timeout_ms: int | None = None,
    ) -> None:
        """Start analysis without blocking the Qt event loop.

        ``command`` accepts the CommandBuilder's ProcessCommand shape
        (``executable``/``args``) as well as ``ProcessSpec``.  Supplying an
        argument array never invokes a shell.
        """

        _validate_media_url(url)
        if self.is_running:
            raise RuntimeError("An analysis is already running")
        opts = options or AnalysisOptions()

        if command is not None:
            spec = _coerce_process_spec(command, timeout_ms or opts.timeout_ms)
        else:
            args = (
                [str(value) for value in arguments]
                if arguments is not None
                else build_analysis_arguments(url, opts)
            )
            spec = ProcessSpec.create(
                self.yt_dlp_path,
                args,
                timeout_ms=opts.timeout_ms if timeout_ms is None else timeout_ms,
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
            accepted = self._process.request_stop("analysis_cancelled")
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
        # Extractor JSON can include temporary signed media URLs.  It is kept
        # internal for parsing and is deliberately never forwarded to logLine.
        self._stdout.append(line)

    def _on_stderr(self, line: str) -> None:
        self._stderr.append(line)
        self.logLine.emit(line)

    def _on_timeout(self) -> None:
        self._timed_out = True

    def _on_failed_to_start(self, detail: str) -> None:
        self._stderr.append(detail)
        self.logLine.emit(detail)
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
                "媒体分析超时，请检查网络、代理或稍后重试。",
                detail,
            )
            return
        if exit_code != 0:
            detail = "\n".join(self._stderr)
            classified = self._classifier.classify(detail, url=self._url)
            self.analysisFailed.emit(
                classified.code.value,
                ("分析失败：服务器返回 HTTP 404，资源不存在；请查看运行日志。"
                 if re.search(r'(?i)HTTP(?:\s+Error)?\s*404\b', detail)
                 else "分析失败，请查看运行日志中的脱敏原因。" if classified.code.value == 'unknown'
                 else "分析失败：" + classified.message),
                classified.raw_detail,
            )
            return

        try:
            payload = _find_json_document(self._stdout)
            result = normalize_analysis_payload(payload, source_url=self._url)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            detail = f"yt-dlp 返回了无法解析的分析结果：{exc}"
            self.analysisFailed.emit("invalid_analysis_json", detail, detail)
            return
        self.analysisCompleted.emit(result.to_dict())


# Compatibility alias used by older service wiring.
Analyzer = MediaAnalyzer


def build_analysis_arguments(url: str, options: AnalysisOptions | None = None) -> list[str]:
    _validate_media_url(url)
    opts = options or AnalysisOptions()
    args = [
        "--encoding", "utf-8",
        "--dump-single-json",
        "--skip-download",
        "--no-warnings",
        "--no-color",
        "--socket-timeout",
        str(max(1, int(opts.socket_timeout))),
    ]
    if opts.flat_playlist:
        args.append("--flat-playlist")

    from mediadock.core.network_routing import resolve_route
    args.extend(("--proxy", resolve_route(url, "direct" if opts.direct or not opts.proxy_url else "proxy", opts.proxy_url)))

    cookie_mode = _enum_text(opts.cookie_mode).lower()
    if cookie_mode in {"firefox", "chrome", "edge"}:
        args.extend(("--cookies-from-browser", cookie_mode))
    elif cookie_mode in {"file", "cookie_file", "cookies_file"}:
        if not opts.cookie_file:
            raise ValueError("Cookie file mode requires a path")
        args.extend(("--cookies", opts.cookie_file))

    args.extend(("--", url))
    return args


def normalize_analysis_payload(
    payload: Mapping[str, Any], *, source_url: str = ""
) -> AnalysisResult:
    entries = payload.get("entries")
    entry_list = (
        [item for item in entries if isinstance(item, Mapping)]
        if isinstance(entries, list)
        else []
    )
    raw_formats = payload.get("formats")
    if not isinstance(raw_formats, list) and len(entry_list) == 1:
        raw_formats = entry_list[0].get("formats")
    formats = tuple(
        _safe_format(item) for item in (raw_formats or []) if isinstance(item, Mapping)
    )

    heights = [
        int(value)
        for item in formats
        if (value := item.get("height")) is not None
        and isinstance(value, (int, float))
        and value > 0
    ]
    direct_height = payload.get("height")
    if isinstance(direct_height, (int, float)) and direct_height > 0:
        heights.append(int(direct_height))

    media_type = _media_type(payload, bool(entry_list))
    video_count = len(entry_list)
    if not video_count:
        declared = payload.get("playlist_count") or payload.get("n_entries")
        video_count = int(declared) if isinstance(declared, (int, float)) else 1

    availability = str(payload.get("availability") or "").lower()
    requires_login = bool(
        payload.get("_has_drm")
        or payload.get("is_private")
        or availability in {"private", "premium_only", "subscriber_only", "needs_auth"}
    )
    thumbnail = str(payload.get("thumbnail") or "")
    if not thumbnail and isinstance(payload.get("thumbnails"), list):
        candidates = [
            item.get("url")
            for item in payload["thumbnails"]
            if isinstance(item, Mapping) and item.get("url")
        ]
        thumbnail = str(candidates[-1]) if candidates else ""

    duration_value = payload.get("duration")
    try:
        duration = float(duration_value) if duration_value is not None else None
    except (TypeError, ValueError):
        duration = None

    return AnalysisResult(
        title=str(payload.get("title") or payload.get("playlist_title") or "未命名媒体"),
        video_id=str(payload.get("id") or ""),
        site=str(payload.get("extractor_key") or payload.get("extractor") or "generic"),
        extractor=str(payload.get("extractor") or ""),
        author=str(
            payload.get("uploader")
            or payload.get("channel")
            or payload.get("creator")
            or ""
        ),
        uploader_id=str(
            payload.get("uploader_id")
            or payload.get("channel_id")
            or payload.get("creator_id")
            or ""
        ),
        thumbnail=thumbnail,
        duration=duration,
        video_count=max(0, video_count),
        media_type=media_type,
        playlist_title=str(
            payload.get("playlist_title")
            or (payload.get("title") if media_type != "video" else "")
            or ""
        ),
        max_resolution=max(heights) if heights else None,
        requires_login=requires_login,
        webpage_url=str(payload.get("webpage_url") or payload.get("original_url") or source_url),
        playlist_id=str(
            payload.get("playlist_id")
            or (payload.get("id") if media_type != "video" else "")
            or ""
        ),
        playlist_index=(
            int(payload["playlist_index"])
            if isinstance(payload.get("playlist_index"), (int, float))
            else None
        ),
        is_playlist=media_type != "video",
        formats=formats,
    )


def _safe_format(item: Mapping[str, Any]) -> dict[str, Any]:
    # Never expose extractor URLs/tokens through the UI model or log layer.
    allowed = (
        "format_id",
        "format_note",
        "ext",
        "width",
        "height",
        "fps",
        "vcodec",
        "acodec",
        "tbr",
        "filesize",
        "filesize_approx",
        "dynamic_range",
        "resolution",
    )
    return {key: item.get(key) for key in allowed if item.get(key) is not None}


def _media_type(payload: Mapping[str, Any], has_entries: bool) -> str:
    kind = str(payload.get("_type") or "").lower()
    if kind in {"playlist", "multi_video"} or has_entries:
        extractor = str(payload.get("extractor") or "").lower()
        if "channel" in extractor or payload.get("channel_id") == payload.get("id"):
            return "channel"
        return "playlist"
    return "video"


def _find_json_document(lines: Sequence[str]) -> Mapping[str, Any]:
    combined = "\n".join(lines).strip()
    if combined:
        try:
            parsed = json.loads(combined)
            if isinstance(parsed, Mapping):
                return parsed
        except json.JSONDecodeError:
            pass
    # A wrapper or plugin may print a harmless prefix.  yt-dlp JSON itself is a
    # single line, so search backwards for the last complete object.
    for line in reversed(lines):
        candidate = line.strip()
        if not candidate.startswith("{"):
            continue
        parsed = json.loads(candidate)
        if isinstance(parsed, Mapping):
            return parsed
    raise ValueError("未找到 JSON 对象")


def _coerce_process_spec(command: Any, timeout_ms: int) -> ProcessSpec:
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
        # CommandBuilder.build_analysis_command returns [program, *arguments].
        # A two-tuple of (program, argument-sequence) is also convenient in
        # tests and service wiring.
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


def _validate_media_url(url: str) -> None:
    parsed = urlsplit((url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("请输入完整的 HTTP(S) 媒体链接")


def _enum_text(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


__all__ = [
    "AnalysisOptions",
    "AnalysisResult",
    "Analyzer",
    "MediaAnalyzer",
    "build_analysis_arguments",
    "normalize_analysis_payload",
]
