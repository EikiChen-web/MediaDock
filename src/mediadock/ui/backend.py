"""QML-facing application controller.

The controller translates UI values into typed domain models.  It never builds
shell command strings; CommandBuilder output is passed to QProcess by the
download/analyzer services.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Property, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QClipboard, QDesktopServices, QGuiApplication, QIcon, QPalette
from PySide6.QtWidgets import QFileDialog, QSystemTrayIcon

from mediadock.core.analyzer import MediaAnalyzer
from mediadock.core.command_builder import (
    CommandBuilder,
    UnsafeCustomArgumentError,
    validate_custom_arguments,
)
from mediadock.core.network_checker import NetworkChecker
from mediadock.core.tool_resolver import resolve_tool_path
from mediadock.models.enums import (
    ContainerFormat,
    CookieMode,
    DownloadScope,
    ProxyMode,
    QualityPreset,
    SiteType,
    TaskKind,
    Theme,
)
from mediadock.models.settings import AppSettings
from mediadock.models.task import DownloadTask
from mediadock.services.database import Database
from mediadock.services.diagnostics import SystemDiagnostics
from mediadock.services.download_coordinator import DownloadCoordinator
from mediadock.services.log_service import LogBuffer
from mediadock.services.notification_service import NotificationService
from mediadock.services.power_service import KeepAwakeService
from mediadock.services.settings_service import SettingsService
from mediadock.services.task_queue import TaskQueue
from mediadock.services.thumbnail_cache import ThumbnailCache
from mediadock.services.tool_update_service import ToolUpdateService
from mediadock.sites import detect_site, inspect_youtube_url
from mediadock.sites.base import hostname_from_url
from mediadock.ui.task_model import TaskListModel, format_bytes


_QUALITY_FROM_LABEL = {
    "原始最高": QualityPreset.ORIGINAL,
    "最高 4K": QualityPreset.UHD_4K,
    "最高 2K": QualityPreset.QHD_2K,
    "最高 1080p": QualityPreset.FULL_HD,
    "最高 720p": QualityPreset.HD,
    "仅音频": QualityPreset.AUDIO_ONLY,
    "自定义格式": QualityPreset.CUSTOM,
}
_QUALITY_TO_LABEL = {value.value: label for label, value in _QUALITY_FROM_LABEL.items()}
_CONTAINER_FROM_LABEL = {
    "自动": ContainerFormat.AUTO,
    "auto": ContainerFormat.AUTO,
    "mkv": ContainerFormat.MKV,
    "mp4": ContainerFormat.MP4,
    "webm": ContainerFormat.WEBM,
    "m4a": ContainerFormat.M4A,
    "mp3": ContainerFormat.MP3,
}
_SITE_NAMES = {
    "youtube": "YouTube",
    "bilibili": "Bilibili",
    "generic": "通用站点",
}


def application_data_directory() -> Path:
    override = os.environ.get("MEDIADOCK_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        return Path(base) / "MediaDock"
    return Path.home() / "AppData" / "Local" / "MediaDock"


def _duration_text(value: Any) -> str:
    try:
        seconds = max(0, int(float(value)))
    except (TypeError, ValueError):
        return "—"
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def _parse_custom_arguments(text: str) -> list[str]:
    if not text.strip():
        return []
    if any(character in text for character in ("\x00", "\r", "\n")):
        raise ValueError("自定义参数不能包含换行或控制字符")
    try:
        values = shlex.split(text, posix=False)
    except ValueError as exc:
        raise ValueError(f"自定义参数引号不匹配：{exc}") from exc
    values = [
        value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"} else value
        for value in values
    ]
    blocked = {
        "--exec",
        "--exec-before-download",
        "--batch-file",
        "-a",
        "--config-locations",
        "--load-info-json",
    }
    for value in values:
        if value.split("=", 1)[0].lower() in blocked:
            raise UnsafeCustomArgumentError(f"出于安全原因不允许参数 {value}")
    return validate_custom_arguments(values)


class AppBackend(QObject):
    stateChanged = Signal()
    toastRequested = Signal(str, str)
    pasteReady = Signal(str)
    queueEvent = Signal(str, dict)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._data_dir = application_data_directory()
        self._data_dir.mkdir(parents=True, exist_ok=True)
        for relative in ("archives", "cache", "downloads"):
            (self._data_dir / relative).mkdir(parents=True, exist_ok=True)
        isolated_data = bool(os.environ.get("MEDIADOCK_DATA_DIR"))
        defaults = {"archive_directory": str(self._data_dir / "archives")}
        if isolated_data:
            defaults["download_directory"] = str(self._data_dir / "downloads")
        self._settings_service = SettingsService(
            self._data_dir / "settings.json",
            defaults=defaults,
        )
        if isolated_data and not self._settings_service.path.exists():
            self._settings_service.save()
        self._settings_model = self._settings_service.load_model()
        self._database = Database(self._data_dir / "mediadock.db")
        self._log = LogBuffer(parent=self)
        self._log.changed.connect(self.stateChanged.emit)
        self._tray_icon: QSystemTrayIcon | None = None
        icon_path = Path(__file__).resolve().parents[1] / "resources" / "icons" / "mediadock.ico"
        if QSystemTrayIcon.isSystemTrayAvailable():
            icon = QIcon(str(icon_path))
            if not icon.isNull():
                self._tray_icon = QSystemTrayIcon(icon, self)
                self._tray_icon.setToolTip("MediaDock")
                self._tray_icon.show()
        self._notifications = NotificationService(
            enabled=self._settings_model.general.show_notifications,
            tray_icon=self._tray_icon,
        )
        self._keep_awake = KeepAwakeService()

        self._network_checker = NetworkChecker()
        self._coordinator = DownloadCoordinator(self._current_settings, self)
        self._queue = TaskQueue(
            self._database,
            self._coordinator,
            network_checker=self._proxy_available_now,
            max_concurrent=self._settings_model.advanced.concurrent_downloads,
            restore=self._settings_model.general.restore_incomplete_tasks,
            auto_resume=False,
        )
        self._coordinator.set_queue(self._queue)
        self._coordinator.logLine.connect(self._download_log)
        self._queue.subscribe(lambda event, task: self.queueEvent.emit(event, task))
        self.queueEvent.connect(self._apply_queue_event)
        self._task_model = TaskListModel(self._queue.tasks, self)

        self._analyzer = MediaAnalyzer(
            self._current_settings().advanced.yt_dlp_path,
            parent=self,
        )
        self._analyzer.analysisStarted.connect(self._analysis_started)
        self._analyzer.analysisCompleted.connect(self._analysis_completed)
        self._analyzer.analysisFailed.connect(self._analysis_failed)
        self._analyzer.analysisCancelled.connect(self._analysis_cancelled)
        self._analyzer.logLine.connect(lambda line: self._log.append(line, level="warning", source="分析"))

        self._tool_updates = ToolUpdateService(
            self._current_settings,
            busy_provider=self._media_tools_busy,
            preference_reader=self._settings_service.get,
            preference_writer=lambda key, value: self._settings_service.set(
                key, value, save=True
            ),
            parent=self,
        )
        self._tool_updates.toastRequested.connect(self.toastRequested.emit)
        self._tool_updates.operationFinished.connect(self._tool_operation_finished)

        self._diagnostics = SystemDiagnostics(self)
        self._diagnostics.completed.connect(self._diagnostics_completed)
        self._thumbnail_cache = ThumbnailCache(str(self._data_dir / "cache"), self)
        self._thumbnail_cache.ready.connect(self._thumbnail_ready)

        self._analysis_busy = False
        self._analysis_result: dict[str, Any] = {}
        self._analysis_url = ""
        self._analysis_scope = ""
        self._analysis_thumbnail_source = ""
        self._connectivity_test = ""
        self._proxy_available = False
        self._diagnostics_ok = False
        self._diagnostics_summary = "正在检查本机工具与下载环境…"
        self._tool_status_text = "尚未完成工具检测"
        self._disk_free_text = "磁盘容量待检测"
        self._network_status = "网络检测中"
        self._status_message = "就绪"
        self._exit_prepared = False

        application = QGuiApplication.instance()
        if application is not None:
            application.paletteChanged.connect(lambda _palette: self.stateChanged.emit())

        self._proxy_timer = QTimer(self)
        self._proxy_timer.setInterval(15_000)
        self._proxy_timer.timeout.connect(self._poll_proxy)
        self._proxy_timer.start()
        self._log.append("MediaDock 已启动；下载命令将通过 QProcess 参数数组执行。")

    def _current_settings(self) -> AppSettings:
        model = AppSettings.from_dict(self._settings_model.to_dict())
        advanced = model.advanced
        advanced.yt_dlp_path = (
            resolve_tool_path("yt-dlp", advanced.yt_dlp_path)
            or advanced.yt_dlp_path
            or "yt-dlp"
        )
        resolved_ffmpeg = resolve_tool_path("ffmpeg", advanced.ffmpeg_path)
        if resolved_ffmpeg:
            advanced.ffmpeg_path = resolved_ffmpeg
        advanced.deno_path = (
            resolve_tool_path("deno", advanced.deno_path)
            or advanced.deno_path
            or "deno"
        )
        return model

    @Property(QObject, constant=True)
    def taskModel(self) -> QObject:
        return self._task_model

    @Property(QObject, constant=True)
    def toolUpdateService(self) -> QObject:
        return self._tool_updates

    @Property(bool, notify=stateChanged)
    def darkTheme(self) -> bool:
        selected = self._settings_model.general.theme
        if selected is Theme.SYSTEM:
            window_color = QGuiApplication.palette().color(QPalette.ColorRole.Window)
            return window_color.lightness() < 128
        return selected is Theme.DARK

    @Property(bool, notify=stateChanged)
    def proxyAvailable(self) -> bool:
        return self._proxy_available

    @Property(str, notify=stateChanged)
    def networkStatus(self) -> str:
        return self._network_status

    @Property(bool, notify=stateChanged)
    def diagnosticsOk(self) -> bool:
        return self._diagnostics_ok

    @Property(str, notify=stateChanged)
    def diagnosticsSummary(self) -> str:
        return self._diagnostics_summary

    @Property(str, notify=stateChanged)
    def toolStatusText(self) -> str:
        return self._tool_status_text

    @Property(str, notify=stateChanged)
    def diskFreeText(self) -> str:
        return self._disk_free_text

    @Property(bool, notify=stateChanged)
    def analysisBusy(self) -> bool:
        return self._analysis_busy

    @Property("QVariantMap", notify=stateChanged)
    def analysisResult(self) -> dict[str, Any]:
        return dict(self._analysis_result)

    @Property("QVariantMap", notify=stateChanged)
    def settings(self) -> dict[str, Any]:
        return self._qml_settings()

    @Property(str, notify=stateChanged)
    def defaultQuality(self) -> str:
        return _QUALITY_TO_LABEL.get(self._settings_model.general.quality.value, "原始最高")

    @Property(str, notify=stateChanged)
    def defaultContainer(self) -> str:
        return self._settings_model.general.container.value

    @Property(str, notify=stateChanged)
    def downloadDirectory(self) -> str:
        return self._settings_model.general.download_directory

    @Property(str, notify=stateChanged)
    def statusMessage(self) -> str:
        return self._status_message

    @Property(str, notify=stateChanged)
    def logsText(self) -> str:
        return self._log.text

    @Property(str, notify=stateChanged)
    def lastLogLine(self) -> str:
        return self._log.last_line

    @Property(bool, notify=stateChanged)
    def verboseLogging(self) -> bool:
        return self._log.verbose

    @Property(int, notify=stateChanged)
    def totalTaskCount(self) -> int:
        return len(self._queue.tasks)

    @Property(int, notify=stateChanged)
    def waitingCount(self) -> int:
        return int(self._queue.summary()["waiting"])

    @Property(int, notify=stateChanged)
    def activeCount(self) -> int:
        return int(self._queue.summary()["active"])

    @Property(int, notify=stateChanged)
    def completedCount(self) -> int:
        return int(self._queue.summary()["completed"])

    @Property(int, notify=stateChanged)
    def failedCount(self) -> int:
        return int(self._queue.summary()["failed"])

    @Property(str, notify=stateChanged)
    def totalSpeed(self) -> str:
        return f"{format_bytes(self._queue.summary()['total_speed'])}/s"

    def _qml_settings(self) -> dict[str, Any]:
        model = self._settings_model
        custom_text = subprocess.list2cmdline(model.advanced.custom_yt_dlp_args)
        return {
            "downloadDirectory": model.general.download_directory,
            "defaultQuality": _QUALITY_TO_LABEL.get(model.general.quality.value, "原始最高"),
            "defaultContainer": model.general.container.value,
            "theme": model.general.theme.value,
            "completionAction": model.general.completion_behavior,
            "showNotifications": model.general.show_notifications,
            "keepAwake": model.general.keep_awake,
            "restoreTasks": model.general.restore_incomplete_tasks,
            "youtubeProxy": model.network.youtube_proxy,
            "youtubeProxyRequired": model.network.youtube_require_proxy,
            "bilibiliForceDirect": model.network.bilibili_force_direct,
            "genericRoute": model.network.generic_default_mode.value,
            "socketTimeout": model.network.connection_timeout,
            "retries": model.network.retries,
            "fragmentRetries": model.network.fragment_retries,
            "sleepMin": model.network.sleep_interval_min,
            "sleepMax": model.network.sleep_interval_max,
            "youtubeCookie": model.cookies.youtube_mode.value,
            "bilibiliCookie": model.cookies.bilibili_mode.value,
            "genericCookie": model.cookies.generic_mode.value,
            "cookieFile": model.cookies.cookie_file,
            "ytDlpPath": model.advanced.yt_dlp_path,
            "ffmpegPath": model.advanced.ffmpeg_path,
            "denoPath": model.advanced.deno_path,
            "archiveDirectory": model.advanced.archive_directory,
            "maxConcurrent": model.advanced.concurrent_downloads,
            "fragmentConcurrent": model.advanced.fragment_concurrency,
            "customArgs": custom_text,
        }

    @Slot()
    def uiReady(self) -> None:
        self.runDiagnostics()
        self._task_model.reset_tasks(self._queue.tasks)
        restored = len(self._queue.tasks)
        if restored:
            self._status_message = f"已恢复 {restored} 个历史任务；未完成任务保持暂停。"
        if self._tool_updates.shouldCheckOnStartup:
            QTimer.singleShot(700, self._tool_updates.detectAll)
        self.stateChanged.emit()

    def _media_tools_busy(self) -> bool:
        if self._analyzer.is_running:
            return True
        return self._coordinator.has_active_processes

    def _tool_operation_finished(self, operation: str, success: bool) -> None:
        if success and operation.startswith("update"):
            self.runDiagnostics()
        self.stateChanged.emit()

    @Slot()
    def runDiagnostics(self) -> None:
        self._diagnostics_summary = "正在检查 yt-dlp、FFmpeg、ffprobe、Deno、代理与下载目录…"
        self._status_message = "正在运行环境检测"
        self.stateChanged.emit()
        self._diagnostics.run(self._qml_settings())

    @Slot(dict)
    def _diagnostics_completed(self, result: dict[str, Any]) -> None:
        self._diagnostics_ok = bool(result.get("ok"))
        self._diagnostics_summary = str(result.get("summary") or "环境检测完成")
        self._proxy_available = bool(result.get("proxy_available"))
        self._disk_free_text = f"剩余 {result.get('disk_free', '未知')}"
        tools = result.get("tools") or {}
        lines: list[str] = []
        for name in ("yt-dlp", "ffmpeg", "ffprobe", "deno"):
            probe = tools.get(name) or {}
            marker = "✓" if probe.get("available") else "✕"
            detail = probe.get("version") or probe.get("hint") or "未找到"
            path = probe.get("path") or "自动搜索 PATH"
            lines.append(f"{marker} {name}: {detail}\n  {path}")
        self._tool_status_text = "\n".join(lines)
        self._network_status = "网络就绪" if self._proxy_available else "Bilibili 可直连"
        self._status_message = self._diagnostics_summary
        self._queue.set_proxy_available(self._proxy_available)
        self._log.append(self._diagnostics_summary, level="info", source="环境")
        self.stateChanged.emit()

    def _proxy_available_now(self) -> bool:
        try:
            return self._network_checker.youtube_proxy_available(self._settings_model.network.youtube_proxy)
        except (OSError, ValueError):
            return False

    def _poll_proxy(self) -> None:
        available = self._proxy_available_now()
        if available == self._proxy_available:
            return
        self._proxy_available = available
        self._network_status = "网络就绪" if available else "Bilibili 可直连"
        self._queue.set_proxy_available(available)
        self._status_message = "YouTube 代理已恢复" if available else "YouTube 代理不可用；相关任务将等待网络"
        self.stateChanged.emit()

    @Slot(str, result=str)
    def detectSite(self, url: str) -> str:
        try:
            return detect_site(url).value
        except (TypeError, ValueError):
            return "generic"

    @Slot(str, result="QVariantMap")
    def youtubeUrlInfo(self, url: str) -> dict[str, Any]:
        try:
            if detect_site(url) is not SiteType.YOUTUBE:
                raise ValueError
            info = inspect_youtube_url(url)
        except (TypeError, ValueError):
            return {
                "isYouTube": False,
                "hasVideo": False,
                "hasPlaylist": False,
                "isPurePlaylist": False,
                "isMix": False,
                "defaultScope": "",
            }
        return {
            "isYouTube": True,
            "hasVideo": info.has_video,
            "hasPlaylist": info.has_playlist,
            "isPurePlaylist": info.is_pure_playlist,
            "isMix": info.is_mix,
            "videoId": info.video_id,
            "playlistId": info.playlist_id,
            "defaultScope": info.default_scope.value,
        }

    @staticmethod
    def _youtube_download_scope(url: str, requested: str = "") -> DownloadScope:
        info = inspect_youtube_url(url)
        if info.is_pure_playlist or not info.has_video:
            return DownloadScope.PLAYLIST
        if not requested:
            return DownloadScope.CURRENT_VIDEO
        try:
            selected = DownloadScope(requested)
        except ValueError:
            selected = DownloadScope.CURRENT_VIDEO
        if selected is DownloadScope.PLAYLIST and not info.has_playlist:
            return DownloadScope.CURRENT_VIDEO
        return selected

    @Slot()
    def requestPaste(self) -> None:
        clipboard: QClipboard = QGuiApplication.clipboard()
        text = clipboard.text().strip()
        if text:
            self.pasteReady.emit(text)
        else:
            self.toastRequested.emit("剪贴板中没有文本链接", "warning")

    @Slot(str)
    @Slot(str, str)
    def analyze(self, url: str, download_scope: str = "") -> None:
        self._start_analysis(
            url.strip(), connectivity_test="", download_scope=download_scope
        )

    def _start_analysis(
        self, url: str, *, connectivity_test: str, download_scope: str = ""
    ) -> None:
        if self._tool_updates.updating:
            self.toastRequested.emit("媒体工具正在更新，请等待验证完成后再分析", "warning")
            return
        if self._analysis_busy:
            self.toastRequested.emit("已有分析任务正在运行", "warning")
            return
        try:
            site = detect_site(url)
            if (
                site is SiteType.YOUTUBE
                and self._settings_model.network.youtube_require_proxy
                and not self._proxy_available_now()
            ):
                self._proxy_available = False
                self._network_status = "Bilibili 可直连"
                self._status_message = "代理不可用：YouTube 分析未启动"
                self.stateChanged.emit()
                self.toastRequested.emit("代理不可用，YouTube 任务已进入等待网络状态", "warning")
                return
            effective_scope = ""
            if site is SiteType.YOUTUBE:
                effective_scope = self._youtube_download_scope(
                    url, download_scope
                ).value
            command = CommandBuilder(self._settings_model).build_analysis_process_command(
                url, site=site, download_scope=effective_scope or None
            )
            self._analysis_result = {}
            self._analysis_thumbnail_source = ""
            self._analysis_url = url
            self._analysis_scope = effective_scope
            self._connectivity_test = connectivity_test
            self._analyzer.yt_dlp_path = command.program
            self._analyzer.analyze(url, command=command, timeout_ms=90_000)
        except (TypeError, ValueError, OSError) as exc:
            self._analysis_result = {}
            self._analysis_url = ""
            self._analysis_scope = ""
            self._analysis_thumbnail_source = ""
            self._status_message = f"无法开始分析：{exc}"
            self._log.append(str(exc), level="warning", source="分析")
            self.toastRequested.emit(self._status_message, "error")
            self.stateChanged.emit()

    @Slot()
    def cancelAnalysis(self) -> None:
        if not self._analyzer.cancel():
            self.toastRequested.emit("当前没有可取消的分析任务", "info")

    def _analysis_started(self) -> None:
        self._analysis_busy = True
        self._status_message = "正在通过 yt-dlp 分析媒体信息…"
        self.stateChanged.emit()

    def _analysis_completed(self, result: dict[str, Any]) -> None:
        self._analysis_busy = False
        max_resolution = result.get("max_resolution")
        media_type = str(result.get("media_type") or "single")
        try:
            normalized_site = detect_site(self._analysis_url).value
        except (TypeError, ValueError):
            normalized_site = "generic"
        effective_scope = self._analysis_scope
        if normalized_site == SiteType.YOUTUBE.value and not effective_scope:
            effective_scope = self._youtube_download_scope(self._analysis_url).value
        if effective_scope == DownloadScope.CURRENT_VIDEO.value:
            media_type = "single"
            video_count = 1
        else:
            video_count = int(result.get("video_count") or 1)
            if effective_scope == DownloadScope.PLAYLIST.value and media_type in {
                "single",
                "video",
            }:
                media_type = "playlist"
        display_type = {
            "single": "单视频",
            "video": "单视频",
            "playlist": "播放列表",
            "collection": "合集",
            "channel": "频道",
        }.get(media_type, media_type)
        self._analysis_result = {
            **result,
            "sourceUrl": self._analysis_url,
            "media_type": media_type,
            "video_count": video_count,
            "site": normalized_site,
            "siteName": _SITE_NAMES.get(normalized_site, "通用站点"),
            "uploader": result.get("author") or "",
            "durationText": _duration_text(result.get("duration")),
            "videoCount": video_count,
            "estimatedCount": video_count,
            "mediaType": display_type,
            "downloadScope": effective_scope,
            "downloadScopeLabel": (
                "整个播放列表"
                if effective_scope == DownloadScope.PLAYLIST.value
                else "仅当前视频"
            ),
            "maxResolution": f"{int(max_resolution)}p" if max_resolution else "未知",
            "loginRequired": bool(result.get("requires_login")),
        }
        thumbnail = str(result.get("thumbnail") or "")
        self._analysis_result["thumbnail_url"] = thumbnail
        self._analysis_thumbnail_source = ""
        if thumbnail:
            parsed_thumbnail = urlsplit(thumbnail)
            if parsed_thumbnail.scheme in {"http", "https"}:
                self._analysis_thumbnail_source = thumbnail
                # Do not let QML issue an unbounded parallel network request;
                # the cache service owns timeout, redirect and size policies.
                self._analysis_result["thumbnail"] = ""
                self._thumbnail_cache.fetch(thumbnail)
            else:
                self._analysis_thumbnail_source = ""
        if self._connectivity_test:
            self.toastRequested.emit(f"{self._connectivity_test}连通性测试成功", "info")
            self._connectivity_test = ""
        self._status_message = "分析完成"
        self.stateChanged.emit()

    def _analysis_failed(self, code: str, message: str, raw: str) -> None:
        self._analysis_busy = False
        self._analysis_result = {}
        self._analysis_url = ""
        self._analysis_scope = ""
        self._analysis_thumbnail_source = ""
        self._status_message = message
        self._log.append(raw or message, level="error", source="分析")
        self.toastRequested.emit(message, "error")
        self._connectivity_test = ""
        self.stateChanged.emit()

    def _analysis_cancelled(self) -> None:
        self._analysis_busy = False
        self._analysis_result = {}
        self._analysis_url = ""
        self._analysis_scope = ""
        self._analysis_thumbnail_source = ""
        self._status_message = "分析已取消"
        self._connectivity_test = ""
        self.stateChanged.emit()

    def _thumbnail_ready(self, original: str, local_url: str) -> None:
        if self._analysis_thumbnail_source == original:
            self._analysis_result["thumbnail"] = local_url
            self.stateChanged.emit()

    @Slot(str, bool, str, str, str, bool, str, str)
    @Slot(str, bool, str, str, str, bool, str, str, str)
    def addDownload(
        self,
        url: str,
        immediate: bool,
        quality_label: str,
        container_label: str,
        directory: str,
        force_direct: bool,
        generic_route: str,
        custom_format: str,
        download_scope: str = "",
    ) -> None:
        url = url.strip()
        try:
            if immediate and self._tool_updates.updating:
                raise ValueError("媒体工具正在更新，请稍后再启动任务")
            site = detect_site(url)
            quality = _QUALITY_FROM_LABEL.get(quality_label, QualityPreset.ORIGINAL)
            container = _CONTAINER_FROM_LABEL.get(container_label.lower(), ContainerFormat.MKV)
            output_directory = str(Path(directory.strip() or self.downloadDirectory).expanduser())
            settings = self._settings_model
            hostname = hostname_from_url(url)
            if site is SiteType.YOUTUBE:
                proxy_mode = ProxyMode.DIRECT if force_direct else (
                    ProxyMode.PROXY if settings.network.youtube_require_proxy else ProxyMode.AUTO
                )
            elif site is SiteType.BILIBILI:
                proxy_mode = (
                    ProxyMode.DIRECT
                    if settings.network.bilibili_force_direct
                    else ProxyMode.AUTO
                )
            else:
                proxy_mode = ProxyMode(generic_route) if generic_route in {"direct", "proxy"} else settings.network.route_for(site, hostname)
                if generic_route in {"direct", "proxy"}:
                    settings.network.domain_routes[hostname] = generic_route
                    self._settings_service.save_model(settings)

            cookie_mode = settings.cookies.mode_for(site, hostname)
            effective_scope = ""
            youtube_info = None
            if site is SiteType.YOUTUBE:
                youtube_info = inspect_youtube_url(url)
                effective_scope = self._youtube_download_scope(
                    url, download_scope
                ).value
            matching_analysis = (
                self._analysis_result
                if self._analysis_url == url
                and (
                    site is not SiteType.YOUTUBE
                    or self._analysis_scope == effective_scope
                )
                else {}
            )
            if (
                effective_scope == DownloadScope.PLAYLIST.value
                and not matching_analysis
            ):
                raise ValueError("下载整个播放列表前，请先按当前下载范围完成分析")
            media_type = str(matching_analysis.get("media_type") or "single")
            if effective_scope == DownloadScope.CURRENT_VIDEO.value:
                kind = TaskKind.SINGLE
                total_items = 1
            elif effective_scope == DownloadScope.PLAYLIST.value:
                try:
                    kind = TaskKind(media_type)
                except ValueError:
                    kind = TaskKind.PLAYLIST
                if kind is TaskKind.SINGLE:
                    kind = TaskKind.PLAYLIST
                total_items = int(matching_analysis.get("video_count") or 1)
            else:
                try:
                    kind = TaskKind(media_type)
                except ValueError:
                    kind = TaskKind.PLAYLIST if int(matching_analysis.get("video_count") or 1) > 1 else TaskKind.SINGLE
                total_items = int(matching_analysis.get("video_count") or 1)
            task = DownloadTask(
                url=url,
                site=site,
                title=str(matching_analysis.get("title") or hostname or url),
                media_title=str(matching_analysis.get("title") or hostname or url),
                thumbnail=str(matching_analysis.get("thumbnail") or ""),
                thumbnail_url=str(
                    matching_analysis.get("thumbnail_url")
                    or matching_analysis.get("thumbnail")
                    or ""
                ),
                author=str(matching_analysis.get("author") or ""),
                quality=quality,
                container=container,
                proxy_mode=proxy_mode,
                cookie_mode=cookie_mode,
                cookie_file=settings.cookies.cookie_file,
                kind=kind,
                total_items=total_items,
                output_path=output_directory,
                raw_options={
                    "proxy_url": settings.network.youtube_proxy,
                    "youtube_proxy_required": settings.network.youtube_require_proxy,
                    "archive_enabled": settings.advanced.archive_enabled,
                    "archive_path": settings.advanced.archive_path(site),
                    "custom_format": custom_format.strip(),
                    "audio_format": container.value if quality is QualityPreset.AUDIO_ONLY and container in {ContainerFormat.M4A, ContainerFormat.MP3} else None,
                    "download_scope": effective_scope or None,
                },
            )
            snapshot = self._queue.enqueue(task, start=bool(immediate))
            action = "已开始调度" if immediate else "已加入队列"
            self._status_message = f"{action}：{snapshot.get('title') or hostname}"
            self.toastRequested.emit(self._status_message, "info")
            if (
                youtube_info is not None
                and youtube_info.is_mix
                and effective_scope == DownloadScope.PLAYLIST.value
            ):
                self.toastRequested.emit(
                    "这是 YouTube 自动生成的动态合辑，条目数量可能很多并会随时间变化。",
                    "warning",
                )
            self.stateChanged.emit()
        except (TypeError, ValueError, OSError, UnsafeCustomArgumentError) as exc:
            self._status_message = f"无法添加任务：{exc}"
            self._log.append(str(exc), level="error", source="队列")
            self.toastRequested.emit(self._status_message, "error")
            self.stateChanged.emit()

    @Slot(str)
    def pauseTask(self, task_id: str) -> None:
        try:
            self._queue.pause(task_id)
        except (KeyError, ValueError) as exc:
            self.toastRequested.emit(str(exc), "warning")

    @Slot(str)
    def resumeTask(self, task_id: str) -> None:
        if self._tool_updates.updating:
            self.toastRequested.emit("媒体工具正在更新，请稍后恢复任务", "warning")
            return
        if self._coordinator.is_running(task_id):
            self.toastRequested.emit("原进程仍在结束，请稍后再恢复", "warning")
            return
        try:
            self._queue.resume(task_id)
        except (KeyError, ValueError) as exc:
            self.toastRequested.emit(str(exc), "warning")

    @Slot(str)
    def cancelTask(self, task_id: str) -> None:
        self._coordinator.prepare_stop(task_id, "cancel")
        try:
            self._queue.cancel(task_id)
        except (KeyError, ValueError) as exc:
            self.toastRequested.emit(str(exc), "warning")

    @Slot(str)
    def retryTask(self, task_id: str) -> None:
        if self._tool_updates.updating:
            self.toastRequested.emit("媒体工具正在更新，请稍后重试", "warning")
            return
        try:
            self._queue.retry(task_id)
        except (KeyError, ValueError) as exc:
            self.toastRequested.emit(str(exc), "warning")

    @Slot(str)
    def removeTask(self, task_id: str) -> None:
        self._coordinator.prepare_stop(task_id, "cancel")
        if not self._queue.remove(task_id):
            self.toastRequested.emit("任务不存在", "warning")

    @Slot(str)
    def openTaskFolder(self, task_id: str) -> None:
        task = self._queue.get_task(task_id)
        if task:
            final_file = str(
                task.get("final_filepath") or task.get("final_file_path") or ""
            )
            directory = str(Path(final_file).parent) if final_file else str(
                task.get("output_path") or self.downloadDirectory
            )
            self.openDirectory(directory)

    @Slot(str)
    def openTaskFile(self, task_id: str) -> None:
        task = self._queue.get_task(task_id)
        if not task:
            self.toastRequested.emit("任务不存在", "warning")
            return
        final_file = Path(
            str(task.get("final_filepath") or task.get("final_file_path") or "")
        ).expanduser()
        if not final_file.is_file():
            self.toastRequested.emit("最终文件不存在或尚未生成", "warning")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(final_file)))

    @Slot()
    def startAll(self) -> None:
        if self._tool_updates.updating:
            self.toastRequested.emit("媒体工具正在更新，请稍后启动任务", "warning")
            return
        started = self._queue.pump()
        self._status_message = f"已启动 {len(started)} 个任务" if started else "当前没有可启动的任务"
        self.stateChanged.emit()

    @Slot()
    def clearCompleted(self) -> None:
        removed = 0
        for task in self._queue.tasks:
            if task.get("status") in {"completed", "skipped"}:
                removed += int(self._queue.remove(str(task["id"])))
        self._status_message = f"已从列表清理 {removed} 个完成任务；下载文件未删除"
        self.stateChanged.emit()

    def _apply_queue_event(self, event: str, task: dict[str, Any]) -> None:
        self._task_model.apply_event(event, task)
        if event == "waiting_network":
            self._status_message = "代理不可用：YouTube 任务正在等待网络"
        elif event == "completed":
            media_title = task.get("media_title") or task.get("title") or task.get("url")
            final_filepath = task.get("final_filepath") or task.get("final_file_path")
            self._status_message = f"下载完成：{media_title}"
            self.toastRequested.emit(self._status_message, "info")
            self._notifications.download_completed(
                str(media_title or "任务"),
                str(final_filepath or task.get("output_path") or ""),
            )
            completion_action = self._settings_model.general.completion_behavior
            if completion_action == "open_folder":
                QTimer.singleShot(0, lambda task_id=str(task.get("id")): self.openTaskFolder(task_id))
            elif completion_action == "exit":
                summary = self._queue.summary()
                if int(summary["active"]) == 0 and int(summary["waiting"]) == 0:
                    QTimer.singleShot(300, QGuiApplication.quit)
        elif event == "failed":
            self._status_message = str(task.get("error_message") or "下载失败")
            self.toastRequested.emit(self._status_message, "error")
            self._notifications.download_failed(
                str(task.get("title") or task.get("url") or "任务"),
                self._status_message,
            )
        self._keep_awake.set_active(
            self._settings_model.general.keep_awake
            and int(self._queue.summary()["active"]) > 0
        )
        self.stateChanged.emit()

    def _download_log(self, task_id: str, message: str) -> None:
        level = "error" if "error" in message.lower() else "info"
        self._log.append(message, level=level, source=f"任务 {task_id[:8]}")

    @Slot(result=None)
    def clearLogs(self) -> None:
        self._log.clear()

    @Slot(bool)
    def setVerboseLogging(self, enabled: bool) -> None:
        self._log.set_verbose(enabled)

    @Slot()
    def toggleTheme(self) -> None:
        self._settings_model.general.theme = Theme.LIGHT if self.darkTheme else Theme.DARK
        self._settings_service.save_model(self._settings_model)
        self.stateChanged.emit()

    @Slot("QVariantMap", result=bool)
    def saveSettings(self, changes: dict[str, Any]) -> bool:
        try:
            # Validate and mutate an isolated copy.  A rejected custom argument
            # must not partially alter the live in-memory configuration.
            model = AppSettings.from_dict(self._settings_model.to_dict())
            model.general.download_directory = str(changes.get("downloadDirectory") or model.general.download_directory)
            model.general.quality = _QUALITY_FROM_LABEL.get(str(changes.get("defaultQuality")), model.general.quality)
            model.general.container = _CONTAINER_FROM_LABEL.get(str(changes.get("defaultContainer", "mkv")).lower(), model.general.container)
            model.general.theme = Theme(str(changes.get("theme", model.general.theme.value)))
            model.general.completion_behavior = str(changes.get("completionAction", "none"))
            model.general.show_notifications = bool(changes.get("showNotifications", True))
            model.general.keep_awake = bool(changes.get("keepAwake", False))
            model.general.restore_incomplete_tasks = bool(changes.get("restoreTasks", True))
            model.network.youtube_proxy = str(changes.get("youtubeProxy") or model.network.youtube_proxy)
            model.network.youtube_require_proxy = bool(changes.get("youtubeProxyRequired", True))
            model.network.bilibili_force_direct = bool(changes.get("bilibiliForceDirect", True))
            model.network.generic_default_mode = ProxyMode(str(changes.get("genericRoute", "auto")))
            model.network.connection_timeout = max(5, int(changes.get("socketTimeout", 60)))
            model.network.retries = max(0, int(changes.get("retries", 5)))
            model.network.fragment_retries = max(0, int(changes.get("fragmentRetries", 10)))
            model.network.sleep_interval_min = max(0, int(changes.get("sleepMin", 8)))
            model.network.sleep_interval_max = max(model.network.sleep_interval_min, int(changes.get("sleepMax", 15)))
            model.cookies.youtube_mode = CookieMode(str(changes.get("youtubeCookie", "firefox")))
            model.cookies.bilibili_mode = CookieMode(str(changes.get("bilibiliCookie", "none")))
            model.cookies.generic_mode = CookieMode(str(changes.get("genericCookie", "none")))
            model.cookies.cookie_file = str(changes.get("cookieFile") or "")
            model.advanced.yt_dlp_path = str(changes.get("ytDlpPath") or "yt-dlp")
            model.advanced.ffmpeg_path = str(changes.get("ffmpegPath") or "")
            model.advanced.deno_path = str(changes.get("denoPath") or "deno")
            model.advanced.archive_directory = str(changes.get("archiveDirectory") or self._data_dir / "archives")
            model.advanced.concurrent_downloads = max(1, int(changes.get("maxConcurrent", 1)))
            model.advanced.fragment_concurrency = max(1, int(changes.get("fragmentConcurrent", 1)))
            model.advanced.custom_yt_dlp_args = _parse_custom_arguments(str(changes.get("customArgs") or ""))
            self._settings_service.save_model(model)
            self._settings_model = self._settings_service.load_model()
            self._notifications.set_enabled(self._settings_model.general.show_notifications)
            self._keep_awake.set_active(
                self._settings_model.general.keep_awake
                and int(self._queue.summary()["active"]) > 0
            )
            self._queue.set_max_concurrent(self._settings_model.advanced.concurrent_downloads)
            self._analyzer.yt_dlp_path = self._current_settings().advanced.yt_dlp_path
            self._status_message = "设置已安全保存"
            self.toastRequested.emit(self._status_message, "info")
            self.runDiagnostics()
            self.stateChanged.emit()
            return True
        except (TypeError, ValueError, OSError, UnsafeCustomArgumentError) as exc:
            self._status_message = f"设置未保存：{exc}"
            self.toastRequested.emit(self._status_message, "error")
            self._log.append(str(exc), level="error", source="设置")
            self.stateChanged.emit()
            return False

    @Slot(str, result=str)
    def chooseDownloadDirectory(self, current: str) -> str:
        start = current if Path(current).is_dir() else str(Path.home())
        return QFileDialog.getExistingDirectory(None, "选择下载目录", start)

    @Slot(str)
    def openDirectory(self, raw_path: str) -> None:
        path = Path(raw_path).expanduser()
        if path.is_file() or (not path.is_dir() and path.suffix):
            path = path.parent
        if not path.is_dir():
            self.toastRequested.emit("目录不存在，请先在设置中选择有效路径", "warning")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    @Slot()
    def testYouTubeConnectivity(self) -> None:
        self._start_analysis("https://www.youtube.com/watch?v=BaW_jenozKc", connectivity_test="YouTube")

    @Slot()
    def testBilibiliConnectivity(self) -> None:
        self._start_analysis("https://www.bilibili.com/video/BV1xx411c7mD", connectivity_test="Bilibili 直连")

    @Slot()
    def prepareExit(self) -> None:
        if self._exit_prepared:
            return
        self._exit_prepared = True
        self._proxy_timer.stop()
        self._analyzer.close()
        self._tool_updates.close()
        self._queue.shutdown()
        self._coordinator.close()
        self._database.pause_active_tasks()
        self._keep_awake.close()
        if self._tray_icon is not None:
            self._tray_icon.hide()
        self._log.append("任务状态已保存，子进程已终止。")


__all__ = ["AppBackend", "application_data_directory"]
