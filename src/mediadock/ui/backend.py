"""QML-facing application controller.

The controller translates UI values into typed domain models.  It never builds
shell command strings; CommandBuilder output is passed to QProcess by the
download/analyzer services.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import ipaddress
import json
import math
import os
import shlex
import subprocess
import time
from threading import Thread
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit

from PySide6.QtCore import (
    QCoreApplication,
    QFileSystemWatcher,
    QObject,
    Property,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QClipboard, QDesktopServices, QGuiApplication, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QFileDialog, QSystemTrayIcon

from mediadock.core.analyzer import MediaAnalyzer
from mediadock.core.command_builder import (
    CommandBuilder,
    UnsafeCustomArgumentError,
    validate_custom_arguments,
)
from mediadock.core.network_checker import NetworkChecker
from mediadock.core.recovery_intent import USER_START_HOLD, sync_options
from mediadock.core.media_metadata import canonical_media_metadata
from mediadock.core.playlist import canonical_single_video_url
from mediadock.core.tool_resolver import ResolvedTool, ToolResolver, ToolSource
from mediadock.core.github_tool_update_provider import GitHubYtDlpUpdateProvider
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
from mediadock.models.playlist import availability_is_selectable
from mediadock.models.task import DownloadTask
from mediadock.services.database import Database
from mediadock.services.diagnostics import SystemDiagnostics
from mediadock.services.download_coordinator import DownloadCoordinator
from mediadock.services.download_engine_router import DownloadEngineRouter
from mediadock.services.aria2_engine import Aria2Engine
from mediadock.services.bt_engine import BtEngine
from mediadock.services.bt_import_service import BtImportService
from mediadock.core.bt_seeding import (
    format_seeding_duration,
    format_seeding_policy,
    format_share_ratio,
    new_seeding_policy,
    task_seeding_policy,
    verified_selected_bytes,
)
from mediadock.core.bt_transfer import (
    bt_display_path,
    bt_layout_mode,
    bt_layout_schema,
    bt_open_directory,
    is_bt_task,
)
from mediadock.core.bt_network import default_profile, validate_profile, HOST_VERSION
from mediadock.ui.bt_file_model import BtFileModel
from mediadock.core.file_transfer import NAMESPACE, is_file_task, make_file_task, suggested_filename, assert_target_available, validate_http_proxy
from mediadock.services.log_service import LogBuffer
from mediadock.services.notification_service import NotificationService
from mediadock.services.playlist_analysis_service import PlaylistAnalysisService
from mediadock.services.download_records import DownloadRecordService, active_identities, media_identity
from mediadock.services.task_details import TaskDetailsService
from mediadock.services.power_service import KeepAwakeService
from mediadock.services.settings_service import SettingsService
from mediadock.services.network_test import NetworkTest
from mediadock.services.workspace_coordinator import DownloadCoordinator as WorkspaceCoordinator, independent_policy
from mediadock.services.thumbnail_cache import ThumbnailCache
from mediadock.services.tool_update_service import ToolUpdateService
from mediadock.sites import detect_site, inspect_youtube_url
from mediadock.sites.base import hostname_from_url
from mediadock.ui.task_model import TaskListModel, format_bytes
from mediadock.ui.playlist_model import PlaylistEntryModel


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
AUTO_ANALYZE_DEBOUNCE_MS = 500
STARTUP_DIAGNOSTICS_DELAY_MS = 2000


@dataclass(frozen=True, slots=True)
class _AnalysisRequest:
    url: str
    scope: str
    identity: tuple[str, str]
    generation: int
    connectivity_test: str = ""


@dataclass(frozen=True, slots=True)
class _PlaylistRequest:
    url: str
    playlist_id: str
    identity: tuple[str, str]
    generation: int


def _canonical_media_url(url: str, *, require_complete_host: bool) -> str:
    """Canonicalize identity without broadening which URLs reach yt-dlp."""

    text = str(url or "").strip()
    try:
        parsed = urlsplit(text)
        hostname = (parsed.hostname or "").casefold().rstrip(".")
        port = parsed.port
    except (TypeError, ValueError):
        return ""
    if parsed.scheme.casefold() not in {"http", "https"} or not hostname:
        return ""
    if require_complete_host and "." not in hostname and hostname != "localhost":
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            return ""

    host_text = f"[{hostname}]" if ":" in hostname else hostname
    default_port = 80 if parsed.scheme.casefold() == "http" else 443
    if port is not None and port != default_port:
        host_text = f"{host_text}:{port}"
    userinfo = ""
    if parsed.username is not None:
        userinfo = parsed.username
        if parsed.password is not None:
            userinfo += f":{parsed.password}"
        userinfo += "@"
    return urlunsplit(
        (
            parsed.scheme.casefold(),
            userinfo + host_text,
            parsed.path,
            parsed.query,
            "",
        )
    )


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
    taskSettingsChanged = Signal()
    queueLayoutChanged = Signal()
    taskTrackersChanged = Signal()
    downloadDirectoriesChanged = Signal()
    trackerProjectionReady = Signal(int, str, int, object)
    exitReady = Signal()
    toastRequested = Signal(str, str)
    pasteReady = Signal(str)
    queueEvent = Signal(str, dict)
    playlistInspectorRequested = Signal()
    btDetailsRequested = Signal()
    settingsRequested = Signal(str)
    taskSettingsRequested = Signal()
    cacheChanged = Signal()

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        tool_resolver: ToolResolver | None = None,
    ) -> None:
        super().__init__(parent)
        self._state_update_timer = QTimer(self)
        self._state_update_timer.setInterval(150)
        self._state_update_timer.setSingleShot(True)
        self._state_update_timer.timeout.connect(self.stateChanged.emit)
        self._data_dir = application_data_directory()
        self._data_dir.mkdir(parents=True, exist_ok=True)
        for relative in ("archives", "cache", "downloads"):
            (self._data_dir / relative).mkdir(parents=True, exist_ok=True)
        from mediadock.core.tool_resolver import application_tool_root
        application_dir = application_tool_root(
            QCoreApplication.applicationDirPath() if QCoreApplication.instance() is not None else None
        )
        self._tool_resolver = tool_resolver or ToolResolver(
            application_dir=application_dir,
            user_data_dir=self._data_dir,
        )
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
        self._current_download_directory = str(
            self._settings_model.directory_for("video") or ""
        )
        self._database = Database(self._data_dir / "mediadock.db")
        self._log = LogBuffer(parent=self)
        self._transfer_log_states = {}
        self._log.changed.connect(self.stateChanged.emit)
        self._tray_icon: QSystemTrayIcon | None = None
        icon_path = Path(__file__).resolve().parents[1] / "resources" / "icons" / "mediadock.ico"
        if isinstance(QCoreApplication.instance(), QApplication) and QSystemTrayIcon.isSystemTrayAvailable():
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
        aria2_tool = self._tool_resolver.resolve("aria2")
        if aria2_tool is not None and aria2_tool.source is ToolSource.SYSTEM_PATH:
            aria2_tool = None
        self._file_engine = Aria2Engine(aria2_tool.path if aria2_tool else "", self._data_dir, self)
        self._file_tool_status = {"available": aria2_tool is not None, "version": "等待检测",
                                  "source": aria2_tool.source.value if aria2_tool else "",
                                  "path": aria2_tool.path if aria2_tool else ""}
        bt_host = os.environ.get("MEDIADOCK_BT_HOST", "") if "__compiled__" not in globals() else ""
        bt_python = os.environ.get("MEDIADOCK_BT_PYTHON", "") if "__compiled__" not in globals() else ""
        bt_component = application_dir / "tools" / "bt_host"
        bt_command = [bt_host or str(bt_component / "BtEngineHost.exe")]
        bt_source = None
        if bt_python:
            bt_command = [bt_python, "-B", "-m", "mediadock.bt_host"]
            bt_source = Path(__file__).resolve().parents[2]
        try:
            bt_profile = validate_profile(self._settings_service.get("bt_profile", default_profile()))
        except ValueError:
            bt_profile = default_profile()
        self._bt_engine = BtEngine(bt_command, self._data_dir, self, source_root=bt_source,
            profile=bt_profile, save_profile=lambda value: self._settings_service.set("bt_profile", value, save=True),
            component_directory=None if bt_host or bt_python else bt_component,
            read_import_directory=lambda: self._settings_service.get('bt_import_directory', ''),
            save_import_directory=lambda value: self._settings_service.set('bt_import_directory', value, save=True),
            read_seeding_policy=lambda: self._settings_model.bt_seeding_policy())
        self._bt_engine.stateChanged.connect(self._request_state_update)
        self._bt_engine.directoryAccepted.connect(lambda path: self._remember_download_directory("bt", path))
        self._bt_engine.blocked = lambda: self._exit_prepared or self._lifecycle_gate or (hasattr(self, "_tool_updates") and self._tool_updates.updating)
        self._bt_engine.toastRequested.connect(lambda message: self.toastRequested.emit(message, "info"))
        self._bt_details_id = ""
        self._task_settings_id = ""
        self._task_settings_generation = 0
        from mediadock.ui.bt_tracker_model import BtTrackerModel
        self._task_tracker_model = BtTrackerModel(self)
        self._task_tracker_snapshot = {}
        self._task_tracker_visible = False
        self._task_tracker_job = 0
        self._task_tracker_requested = None
        self._task_tracker_running = False
        self._task_tracker_thread = None
        self._task_tracker_timer = QTimer(self)
        self._task_tracker_timer.setInterval(500)
        self._task_tracker_timer.timeout.connect(self._refresh_task_trackers)
        self.trackerProjectionReady.connect(self._apply_task_trackers)
        self._task_settings_observed = {}
        self.stateChanged.connect(self._notify_task_settings)
        self._bt_detail_files = BtFileModel(self)
        self._engine_router = DownloadEngineRouter(self._coordinator, self._file_engine, self._bt_engine)
        migrated_policy = independent_policy(self._settings_model.queue)
        if self._settings_model.queue != migrated_policy:
            self._settings_model.queue = migrated_policy
            self._settings_service.save_model(self._settings_model)
        self._lifecycle_gate = False
        self._ui_ready = False
        self._queue = WorkspaceCoordinator(
            self._database,
            self._engine_router,
            network_checker=self._proxy_available_now,
            policy=self._settings_model.queue,
            restore=True,
            auto_resume=self._settings_model.general.restore_incomplete_tasks,
        )
        self._startup_has_history = bool(self._queue.task_count)
        self._queue.set_scheduling_blocked(self._startup_has_history)
        self._engine_router.set_queue(self._queue)
        from mediadock.core.rate_policy import adopt_global_rates
        for task in self._queue.tasks:
            kind = "bt" if is_bt_task(task) else "file" if is_file_task(task) else ""
            if kind:
                namespace = "bt" if kind == "bt" else NAMESPACE
                previous = task["raw_options"][namespace]
                adopted = adopt_global_rates(previous, kind)
                if adopted != previous:
                    if kind == "bt":
                        self._queue.update_bt(task["id"], adopted)
                    else:
                        self._queue.update_file_transfer(task["id"], adopted)
        self._bt_engine.set_global_limits(self._settings_model.limit_for("bt"), self._settings_model.limit_for("bt", "upload"))
        self._file_engine.set_global_limit(self._settings_model.limit_for("file"))
        self._file_engine.rateChanged.connect(self.stateChanged.emit)
        self._bt_imports = BtImportService(self._bt_engine, self._settings_service, self._data_dir, self)
        self._bt_imports.stateChanged.connect(self.stateChanged.emit)
        self._bt_engine.prepare_metadata = self._bt_imports.apply_templates
        self._queue.configure_policy(self._settings_model.queue, schedule=False)
        self._queue_timer = QTimer(self)
        self._queue_timer.setInterval(1000)
        self._queue_timer.timeout.connect(self._queue.rotate_waiting_bt)
        self._queue_timer.start()
        self._coordinator.logLine.connect(self._download_log)
        self._queue.subscribe(lambda event, task: self.queueEvent.emit(event, task))
        self.queueEvent.connect(self._apply_queue_event)
        self._task_model = TaskListModel(
            [self._task_with_file_state(task) for task in self._queue.tasks], self
        )
        self._workspace_models = {
            kind: TaskListModel([self._task_with_file_state(task) for task in queue.tasks], self)
            for kind, queue in self._queue.queues.items()
        }
        workspace = self._settings_service.get("workspace", "video")
        self._workspace = workspace if workspace in self._workspace_models else "video"
        self._workspace_selections = {kind: "" for kind in self._workspace_models}
        self._task_file_watcher = QFileSystemWatcher(self)
        self._task_file_watcher.fileChanged.connect(self._task_file_changed)
        self._task_file_watcher.directoryChanged.connect(self._task_file_changed)

        self._analyzer = MediaAnalyzer(
            self._current_settings().advanced.yt_dlp_path,
            parent=self,
        )
        self._analyzer.analysisStarted.connect(self._analysis_started)
        self._analyzer.analysisCompleted.connect(self._analysis_completed)
        self._analyzer.analysisFailed.connect(self._analysis_failed)
        self._analyzer.analysisCancelled.connect(self._analysis_cancelled)
        self._analyzer.logLine.connect(lambda line: self._log.append(line, level="warning", source="分析"))

        self._playlist_model = PlaylistEntryModel(self)
        self._playlist_model.selectionChanged.connect(self.stateChanged.emit)
        self._record_service = DownloadRecordService(self)
        self._record_service.completed.connect(self._playlist_records_completed)
        self._record_generation = 0
        self._record_summary = "下载记录：尚未载入"
        self._record_busy = False
        self._record_refresh_timer = QTimer(self)
        self._record_refresh_timer.setSingleShot(True)
        self._record_refresh_timer.setInterval(150)
        self._record_refresh_timer.timeout.connect(self.refreshPlaylistRecords)
        self._task_details = TaskDetailsService(self)
        self._task_details.updated.connect(self.stateChanged.emit)
        self._playlist_analyzer = PlaylistAnalysisService(parent=self)
        self._playlist_analyzer.analysisStarted.connect(self._playlist_analysis_started)
        self._playlist_analyzer.analysisCompleted.connect(self._playlist_analysis_completed)
        self._playlist_analyzer.analysisFailed.connect(self._playlist_analysis_failed)
        self._playlist_analyzer.analysisCancelled.connect(self._playlist_analysis_cancelled)
        self._playlist_analyzer.logLine.connect(
            lambda line: self._log.append(line, level="warning", source="播放列表分析")
        )

        self._tool_updates = ToolUpdateService(
            lambda: AppSettings.from_dict(self._settings_model.to_dict()),
            provider=GitHubYtDlpUpdateProvider(),
            busy_provider=self._media_tools_busy,
            stop_gate=self._prepare_tool_update,
            preference_reader=self._settings_service.get,
            preference_writer=lambda key, value: self._settings_service.set(
                key, value, save=True
            ),
            tool_resolver=self._tool_resolver,
            parent=self,
        )
        self._tool_updates.toastRequested.connect(self.toastRequested.emit)
        self._tool_updates.stateChanged.connect(self._sync_tool_update_scheduling)
        self._tool_updates.operationFinished.connect(self._tool_operation_finished)
        self._network_test = NetworkTest(self)
        self._network_test.completed.connect(self.toastRequested.emit)

        self._diagnostics = SystemDiagnostics(
            self,
            tool_resolver=self._tool_resolver,
        )
        self._diagnostics.completed.connect(self._diagnostics_completed)
        self._thumbnail_cache = ThumbnailCache(str(self._data_dir / "cache"), self)
        self._thumbnail_cache.ready.connect(self._thumbnail_ready)
        self._thumbnail_cache.failed.connect(self._thumbnail_failed)
        self._thumbnail_cache.statsReady.connect(self._cache_stats_ready)
        self._thumbnail_cache.clearFinished.connect(self._cache_clear_finished)
        self._cache_stats: dict[str, Any] = {
            **self._thumbnail_cache.measure_cache(),
            "formatted_total": "0 B",
            "formatted_thumbnails": "0 B",
            "formatted_network": "0 B",
        }
        self._cache_stats["formatted_total"] = format_bytes(self._cache_stats.get("total_bytes", 0))
        self._cache_stats["formatted_thumbnails"] = format_bytes(self._cache_stats.get("thumbnail_bytes", 0))
        self._cache_stats["formatted_network"] = format_bytes(self._cache_stats.get("network_bytes", 0))
        self._cache_last_result: dict[str, Any] = {}
        self._last_diagnostics: dict[str, Any] = {}

        self._analysis_busy = False
        self._analysis_result: dict[str, Any] = {}
        self._analysis_url = ""
        self._analysis_scope = ""
        self._analysis_generation = 0
        self._desired_analysis_request: _AnalysisRequest | None = None
        self._active_analysis_request: _AnalysisRequest | None = None
        self._pending_analysis_request: _AnalysisRequest | None = None
        self._analysis_result_identity: tuple[str, str] | None = None
        self._last_successful_analysis_identity: tuple[str, str] | None = None
        self._analysis_thumbnail_source = ""
        self._thumbnail_task_ids: dict[str, set[str]] = {}
        self._playlist_analysis_busy = False
        self._playlist_result: dict[str, Any] = {}
        self._playlist_generation = 0
        self._playlist_desired_request: _PlaylistRequest | None = None
        self._playlist_active_request: _PlaylistRequest | None = None
        self._playlist_pending_request: _PlaylistRequest | None = None
        self._playlist_inspector_open = False
        self._connectivity_test = ""
        self._proxy_available = False
        self._diagnostics_ok = False
        self._diagnostics_summary = "正在检查本机工具与下载环境…"
        self._tool_status_text = "尚未完成工具检测"
        self._disk_free_text = "磁盘容量待检测"
        self._refresh_current_disk_free()
        self._disk_refresh_timer = QTimer(self)
        self._disk_refresh_timer.setInterval(30_000)
        self._disk_refresh_timer.timeout.connect(self._poll_disk_free)
        self._disk_refresh_timer.start()
        self._refresh_task_file_watches()
        self._network_status = "网络检测中"
        self._workspace_status_messages: dict[str, str] = {
            "video": "就绪",
            "http": "就绪",
            "bt": "就绪",
        }
        self._exit_prepared = False
        self._exit_draining = False
        self._exit_async_phase = ""
        self._exit_cleanup_threads = []
        self._exit_cleanup_error = ""
        self._exit_checkpoint_thread = None
        self._exit_checkpoint_owners = ()
        self._exit_checkpoint_history = []
        self._exit_async_timer = QTimer(self)
        self._exit_async_timer.setInterval(50)
        self._exit_async_timer.timeout.connect(self._poll_exit)

        application = QGuiApplication.instance()
        if application is not None:
            application.paletteChanged.connect(lambda _palette: self.stateChanged.emit())

        self._auto_analysis_timer = QTimer(self)
        self._auto_analysis_timer.setSingleShot(True)
        self._auto_analysis_timer.setInterval(AUTO_ANALYZE_DEBOUNCE_MS)
        self._auto_analysis_timer.timeout.connect(self._auto_analysis_timeout)

        self._startup_diagnostics_timer = QTimer(self)
        self._startup_diagnostics_timer.setSingleShot(True)
        self._startup_diagnostics_timer.setInterval(STARTUP_DIAGNOSTICS_DELAY_MS)
        self._startup_diagnostics_timer.timeout.connect(self.runDiagnostics)
        self._startup_update_timer = QTimer(self)
        self._startup_update_timer.setSingleShot(True)
        self._startup_update_timer.setInterval(800)
        self._startup_update_timer.timeout.connect(self._tool_updates.startupCheck)

        self._proxy_timer = QTimer(self)
        self._proxy_timer.setInterval(15_000)
        self._proxy_timer.timeout.connect(self._poll_proxy)
        self._proxy_timer.start()
        self._log.append("MediaDock 已启动；下载命令将通过 QProcess 参数数组执行。")

    def _resolve_current_tools(
        self, model: AppSettings | None = None
    ) -> dict[str, ResolvedTool | None]:
        current = model or self._settings_model
        advanced = current.advanced
        return self._tool_resolver.resolve_many(
            {
                "yt-dlp": advanced.yt_dlp_path,
                "ffmpeg": advanced.ffmpeg_path,
                "ffprobe": advanced.ffmpeg_path,
                "deno": advanced.deno_path,
            }
        )

    def _current_settings(self) -> AppSettings:
        model = AppSettings.from_dict(self._settings_model.to_dict())
        advanced = model.advanced
        resolved = self._resolve_current_tools(model)
        advanced.yt_dlp_path = (
            resolved["yt-dlp"].path
            if resolved["yt-dlp"] is not None
            else advanced.yt_dlp_path or "yt-dlp"
        )
        if resolved["ffmpeg"] is not None:
            advanced.ffmpeg_path = resolved["ffmpeg"].path
        advanced.deno_path = (
            resolved["deno"].path
            if resolved["deno"] is not None
            else advanced.deno_path or "deno"
        )
        return model

    @staticmethod
    def _task_file_exists(task: Mapping[str, Any]) -> bool:
        if str(task.get("status") or "") not in {"completed", "sharing"}:
            return True
        if is_bt_task(task):
            bt = (task.get("raw_options") or {}).get("bt", {})
            target = bt_display_path(bt) or str(task.get("final_filepath") or task.get("final_file_path") or "").strip()
            if not target or "\x00" in target:
                return False
            try:
                path = Path(target)
                if bt.get("resource_kind") == "single_file" and bt_layout_schema(bt) == 2:
                    return path.is_file()
                return path.is_dir()
            except (OSError, RuntimeError, TypeError, ValueError):
                return False
        raw_path = str(task.get("final_filepath") or task.get("final_file_path") or "").strip()
        if not raw_path or "\x00" in raw_path:
            return False
        try:
            return Path(raw_path).expanduser().is_file()
        except (OSError, RuntimeError, TypeError, ValueError):
            return False

    def _task_with_file_state(self, task: Mapping[str, Any]) -> dict[str, Any]:
        enriched = dict(task)
        enriched["file_exists"] = self._task_file_exists(enriched)
        return enriched

    def _refresh_current_disk_free(self) -> bool:
        text = f"剩余 {SystemDiagnostics.free_space_text(self._current_download_directory)}"
        changed = text != self._disk_free_text
        self._disk_free_text = text
        return changed

    def _poll_disk_free(self):
        if self._refresh_current_disk_free():
            self.stateChanged.emit()

    @Slot(str, str, result=str)
    def displayCode(self, category, value):
        from mediadock.core.display_text import display_code
        return display_code(category, value)

    def _refresh_task_file_watches(self) -> None:
        desired: set[str] = set()
        for task in self._queue.tasks:
            if str(task.get("status") or "") != "completed":
                continue
            raw_path = str(task.get("final_filepath") or task.get("final_file_path") or "").strip()
            if not raw_path or "\x00" in raw_path:
                continue
            try:
                path = Path(raw_path).expanduser()
                if path.is_file():
                    desired.add(str(path.resolve()))
                parent = path.parent
                while not parent.is_dir() and parent != parent.parent:
                    parent = parent.parent
                if parent.is_dir():
                    desired.add(str(parent.resolve()))
            except (OSError, RuntimeError, TypeError, ValueError):
                continue
        current = set(self._task_file_watcher.files()) | set(self._task_file_watcher.directories())
        removed = current - desired
        added = desired - current
        if removed:
            self._task_file_watcher.removePaths(list(removed))
        if added:
            self._task_file_watcher.addPaths(list(added))

    def _task_file_changed(self, _path: str) -> None:
        self.refreshTaskFileStates()
        self._task_details.refresh_file()

    @Property(str, constant=True)
    def appVersion(self) -> str:
        from mediadock.version import APP_VERSION
        return APP_VERSION

    @Property(QObject, constant=True)
    def taskModel(self) -> QObject:
        return self._task_model

    @Slot(str, str, result=bool)
    def queueContainsTask(self, kind, task_id):
        return kind in self._workspace_models and self._queue.queue_for(kind).contains(task_id)

    @Property(QObject, constant=True)
    def videoTaskModel(self):
        return self._workspace_models["video"]

    @Property(QObject, constant=True)
    def httpTaskModel(self):
        return self._workspace_models["http"]

    @Property(QObject, constant=True)
    def btTaskModel(self):
        return self._workspace_models["bt"]

    @Property(str, notify=stateChanged)
    def workspace(self):
        return self._workspace

    @Property("QVariantMap", notify=stateChanged)
    def workspaceStats(self):
        return self._queue.statistics()

    @Property("QVariantMap", notify=queueLayoutChanged)
    def taskViews(self):
        saved = self._settings_service.get("task_views", {})
        saved = saved if isinstance(saved, dict) else {}
        return {kind: saved.get(kind) if isinstance(saved.get(kind), str) and saved.get(kind) in {"cards", "list"} else "cards"
                for kind in self._workspace_models}

    @Slot(str, str, result=bool)
    def setTaskView(self, kind, view):
        if kind not in self._workspace_models or view not in {"cards", "list"}:
            return False
        values = self.taskViews
        if values[kind] == view:
            return True
        previous = self._settings_service.get("task_views", {})
        values[kind] = view
        try:
            self._settings_service.set("task_views", values, save=True)
        except OSError:
            self._settings_service.set("task_views", previous)
            self.toastRequested.emit("任务视图偏好未能保存，请检查数据目录", "error")
            return False
        self.queueLayoutChanged.emit()
        return True

    @Slot(str)
    def setWorkspace(self, kind):
        if kind in self._workspace_models and kind != self._workspace:
            self._workspace = kind
            self._settings_service.set("workspace", kind, save=True)
            self.stateChanged.emit()

    @Slot(str, str)
    def selectWorkspaceTask(self, kind, task_id):
        if kind in self._workspace_models:
            task = self._queue.get_task(task_id)
            if not task_id or (task and task.get("queue_kind") == kind):
                self._workspace_selections[kind] = task_id

    @Slot(str, result=str)
    def workspaceSelection(self, kind):
        return self._workspace_selections.get(kind, "")

    @Slot(str, result="QVariantMap")
    def settingsGeometry(self, screen_name):
        return self._window_geometry("settings_window", screen_name, (1000, 740), (900, 600))

    @Slot(str, str, result="QVariantMap")
    def btWindowGeometry(self, kind, screen_name):
        if kind not in {"add", "files"}:
            return {}
        return self._window_geometry("bt_" + kind + "_window", screen_name, (940, 640), (640, 420))

    def _window_geometry(self, key, screen_name, defaults, minima):
        screen = next((screen for screen in QGuiApplication.screens() if screen.name() == screen_name),
                      QGuiApplication.primaryScreen())
        area = screen.availableGeometry()
        bounds = {"x": area.x(), "y": area.y() + 32, "width": area.width(), "height": max(1, area.height() - 32)}
        saved = self._settings_service.get(key, {})
        if not isinstance(saved, dict):
            saved = {}
        def dimension(key, default, minimum, maximum):
            value = saved.get(key, default)
            value = value if type(value) is int else default
            return max(min(minimum, maximum), min(value, maximum))
        width = dimension("width", defaults[0], minima[0], bounds["width"])
        height = dimension("height", defaults[1], minima[1], bounds["height"])
        x = saved.get("x", bounds["x"] + (bounds["width"] - width) // 2)
        y = saved.get("y", bounds["y"] + (bounds["height"] - height) // 2)
        x = x if type(x) is int else bounds["x"]
        y = y if type(y) is int else bounds["y"]
        return {"bounds": bounds, "width": width, "height": height,
                "x": max(bounds["x"], min(x, bounds["x"] + bounds["width"] - width)),
                "y": max(bounds["y"], min(y, bounds["y"] + bounds["height"] - height))}

    @Slot(int, int, int, int)
    def saveSettingsGeometry(self, x, y, width, height):
        self._settings_service.set("settings_window", {"x": x, "y": y, "width": width, "height": height}, save=True)

    @Slot(str, int, int, int, int)
    def saveBtWindowGeometry(self, kind, x, y, width, height):
        if kind not in {"add", "files"}:
            return
        try:
            self._settings_service.set("bt_" + kind + "_window", {"x": x, "y": y, "width": width, "height": height}, save=True)
        except OSError:
            self.toastRequested.emit("BT 窗口位置未能保存", "warning")

    @Property(QObject, constant=True)
    def playlistEntryModel(self) -> QObject:
        return self._playlist_model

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

    def _evaluate_workspace_diagnostics(self, workspace: str | None = None) -> tuple[bool, str]:
        result = self._last_diagnostics
        if not result:
            return self._diagnostics_ok, self._diagnostics_summary
        dirs = result.get("directories") or {}
        tools = result.get("tools") or {}
        ws = workspace if workspace in {"video", "http", "bt"} else self._workspace
        if ws == "bt":
            problems: list[str] = []
            bt_dir = dirs.get("bt")
            bt_writable = bt_dir.get("writable", result.get("download_writable", True)) if bt_dir else result.get("download_writable", True)
            if not bt_writable:
                problems.append("BT 下载目录不存在或不可写")
            comp_state = str(self._bt_engine.componentStatus.get("state") or "")
            if comp_state in {"missing", "invalid", "mismatch"}:
                problems.append("BT 原生组件不可用")
            if self._bt_engine.network == "socks5" and not self._proxy_available:
                problems.append("BT 代理端口不可用")
            return (not problems, "；".join(problems) if problems else "BT 下载环境正常")
        if ws == "http":
            problems = []
            if "aria2" in tools and not tools["aria2"].get("available"):
                problems.append("缺少可用 aria2")
            http_dir = dirs.get("http")
            http_writable = http_dir.get("writable", result.get("download_writable", True)) if http_dir else result.get("download_writable", True)
            if not http_writable:
                problems.append("普通文件下载目录不存在或不可写")
            if self._settings_model.file_downloads.proxy_mode == "configured" and not self._proxy_available:
                problems.append("HTTP 代理端口不可用")
            return (not problems, "；".join(problems) if problems else "普通文件下载环境正常")
        problems = []
        missing = [name for name, probe in tools.items() if name != "aria2" and not probe.get("available")]
        if missing:
            problems.append("缺少 " + "、".join(missing))
        video_dir = dirs.get("video")
        video_writable = video_dir.get("writable", result.get("download_writable", True)) if video_dir else result.get("download_writable", True)
        if not video_writable:
            problems.append("视频下载目录不存在或不可写")
        if self._settings_model.network.default_route is ProxyMode.PROXY and not self._proxy_available:
            problems.append("代理端口不可用")
        return (not problems, "；".join(problems) if problems else "本机视频工具与下载目录检测正常")

    @Property(bool, notify=stateChanged)
    def workspaceDiagnosticsOk(self) -> bool:
        return self._evaluate_workspace_diagnostics()[0]

    @Property(str, notify=stateChanged)
    def workspaceDiagnosticsSummary(self) -> str:
        return self._evaluate_workspace_diagnostics()[1]

    @Property(bool, notify=stateChanged)
    def currentWorkspaceUsesHttpProxy(self) -> bool:
        if self._workspace == "bt":
            return self._bt_engine.network == "socks5"
        if self._workspace == "http":
            return self._settings_model.file_downloads.proxy_mode == "configured"
        return self._settings_model.network.default_route is ProxyMode.PROXY

    @Property("QVariantMap", notify=cacheChanged)
    def cacheStats(self) -> dict[str, Any]:
        return dict(self._cache_stats)

    @Property("QVariantMap", notify=cacheChanged)
    def cacheLastResult(self) -> dict[str, Any]:
        return dict(self._cache_last_result)

    @Slot(result=bool)
    def refreshCacheStats(self) -> bool:
        started = self._thumbnail_cache.refresh_stats()
        if started:
            self._cache_stats = {**self._cache_stats, "busy": True}
            self.cacheChanged.emit()
        return started

    @Slot(result=bool)
    def clearThumbnailCache(self) -> bool:
        started = self._thumbnail_cache.clear_cache()
        if started:
            self._cache_stats = {**self._cache_stats, "busy": True}
            self.cacheChanged.emit()
        return started

    def _cache_stats_ready(self, stats: dict[str, Any]) -> None:
        self._cache_stats = {
            **stats,
            "busy": False,
            "formatted_total": format_bytes(stats.get("total_bytes", 0)),
            "formatted_thumbnails": format_bytes(stats.get("thumbnail_bytes", 0)),
            "formatted_network": format_bytes(stats.get("network_bytes", 0)),
        }
        self.cacheChanged.emit()

    def _cache_clear_finished(self, result: dict[str, Any]) -> None:
        deleted = int(result.get("deleted_count", 0))
        freed_text = format_bytes(result.get("deleted_bytes", 0))
        skipped = int(result.get("skipped_count", 0))
        errors = int(result.get("error_count", 0))
        remaining_text = format_bytes(result.get("remaining_bytes", 0))
        summary = f"已清理 {deleted} 个缓存项（释放 {freed_text}），跳过 {skipped} 个，错误 {errors} 个；剩余 {remaining_text}"
        self._cache_last_result = {
            **result,
            "formatted_freed": freed_text,
            "formatted_remaining": remaining_text,
            "summary": summary,
        }
        self.toastRequested.emit(summary, "warning" if errors else "info")
        self.cacheChanged.emit()
        self.stateChanged.emit()

    @Property(str, notify=stateChanged)
    def toolStatusText(self) -> str:
        return self._tool_status_text

    @Property(str, notify=stateChanged)
    def diskFreeText(self) -> str:
        return self._disk_free_text

    @Property(bool, notify=stateChanged)
    def analysisBusy(self) -> bool:
        return self._analysis_busy

    @Property(bool, notify=stateChanged)
    def playlistAnalysisBusy(self) -> bool:
        return self._playlist_analysis_busy

    @Property(bool, notify=stateChanged)
    def playlistInspectorOpen(self) -> bool:
        return self._playlist_inspector_open

    @Property("QVariantMap", notify=stateChanged)
    def playlistAnalysisResult(self) -> dict[str, Any]:
        return dict(self._playlist_result)

    @Property(int, notify=stateChanged)
    def playlistTotalCount(self) -> int:
        return int(self._playlist_result.get("total_entries") or 0)

    @Property(int, notify=stateChanged)
    def playlistSelectedCount(self) -> int:
        return self._playlist_model.selectedCount

    @Property(str, notify=stateChanged)
    def playlistRecordSummary(self) -> str:
        return self._record_summary

    @Property(bool, notify=stateChanged)
    def playlistRecordsBusy(self) -> bool:
        return self._record_busy

    @Property("QVariantMap", notify=stateChanged)
    def taskDetails(self) -> dict[str, Any]:
        return self._task_details.snapshot

    @Property(QObject, constant=True)
    def btController(self):
        return self._bt_engine

    @Property(QObject, constant=True)
    def btImports(self):
        return self._bt_imports

    @Property("QVariantList", notify=stateChanged)
    def publicBtTasks(self):
        return self._queue.public_bt_names()

    @Property("QVariantMap", notify=stateChanged)
    def concurrencySettings(self):
        return {**self._settings_model.queue, "shared": self._settings_model.advanced.concurrent_downloads}

    @Property(str, notify=stateChanged)
    def concurrencyUsage(self):
        counts, policy = self._queue.category_usage(), self._queue.policy
        value = "BT %d/%d · 普通 %d/%d · 视频 %d/%d" % (counts["bt"], policy["bt"], counts["file"], policy["file"], counts["video"], policy["video"])
        if any(counts[key] > policy[key] for key in counts):
            value += " · 等待活动数降低"
        return value

    @Slot("QVariantMap", bool, result=bool)
    def saveConcurrency(self, value, consent):
        from mediadock.core.queue_policy import validate_policy
        try:
            policy = independent_policy({key: value[key] for key in self._settings_model.queue})
            shared = value.get("shared", self._settings_model.advanced.concurrent_downloads)
            if type(shared) is not int or not 1 <= shared <= 8:
                raise ValueError("共享并发需为 1–8")
            model = AppSettings.from_dict(self._settings_model.to_dict())
            model.queue = policy
            model.advanced.concurrent_downloads = shared
            self._settings_service.save_model(model)
            self._settings_model = self._settings_service.load_model()
            self._queue.configure_policy(policy)
            self.stateChanged.emit()
            return True
        except (KeyError, TypeError, ValueError, OSError) as error:
            self._status_message = str(error)
            self.stateChanged.emit()
            return False

    @Property(QObject, constant=True)
    def btDetailFiles(self):
        return self._bt_detail_files

    @Property("QVariantMap", notify=stateChanged)
    def btDetails(self):
        task = self._queue.get_task(self._bt_details_id)
        if not task or not is_bt_task(task):
            return {}
        bt = task["raw_options"]["bt"]
        from mediadock.core.display_text import detail_code, display_code
        status = task.get('status', '')
        started = bool(task.get('started_at')) or (type(bt.get('attempt')) is int and bt['attempt'] > 0)
        code = bt.get('tracker_error')
        tracker_error_text = ('暂无错误记录' if code is None or type(code) is int and code == 0 else
            f'最近一次错误代码{code}（具体原因未确认，可查看诊断）' if type(code) is int else
            '错误代码暂不可识别（可复制诊断）')
        private = bt.get('private') is True
        dht_text = ('DHT已禁用（私有种子限制）；节点数量未验证' if private else
            'DHT已启用，节点数量未验证（无采集时点）' if bt.get('profile', {}).get('dht') is True else 'DHT已禁用')
        from mediadock.services.task_details import redact_text
        return {"task_id": task["id"], "name": task["title"], "hashes": bt["hashes"],
                "task_status": status, "status_text": display_code('status', status),
                "engine_phase_label": '停机阶段（最后记录）' if status in {'cancelled', 'completed', 'failed'} else '引擎阶段',
                "engine_phase_text": detail_code('bt_phase', bt.get('phase'), status=status, started=started),
                "resume_text": detail_code('resume', bt.get('resume_state'), status=status, started=started),
                "tracker_state_text": detail_code('tracker', bt.get('tracker_state'), status=status, started=started),
                "tracker_error_text": tracker_error_text, "dht_text": dht_text,
                "download_limit_text": self.formatRate(self._settings_model.limit_for('bt')),
                "upload_limit_text": self.formatRate(self._settings_model.limit_for('bt', 'upload')),
                "downloaded": task.get("downloaded_bytes", 0), "error": redact_text(task.get("error_message") or ""),
                "tracker_revision": bt.get("trackers", {}).get("revision", 0),
                "tracker_applied": bt.get("trackers", {}).get("applied_revision"),
                "phase": bt.get("phase", "paused"), "version": "2.1.1.0",
                "uploaded": bt.get("uploaded", 0), "resume": bt.get("resume_state", "未运行"),
                "tracker_error": bt.get("tracker_error", 0), "network": bt["network"],
                "tracker_state": bt.get("tracker_state", "idle"),
                "download_limit": self._settings_model.limit_for("bt"),
                "upload_limit": self._settings_model.limit_for("bt", "upload"),
                "rate_status": self._bt_engine.rateStatus, "rate_source": "BT 全局会话",
                "full_seed": bt.get("full_seed", False), "private": bt.get("private", False),
                "host_version": bt.get("host_version", HOST_VERSION), "profile": bt.get("profile", {}),
                "connections_current": status in {'checking', 'downloading', 'sharing', 'analyzing'},
                "connected_downloaders": max(0, bt.get("connected_peers", 0) - bt.get("connected_seeds", 0)) if status in {'checking', 'downloading', 'sharing', 'analyzing'} else 0,
                "connected_seeds": bt.get("connected_seeds", 0) if status in {'checking', 'downloading', 'sharing', 'analyzing'} else 0,
                "network_status": bt.get("network_status", {}),
                "can_adopt": not self._bt_engine.is_running(task["id"]) and not self._bt_engine.switching,
                "profile_matches": bt.get("profile", {}) == self._bt_engine.networkProfile,
                "layout_mode_text": "独立任务目录（UUID）" if bt_layout_mode(bt) == "exclusive" else "自然目录",
                "save_location": bt_display_path(bt),
                "seeding_policy_text": format_seeding_policy(task_seeding_policy(bt)),
                "seeding_elapsed_text": format_seeding_duration(bt.get("seeding_elapsed", 0)),
                "seeding_remaining_text": format_seeding_duration(bt["seeding_remaining"]) if bt.get("seeding_remaining") is not None else ("持续" if status == "sharing" else "—"),
                "uploaded_text": format_bytes(bt.get("uploaded", 0)),
                "share_ratio_text": format_share_ratio(int(bt.get("uploaded") or 0), verified_selected_bytes(bt)),
                "upload_rate_text": (format_bytes(bt.get("upload_rate", 0)) + "/s") if status == "sharing" else "0 B/s"}

    @Slot('QVariant', result=str)
    def formatRate(self, value):
        if type(value) is not int or not 0 <= value <= 1024**3:
            return '限速值无效（可复制诊断）'
        return '不限速' if value == 0 else format_bytes(value) + '/s'

    @Property("QVariantMap", notify=stateChanged)
    def btTrackers(self):
        return self._bt_engine.tracker_snapshot(self._bt_details_id)

    @Slot(str)
    def openSettings(self, section="general"):
        if section == "downloads":
            section = "general"
        if section not in {"general", "file", "network", "bt", "video", "components"}:
            section = "general"
        self.settingsRequested.emit(section)

    @Property("QVariantMap", notify=taskSettingsChanged)
    def taskSettings(self):
        task = self._queue.get_task(self._task_settings_id)
        if not task:
            return {}
        result = {"task_id": task["id"], "generation": self._task_settings_generation,
                  "name": task["title"],
                  "directory": bt_display_path(task["raw_options"]["bt"]) if is_bt_task(task) else task.get("output_path", ""),
                  "status": task["status"], "is_bt": is_bt_task(task), "is_http": is_file_task(task)}
        if is_bt_task(task):
            bt = task["raw_options"]["bt"]
            running = self._bt_engine.is_running(task["id"])
            policy = task_seeding_policy(bt)
            result.update(files=[{**f, "selected": bool(p)} for f, p in zip(bt["files"], bt["priorities"])],
                priorities=list(bt["priorities"]), download_limit=bt.get("download_limit", 0),
                upload_limit=bt.get("upload_limit", 0), profile=deepcopy(bt.get("profile", {})),
                creation_profile=deepcopy(bt.get("creation_profile", bt.get("profile", {}))),
                global_profile=self._bt_engine.networkProfile,
                profile_matches=bt.get("profile", {}) == self._bt_engine.networkProfile,
                can_adopt=not running and not self._bt_engine.busy and not self._bt_engine.blocked(),
                can_save=not running and not self._bt_engine.busy and not self._bt_engine.blocked(),
                files_editable=not running and bt.get("attempt", 0) == 0,
                can_share=not running and task["status"] == "completed" and bool(bt.get("selected_complete")),
                can_stop_seeding=running and task["status"] == "sharing" and not bool(bt.get("stopping_seeding")),
                stopping_seeding=bool(bt.get("stopping_seeding")),
                is_sharing=task["status"] == "sharing",
                layout_mode_text="独立任务目录（UUID）" if bt_layout_mode(bt) == "exclusive" else "自然目录",
                save_location=bt_display_path(bt),
                seeding_policy=policy,
                seeding_policy_text=format_seeding_policy(policy),
                private=bool(bt.get("private")),
                options_revision=json.dumps([bt["priorities"], bt.get("download_limit", 0),
                    bt.get("upload_limit", 0), bt.get("attempt", 0), bt.get("profile", {}), policy], sort_keys=True))
        elif is_file_task(task):
            transfer = task["raw_options"][NAMESPACE]
            stopped = task["id"] not in self._queue.running_ids and not self._file_engine.is_running(task["id"])
            result.update(directory=transfer["directory"], connections=transfer["connections"],
                download_limit=transfer.get("download_limit", 0), network=transfer["network"],
                can_save=stopped and task["status"] in {"pending", "paused", "failed", "waiting_network"}
                         and not self._queue.scheduling_blocked,
                options_revision=json.dumps([transfer["connections"], transfer.get("download_limit", 0),
                    transfer.get("attempt", 0), transfer["network"]], sort_keys=True))
        else:
            result["summary"] = "此任务沿用创建时参数；当前合同未开放原任务参数修改。全局默认值在设置中修改。"
        kind = "bt" if result["is_bt"] else "file" if result["is_http"] else "video"
        result["effective_download_limit"] = self._settings_model.limit_for(kind)
        result["effective_upload_limit"] = self._settings_model.limit_for("bt", "upload") if kind == "bt" else 0
        namespace = "bt" if kind == "bt" else NAMESPACE
        result["historical_rate_request"] = deepcopy(task.get("raw_options", {}).get(namespace, {}).get("rate_policy", {}).get("historical_requested", {}))
        return result

    def _request_state_update(self):
        if not self._state_update_timer.isActive():
            self._state_update_timer.start()

    def _notify_task_settings(self):
        value = self.taskSettings if getattr(self, "_task_settings_id", "") else {}
        if value != self._task_settings_observed:
            self._task_settings_observed = value
            self.taskSettingsChanged.emit()

    @Property(QObject, constant=True)
    def taskTrackerModel(self):
        return self._task_tracker_model

    @Property("QVariantMap", notify=taskTrackersChanged)
    def taskTrackers(self):
        return dict(self._task_tracker_snapshot)

    @Slot(str, int, bool)
    def setTaskTrackerVisible(self, task_id, generation, visible):
        if not self._matches_task_settings(task_id, generation):
            return
        if self._task_tracker_visible == visible:
            return
        self._task_tracker_visible = visible
        self._task_tracker_job += 1
        self._task_tracker_requested = None
        if visible:
            if not self._task_tracker_snapshot:
                self._task_tracker_snapshot = {"task_id": task_id, "application": "正在读取 Tracker 状态", "rows": []}
                self.taskTrackersChanged.emit()
            self._task_tracker_timer.start()
            self._refresh_task_trackers()
        else:
            self._task_tracker_timer.stop()

    def _tracker_context(self, task):
        if not task or not is_bt_task(task):
            return None
        identity = task["id"]
        bt = task["raw_options"]["bt"]
        attempt = self._bt_engine.attempts.get(identity)
        config = bt.get("trackers", {})
        flags = (bool(attempt), bool(attempt and attempt.stop.is_set()), self._bt_engine.blocked(),
                 self._bt_engine.switching, self._bt_engine.closed.is_set())
        return (id(attempt), bt.get("attempt"), bt["profile"].get("generation"),
                config.get("revision", 0), config.get("applied_revision"),
                bt.get("tracker_status_revision"), flags)

    def _refresh_task_trackers(self):
        if not self._task_tracker_visible or self._task_tracker_running or self._exit_prepared:
            return
        identity, generation, job = self._task_settings_id, self._task_settings_generation, self._task_tracker_job
        task = self._queue.get_task(identity)
        context = self._tracker_context(task)
        if context is None:
            return
        self._task_tracker_requested = context
        # Retain the actual attempt while the projection runs; object identity
        # cannot be recycled into a later attempt using the same revision.
        attempt = self._bt_engine.attempts.get(identity)
        self._task_tracker_running = True
        def project():
            try:
                value = BtEngine.project_trackers(identity, task["raw_options"]["bt"], *context[-1])
            except Exception:
                value = {"task_id": identity, "application": "Tracker 状态读取失败，可重试", "projection_failed": True}
            try:
                self.trackerProjectionReady.emit(job, identity, generation, (context, value, attempt))
            except RuntimeError:
                pass
        self._task_tracker_thread = Thread(target=project, daemon=True, name="bt-tracker-projection")
        self._task_tracker_thread.start()

    @Slot(int, str, int, object)
    def _apply_task_trackers(self, job, identity, generation, payload):
        self._task_tracker_running = False
        context, value, attempt = payload
        if (job != self._task_tracker_job or not self._task_tracker_visible
                or not self._matches_task_settings(identity, generation)):
            return
        task = self._queue.get_task(identity)
        if (self._bt_engine.attempts.get(identity) is not attempt
                or context != self._tracker_context(task)):
            return
        if value.get("projection_failed"):
            value = {**self._task_tracker_snapshot, **value}
        self._task_tracker_model.update(value.get("rows", []))
        metadata = {key: item for key, item in value.items() if key != "rows"}
        previous = {key: item for key, item in self._task_tracker_snapshot.items() if key != "rows"}
        self._task_tracker_snapshot = value
        if metadata != previous:
            self.taskTrackersChanged.emit()

    def _matches_task_settings(self, task_id, generation):
        return task_id == self._task_settings_id and generation == self._task_settings_generation and bool(self._queue.get_task(task_id))

    @Slot(str)
    def openTaskSettings(self, task_id):
        self._task_tracker_visible = False
        self._task_tracker_timer.stop()
        self._task_tracker_job += 1
        self._task_tracker_requested = None
        self._task_tracker_snapshot = {}
        self._task_tracker_model.update([])
        self.taskTrackersChanged.emit()
        self._task_settings_generation += 1
        self._task_settings_id = task_id if self._queue.get_task(task_id) else ""
        self.stateChanged.emit()
        if self._task_settings_id:
            self.taskSettingsRequested.emit()

    @Slot(str, int)
    def closeTaskSettings(self, task_id, generation):
        if self._matches_task_settings(task_id, generation):
            self._task_settings_id = ""
            self._task_tracker_visible = False
            self._task_tracker_timer.stop()
            self._task_tracker_job += 1
            self._task_tracker_requested = None
            self._task_tracker_snapshot = {}
            self._task_tracker_model.update([])
            self.taskTrackersChanged.emit()
            self._task_settings_generation += 1
            self.stateChanged.emit()

    @Slot(str, int, str, "QVariantMap", result=bool)
    def saveTaskSettings(self, task_id, generation, revision, changes):
        snapshot = self.taskSettings
        if (not self._matches_task_settings(task_id, generation) or not snapshot.get("is_bt")
                or snapshot.get("options_revision") != revision):
            self.toastRequested.emit("任务参数已变化，请重新打开任务设置", "warning")
            return False
        saved = self._bt_engine.saveTaskOptions(task_id, changes)
        message = "任务设置已保存；开始或恢复时生效" if saved else "任务设置未保存：" + self._bt_engine.message
        self.toastRequested.emit(message, "info" if saved else "error")
        return saved

    @Slot(str, int, str, "QVariantMap", result=bool)
    def saveHttpTaskSettings(self, task_id, generation, revision, changes):
        snapshot = self.taskSettings
        if (not self._matches_task_settings(task_id, generation) or not snapshot.get("is_http")
                or not snapshot.get("can_save") or snapshot.get("options_revision") != revision):
            return False
        try:
            connections, limit = changes.get("connections"), changes.get("download_limit", 0)
            if any(type(value) not in (int, float) or not math.isfinite(value) or int(value) != value
                   for value in (connections, limit)):
                raise ValueError("连接数或限速无效")
            connections, limit = int(connections), int(limit)
            if connections not in {1, 4, 8} or not 0 <= limit <= 1073741824:
                raise ValueError("连接数或限速无效")
            task = self._queue.get_task(task_id)
            transfer = deepcopy(task["raw_options"][NAMESPACE])
            from mediadock.core.rate_policy import adopt_global_rates
            transfer.update(connections=connections, download_limit=limit)
            transfer = adopt_global_rates(transfer, "file")
            if changes.get("adopt_route"):
                expected = self._http_default_route()
                if changes.get("route_revision") != json.dumps(expected, sort_keys=True):
                    raise ValueError("全局网络策略已变化，请重新确认")
                from mediadock.core.network_routing import resolve_route
                proxy = resolve_route(task["url"], expected["mode"], expected["proxy"])
                transfer["network"] = {"mode": "proxy" if proxy else "direct", "proxy": proxy}
            self._queue.update_file_transfer(task_id, transfer)
            self.stateChanged.emit()
            return True
        except (ValueError, TypeError) as error:
            self.toastRequested.emit(str(error), "warning")
            return False

    def _http_default_route(self):
        proxy = self._settings_model.network.proxy_url if self._settings_model.network.default_route.value == "proxy" else ""
        return {"mode": "proxy" if proxy else "direct", "proxy": proxy}

    @Property(str, notify=stateChanged)
    def httpRouteRevision(self):
        return json.dumps(self._http_default_route(), sort_keys=True)

    @Slot(str, int, int, str, result=str)
    def taskTrackerUrl(self, task_id, generation, revision, identity):
        if not self._matches_task_settings(task_id, generation):
            return ""
        return self._bt_engine.trackerUrl(task_id, revision, identity)

    @Slot(str, int, int, str, str, str, result=bool)
    def editTaskTracker(self, task_id, generation, revision, action, identity, text):
        if (not self._matches_task_settings(task_id, generation)
                or not self._tracker_revision_matches(task_id, revision)):
            self.toastRequested.emit("Tracker 列表已变化，请重新选择", "warning")
            return False
        return self._bt_engine.editTracker(task_id, action, identity, text)

    def _tracker_revision_matches(self, task_id, revision):
        task = self._queue.get_task(task_id)
        return bool(task and is_bt_task(task) and task["raw_options"]["bt"].get("trackers", {}).get("revision", 0) == revision)

    @Slot(str, int, str, bool, result=bool)
    def adoptTaskProfile(self, task_id, generation, profile_generation, consent):
        return bool(consent and self._matches_task_settings(task_id, generation)
                    and profile_generation == self._bt_engine.networkProfile["generation"]
                    and self._bt_engine.adoptCurrentProfile(task_id))

    @Slot(str, int, str, bool, result=bool)
    def applyTaskTrackerSource(self, task_id, generation, source_id, consent):
        return bool(consent and self._matches_task_settings(task_id, generation)
                    and self._bt_imports.applySavedSource(task_id, source_id))

    @Slot(str, int, int, result=bool)
    def announceTaskTrackers(self, task_id, generation, revision):
        return bool(self._matches_task_settings(task_id, generation) and self._tracker_revision_matches(task_id, revision)
                    and self._bt_engine.announceTrackers(task_id))

    @Slot(str, int, bool)
    def shareTask(self, task_id, generation, consent):
        if consent and self._matches_task_settings(task_id, generation):
            self._bt_engine.share(task_id)

    @Slot(str)
    def startTaskSeeding(self, task_id: str) -> None:
        self._bt_engine.share(task_id)

    @Slot(str)
    def stopTaskSeeding(self, task_id: str) -> None:
        self._bt_engine.stop_seeding(task_id)

    @Slot(str)
    def copyTaskUrl(self, task_id):
        task = self._queue.get_task(task_id)
        if task:
            from mediadock.services.task_details import _share_url
            from mediadock.core.file_transfer import display_url
            value = display_url(task["raw_options"][NAMESPACE]["original_url"]) if is_file_task(task) else _share_url(task)
            QGuiApplication.clipboard().setText(value)

    @Slot()
    def copyBtDiagnostics(self):
        details = self.btDetails
        safe = {key: details.get(key) for key in ("task_status", "phase", "version", "resume", "tracker_error", "network", "full_seed",
            "download_limit", "upload_limit")}
        safe["host"] = self._bt_engine.owner.diagnostics()
        profile = details.get("profile", {})
        safe["profile"] = {key: profile.get(key) for key in ("id", "generation", "mode")}
        safe["host_version"] = details.get("host_version")
        safe["submission"] = self._bt_engine.submission
        safe["submission_trace"] = deepcopy(self._bt_engine.submission_trace)
        safe["global_rates"] = {"bt": self._bt_engine.rateStatus, "http": self._file_engine.rateStatus}
        QGuiApplication.clipboard().setText(json.dumps(safe, ensure_ascii=False, indent=2))

    @Slot(str)
    def openTaskDetails(self, task_id: str) -> None:
        task = self._queue.get_task(task_id)
        if task is None:
            self.closeTaskDetails()
            self.toastRequested.emit("任务已不存在", "info")
            return
        if is_bt_task(task):
            self._bt_details_id = task_id
            bt = task["raw_options"]["bt"]
            self._bt_detail_files.reset(bt["files"], bt["priorities"])
            self._bt_detail_files.update_progress(bt.get("file_progress", []))
            self.stateChanged.emit()
            self.btDetailsRequested.emit()
            return
        resolved = self._resolve_current_tools()
        probe = resolved.get("ffprobe")
        ffmpeg = resolved.get("ffmpeg")
        # Require the resolver's same-group pair, never a system PATH fallback.
        path = ""
        if (probe is not None and ffmpeg is not None
                and probe.source is not ToolSource.SYSTEM_PATH
                and ffmpeg.source is not ToolSource.SYSTEM_PATH
                and Path(probe.path).parent == Path(ffmpeg.path).parent):
            path = probe.path
        self._task_details.open(task, path)
        self.stateChanged.emit()

    @Slot()
    def closeTaskDetails(self) -> None:
        self._task_details.close()
        self.stateChanged.emit()

    @Slot()
    def copyTaskDiagnostics(self) -> None:
        if self._task_details.snapshot.get("task_id"):
            QGuiApplication.clipboard().setText(self._task_details.diagnostic_markdown())
            self.toastRequested.emit("已复制脱敏诊断信息（个人路径已隐藏）", "info")

    @Property(int, constant=True)
    def autoAnalyzeDebounceMs(self) -> int:
        return AUTO_ANALYZE_DEBOUNCE_MS

    @Property("QVariantMap", notify=stateChanged)
    def analysisResult(self) -> dict[str, Any]:
        return dict(self._analysis_result)

    @Property("QVariantMap", notify=stateChanged)
    def settings(self) -> dict[str, Any]:
        return self._qml_settings()

    @Property("QVariantMap", notify=stateChanged)
    def fileToolStatus(self) -> dict[str, Any]:
        return dict(self._file_tool_status)

    @Property("QVariantMap", notify=stateChanged)
    def fileDownloadSettings(self) -> dict[str, Any]:
        values = self._settings_model.to_dict()["file_downloads"]
        values["proxy_mode"] = "configured" if self._settings_model.network.default_route is ProxyMode.PROXY else "direct"
        values["http_proxy"] = self._settings_model.network.proxy_url
        return values

    @Slot(int, bool, str, result=bool)
    def saveFileDownloadSettings(self, connections: int, configured: bool, proxy: str) -> bool:
        try:
            if connections not in {1, 4, 8}:
                raise ValueError("每文件连接数只能为 1、4 或 8")
            proxy = validate_http_proxy(proxy)
            if configured and not proxy:
                raise ValueError("请填写普通文件专用 HTTP 代理地址")
            model = AppSettings.from_dict(self._settings_model.to_dict())
            model.file_downloads.default_connections = connections
            model.network.default_route = ProxyMode.PROXY if configured else ProxyMode.DIRECT
            model.network.proxy_url = proxy
            proxy_changed = model.network.proxy_url != self._settings_model.network.proxy_url
            self._settings_service.save_model(model)
            if proxy_changed:
                self._bt_imports.cancelSources()
            self._settings_model = self._settings_service.load_model()
            self.stateChanged.emit()
            return True
        except (ValueError, OSError):
            self.toastRequested.emit("普通文件设置未保存：请检查连接数、无凭据 HTTP 代理地址和设置目录", "error")
            return False

    @Property(str, notify=stateChanged)
    def defaultQuality(self) -> str:
        return _QUALITY_TO_LABEL.get(self._settings_model.general.quality.value, "原始最高")

    @Property(str, notify=stateChanged)
    def defaultContainer(self) -> str:
        return self._settings_model.general.container.value

    @Property(str, notify=stateChanged)
    def downloadDirectory(self) -> str:
        return self._settings_model.directory_for("video")

    @Property(str, notify=stateChanged)
    def btDownloadDirectory(self) -> str:
        return self._settings_model.directory_for("bt")

    @Property(str, notify=stateChanged)
    def fileDownloadDirectory(self) -> str:
        return self._settings_model.directory_for("file")

    @Property("QVariantMap", notify=downloadDirectoriesChanged)
    def lastDownloadDirectories(self):
        return {kind: self._settings_model.transfers[kind].get("last_download_directory", "")
                for kind in ("video", "file", "bt")}

    @Slot(str, result=str)
    def recallDownloadDirectory(self, kind):
        value = self._settings_model.transfers.get(kind, {}).get("last_download_directory", "")
        if not value:
            self.toastRequested.emit("尚未记录上次下载目录", "info")
            return ""
        if self._directory_writable(value):
            return value
        self.toastRequested.emit("上次目录暂不可用，请浏览或选默认目录", "warning")
        return ""

    @staticmethod
    def _directory_writable(value):
        try:
            path = Path(value)
            if not path.is_absolute() or not path.is_dir():
                return False
            if os.name != "nt":
                return os.access(path, os.W_OK | os.X_OK)
            # Request FILE_ADD_FILE on the directory without creating a probe file.
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                           wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            kernel.CreateFileW.restype = wintypes.HANDLE
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel.CreateFileW(str(path), 0x0002, 7, None, 3, 0x02000000, None)
            if handle == wintypes.HANDLE(-1).value:
                return False
            kernel.CloseHandle(handle)
            return True
        except (OSError, ValueError):
            return False

    def _remember_download_directory(self, kind, directory):
        if not directory or self._settings_model.transfers[kind].get("last_download_directory") == directory:
            return
        try:
            path = Path(directory)
            if not path.is_absolute():
                return
            if os.name == "nt" and any(part.endswith((" ", ".")) or Path(part).is_reserved()
                                       or any(c in '<>:"|?*' or ord(c) < 32 for c in part)
                                       for part in path.parts[1:]):
                return
            # New video/file destinations can be created on start. Never create them to record a choice.
            ancestor = path
            while not ancestor.exists() and ancestor.parent != ancestor:
                ancestor = ancestor.parent
            if not self._directory_writable(ancestor):
                return
            model = AppSettings.from_dict(self._settings_model.to_dict())
            model.transfers[kind]["last_download_directory"] = str(path)
            self._settings_service.save_model(model)
            self._settings_model = model
            self.downloadDirectoriesChanged.emit()
        except (OSError, ValueError):
            self.toastRequested.emit("任务已加入队列，上次下载目录未保存", "warning")

    @Property(str, notify=stateChanged)
    def currentDownloadDirectory(self) -> str:
        return self._current_download_directory

    @property
    def _status_message(self) -> str:
        return self._workspace_status_messages.get(self._workspace, "就绪")

    @_status_message.setter
    def _status_message(self, value: str) -> None:
        self._workspace_status_messages[self._workspace] = str(value or "就绪")

    def _set_workspace_status(self, workspace: str | None, message: str) -> None:
        target = workspace if workspace in self._workspace_status_messages else self._workspace
        self._workspace_status_messages[target] = str(message or "就绪")

    @Property(str, notify=stateChanged)
    def statusMessage(self) -> str:
        return self._workspace_status_messages.get(self._workspace, "就绪")

    @Slot(str, result=str)
    def workspaceStatusMessage(self, kind: str) -> str:
        return self._workspace_status_messages.get(kind, "就绪")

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
        return self._queue.task_count

    @Property(int, notify=stateChanged)
    def waitingCount(self) -> int:
        return int(self._queue.summary()["waiting"])

    @Property(int, notify=stateChanged)
    def activeCount(self) -> int:
        return int(self._queue.summary()["active"])

    @Property(int, notify=stateChanged)
    def downloadingCount(self) -> int:
        return int(self._queue.summary().get("downloading_active", 0))

    @Property(int, notify=stateChanged)
    def seedingCount(self) -> int:
        return int(self._queue.summary().get("sharing_active", 0))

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
            "videoDirectory": model.directory_for("video"),
            "fileDirectory": model.directory_for("file"),
            "btDirectory": model.directory_for("bt"),
            "videoDownloadLimit": model.limit_for("video"),
            "fileDownloadLimit": model.limit_for("file"),
            "btDownloadLimit": model.limit_for("bt"),
            "btUploadLimit": model.limit_for("bt", "upload"),
            "btSeedingMode": model.bt_seeding_policy()["mode"],
            "btSeedingMinutes": model.bt_seeding_policy()["duration_minutes"],
            "btSeedingSummary": format_seeding_policy(model.bt_seeding_policy()),
            "btRateStatus": self._bt_engine.rateStatus,
            "fileRateStatus": self._file_engine.rateStatus,
            "defaultQuality": _QUALITY_TO_LABEL.get(model.general.quality.value, "原始最高"),
            "defaultContainer": model.general.container.value,
            "theme": model.general.theme.value,
            "completionAction": model.general.completion_behavior,
            "showNotifications": model.general.show_notifications,
            "keepAwake": model.general.keep_awake,
            "restoreTasks": model.general.restore_incomplete_tasks,
            "proxyUrl": model.network.proxy_url,
            "defaultRoute": model.network.default_route.value,
            "fileDefaultConnections": model.file_downloads.default_connections,
            "socketTimeout": model.network.connection_timeout,
            "retries": model.network.retries,
            "fragmentRetries": model.network.fragment_retries,
            "sleepMin": model.network.sleep_interval_min,
            "sleepMax": model.network.sleep_interval_max,
            "youtubeCookie": model.cookies.youtube_mode.value,
            "bilibiliCookie": model.cookies.mode_for(SiteType.BILIBILI).value,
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
        if self._ui_ready:
            return
        self._ui_ready = True
        self._task_model.reset_tasks(
            [self._task_with_file_state(task) for task in self._queue.tasks]
        )
        for kind, model in self._workspace_models.items():
            model.reset_tasks([self._task_with_file_state(task) for task in self._queue.queue_for(kind).tasks])
        self._refresh_task_file_watches()
        for task in self._queue.tasks:
            self._request_task_thumbnail(task)
        # Let the first window paint before launching local tool probes.  The
        # manual refresh action still runs diagnostics immediately.
        self._startup_diagnostics_timer.start()
        if not self._tool_updates._startup_done:
            self._startup_update_timer.start()
        restored = len(self._queue.tasks)
        if restored:
            self._status_message = (f"已恢复 {restored} 个历史任务；仅重新调度上次正常退出中断的任务。"
                if self._settings_model.general.restore_incomplete_tasks else
                f"已加载 {restored} 个历史任务；启动自动恢复已关闭。")
        self._sync_tool_update_scheduling()
        self.stateChanged.emit()

    def _media_tools_busy(self) -> bool:
        if self._analyzer.is_running or self._playlist_analyzer.is_running:
            return True
        return self._engine_router.has_active_processes

    @Slot()
    def _sync_tool_update_scheduling(self) -> None:
        blocked = (self._exit_prepared or self._lifecycle_gate or self._tool_updates.updating
                   or (self._startup_has_history and not self._ui_ready))
        changed = self._queue.set_scheduling_blocked(blocked)
        if changed and not blocked:
            self._queue.pump()

    def _tool_operation_finished(self, operation: str, success: bool) -> None:
        if success and operation.startswith("update"):
            self.runDiagnostics()
        self.stateChanged.emit()

    @Slot()
    def runDiagnostics(self) -> None:
        self._startup_diagnostics_timer.stop()
        self._diagnostics_summary = "正在检查 yt-dlp、FFmpeg、ffprobe、Deno、aria2、代理与下载目录…"
        self._status_message = "正在运行环境检测"
        self.stateChanged.emit()
        self._diagnostics.run(self._qml_settings())

    @Slot(dict)
    def _diagnostics_completed(self, result: dict[str, Any]) -> None:
        self._last_diagnostics = dict(result)
        self._diagnostics_ok = bool(result.get("ok"))
        self._diagnostics_summary = str(result.get("summary") or "环境检测完成")
        proxy_result = result.get("proxy_available")
        self._proxy_available = self._proxy_available_now() if proxy_result is None else bool(proxy_result)
        # Diagnostics checks the persisted default directory for writability, but
        # the main-page capacity indicator follows the live current path.
        self._refresh_current_disk_free()
        tools = result.get("tools") or {}
        self._tool_updates.apply_local_diagnostics(tools)
        if "aria2" in tools:
            self._file_tool_status = dict(tools["aria2"])
            self._file_engine.owner.executable = str(self._file_tool_status.get("path") or "")
        lines: list[str] = []
        for name in ("yt-dlp", "ffmpeg", "ffprobe", "deno", "aria2"):
            probe = tools.get(name) or {}
            marker = "✓" if probe.get("available") else "✕"
            detail = probe.get("version") or probe.get("hint") or "未找到"
            path = probe.get("path") or ("未找到应用管理的工具" if name == "aria2" else "自动搜索 PATH")
            lines.append(f"{marker} {name}: {detail} [{probe.get('source') or 'unavailable'}]\n  {path}")
        self._tool_status_text = "\n".join(lines)
        self._network_status = "代理可用" if self._proxy_available else "代理不可用"
        for ws in ("video", "http", "bt"):
            if self._workspace_status_messages.get(ws) in {"就绪", "正在运行环境检测"}:
                self._workspace_status_messages[ws] = self._evaluate_workspace_diagnostics(ws)[1]
        self._queue.set_proxy_available(self._proxy_available)
        self._log.append(self._diagnostics_summary, level="info", source="环境")
        self.stateChanged.emit()

    def _proxy_available_now(self) -> bool:
        try:
            # Background polling probes loopback only. A remote proxy is not
            # declared unavailable merely because automatic probing is skipped.
            host = urlsplit(self._settings_model.network.proxy_url).hostname or ""
            from mediadock.core.network_checker import is_loopback_host
            if host and not is_loopback_host(host):
                return True
            return self._network_checker.is_proxy_available(self._settings_model.network.proxy_url)
        except (OSError, ValueError):
            return False

    def _poll_proxy(self) -> None:
        available = self._proxy_available_now()
        if available == self._proxy_available:
            return
        self._proxy_available = available
        self._network_status = "代理可用" if available else "代理不可用"
        self._queue.set_proxy_available(available)
        proxy_msg = "代理已恢复" if available else "代理不可用；使用代理的任务将等待网络"
        if self._settings_model.network.default_route is ProxyMode.PROXY:
            self._set_workspace_status("video", proxy_msg)
        if self._settings_model.file_downloads.proxy_mode == "configured":
            self._set_workspace_status("http", proxy_msg)
        if self._bt_engine.network == "socks5":
            self._set_workspace_status("bt", proxy_msg)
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

    def _build_playlist_request(self, url: str) -> _PlaylistRequest | None:
        canonical_url = _canonical_media_url(url, require_complete_host=True)
        if not canonical_url:
            return None
        try:
            if detect_site(url) is not SiteType.YOUTUBE:
                return None
            info = inspect_youtube_url(url)
        except (TypeError, ValueError):
            return None
        if not info.has_playlist:
            return None
        self._playlist_generation += 1
        return _PlaylistRequest(
            url=url,
            playlist_id=info.playlist_id,
            identity=(canonical_url, info.playlist_id),
            generation=self._playlist_generation,
        )

    def _playlist_request_is_current(
        self, request: _PlaylistRequest | None
    ) -> bool:
        desired = self._playlist_desired_request
        return bool(
            self._playlist_inspector_open
            and request is not None
            and desired is not None
            and request.identity == desired.identity
            and request.generation == desired.generation
        )

    @Slot(str)
    def openPlaylistInspector(self, url: str) -> None:  # noqa: N802 - QML API
        text = str(url or "").strip()
        request = self._build_playlist_request(text)
        if request is None:
            self.toastRequested.emit(
                "请输入包含 playlist 标识的 YouTube 链接后再打开 Playlist Inspector",
                "warning",
            )
            return
        if self._tool_updates.updating:
            self.toastRequested.emit("媒体工具正在更新，请等待验证完成后再分析", "warning")
            return

        self._playlist_inspector_open = True
        self._invalidate_playlist_records()
        self._playlist_desired_request = request
        self._playlist_pending_request = None
        self._playlist_result = {}
        self._playlist_model.clear()
        self._playlist_analysis_busy = True
        self._status_message = "正在读取播放列表条目…"
        self.playlistInspectorRequested.emit()
        self.stateChanged.emit()

        if self._playlist_analyzer.is_running:
            self._playlist_pending_request = request
            self._playlist_analyzer.cancel()
        else:
            self._launch_playlist_analysis(request)

    def _launch_playlist_analysis(self, request: _PlaylistRequest) -> None:
        if self._exit_draining or self._exit_prepared or self._lifecycle_gate:
            self._playlist_pending_request = None
            self._playlist_analysis_busy = False
            return
        if not self._playlist_request_is_current(request):
            return
        if self._tool_updates.updating:
            self._playlist_analysis_busy = False
            self._status_message = "媒体工具正在更新，播放列表分析未启动"
            self.stateChanged.emit()
            return
        try:
            if self._settings_model.network.route_for(SiteType.YOUTUBE, hostname_from_url(request.url)) is ProxyMode.PROXY and not self._proxy_available_now():
                self._playlist_analysis_busy = False
                self._status_message = "代理不可用：播放列表分析未启动"
                self.toastRequested.emit(
                    "代理不可用，YouTube 播放列表分析未启动", "warning"
                )
                self.stateChanged.emit()
                return
            command = CommandBuilder(
                self._current_settings()
            ).build_playlist_analysis_process_command(request.url)
            self._playlist_analyzer.yt_dlp_path = command.program
            self._playlist_active_request = request
            self._playlist_analysis_busy = True
            self._playlist_analyzer.analyze(
                request.url, command=command, timeout_ms=90_000
            )
        except (TypeError, ValueError, OSError, RuntimeError) as exc:
            self._playlist_active_request = None
            self._playlist_analysis_busy = False
            self._playlist_result = {}
            self._playlist_model.clear()
            self._status_message = f"无法开始播放列表分析：{exc}"
            self._log.append(str(exc), level="warning", source="播放列表分析")
            self.toastRequested.emit(self._status_message, "error")
            self.stateChanged.emit()

    def _launch_pending_playlist_analysis(self) -> None:
        pending = self._playlist_pending_request
        self._playlist_pending_request = None
        if pending is not None and self._playlist_request_is_current(pending):
            self._launch_playlist_analysis(pending)

    def _playlist_analysis_started(self) -> None:
        self._playlist_analysis_busy = True
        self._set_workspace_status("video", "正在读取播放列表条目…")
        self.stateChanged.emit()

    def _playlist_analysis_completed(self, result: dict[str, Any]) -> None:
        request = self._playlist_active_request
        self._playlist_active_request = None
        self._playlist_analysis_busy = False
        if request is None:
            return
        if not self._playlist_request_is_current(request):
            self._launch_pending_playlist_analysis()
            return
        self._playlist_result = dict(result or {})
        self._playlist_model.set_result(self._playlist_result)
        self.refreshPlaylistRecords()
        self._set_workspace_status("video", "播放列表分析完成")
        self.stateChanged.emit()

    def _playlist_analysis_failed(self, code: str, message: str, raw: str) -> None:
        request = self._playlist_active_request
        self._playlist_active_request = None
        self._playlist_analysis_busy = False
        if request is not None and not self._playlist_request_is_current(request):
            if raw or message:
                self._log.append(raw or message, level="warning", source="陈旧播放列表分析")
            self._launch_pending_playlist_analysis()
            return
        if request is None:
            return
        self._playlist_result = {}
        self._playlist_model.clear()
        self._set_workspace_status("video", message)
        self._log.append(raw or message, level="error", source="播放列表分析")
        self.toastRequested.emit(message, "error")
        self.stateChanged.emit()

    def _playlist_analysis_cancelled(self) -> None:
        self._playlist_active_request = None
        self._playlist_analysis_busy = False
        if self._playlist_inspector_open:
            self._launch_pending_playlist_analysis()
        self.stateChanged.emit()

    @Slot()
    def cancelPlaylistAnalysis(self) -> None:  # noqa: N802 - QML API
        self._invalidate_playlist_records()
        self._playlist_generation += 1
        self._playlist_desired_request = None
        self._playlist_pending_request = None
        if not self._playlist_analyzer.cancel():
            self._playlist_analysis_busy = False
        self._playlist_result = {}
        self._playlist_model.clear()
        self._status_message = "播放列表分析已取消"
        self.stateChanged.emit()

    @Slot()
    def closePlaylistInspector(self) -> None:  # noqa: N802 - QML API
        self._invalidate_playlist_records()
        self._playlist_generation += 1
        self._playlist_inspector_open = False
        self._playlist_desired_request = None
        self._playlist_pending_request = None
        self._playlist_active_request = None
        self._playlist_analysis_busy = False
        self._playlist_result = {}
        self._playlist_model.clear()
        self._playlist_analyzer.cancel()
        self.stateChanged.emit()

    def _invalidate_playlist_records(self) -> None:
        self._record_generation += 1
        self._record_refresh_timer.stop()
        self._record_service.invalidate()
        self._record_busy = False
        self._record_summary = "下载记录：尚未载入"

    @Slot()
    def refreshPlaylistRecords(self) -> None:
        if not self._playlist_inspector_open or not self._playlist_result:
            return
        self._record_generation += 1
        self._record_busy = True
        self._playlist_model.mark_records_pending()
        self._record_summary = "下载记录：正在读取…"
        advanced = self._settings_model.advanced
        self._record_service.refresh(
            self._record_generation, self._playlist_model.entries(),
            advanced.archive_path(SiteType.YOUTUBE), advanced.archive_enabled,
            str(self._database.path), self._queue.tasks,
        )
        self.stateChanged.emit()

    @Slot(int, dict)
    def _playlist_records_completed(self, generation: int, snapshot: dict[str, Any]) -> None:
        if generation != self._record_generation or not self._playlist_inspector_open:
            return
        self._record_busy = False
        self._playlist_model.update_records(snapshot.get("records") or {})
        archive = str(snapshot.get("archive_state") or "unreadable")
        labels = {"loaded": "已载入", "missing": "Archive 尚未建立", "disabled": "Archive 未启用",
                  "unreadable": "Archive 读取失败", "updating": "Archive 正在更新，请刷新"}
        self._record_summary = "下载记录：" + labels.get(archive, "无法读取")
        if snapshot.get("error"):
            self._record_summary += " · 部分记录无法判断"
        self.stateChanged.emit()

    @Slot()
    def selectPlaylistUndownloaded(self) -> None:
        self._playlist_model.selectUndownloaded()

    @Slot(str, bool)
    def setPlaylistEntrySelected(self, row_key: str, selected: bool) -> None:  # noqa: N802
        self._playlist_model.setSelected(row_key, selected)

    @Slot()
    def selectPlaylistAll(self) -> None:  # noqa: N802
        self._playlist_model.selectAll()

    @Slot()
    def clearPlaylistSelection(self) -> None:  # noqa: N802
        self._playlist_model.clearSelection()

    @Slot()
    def invertPlaylistSelection(self) -> None:  # noqa: N802
        self._playlist_model.invertSelection()

    @Slot(int, int)
    def selectPlaylistRange(self, start: int, end: int) -> None:  # noqa: N802
        self._playlist_model.selectRange(start, end)

    @Slot(str)
    def selectPlaylistRangeText(self, text: str) -> None:  # noqa: N802
        import re

        match = re.fullmatch(r"\s*(\d+)\s*[-~至]\s*(\d+)\s*", str(text or ""))
        if match is None:
            self.toastRequested.emit("范围格式示例：1 - 20", "warning")
            return
        self.selectPlaylistRange(int(match.group(1)), int(match.group(2)))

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
        self._auto_analysis_timer.stop()
        self._pending_analysis_request = None
        request = self._new_analysis_request(
            url.strip(), download_scope, connectivity_test=""
        )
        if request is None:
            self._analysis_start_error(ValueError("请输入完整的 HTTP(S) 媒体链接"))
            return
        self._desired_analysis_request = request
        self._clear_analysis_view()
        self._queue_or_launch_analysis(request)

    @Slot(str)
    @Slot(str, str)
    def scheduleAnalysis(self, url: str, download_scope: str = "") -> None:
        """Debounce URL edits while keeping one yt-dlp analysis process."""

        text = url.strip()
        candidate = self._build_analysis_request(
            text,
            download_scope,
            generation=self._analysis_generation + 1,
            connectivity_test="",
        )
        current = self._desired_analysis_request
        if (
            candidate is not None
            and current is not None
            and candidate.identity == current.identity
        ):
            return

        self._auto_analysis_timer.stop()
        if candidate is None:
            self._analysis_generation += 1
            self._desired_analysis_request = None
            self._pending_analysis_request = None
            self._clear_analysis_view()
            self._analysis_url = ""
            self._analysis_scope = ""
            self._status_message = "就绪" if not text else "请输入完整的 HTTP(S) 媒体链接"
            self.stateChanged.emit()
            return

        self._analysis_generation += 1
        request = self._build_analysis_request(
            text,
            download_scope,
            generation=self._analysis_generation,
            connectivity_test="",
        )
        if request is None:  # Kept fail-closed if URL parsing changes unexpectedly.
            return
        self._desired_analysis_request = request
        self._pending_analysis_request = None
        if self._analysis_result_identity != request.identity:
            self._clear_analysis_view()
        if (
            self._last_successful_analysis_identity == request.identity
            and self._analysis_result_identity == request.identity
        ):
            self.stateChanged.emit()
            return
        self._auto_analysis_timer.start()
        self.stateChanged.emit()

    def _new_analysis_request(
        self, url: str, download_scope: str, *, connectivity_test: str
    ) -> _AnalysisRequest | None:
        self._analysis_generation += 1
        return self._build_analysis_request(
            url,
            download_scope,
            generation=self._analysis_generation,
            connectivity_test=connectivity_test,
        )

    def _build_analysis_request(
        self,
        url: str,
        download_scope: str,
        *,
        generation: int,
        connectivity_test: str,
    ) -> _AnalysisRequest | None:
        canonical_url = _canonical_media_url(url, require_complete_host=True)
        if not canonical_url:
            return None
        try:
            site = detect_site(url)
            effective_scope = (
                self._youtube_download_scope(url, download_scope).value
                if site is SiteType.YOUTUBE
                else ""
            )
        except (TypeError, ValueError):
            return None
        return _AnalysisRequest(
            url=url,
            scope=effective_scope,
            identity=(canonical_url, effective_scope),
            generation=generation,
            connectivity_test=connectivity_test,
        )

    def _clear_analysis_view(self) -> None:
        self._analysis_result = {}
        self._analysis_result_identity = None
        self._analysis_thumbnail_source = ""

    def _auto_analysis_timeout(self) -> None:
        request = self._desired_analysis_request
        if request is None:
            return
        if (
            self._analysis_result_identity == request.identity
            and self._last_successful_analysis_identity == request.identity
        ):
            return
        self._queue_or_launch_analysis(request)

    def _queue_or_launch_analysis(self, request: _AnalysisRequest) -> None:
        if self._active_analysis_request is not None:
            self._pending_analysis_request = request
            return
        self._launch_analysis(request)

    def _start_analysis(
        self, url: str, *, connectivity_test: str, download_scope: str = ""
    ) -> None:
        self._auto_analysis_timer.stop()
        self._pending_analysis_request = None
        request = self._new_analysis_request(
            url.strip(), download_scope, connectivity_test=connectivity_test
        )
        if request is None:
            self._analysis_start_error(ValueError("请输入完整的 HTTP(S) 媒体链接"))
            return
        self._desired_analysis_request = request
        self._clear_analysis_view()
        self._queue_or_launch_analysis(request)

    def _launch_analysis(self, request: _AnalysisRequest) -> None:
        if self._exit_draining or self._exit_prepared or self._lifecycle_gate:
            self._pending_analysis_request = None
            return
        if self._tool_updates.updating:
            self.toastRequested.emit("媒体工具正在更新，请等待验证完成后再分析", "warning")
            return
        try:
            site = detect_site(request.url)
            if (
                self._settings_model.network.route_for(site, hostname_from_url(request.url)) is ProxyMode.PROXY
                and not self._proxy_available_now()
            ):
                self._proxy_available = False
                self._network_status = "代理不可用"
                self._status_message = "代理不可用：分析未启动"
                self.stateChanged.emit()
                self.toastRequested.emit("代理不可用，请检查代理或改用直连", "warning")
                return
            command = CommandBuilder(self._current_settings()).build_analysis_process_command(
                request.url, site=site, download_scope=request.scope or None
            )
            self._clear_analysis_view()
            self._analysis_url = request.url
            self._analysis_scope = request.scope
            self._connectivity_test = request.connectivity_test
            self._active_analysis_request = request
            self._analysis_busy = True
            self._status_message = "正在通过 yt-dlp 分析媒体信息…"
            self.stateChanged.emit()
            self._analyzer.yt_dlp_path = command.program
            self._analyzer.analyze(
                request.url, command=command, timeout_ms=90_000
            )
        except (TypeError, ValueError, OSError, RuntimeError) as exc:
            self._active_analysis_request = None
            self._analysis_busy = False
            self._analysis_start_error(exc)

    def _analysis_start_error(self, exc: Exception) -> None:
        self._clear_analysis_view()
        self._analysis_url = ""
        self._analysis_scope = ""
        self._status_message = f"无法开始分析：{exc}"
        self._log.append(str(exc), level="warning", source="分析")
        self.toastRequested.emit(self._status_message, "error")
        self.stateChanged.emit()

    @Slot()
    def cancelAnalysis(self) -> None:
        self._auto_analysis_timer.stop()
        self._pending_analysis_request = None
        if not self._analyzer.cancel():
            self.toastRequested.emit("当前没有可取消的分析任务", "info")

    def _analysis_started(self) -> None:
        self._analysis_busy = True
        self._status_message = "正在通过 yt-dlp 分析媒体信息…"
        self.stateChanged.emit()

    def _active_request_is_current(self, request: _AnalysisRequest | None) -> bool:
        desired = self._desired_analysis_request
        return bool(
            request is not None
            and desired is not None
            and request.identity == desired.identity
            and request.generation == desired.generation
        )

    def _launch_pending_analysis(self) -> None:
        pending = self._pending_analysis_request
        self._pending_analysis_request = None
        desired = self._desired_analysis_request
        if (
            pending is None
            or desired is None
            or pending.identity != desired.identity
            or pending.generation != desired.generation
        ):
            return
        self._launch_analysis(pending)

    def _analysis_completed(self, result: dict[str, Any]) -> None:
        request = self._active_analysis_request
        self._active_analysis_request = None
        self._analysis_busy = False
        if request is not None and not self._active_request_is_current(request):
            self._clear_analysis_view()
            self._status_message = (
                "等待分析最新链接…"
                if self._desired_analysis_request is not None
                else "就绪"
            )
            self.stateChanged.emit()
            self._launch_pending_analysis()
            return
        if request is None:
            # A completion without the exact launch token cannot establish
            # identity and is therefore ignored.
            return
        max_resolution = result.get("max_resolution")
        media_type = str(result.get("media_type") or "single")
        try:
            normalized_site = detect_site(request.url).value
        except (TypeError, ValueError):
            normalized_site = "generic"
        effective_scope = request.scope
        if normalized_site == SiteType.YOUTUBE.value and not effective_scope:
            effective_scope = self._youtube_download_scope(request.url).value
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
        metadata = canonical_media_metadata(
            result, source_url=request.url, site=normalized_site
        )
        uploader = str(metadata.get("uploader") or "")
        thumbnail = str(metadata.get("thumbnail_url") or "")
        self._analysis_result = {
            **result,
            **metadata,
            "sourceUrl": request.url,
            "media_type": media_type,
            "video_count": video_count,
            "site": normalized_site,
            "siteName": _SITE_NAMES.get(normalized_site, "通用站点"),
            "author": uploader,
            "uploader": uploader,
            "durationText": _duration_text(metadata.get("duration")),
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
            "is_playlist": media_type not in {"single", "video"},
        }
        self._analysis_result["thumbnail_url"] = thumbnail
        self._analysis_result["thumbnail"] = thumbnail
        self._analysis_url = request.url
        self._analysis_scope = effective_scope
        self._analysis_result_identity = request.identity
        self._last_successful_analysis_identity = request.identity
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
        if request.connectivity_test:
            self.toastRequested.emit(f"{request.connectivity_test}连通性测试成功", "info")
            self._connectivity_test = ""
        self._set_workspace_status("video", "分析完成")
        self.stateChanged.emit()

    def _analysis_failed(self, code: str, message: str, raw: str) -> None:
        request = self._active_analysis_request
        self._active_analysis_request = None
        self._analysis_busy = False
        if request is not None and not self._active_request_is_current(request):
            if raw or message:
                self._log.append(message or "分析失败，请查看日志", level="warning", source="陈旧分析")
            self._clear_analysis_view()
            self.stateChanged.emit()
            self._launch_pending_analysis()
            return
        self._clear_analysis_view()
        self._analysis_url = ""
        self._analysis_scope = ""
        self._set_workspace_status("video", message)
        # MediaAnalyzer already streamed stderr through logLine. Append the
        # user-facing outcome once, not the full stderr transcript a second time.
        self._log.append(message, level="error", source="分析")
        self.toastRequested.emit(message, "error")
        self._connectivity_test = ""
        self.stateChanged.emit()

    def _analysis_cancelled(self) -> None:
        request = self._active_analysis_request
        self._active_analysis_request = None
        self._analysis_busy = False
        if request is not None and not self._active_request_is_current(request):
            self._clear_analysis_view()
            self.stateChanged.emit()
            self._launch_pending_analysis()
            return
        self._clear_analysis_view()
        self._analysis_url = ""
        self._analysis_scope = ""
        self._set_workspace_status("video", "分析已取消")
        self._connectivity_test = ""
        self.stateChanged.emit()

    def _thumbnail_ready(self, original: str, local_url: str) -> None:
        if self._analysis_thumbnail_source == original:
            self._analysis_result["thumbnail"] = local_url
            self.stateChanged.emit()

        task_ids = self._thumbnail_task_ids.pop(original, set())
        for task_id in task_ids:
            try:
                self._queue.update_metadata(
                    task_id, {"cached_thumbnail": local_url}
                )
            except (KeyError, ValueError):
                continue

    def _thumbnail_failed(self, original: str) -> None:
        self._thumbnail_task_ids.pop(original, None)

    def _matching_analysis(
        self, url: str, effective_scope: str
    ) -> dict[str, Any]:
        canonical_url = _canonical_media_url(url, require_complete_host=False)
        if not canonical_url or not self._analysis_result:
            return {}
        requested_identity = (canonical_url, effective_scope)
        result_identity = self._analysis_result_identity
        if result_identity is None and self._analysis_url:
            stored_url = _canonical_media_url(
                self._analysis_url, require_complete_host=False
            )
            if stored_url:
                result_identity = (stored_url, self._analysis_scope)
        return (
            dict(self._analysis_result)
            if result_identity == requested_identity
            else {}
        )

    @Slot(str, str, result=bool)
    def analysisMatches(self, url: str, download_scope: str = "") -> bool:
        try:
            site = detect_site(url)
            effective_scope = (
                self._youtube_download_scope(url, download_scope).value
                if site is SiteType.YOUTUBE
                else ""
            )
        except (TypeError, ValueError):
            return False
        return bool(self._matching_analysis(url, effective_scope))

    @Slot(bool, str, str, str, bool, str, str)
    def enqueuePlaylistSelection(
        self,
        immediate: bool = False,
        quality_label: str = "",
        container_label: str = "",
        directory: str = "",
        force_direct: bool = False,
        generic_route: str = "auto",
        custom_format: str = "",
    ) -> None:  # noqa: N802 - QML API
        """Create independent normal tasks for the current Inspector selection."""

        if not self._playlist_result:
            self.toastRequested.emit("请先完成播放列表分析", "warning")
            return
        selected = self._playlist_model.selected_entries()
        if not selected:
            self.toastRequested.emit("请至少选择一个视频", "warning")
            return

        quality = _QUALITY_FROM_LABEL.get(
            str(quality_label or self.defaultQuality), QualityPreset.ORIGINAL
        )
        container = _CONTAINER_FROM_LABEL.get(
            str(container_label or self.defaultContainer).lower(), ContainerFormat.MKV
        )
        output_directory = str(
            Path(str(directory or self._current_download_directory or self.downloadDirectory).strip()).expanduser()
        )
        settings = self._settings_model
        playlist_id = str(self._playlist_result.get("playlist_id") or "")
        playlist_context = {
            "playlist_id": playlist_id,
            "playlist_title": str(self._playlist_result.get("title") or ""),
            "playlist_uploader": str(self._playlist_result.get("uploader") or ""),
            "playlist_url": str(self._playlist_result.get("webpage_url") or ""),
            "is_mix": bool(self._playlist_result.get("is_mix")),
            "total_entries": int(self._playlist_result.get("total_entries") or 0),
        }
        prepared: list[tuple[DownloadTask, dict[str, Any]]] = []
        skipped: list[str] = []
        duplicate_count = 0
        active_before = active_identities(self._queue.tasks)
        seen_identities = set(active_before)

        for entry in selected:
            title = str(entry.get("title") or "未命名视频")
            identity = media_identity(entry)
            if identity and identity in seen_identities:
                if identity in active_before:
                    skipped.append(title)
                else:
                    duplicate_count += 1
                continue
            entry_url = canonical_single_video_url(
                str(entry.get("media_id") or ""),
                str(entry.get("webpage_url") or ""),
            )
            try:
                playlist_index = int(entry.get("playlist_index") or 0)
            except (TypeError, ValueError):
                playlist_index = 0
            if (
                not entry_url
                or not playlist_id
                or playlist_index < 1
                or not availability_is_selectable(str(entry.get("availability") or ""))
            ):
                skipped.append(title)
                continue

            try:
                metadata = canonical_media_metadata(
                    entry, source_url=entry_url, site=SiteType.YOUTUBE.value
                )
                metadata.update(
                    {"playlist_id": playlist_id, "playlist_index": playlist_index}
                )
                hostname = hostname_from_url(entry_url)
                proxy_mode = self._task_route(entry_url, force_direct, generic_route)
                raw_options = {
                    "proxy_url": settings.network.proxy_url,
                    "archive_enabled": settings.advanced.archive_enabled,
                    "archive_path": settings.advanced.archive_path(SiteType.YOUTUBE),
                    "custom_format": str(custom_format or "").strip(),
                    "audio_format": (
                        container.value
                        if quality is QualityPreset.AUDIO_ONLY
                        and container in {ContainerFormat.M4A, ContainerFormat.MP3}
                        else None
                    ),
                    "download_scope": DownloadScope.CURRENT_VIDEO.value,
                    "playlist_id": playlist_id,
                    "playlist_index": playlist_index,
                    "playlist_context": playlist_context,
                    "playlist_entry_metadata": dict(entry),
                    "metadata": metadata,
                }
                task = DownloadTask(
                    url=entry_url,
                    site=SiteType.YOUTUBE,
                    title=title,
                    media_title=title,
                    thumbnail_url=str(entry.get("thumbnail_url") or ""),
                    author=str(entry.get("uploader") or ""),
                    quality=quality,
                    container=container,
                    proxy_mode=proxy_mode,
                    cookie_mode=settings.cookies.mode_for(SiteType.YOUTUBE, hostname),
                    cookie_file=settings.cookies.cookie_file,
                    kind=TaskKind.SINGLE,
                    playlist_id=playlist_id,
                    playlist_index=playlist_index,
                    total_items=1,
                    output_path=output_directory,
                    raw_options=raw_options,
                )
                if not immediate:
                    task.raw_options[USER_START_HOLD] = True
                prepared.append((task, entry))
                if identity:
                    seen_identities.add(identity)
            except (TypeError, ValueError, OSError) as exc:
                skipped.append(f"{title}（{exc}）")

        added: list[dict[str, Any]] = []
        for task, entry in prepared:
            try:
                added.append(self._queue.enqueue(task, start=False))
            except (TypeError, ValueError, OSError) as exc:
                skipped.append(f"{entry.get('title') or '未命名视频'}（{exc}）")

        if added:
            self._remember_download_directory("video", added[-1]["output_path"])
        if immediate and added:
            self._queue.pump(kind="video")
        exclusions = ""
        if skipped:
            exclusions += f"，排除 {len(skipped)} 个已在队列或不可用条目"
        if duplicate_count:
            exclusions += f"，排除 {duplicate_count} 个批次内重复视频条目"
        if not added:
            self._status_message = "新增 0 个任务" + exclusions
            self.toastRequested.emit(self._status_message, "warning")
            self.stateChanged.emit()
            return

        self._status_message = f"已将 {len(added)} 个视频作为独立任务加入队列"
        self._status_message += exclusions
        self.toastRequested.emit(
            self._status_message, "warning" if exclusions else "info"
        )
        self.closePlaylistInspector()
        self.stateChanged.emit()

    @Slot(str, result=str)
    def fileDownloadPreview(self, urls: str) -> str:
        try:
            lines = [line.strip() for line in urls.splitlines() if line.strip()]
            if len(lines) > 20:
                raise ValueError("单批最多 20 个文件")
            return "\n".join(suggested_filename(url) for url in lines)
        except ValueError as exc:
            return str(exc)

    @Slot(str, result=str)
    def fileSuggestedName(self, urls):
        """Local suggestion only; invalid input cannot become a filename."""
        lines = [line.strip() for line in urls.splitlines() if line.strip()]
        if len(lines) != 1:
            return ""
        try:
            return suggested_filename(lines[0])
        except ValueError:
            return ""

    def _task_route(self, url: str, force_direct: bool, requested: str) -> ProxyMode:
        from mediadock.core.network_routing import resolve_route

        network = self._settings_model.network
        route = "direct" if force_direct else requested if requested in {"proxy", "direct"} else network.default_route.value
        return ProxyMode.PROXY if resolve_route(url, route, network.proxy_url) else ProxyMode.DIRECT

    @Slot(str, str, str, int, bool, bool, result=bool)
    def addFileDownloads(self, urls: str, directory: str, filename: str,
                         connections: int, use_proxy: bool, immediate: bool) -> bool:
        try:
            lines = [line.strip() for line in urls.splitlines() if line.strip()]
            if not 1 <= len(lines) <= 20:
                raise ValueError("请输入 1 至 20 个 HTTP/HTTPS 直链")
            if not self._file_tool_status.get("available"):
                raise ValueError("aria2 不可用，普通文件下载暂不可用；视频功能仍可使用")
            if immediate and self._tool_updates.updating:
                raise ValueError("媒体工具正在更新，请稍后再启动任务")
            staged = []
            for url in lines:
                from mediadock.core.network_routing import resolve_route
                proxy = resolve_route(url, "proxy" if use_proxy else "direct", self._settings_model.network.proxy_url)
                name = filename if len(lines) == 1 else suggested_filename(url)
                task = make_file_task(url, directory.strip() or self.fileDownloadDirectory, name, connections=connections, proxy=proxy)
                if not immediate:
                    task["raw_options"][USER_START_HOLD] = True
                    sync_options(task)
                assert_target_available(task, self._queue.tasks + staged)
                staged.append(task)
            for task in staged:
                accepted = self._queue.enqueue(task)
                self._remember_download_directory("file", accepted["output_path"])
            if immediate:
                self._queue.pump(kind="http")
            self.toastRequested.emit(f"已加入 {len(staged)} 个普通文件任务", "info")
            return True
        except (ValueError, OSError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "磁盘错误：无法访问保存目录"
            self.toastRequested.emit(message, "error")
            return False

    @Slot(str, bool, str, str, str, bool, str, str, result=bool)
    @Slot(str, bool, str, str, str, bool, str, str, str, result=bool)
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
    ) -> bool:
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
            proxy_mode = self._task_route(url, force_direct, generic_route)

            cookie_mode = settings.cookies.mode_for(site, hostname)
            effective_scope = ""
            youtube_info = None
            if site is SiteType.YOUTUBE:
                youtube_info = inspect_youtube_url(url)
                effective_scope = self._youtube_download_scope(
                    url, download_scope
                ).value
            matching_analysis = self._matching_analysis(url, effective_scope)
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
            analysis_metadata = canonical_media_metadata(
                matching_analysis,
                source_url=url,
                site=site.value,
            )
            analyzed_title = str(analysis_metadata.get("title") or "")
            analyzed_thumbnail = str(
                analysis_metadata.get("thumbnail_url") or ""
            )
            analyzed_uploader = str(analysis_metadata.get("uploader") or "")
            task = DownloadTask(
                url=url,
                site=site,
                title=analyzed_title or hostname or url,
                media_title=analyzed_title or hostname or url,
                thumbnail=str(matching_analysis.get("thumbnail") or ""),
                thumbnail_url=analyzed_thumbnail,
                author=analyzed_uploader,
                quality=quality,
                container=container,
                proxy_mode=proxy_mode,
                cookie_mode=cookie_mode,
                cookie_file=settings.cookies.cookie_file,
                kind=kind,
                total_items=total_items,
                output_path=output_directory,
                raw_options={
                    "proxy_url": settings.network.proxy_url,
                    "archive_enabled": settings.advanced.archive_enabled,
                    "archive_path": settings.advanced.archive_path(site),
                    "custom_format": custom_format.strip(),
                    "audio_format": container.value if quality is QualityPreset.AUDIO_ONLY and container in {ContainerFormat.M4A, ContainerFormat.MP3} else None,
                    "download_scope": effective_scope or None,
                    "metadata": analysis_metadata,
                },
            )
            if not immediate:
                task.raw_options[USER_START_HOLD] = True
            snapshot = self._queue.enqueue(task, start=bool(immediate))
            self._remember_download_directory("video", snapshot["output_path"])
            started_task = self._queue.get_task(str(snapshot.get("id") or ""))
            if immediate and str((started_task or {}).get("status") or "") == "failed":
                self.stateChanged.emit()
                return True  # Persisted creation; retry uses this existing Task ID.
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
            return True
        except (TypeError, ValueError, OSError, UnsafeCustomArgumentError) as exc:
            self._status_message = f"无法添加任务：{exc}"
            self._log.append(str(exc), level="error", source="队列")
            self.toastRequested.emit(self._status_message, "error")
            self.stateChanged.emit()
            return False

    @Slot(str)
    def pauseTask(self, task_id: str) -> None:
        try:
            self._queue.pause(task_id)
        except (KeyError, ValueError) as exc:
            self.toastRequested.emit(str(exc), "warning")

    @Slot(str)
    def startTask(self, task_id: str) -> None:
        if self._exit_prepared or self._tool_updates.updating:
            self.toastRequested.emit("正在退出或更新组件，请稍后启动任务", "warning")
            return
        if self._engine_router.is_running(task_id):
            self.toastRequested.emit("原进程仍在结束，请稍后再启动", "warning")
            return
        try:
            self._queue.start(task_id)
        except (KeyError, ValueError) as exc:
            self.toastRequested.emit(str(exc), "warning")

    @Slot(str)
    def resumeTask(self, task_id: str) -> None:
        if self._tool_updates.updating:
            self.toastRequested.emit("媒体工具正在更新，请稍后恢复任务", "warning")
            return
        if self._engine_router.is_running(task_id):
            task = self._queue.get_task(task_id)
            if task and is_file_task(task) and task.get("error_code") == "rpc_stop_uncertain":
                self._queue.resume(task_id)
                return
            self.toastRequested.emit("原进程仍在结束，请稍后再恢复", "warning")
            return
        try:
            self._queue.resume(task_id)
        except (KeyError, ValueError) as exc:
            self.toastRequested.emit(str(exc), "warning")

    @Slot(str)
    def cancelTask(self, task_id: str) -> None:
        self._engine_router.prepare_stop(task_id, "cancel")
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
    def redownloadTask(self, task_id: str) -> None:
        source = self._queue.get_task(task_id)
        if source and is_file_task(source):
            if self._tool_updates.updating or self._engine_router.is_running(task_id):
                self.toastRequested.emit("引擎仍在工作，请稍后再重新下载", "warning")
                return
            if source["status"] not in {"failed", "paused", "cancelled"}:
                self.toastRequested.emit("普通文件请使用新文件名加入新任务；原文件会保留", "info")
                return
            old = source["raw_options"][NAMESPACE]
            fresh = make_file_task(old["original_url"], old["directory"], old["filename"],
                                   connections=old["connections"], proxy=old["network"].get("proxy", ""),
                                   expected_sha256=old.get("expected_sha256", ""))["raw_options"][NAMESPACE]
            fresh["attempt"] = old.get("attempt", 0)
            self._queue.update_file_transfer(task_id, fresh)
            self._queue.update_progress(task_id, downloaded_bytes=0, total_bytes=None, progress=0)
            if source["status"] == "paused":
                self._queue.resume(task_id)
            else:
                self._queue.retry(task_id)
            return
        if self._tool_updates.updating:
            self.toastRequested.emit("媒体工具正在更新，请稍后重新下载", "warning")
            return

        source = self._queue.get_task(task_id)
        if not source:
            self.toastRequested.emit("任务不存在", "warning")
            return
        status = str(source.get("status") or "").lower()
        if status not in {"completed", "skipped"}:
            self.toastRequested.emit("只有已完成或已跳过的任务可以重新下载", "warning")
            return

        raw_options = source.get("raw_options")
        copied_options = (
            deepcopy(dict(raw_options)) if isinstance(raw_options, Mapping) else {}
        )
        copied_options["force_redownload"] = True
        metadata = copied_options.get("metadata")
        if isinstance(metadata, dict):
            metadata.pop("selected_formats", None)
        try:
            task = DownloadTask(
                url=str(source.get("url") or ""),
                site=source.get("site"),
                title=str(source.get("title") or ""),
                media_title=str(source.get("media_title") or source.get("title") or ""),
                thumbnail=str(source.get("thumbnail") or ""),
                thumbnail_url=str(source.get("thumbnail_url") or ""),
                author=str(source.get("author") or ""),
                quality=source.get("quality"),
                container=source.get("container"),
                proxy_mode=source.get("proxy_mode"),
                cookie_mode=source.get("cookie_mode"),
                cookie_file=str(source.get("cookie_file") or ""),
                kind=source.get("kind"),
                playlist_id=str(source.get("playlist_id") or ""),
                playlist_index=source.get("playlist_index"),
                total_items=source.get("total_items"),
                resolution=str(source.get("resolution") or ""),
                # A redownload inherits the media/download parameters, but its
                # destination is the live directory shown on the main page.
                # The completed task's output_path is historical state and must
                # not silently override the user's current destination.
                output_path=str(
                    self._current_download_directory or self.downloadDirectory
                ),
                raw_options=copied_options,
            )
            snapshot = self._queue.enqueue(task, start=True)
            started_task = self._queue.get_task(str(snapshot.get("id") or ""))
            if str((started_task or {}).get("status") or "") == "failed":
                self.stateChanged.emit()
                return
        except (TypeError, ValueError, OSError) as exc:
            self._status_message = f"无法重新下载：{exc}"
            self._log.append(str(exc), level="error", source="队列")
            self.toastRequested.emit(self._status_message, "error")
            self.stateChanged.emit()
            return

        title = snapshot.get("media_title") or snapshot.get("title") or snapshot.get("url")
        self._status_message = f"已开始重新下载：{title}"
        self.toastRequested.emit(self._status_message, "info")
        self.stateChanged.emit()

    @Slot(str)
    def removeTask(self, task_id: str) -> None:
        try:
            self._engine_router.prepare_stop(task_id, "cancel")
            if not self._queue.remove(task_id):
                self.toastRequested.emit("任务不存在", "warning")
        except ValueError as error:
            self.toastRequested.emit(str(error), "warning")

    @Slot(str)
    def openTaskFolder(self, task_id: str) -> None:
        task = self._queue.get_task(task_id)
        if task:
            if is_bt_task(task):
                directory = bt_open_directory(task["raw_options"]["bt"]) or str(
                    task.get("output_path") or self.btDownloadDirectory
                )
                self.openDirectory(directory)
                return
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
        if task and is_file_task(task):
            self.openTaskFolder(task_id)
            return
        if not task:
            self.toastRequested.emit("任务不存在", "warning")
            return
        final_file = Path(
            str(task.get("final_filepath") or task.get("final_file_path") or "")
        ).expanduser()
        file_exists = final_file.is_file()
        self.refreshTaskFileStates()
        if not file_exists:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(final_file)))

    @Slot()
    def startAll(self) -> None:
        if self._tool_updates.updating:
            self.toastRequested.emit("媒体工具正在更新，请稍后启动任务", "warning")
            return
        try:
            started = self._queue.start_all(kind=self._workspace)
        except (OSError, ValueError) as error:
            self.toastRequested.emit("开始请求未完成：" + type(error).__name__ + "；请稍后重试", "error")
            return
        self._status_message = f"已启动 {len(started)} 个任务" if started else "当前没有可启动的任务"
        self.stateChanged.emit()

    @Slot()
    def clearCompleted(self) -> None:
        removed = 0
        for task in self._queue.queue_for(self._workspace).tasks:
            if task.get("status") in {"completed", "skipped"}:
                removed += int(self._queue.remove(str(task["id"])))
        self._status_message = f"已从列表清理 {removed} 个完成任务；下载文件未删除"
        self.stateChanged.emit()

    def _apply_queue_event(self, event: str, task: dict[str, Any]) -> None:
        if (task.get('queue_kind') in {'http', 'bt'} and event in {'added', 'restored', 'removed', 'retried',
                'started', 'downloading', 'checking', 'sharing', 'resumed', 'paused', 'cancelled', 'completed', 'failed', 'bt_state', 'progress'}):
            from mediadock.core.display_text import display_code
            import hashlib
            key = (task['queue_kind'], str(task.get('id', '')))
            status = task.get('status')
            previous = self._transfer_log_states.get(key)
            if event == 'removed':
                self._transfer_log_states.pop(key, None)
            else:
                self._transfer_log_states[key] = status
                if (event not in {'added', 'restored'} and status != previous
                        and status in {'downloading', 'checking', 'sharing', 'paused', 'cancelled', 'completed', 'failed'}):
                    tag = hashlib.sha256(key[1].encode()).hexdigest()[:8]
                    self._log.append(f"任务 {tag}：{display_code('status', status)}",
                        level='error' if status == 'failed' else 'info', source='HTTP' if key[0] == 'http' else 'BT')
        if (is_bt_task(task) and task["id"] == self._task_settings_id and self._task_tracker_visible):
            target = self._tracker_context(task)
            if target != self._task_tracker_requested:
                self._task_tracker_requested = target
                self._task_tracker_job += 1
                self._refresh_task_trackers()
        if self._task_details.snapshot.get("task_id") == str(task.get("id") or ""):
            if event == "removed":
                self.closeTaskDetails()
            else:
                self._task_details.update_task(task)
        if (not is_file_task(task) and self._playlist_inspector_open and self._playlist_result
                and event in {"added", "started", "analyzing", "downloading", "merging", "completed",
                              "skipped", "removed", "failed", "cancelled", "paused", "resumed", "retried", "network_restored", "waiting_network"}
                and media_identity(task) in {media_identity(e) for e in self._playlist_model.entries()}):
            self._record_generation += 1
            self._record_service.invalidate(clear_cache=False)
            self._playlist_model.mark_records_pending()
            self._record_refresh_timer.start()
        try:
            visible_task = self._task_with_file_state(task)
            self._task_model.apply_event(event, visible_task)
            self._workspace_models[task["queue_kind"]].apply_event(event, visible_task)
        except Exception:
            # Queue/DB remains authoritative: recover the same IDs, never create
            # a replacement task or restart its writer to repair a view.
            try:
                self._task_model.reset_tasks([self._task_with_file_state(row) for row in self._queue.tasks])
                for kind, model in self._workspace_models.items():
                    model.reset_tasks([self._task_with_file_state(row)
                        for row in self._queue.queue_for(kind).tasks])
                self.toastRequested.emit("任务已保存，任务列表已重新同步", "warning")
            except Exception:
                self._status_message = "任务已保存，但列表显示失败；请重新打开应用恢复列表"
                self.toastRequested.emit(self._status_message, "error")
                self.stateChanged.emit()
                return
        if is_bt_task(task) and event != "removed":
            self._bt_engine.task_visible(task["id"])
        if event == "removed" and self._workspace_selections[task["queue_kind"]] == task["id"]:
            self._workspace_selections[task["queue_kind"]] = ""
        if is_bt_task(task) and task["id"] == self._bt_details_id:
            self._bt_detail_files.update_progress(task["raw_options"]["bt"].get("file_progress", []))
        if event == "removed":
            task_id = str(task.get("id") or "")
            for waiting in self._thumbnail_task_ids.values():
                waiting.discard(task_id)
        else:
            self._request_task_thumbnail(task)
        if event in {"removed", "completed", "download_completed", "seeding_ended", "skipped"}:
            self._refresh_task_file_watches()
        task_workspace = str(task.get("queue_kind") or self._workspace)
        if event == "waiting_network":
            self._set_workspace_status(task_workspace, "代理不可用：YouTube 任务正在等待网络")
        elif event == "download_completed":
            media_title = task.get("media_title") or task.get("title") or task.get("url")
            final_filepath = task.get("final_filepath") or task.get("final_file_path")
            self._set_workspace_status(task_workspace, f"下载完成，已开始自动做种：{media_title}")
            self.toastRequested.emit(f"下载完成：{media_title}", "info")
            self._notifications.download_completed(
                str(media_title or "任务"),
                str(final_filepath or task.get("output_path") or ""),
            )
            completion_action = self._settings_model.general.completion_behavior
            if completion_action == "open_folder":
                QTimer.singleShot(0, lambda task_id=str(task.get("id")): self.openTaskFolder(task_id))
        elif event == "seeding_ended":
            media_title = task.get("media_title") or task.get("title") or task.get("url")
            bt = (task.get("raw_options") or {}).get("bt") or {}
            reason = str(bt.get("last_seeding_end_reason") or "manual_stop")
            if reason == "timed_out":
                end_message = f"定时做种已结束：{media_title}"
            elif reason == "yielded":
                end_message = f"已暂停自动做种，优先启动等待中的 BT 下载：{media_title}"
            else:
                end_message = f"已停止做种：{media_title}"
            self._set_workspace_status(task_workspace, end_message)
            self.toastRequested.emit(end_message, "info")
            completion_action = self._settings_model.general.completion_behavior
            if completion_action == "exit" and reason == "timed_out":
                summary = self._queue.summary()
                if int(summary["active"]) == 0 and int(summary["waiting"]) == 0 and not self._engine_router.has_active_processes:
                    QTimer.singleShot(300, self._quit_if_idle)
        elif event == "completed":
            media_title = task.get("media_title") or task.get("title") or task.get("url")
            final_filepath = task.get("final_filepath") or task.get("final_file_path")
            done_message = f"下载完成：{media_title}"
            self._set_workspace_status(task_workspace, done_message)
            self.toastRequested.emit(done_message, "info")
            self._notifications.download_completed(
                str(media_title or "任务"),
                str(final_filepath or task.get("output_path") or ""),
            )
            completion_action = self._settings_model.general.completion_behavior
            if completion_action == "open_folder":
                QTimer.singleShot(0, lambda task_id=str(task.get("id")): self.openTaskFolder(task_id))
            elif completion_action == "exit":
                summary = self._queue.summary()
                if int(summary["active"]) == 0 and int(summary["waiting"]) == 0 and not self._engine_router.has_active_processes:
                    QTimer.singleShot(300, self._quit_if_idle)
        elif event == "failed":
            fail_message = str(task.get("error_message") or "下载失败")
            self._set_workspace_status(task_workspace, fail_message)
            self.toastRequested.emit(fail_message, "error")
            self._notifications.download_failed(
                str(task.get("title") or task.get("url") or "任务"),
                fail_message,
            )
        self._keep_awake.set_active(
            self._settings_model.general.keep_awake
            and int(self._queue.summary()["active"]) > 0
        )
        if event in {"progress", "bt_state"}:
            self._request_state_update()
        else:
            self.stateChanged.emit()

    def _quit_if_idle(self):
        summary = self._queue.summary()
        if not summary["active"] and not summary["waiting"] and not self._engine_router.has_active_processes:
            self.requestExit()

    @Slot()
    def refreshTaskFileStates(self) -> None:
        for task in self._queue.tasks:
            self._task_model.apply_event("file_state", self._task_with_file_state(task))
            self._workspace_models[task["queue_kind"]].apply_event("file_state", self._task_with_file_state(task))
        self._refresh_task_file_watches()
        self.stateChanged.emit()

    def _request_task_thumbnail(self, task: dict[str, Any]) -> None:
        task_id = str(task.get("id") or "")
        remote = str(task.get("thumbnail_url") or "")
        local = str(task.get("thumbnail") or "")
        if not task_id or urlsplit(remote).scheme not in {"http", "https"}:
            return
        if local and urlsplit(local).scheme not in {"http", "https"}:
            return
        waiting = self._thumbnail_task_ids.setdefault(remote, set())
        should_fetch = not waiting
        waiting.add(task_id)
        if should_fetch:
            self._thumbnail_cache.fetch(remote)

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
            previous_default_directory = self._settings_model.directory_for("video")
            current_follows_default = (
                self._current_download_directory == previous_default_directory
            )
            model = AppSettings.from_dict(self._settings_model.to_dict())
            model.general.download_directory = str(changes.get("downloadDirectory") or model.general.download_directory)
            from mediadock.models.settings import rate_limit
            for kind in ("video", "file", "bt"):
                field = kind + "Directory"
                if field in changes:
                    text = str(changes[field]).strip()
                    if not text or "\x00" in text:
                        raise ValueError("默认下载目录不能为空或包含空字符")
                    model.transfers[kind]["directory"] = text
                for direction in (("download", "upload") if kind == "bt" else ("download",)):
                    field = kind + direction.title() + "Limit"
                    if field in changes:
                        amount = changes[field]
                        if type(amount) not in (int, float) or not math.isfinite(amount) or int(amount) != amount:
                            raise ValueError("速度限制必须是整数字节/秒")
                        model.transfers[kind][direction + "_limit"] = rate_limit(int(amount))
            model.general.quality = _QUALITY_FROM_LABEL.get(str(changes.get("defaultQuality")), model.general.quality)
            model.general.container = _CONTAINER_FROM_LABEL.get(str(changes.get("defaultContainer", "mkv")).lower(), model.general.container)
            model.general.theme = Theme(str(changes.get("theme", model.general.theme.value)))
            model.general.completion_behavior = str(changes.get("completionAction", "none"))
            model.general.show_notifications = bool(changes.get("showNotifications", True))
            model.general.keep_awake = bool(changes.get("keepAwake", False))
            model.general.restore_incomplete_tasks = bool(changes.get("restoreTasks", True))
            model.network.proxy_url = validate_http_proxy(str(changes.get("proxyUrl", model.network.proxy_url)))
            route = str(changes.get("defaultRoute", model.network.default_route.value))
            if route not in {"proxy", "direct"} or (route == "proxy" and not model.network.proxy_url):
                raise ValueError("请选择直连或配置 HTTP 代理")
            model.network.default_route = ProxyMode(route)
            connections = changes.get("fileDefaultConnections", model.file_downloads.default_connections)
            if type(connections) not in {int, float} or connections not in {1, 4, 8}:
                raise ValueError("普通文件默认连接数只能为 1、4 或 8")
            model.file_downloads.default_connections = int(connections)
            model.network.connection_timeout = max(5, int(changes.get("socketTimeout", 60)))
            model.network.retries = max(0, int(changes.get("retries", 5)))
            model.network.fragment_retries = max(0, int(changes.get("fragmentRetries", 10)))
            model.network.sleep_interval_min = max(0, int(changes.get("sleepMin", 8)))
            model.network.sleep_interval_max = max(model.network.sleep_interval_min, int(changes.get("sleepMax", 15)))
            inherited_bilibili_before = model.cookies.bilibili_mode is None
            effective_bilibili_before = model.cookies.mode_for(SiteType.BILIBILI)
            model.cookies.youtube_mode = CookieMode(str(changes.get("youtubeCookie", "firefox")))
            if "bilibiliCookie" in changes:
                requested_bilibili = CookieMode(str(changes.get("bilibiliCookie", "none")))
                if not (
                    inherited_bilibili_before
                    and requested_bilibili is effective_bilibili_before
                ):
                    model.cookies.bilibili_mode = requested_bilibili
            model.cookies.generic_mode = CookieMode(str(changes.get("genericCookie", "none")))
            model.cookies.cookie_file = str(changes.get("cookieFile") or "")
            model.advanced.yt_dlp_path = str(changes.get("ytDlpPath") or "yt-dlp")
            model.advanced.ffmpeg_path = str(changes.get("ffmpegPath") or "")
            model.advanced.deno_path = str(changes.get("denoPath") or "deno")
            model.advanced.archive_directory = str(changes.get("archiveDirectory") or self._data_dir / "archives")
            model.advanced.concurrent_downloads = max(1, int(changes.get("maxConcurrent", 1)))
            if "btSeedingMode" in changes or "btSeedingMinutes" in changes:
                mode_val = str(changes.get("btSeedingMode", model.bt_seeding_policy()["mode"]))
                minutes_raw = changes.get("btSeedingMinutes", model.bt_seeding_policy()["duration_minutes"])
                if mode_val == "timed":
                    if type(minutes_raw) not in (int, float) or not math.isfinite(minutes_raw) or int(minutes_raw) != minutes_raw:
                        raise ValueError("做种时长需为整数分钟")
                    minutes_int = int(minutes_raw)
                else:
                    minutes_int = 0
                model.transfers["bt"]["seeding"] = new_seeding_policy(mode_val, minutes_int)
            if "queuePolicy" in changes:
                from mediadock.core.queue_policy import validate_policy
                policy = independent_policy(changes["queuePolicy"])
                model.queue = policy
            model.advanced.fragment_concurrency = max(1, int(changes.get("fragmentConcurrent", 1)))
            model.advanced.custom_yt_dlp_args = _parse_custom_arguments(str(changes.get("customArgs") or ""))
            policy_changed = model.queue != self._settings_model.queue
            extensions = {}
            tracker_notice = ""
            route_changed = model.network.proxy_url != self._settings_model.network.proxy_url
            if "globalTrackers" in changes:
                trackers = self._bt_imports.validateGlobalSettings(changes["globalTrackers"])
                extensions["bt_global_trackers"] = trackers
                tracker_notice = self._bt_imports.manualSaveNotice(changes["globalTrackers"])
                route_changed |= any(trackers[key] != self._bt_imports.globalSettings[key] for key in ("source_url", "fetch_route", "url_enabled"))
            self._settings_service.save_model(model, extensions=extensions)
            self._bt_imports.settingsSaved(tracker_notice, route_changed)
            self._settings_model = self._settings_service.load_model()
            self._bt_engine.set_global_limits(self._settings_model.limit_for("bt"), self._settings_model.limit_for("bt", "upload"))
            self._file_engine.set_global_limit(self._settings_model.limit_for("file"))
            if current_follows_default:
                self._current_download_directory = str(
                    self._settings_model.directory_for("video") or ""
                )
            self._refresh_current_disk_free()
            self._notifications.set_enabled(self._settings_model.general.show_notifications)
            self._keep_awake.set_active(
                self._settings_model.general.keep_awake
                and int(self._queue.summary()["active"]) > 0
            )
            self._queue.configure_policy(self._settings_model.queue, schedule=policy_changed)
            self._analyzer.yt_dlp_path = self._current_settings().advanced.yt_dlp_path
            self._playlist_analyzer.yt_dlp_path = self._current_settings().advanced.yt_dlp_path
            self._record_service.invalidate()
            self.refreshPlaylistRecords()
            self._status_message = "设置已保存；BT / 普通下载整体限速将经引擎确认生效，未运行时下次启动生效；视频每任务默认限速在下次启动 / 恢复生效"
            if tracker_notice:
                self._status_message = "设置已保存；" + tracker_notice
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

    @staticmethod
    def _folder_picker_start(current: str) -> str:
        try:
            text = str(current or "").strip()
            if text and "\x00" not in text:
                candidate = Path(text).expanduser()
                while True:
                    if candidate.is_dir():
                        return str(candidate)
                    parent = candidate.parent
                    if parent == candidate:
                        break
                    candidate = parent
        except (OSError, RuntimeError, TypeError, ValueError):
            pass
        return str(Path.home())

    @Slot(str)
    def setCurrentDownloadDirectory(self, raw_path: str) -> None:
        current = str(raw_path or "").strip()
        path_changed = current != self._current_download_directory
        if not path_changed:
            return
        self._current_download_directory = current
        self._refresh_current_disk_free()
        self.stateChanged.emit()

    @Slot(str, result=str)
    def chooseDownloadDirectory(self, current: str) -> str:
        start = self._folder_picker_start(current)
        return QFileDialog.getExistingDirectory(None, "选择下载目录", start)

    @Slot(str)
    def openDirectory(self, raw_path: str) -> None:
        text = str(raw_path or "").strip()
        if not text or "\x00" in text:
            self.toastRequested.emit("目录不存在，请先在设置中选择有效路径", "warning")
            return
        try:
            path = Path(text).expanduser()
        except (OSError, RuntimeError, TypeError, ValueError):
            self.toastRequested.emit("目录不存在，请先在设置中选择有效路径", "warning")
            return
        if path.is_file() or (not path.is_dir() and path.suffix):
            path = path.parent
        if not path.is_dir():
            self.toastRequested.emit("目录不存在，请先在设置中选择有效路径", "warning")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    @Slot(str)
    def testProxyConnectivity(self, proxy_url: str) -> None:
        try:
            if not proxy_url.strip():
                raise ValueError("请填写代理地址")
            self._network_test.start(proxy_url)
        except ValueError:
            self.toastRequested.emit("请填写有效的无凭据 HTTP 代理地址", "warning")

    @Slot()
    def testDirectConnectivity(self) -> None:
        self._network_test.start("")

    def _prepare_tool_update(self):
        if self._analyzer.is_running or self._playlist_analyzer.is_running:
            return False
        self._lifecycle_gate = True
        self._bt_engine.cancelPreview()
        # Updating never waits synchronously for native/RPC stop confirmation.
        # A failed gate leaves admission closed; a later explicit update checks
        # the actual state again before any replacement can begin.
        self._queue.request_safe_stop()
        safe = self._queue.safe
        if safe:
            self._lifecycle_gate = False
        return safe

    @Slot(result=bool)
    def requestExit(self):
        if self._exit_prepared:
            return True
        if self._exit_draining:
            return False
        self._exit_draining = True
        self._exit_async_phase = "stopping"
        self._exit_deadline = time.monotonic() + 20
        self._lifecycle_gate = True
        self._task_tracker_timer.stop()
        self._auto_analysis_timer.stop()
        self._pending_analysis_request = None
        self._active_analysis_request = None
        self._desired_analysis_request = None
        self._playlist_pending_request = None
        self._playlist_active_request = None
        self._playlist_desired_request = None
        self._bt_engine.cancelPreview()
        self._analyzer.cancel()
        self._playlist_analyzer.cancel()
        self._task_details.close()
        self._queue.request_safe_stop(for_exit=True)
        self._status_message = "正在确认所有任务停止并保存状态…"
        self.stateChanged.emit()
        self._exit_async_timer.start()
        return False

    def _poll_exit(self):
        if self._exit_async_phase == "stopping":
            if (self._queue.safe and not self._analyzer.is_running and not self._playlist_analyzer.is_running
                    and self._task_details._process.state().value == 0):
                self._network_test.close()
                for timer in (self._startup_update_timer, self._auto_analysis_timer,
                              self._startup_diagnostics_timer, self._proxy_timer, self._queue_timer, self._disk_refresh_timer):
                    timer.stop()
                self._analyzer.close()
                self.closePlaylistInspector()
                self._playlist_analyzer.close()
                self._record_service.close()
                self._task_details.shutdown()
                self._tool_updates.close()
                self._engine_router.video.close()  # Queue has confirmed no QProcess writer.
                self._exit_cleanup_threads = [self._bt_imports.begin_close(),
                    self._bt_engine.begin_close(), self._file_engine.begin_close()]
                owners = tuple(self._exit_cleanup_threads)
                result = {'finished': False, 'error': ''}
                def checkpoint():
                    try:
                        # Waiting belongs to this worker, never the GUI thread.
                        # Recovery consent is not committed before native cleanup.
                        for owner_thread in owners:
                            owner_thread.join()
                        if any(not getattr(owner, 'cleanup_result', {}).get('finished')
                               or getattr(owner, 'cleanup_result', {}).get('error') for owner in owners):
                            raise RuntimeError("Engine cleanup not confirmed")
                        self._database.pause_active_tasks()
                        self._database.confirm_normal_exit(self._queue.exit_token,
                            expected_ids=self._queue.normal_exit_ids())
                    except Exception as error:
                        result['error'] = type(error).__name__
                        if self._exit_checkpoint_thread is thread:
                            self._exit_cleanup_error = result['error']
                    finally:
                        result['finished'] = True
                thread = self._exit_checkpoint_thread
                if (thread is None or self._exit_checkpoint_owners != owners
                        or (not thread.is_alive() and getattr(thread, 'cleanup_result', {}).get('error'))):
                    self._exit_cleanup_error = ""
                    thread = Thread(target=checkpoint, daemon=True, name="exit-checkpoint")
                    thread.cleanup_result = result
                    self._exit_checkpoint_thread = thread
                    self._exit_checkpoint_owners = owners
                    self._exit_checkpoint_history.append(thread)
                    thread.start()
                self._exit_cleanup_threads.extend(self._exit_checkpoint_history)
                self._exit_async_phase = "cleanup"
                self._exit_deadline = time.monotonic() + 45
        elif self._exit_async_phase == "cleanup":
            if not any(thread.is_alive() for thread in self._exit_cleanup_threads):
                errors = [self._exit_cleanup_error, *(getattr(owner, 'cleanup_result', {}).get('error')
                          or not getattr(owner, 'cleanup_result', {}).get('finished')
                          for owner in (*self._exit_checkpoint_owners, self._exit_checkpoint_thread))]
                if (not any(errors) and self._queue.safe and not self._analyzer.is_running
                        and not self._playlist_analyzer.is_running):
                    self._exit_prepared = True
                    self._exit_draining = False
                    self._exit_async_timer.stop()
                    self._keep_awake.close()
                    if self._tray_icon is not None:
                        self._tray_icon.hide()
                    self._log.append("任务状态已保存，子进程已终止。")
                    self.exitReady.emit()
                    return
        if time.monotonic() >= self._exit_deadline:
            self._exit_async_timer.stop()
            self._exit_draining = False
            self._status_message = "停止或清理尚未确认，任务与工作文件已保留；可查看错误并重试退出"
            self.toastRequested.emit(self._status_message, "warning")
            self.stateChanged.emit()

    @Slot(result=bool)
    def prepareExit(self) -> bool:
        if self._exit_prepared:
            return True
        if self._exit_draining:
            return False
        self._exit_draining = True
        self._lifecycle_gate = True
        self._bt_engine.cancelPreview()
        try:
            safe = self._queue.shutdown(process_events=QGuiApplication.processEvents, for_exit=True)
        finally:
            self._exit_draining = False
        if not safe:
            self._status_message = "停止未确认，已保留任务与工作文件；请重试暂停后退出"
            self.toastRequested.emit(self._status_message, "warning")
            self.stateChanged.emit()
            return False
        self._network_test.close()
        self._startup_update_timer.stop()
        self._queue.set_scheduling_blocked(True)
        self._auto_analysis_timer.stop()
        self._startup_diagnostics_timer.stop()
        self._proxy_timer.stop()
        self._disk_refresh_timer.stop()
        self._analyzer.close()
        self.closePlaylistInspector()
        self._playlist_analyzer.close()
        self._record_service.close()
        self._task_details.shutdown()
        self._tool_updates.close()
        self._queue_timer.stop()
        self._bt_imports.close()
        self._engine_router.close()
        owners = (self._bt_imports, self._bt_engine, self._file_engine)
        if any(getattr(owner, '_close_thread', None) is None or owner._close_thread.is_alive()
               or getattr(owner._close_thread, 'cleanup_result', {}).get('error') for owner in owners):
            self._status_message = "清理尚未确认，任务和工作文件已保留；请重试退出"
            self.stateChanged.emit()
            return False
        try:
            self._database.pause_active_tasks()
            self._database.confirm_normal_exit(self._queue.exit_token, expected_ids=self._queue.normal_exit_ids())
        except Exception as error:
            self._status_message = "退出保存未确认，任务和工作文件已保留；请重试退出"
            self._log.append(f"退出保存失败：{type(error).__name__}")
            self.stateChanged.emit()
            return False
        self._exit_prepared = True
        self._keep_awake.close()
        if self._tray_icon is not None:
            self._tray_icon.hide()
        self._log.append("任务状态已保存，子进程已终止。")
        return True


__all__ = ["AppBackend", "application_data_directory"]
