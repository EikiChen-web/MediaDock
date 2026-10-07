"""Resolver-scoped transactional updates for MediaDock sidecar tools."""

from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any, Callable
from urllib.parse import urlsplit
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from mediadock.core.process_manager import ProcessManager, ProcessSpec
from mediadock.core.progress_parser import sanitize_log_line
from mediadock.core.tool_resolver import (
    ToolResolver,
    ToolSource,
    development_project_root,
)
from mediadock.core.tool_update_provider import (
    NullToolUpdateProvider,
    ToolUpdateProvider,
    ToolUpdateProviderError,
    ToolUpdateRelease,
)
from mediadock.core.tool_update_adapter import (
    ToolUpdateAdapter,
    classify_install_source,
    default_tool_adapters,
    parse_winget_latest_version,
    same_install_directory,
    winget_package_is_listed,
    winget_reports_no_update,
)
from mediadock.models.settings import AppSettings
from mediadock.models.tool_update import (
    ToolInfo,
    ToolInstallSource,
    ToolUpdateStatus,
)


@dataclass
class _Step:
    tool_key: str
    action: str
    spec: ProcessSpec
    handler: Callable[[int, str], bool]


class _LegacyToolUpdateService(QObject):
    """Deprecated compatibility shell; the exported service below is active.

    It is retained temporarily so older injected-process test doubles can be
    imported while callers migrate to the provider-backed implementation.  No
    application code constructs this class.
    """
    toolsChanged = Signal()
    stateChanged = Signal()
    logChanged = Signal()
    toastRequested = Signal(str, str)
    operationFinished = Signal(str, bool)

    def __init__(
        self,
        settings_provider: Callable[[], AppSettings],
        *,
        busy_provider: Callable[[], bool] | None = None,
        preference_reader: Callable[[str, Any], Any] | None = None,
        preference_writer: Callable[[str, Any], Any] | None = None,
        process_manager: Any | None = None,
        path_resolver: Callable[[str], str | None] | None = None,
        tool_resolver: ToolResolver | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings_provider = settings_provider
        self._busy_provider = busy_provider or (lambda: False)
        self._preference_reader = preference_reader or (lambda _key, default: default)
        self._preference_writer = preference_writer
        self._path_resolver = path_resolver or shutil.which
        self._tool_resolver = tool_resolver or ToolResolver(path_resolver=path_resolver)
        self._development_isolation = development_project_root() is not None
        self._adapters = {item.key: item for item in default_tool_adapters()}
        self._records = {
            item.key: ToolInfo(item.key, item.name, item.package_id)
            for item in self._adapters.values()
        }
        self._manager = process_manager or ProcessManager(self)
        self._manager.rawStdoutLine.connect(self._capture_raw)
        self._manager.rawStderrLine.connect(self._capture_raw)
        self._manager.stdoutLine.connect(self._process_log_line)
        self._manager.stderrLine.connect(self._process_log_line)
        self._manager.finished.connect(self._process_finished)
        self._manager.failedToStart.connect(self._failed_to_start)
        self._manager.timedOut.connect(
            lambda: self._append_log("操作超时，正在停止进程")
        )
        self._pending: deque[_Step] = deque()
        self._current: _Step | None = None
        self._raw_lines: list[str] = []
        self._log_lines: list[str] = []
        self._operation = ""
        self._operation_failed = False
        self._winget_path = ""
        self._no_update_tools: set[str] = set()

    @Property("QVariantList", notify=toolsChanged)
    def tools(self) -> list[dict[str, object]]:
        return [self._records[key].to_qml() for key in ("yt-dlp", "ffmpeg", "deno")]

    @Property(bool, notify=stateChanged)
    def busy(self) -> bool:
        return bool(self._current or self._pending)

    @Property(bool, notify=stateChanged)
    def updating(self) -> bool:
        return self._operation.startswith("update")

    @Property(int, notify=toolsChanged)
    def availableUpdateCount(self) -> int:
        return sum(
            item.status is ToolUpdateStatus.UPDATE_AVAILABLE
            and item.resolved_source is not ToolSource.BUNDLED
            for item in self._records.values()
        )

    @Property(str, notify=logChanged)
    def logText(self) -> str:
        return "\n".join(self._log_lines)

    @Property(bool, notify=stateChanged)
    def checkOnStartup(self) -> bool:
        return bool(self._preferences().get("check_on_startup", True))

    @Property(bool, notify=stateChanged)
    def autoInstall(self) -> bool:
        return bool(self._preferences().get("auto_install", False))

    @Property(str, notify=stateChanged)
    def checkFrequency(self) -> str:
        return str(self._preferences().get("frequency", "daily"))

    @Property(str, notify=stateChanged)
    def ytDlpChannel(self) -> str:
        return str(self._preferences().get("yt_dlp_channel", "keep"))

    @Property(bool, notify=stateChanged)
    def shouldCheckOnStartup(self) -> bool:
        preferences = self._preferences()
        if not bool(preferences.get("check_on_startup", True)):
            return False
        frequency = str(preferences.get("frequency", "daily"))
        if frequency == "never":
            return False
        raw_last = str(preferences.get("last_checked_at", ""))
        if not raw_last:
            return True
        try:
            last = datetime.fromisoformat(raw_last)
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
        except ValueError:
            return True
        interval = timedelta(days=7 if frequency == "weekly" else 1)
        return datetime.now(timezone.utc) - last.astimezone(timezone.utc) >= interval

    def _preferences(self) -> dict[str, Any]:
        value = self._preference_reader("tool_updates", {})
        return dict(value) if isinstance(value, dict) else {}

    @Slot(bool, bool, str, str)
    def savePreferences(
        self, check_on_startup: bool, auto_install: bool, frequency: str, channel: str
    ) -> None:
        if frequency not in {"daily", "weekly", "never"}:
            frequency = "daily"
        if channel not in {"keep", "stable", "nightly"}:
            channel = "keep"
        value = {
            "check_on_startup": bool(check_on_startup),
            "auto_install": bool(auto_install),
            "frequency": frequency,
            "yt_dlp_channel": channel,
            "last_checked_at": self._preferences().get("last_checked_at", ""),
        }
        if self._preference_writer is not None:
            self._preference_writer("tool_updates", value)
        self.stateChanged.emit()

    @Slot()
    def detectAll(self) -> None:
        if self.busy:
            self.toastRequested.emit("工具检查正在进行", "info")
            return
        self._operation = "detect"
        self._operation_failed = False
        self._no_update_tools.clear()
        # An isolated development session must not inspect shared WinGet state
        # automatically. Project-local tools are version-probed directly.
        self._winget_path = (
            "" if self._development_isolation else self._path_resolver("winget") or ""
        )
        settings = self._settings_provider()
        configured = {
            "yt-dlp": settings.advanced.yt_dlp_path,
            "ffmpeg": settings.advanced.ffmpeg_path,
            "deno": settings.advanced.deno_path,
        }
        resolved_tools = self._tool_resolver.resolve_many(configured)
        for key, adapter in self._adapters.items():
            record = self._records[key]
            record.version = ""
            record.secondary_version = ""
            record.latest_version = ""
            record.source = ToolInstallSource.UNKNOWN
            record.resolved_source = None
            record.status = ToolUpdateStatus.CHECKING
            record.message = "正在检测版本与安装来源"
            record.progress = 0
            resolved = resolved_tools.get(key)
            record.resolved_source = resolved.source if resolved is not None else None
            record.path = resolved.path if resolved is not None else ""
            secondary = resolved_tools.get("ffprobe") if key == "ffmpeg" else None
            record.secondary_path = secondary.path if secondary is not None else ""
            used_configured_path = (
                resolved is not None and resolved.source is ToolSource.USER_EXPLICIT
            )
            classification_path = (
                configured[key] if used_configured_path else adapter.executable_name
            )
            if not record.path:
                record.status = ToolUpdateStatus.NOT_INSTALLED
                record.message = "未在自定义路径或 PATH 中找到"
                continue
            self._pending.append(
                _Step(
                    key,
                    "version",
                    adapter.version_spec(record.path),
                    self._version_handler(key, "version"),
                )
            )
            if key == "ffmpeg" and record.secondary_path:
                self._pending.append(
                    _Step(
                        key,
                        "secondary_version",
                        ProcessSpec.create(
                            record.secondary_path, ("-version",), timeout_ms=15_000
                        ),
                        self._version_handler(key, "secondary_version"),
                    )
                )
            source_without_winget = classify_install_source(
                tool_key=key,
                executable_path=record.path,
                configured_path=classification_path,
                winget_listed=False,
                package_id=adapter.package_id,
            )
            if record.resolved_source is ToolSource.BUNDLED:
                record.source = source_without_winget
                record.status = ToolUpdateStatus.MANUAL
                record.message = "内置工具；更新功能待实现"
            elif source_without_winget is ToolInstallSource.PROJECT_LOCAL:
                record.source = ToolInstallSource.PROJECT_LOCAL
                record.status = ToolUpdateStatus.MANUAL
                record.message = "项目本地工具；仅检测版本，不调用 WinGet"
            elif self._development_isolation:
                record.source = source_without_winget
                record.status = ToolUpdateStatus.MANUAL
                record.message = "开发隔离模式：共享工具仅检测版本，不查询或调用 WinGet"
            elif self._winget_path:
                self._pending.append(
                    _Step(
                        key,
                        "winget_list",
                        adapter.winget_list_spec(self._winget_path),
                        self._winget_list_handler(key, classification_path),
                    )
                )
            else:
                record.source = source_without_winget
                record.status = ToolUpdateStatus.MANUAL
                record.message = "WinGet 不可用；当前来源仅支持检测"
        self.toolsChanged.emit()
        self.stateChanged.emit()
        self._run_next()

    @Slot(str)
    def detectTool(self, _tool_key: str) -> None:
        # Three local probes are cheap and a full pass keeps shared WinGet state coherent.
        self.detectAll()

    @Slot(str)
    def checkTool(self, _tool_key: str) -> None:
        self.detectAll()

    @Slot(str)
    def updateTool(self, tool_key: str) -> None:
        if tool_key not in self._records:
            return
        self._start_updates([tool_key], operation="update")

    @Slot()
    def updateAll(self) -> None:
        keys = [
            key
            for key in ("yt-dlp", "deno", "ffmpeg")
            if self._records[key].status is ToolUpdateStatus.UPDATE_AVAILABLE
        ]
        if not keys:
            self.toastRequested.emit("当前没有可用更新", "info")
            return
        self._start_updates(keys, operation="update_all")

    def _start_updates(self, keys: list[str], *, operation: str) -> None:
        if self.busy:
            self.toastRequested.emit("另一项工具操作正在进行", "warning")
            return
        if self._busy_provider():
            message = "当前有媒体任务正在使用该组件，请等待任务结束或暂停全部任务后更新。"
            for key in keys:
                self._records[key].status = ToolUpdateStatus.IN_USE
                self._records[key].message = message
            self.toolsChanged.emit()
            self.toastRequested.emit(message, "warning")
            return
        winget = self._path_resolver("winget") or self._winget_path
        if not winget:
            self.toastRequested.emit("WinGet 不可用，无法执行自动更新", "error")
            return
        self._operation = operation
        self._operation_failed = False
        self._no_update_tools.clear()
        added = False
        for key in keys:
            record = self._records[key]
            adapter = self._adapters[key]
            if record.source is ToolInstallSource.PROJECT_LOCAL:
                record.status = ToolUpdateStatus.MANUAL
                record.message = "项目本地工具禁止调用 WinGet；请由项目维护流程更新"
                continue
            if record.source is not ToolInstallSource.WINGET:
                record.status = ToolUpdateStatus.MANUAL
                record.message = "当前为手动安装，无法安全自动更新"
                continue
            added = True
            self._pending.append(
                _Step(
                    key,
                    "update",
                    adapter.winget_update_spec(winget),
                    self._update_handler(key),
                )
            )
            verification = adapter.verification_specs(
                record.path, record.secondary_path
            )
            for index, (kind, spec) in enumerate(verification):
                final = index == len(verification) - 1
                self._pending.append(
                    _Step(
                        key,
                        kind,
                        spec,
                        self._verification_handler(key, kind, final),
                    )
                )
        self.toolsChanged.emit()
        if not added:
            self.toastRequested.emit("安装来源不支持安全自动更新", "warning")
            return
        self.stateChanged.emit()
        self._run_next()

    @Slot(str)
    def openToolDirectory(self, tool_key: str) -> None:
        record = self._records.get(tool_key)
        if record is None or not record.path:
            self.toastRequested.emit("工具路径不可用", "warning")
            return
        directory = Path(record.path).parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    @Slot()
    def clearLog(self) -> None:
        self._log_lines.clear()
        self.logChanged.emit()

    def close(self) -> None:
        self._pending.clear()
        self._manager.close()

    def _resolve_tool_paths(
        self, adapter: ToolUpdateAdapter, configured: str
    ) -> tuple[str, str, bool]:
        configured_tools = {adapter.key: str(configured or "")}
        if adapter.key == "ffmpeg":
            configured_tools["ffprobe"] = str(configured or "")
        resolved = self._tool_resolver.resolve_many(configured_tools)
        primary = resolved.get(adapter.key)
        secondary = resolved.get("ffprobe") if adapter.key == "ffmpeg" else None
        return (
            primary.path if primary is not None else "",
            secondary.path if secondary is not None else "",
            primary is not None and primary.source is ToolSource.USER_EXPLICIT,
        )

    def _version_handler(self, key: str, field: str) -> Callable[[int, str], bool]:
        def handle(exit_code: int, output: str) -> bool:
            record = self._records[key]
            if exit_code != 0:
                return self._fail(key, "更新后版本验证失败" if self._operation.startswith("update") else "版本检测失败")
            version = self._adapters[key].parse_version(output)
            if not version:
                return self._fail(key, "无法解析工具版本")
            setattr(record, field, version)
            if key == "deno" and "stable" in output.lower():
                record.channel = "stable"
            return True

        return handle

    def _winget_list_handler(
        self, key: str, configured: str
    ) -> Callable[[int, str], bool]:
        def handle(exit_code: int, output: str) -> bool:
            record = self._records[key]
            adapter = self._adapters[key]
            listed = exit_code == 0 and winget_package_is_listed(
                output, adapter.package_id
            )
            record.source = classify_install_source(
                tool_key=key,
                executable_path=record.path,
                configured_path=configured,
                winget_listed=listed,
                package_id=adapter.package_id,
            )
            if record.source is ToolInstallSource.WINGET:
                self._pending.append(
                    _Step(
                        key,
                        "check_update",
                        adapter.winget_check_spec(self._winget_path),
                        self._check_handler(key),
                    )
                )
            else:
                record.status = ToolUpdateStatus.MANUAL
                record.message = "当前来源仅支持版本检测；不会覆盖未知目录"
            return True

        return handle

    def _check_handler(self, key: str) -> Callable[[int, str], bool]:
        def handle(exit_code: int, output: str) -> bool:
            record = self._records[key]
            if key == "ffmpeg" and not same_install_directory(
                record.path, record.secondary_path
            ):
                return self._fail(key, "ffmpeg 与 ffprobe 路径不一致")
            if winget_reports_no_update(output):
                record.latest_version = record.version
                record.status = ToolUpdateStatus.UP_TO_DATE
                record.message = "Windows 系统共享工具；WinGet 未发现可用更新"
                record.progress = 100
                return True
            latest = parse_winget_latest_version(output, record.version)
            if exit_code == 0 and latest:
                record.latest_version = latest
                if latest == record.version:
                    record.status = ToolUpdateStatus.UP_TO_DATE
                    record.message = "Windows 系统共享工具；WinGet 发布版本与当前版本一致"
                else:
                    record.status = ToolUpdateStatus.UPDATE_AVAILABLE
                    record.message = f"Windows 系统共享工具；可更新到 {latest}"
                record.progress = 100
                return True
            return self._fail(key, "无法确认 WinGet 更新状态")

        return handle

    def _update_handler(self, key: str) -> Callable[[int, str], bool]:
        def handle(exit_code: int, output: str) -> bool:
            if winget_reports_no_update(output):
                self._no_update_tools.add(key)
                return True
            if exit_code != 0:
                message = self._classify_update_error(output)
                return self._fail(key, message)
            return True

        return handle

    def _verification_handler(
        self, key: str, kind: str, final: bool
    ) -> Callable[[int, str], bool]:
        def handle(exit_code: int, output: str) -> bool:
            record = self._records[key]
            if exit_code != 0:
                return self._fail(key, "更新后版本验证失败")
            if kind in {"version", "secondary_version"}:
                version = self._adapters[key].parse_version(output)
                if not version:
                    return self._fail(key, "更新后版本验证失败")
                setattr(record, kind, version)
            if final:
                if key == "ffmpeg" and not same_install_directory(
                    record.path, record.secondary_path
                ):
                    return self._fail(key, "ffmpeg 与 ffprobe 路径不一致")
                if key in self._no_update_tools:
                    record.status = ToolUpdateStatus.UP_TO_DATE
                    record.message = "WinGet 未发现可用更新"
                else:
                    record.status = ToolUpdateStatus.UPDATE_SUCCESS
                    record.message = "更新完成，版本验证通过"
                record.latest_version = record.version
                record.progress = 100
            return True

        return handle

    def _run_next(self) -> None:
        if self._current is not None:
            return
        if not self._pending:
            operation = self._operation
            failed = self._operation_failed
            self._operation = ""
            if operation == "detect" and not failed:
                preferences = self._preferences()
                preferences["last_checked_at"] = datetime.now(timezone.utc).isoformat(
                    timespec="seconds"
                )
                if self._preference_writer is not None:
                    self._preference_writer("tool_updates", preferences)
            self.stateChanged.emit()
            self.toolsChanged.emit()
            self.operationFinished.emit(operation, not failed)
            if operation:
                self.toastRequested.emit(
                    "工具操作完成" if not failed else "工具操作失败，请查看日志",
                    "info" if not failed else "error",
                )
            return
        self._current = self._pending.popleft()
        self._raw_lines.clear()
        record = self._records[self._current.tool_key]
        if self._current.action == "update":
            if self._busy_provider():
                record.status = ToolUpdateStatus.IN_USE
                record.message = "媒体任务已开始使用组件，后续更新已停止"
                self._current = None
                self._pending.clear()
                self._operation_failed = True
                self.toolsChanged.emit()
                QTimer.singleShot(0, self._run_next)
                return
            record.status = ToolUpdateStatus.UPDATING
            record.message = "正在通过 WinGet 更新 Windows 系统共享工具"
            record.progress = 0
            self.toolsChanged.emit()
        self._append_log(
            f"[{record.name}] {self._current.action}: {self._current.spec.program} "
            + " ".join(self._current.spec.arguments)
        )
        self.stateChanged.emit()
        self._manager.start_spec(self._current.spec)

    def _capture_raw(self, line: str) -> None:
        self._raw_lines.append(str(line))

    def _append_log(self, line: str) -> None:
        safe = sanitize_log_line(line)
        self._log_lines.append(safe)
        if len(self._log_lines) > 500:
            del self._log_lines[:100]
        self.logChanged.emit()

    def _process_log_line(self, line: str) -> None:
        # yt-dlp -v is used only as a launch verification.  Its debug dump can
        # contain complete local configuration, so never expose it to the UI.
        if self._current is not None and self._current.action == "verbose":
            return
        if self._current is not None:
            match = re.search(r"(?<!\d)(\d{1,3})%", line)
            if match:
                progress = min(100, int(match.group(1)))
                self._records[self._current.tool_key].progress = progress
                self.toolsChanged.emit()
        self._append_log(line)

    def _process_finished(self, exit_code: int, _exit_status: int) -> None:
        if self._current is None:
            return
        step = self._current
        self._current = None
        output = "\n".join(self._raw_lines)
        self._raw_lines.clear()
        if not step.handler(int(exit_code), output):
            self._operation_failed = True
            self._pending.clear()
        self.toolsChanged.emit()
        QTimer.singleShot(0, self._run_next)

    def _failed_to_start(self, message: str) -> None:
        if self._current is None:
            return
        self._append_log(message)
        step = self._current
        self._current = None
        self._fail(step.tool_key, "工具进程无法启动")
        self._operation_failed = True
        self._pending.clear()
        QTimer.singleShot(0, self._run_next)

    def _fail(self, key: str, message: str) -> bool:
        record = self._records[key]
        record.status = ToolUpdateStatus.UPDATE_FAILED
        record.message = message
        record.progress = 0
        self._append_log(f"[{record.name}] {message}")
        return False

    @staticmethod
    def _classify_update_error(output: str) -> str:
        text = output.lower()
        if "access is denied" in text or "0x80070005" in text or "拒绝访问" in text:
            return "权限不足；MediaDock 不会静默请求管理员权限"
        if "being used by another process" in text or "文件被另一进程" in text:
            return "文件被占用"
        if "network" in text or "internet" in text or "网络" in text:
            return "网络连接失败"
        return "WinGet 更新失败"


class ToolUpdateError(RuntimeError):
    """Raised when an update cannot be completed safely."""


@dataclass(frozen=True, slots=True)
class _UpdateTarget:
    source: ToolSource
    install_root: Path
    tools_root: Path
    manifest_path: Path


@dataclass(frozen=True, slots=True)
class _ManifestEntry:
    key: str
    version: str
    relative_path: str
    path: Path
    sha256: str
    license: str
    source: str


_UPDATABLE_KEYS = ("yt-dlp", "ffmpeg", "deno")
_TOOL_FILENAMES = {
    "yt-dlp": ("yt-dlp.exe",),
    "ffmpeg": ("ffmpeg.exe", "ffprobe.exe"),
    "deno": ("deno.exe",),
}
_SCOPES = {ToolSource.BUNDLED: "BUNDLED", ToolSource.USER_LOCAL: "USER_LOCAL"}


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _version_key(value: str) -> tuple[Any, ...]:
    result: list[Any] = []
    for part in re.split(r"[.+_\-]", str(value or "").strip().lower()):
        if part.isdigit():
            result.append((0, int(part)))
        elif part:
            result.append((1, part))
    return tuple(result)


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
    except (OSError, ValueError):
        return False
    return True


def _install_source(source: ToolSource | None) -> ToolInstallSource:
    if source is ToolSource.USER_EXPLICIT:
        return ToolInstallSource.CUSTOM_PATH
    if source is ToolSource.PROJECT_LOCAL:
        return ToolInstallSource.PROJECT_LOCAL
    if source in {ToolSource.BUNDLED, ToolSource.USER_LOCAL, ToolSource.SYSTEM_PATH}:
        return ToolInstallSource.STANDALONE_BINARY
    return ToolInstallSource.UNKNOWN


class ToolUpdateService(QObject):
    """Resolver-backed transactional updates for application-owned tools."""

    toolsChanged = Signal()
    stateChanged = Signal()
    logChanged = Signal()
    toastRequested = Signal(str, str)
    operationFinished = Signal(str, bool)
    _workFinished = Signal(object)

    def __init__(
        self,
        settings_provider: Callable[[], AppSettings],
        *,
        busy_provider: Callable[[], bool] | None = None,
        preference_reader: Callable[[str, Any], Any] | None = None,
        preference_writer: Callable[[str, Any], Any] | None = None,
        process_manager: Any | None = None,
        path_resolver: Callable[[str], str | None] | None = None,
        tool_resolver: ToolResolver | None = None,
        provider: ToolUpdateProvider | None = None,
        stop_gate: Callable[[], bool] | None = None,
        background: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings_provider = settings_provider
        self._busy_provider = busy_provider or (lambda: False)
        self._preference_reader = preference_reader or (lambda _key, default: default)
        self._preference_writer = preference_writer
        self._manager = process_manager  # compatibility only; never used to update files
        self._tool_resolver = tool_resolver or ToolResolver(path_resolver=path_resolver)
        self._provider = provider or NullToolUpdateProvider()
        self._stop_gate = stop_gate
        self._background = background
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False
        self._check_summary = ""
        self._workFinished.connect(self._finish_work, Qt.ConnectionType.QueuedConnection)
        self._records = {
            "yt-dlp": ToolInfo("yt-dlp", "yt-dlp", "yt-dlp"),
            "ffmpeg": ToolInfo("ffmpeg", "FFmpeg", "Gyan.FFmpeg"),
            "deno": ToolInfo("deno", "Deno", "DenoLand.Deno"),
            "aria2": ToolInfo("aria2", "aria2", "aria2"),
        }
        self._releases: dict[str, ToolUpdateRelease] = {}
        self._operation = ""
        self._log_lines: list[str] = []
        self._startup_done = False
        self._startup_auto_install = False
        for key, record in self._records.items():
            if not self._supports_remote(key):
                record.message = record.update_reason = "暂不支持在线检查"

    @Property("QVariantList", notify=toolsChanged)
    def tools(self) -> list[dict[str, object]]:
        return [record.to_qml() for record in self._records.values()]

    def _supports_remote(self, key: str) -> bool:
        return key in _UPDATABLE_KEYS and key in getattr(self._provider, "supported_tools", _UPDATABLE_KEYS)

    def apply_local_diagnostics(self, tools: dict) -> None:
        """Merge worker-produced local versions on the QObject owner thread."""
        if self._closed:
            return
        for key, record in self._records.items():
            if record.status in {ToolUpdateStatus.CHECKING, ToolUpdateStatus.UPDATING, ToolUpdateStatus.UPDATE_SUCCESS}:
                continue
            probe = tools.get(key) or {}
            if record.status is ToolUpdateStatus.NOT_CHECKED:
                record.path = str(probe.get("path") or "")
                record.current_version = record.version = str(probe.get("version") or "")
                try:
                    record.resolved_source = ToolSource(probe["source"])
                    record.source = _install_source(record.resolved_source)
                except (KeyError, ValueError):
                    record.resolved_source = None
                    record.source = ToolInstallSource.UNKNOWN
            elif str(probe.get("path") or "") != record.path:
                continue
            if not record.current_version:
                record.current_version = record.version = str(probe.get("version") or "")
            if key == "ffmpeg":
                secondary = tools.get("ffprobe") or {}
                if record.status is ToolUpdateStatus.NOT_CHECKED:
                    record.secondary_path = str(secondary.get("path") or "")
                    record.secondary_version = str(secondary.get("version") or "")
                elif str(secondary.get("path") or "") != record.secondary_path:
                    continue
                if not record.secondary_version:
                    record.secondary_version = str(secondary.get("version") or "")
        self.toolsChanged.emit()

    @Slot()
    def startupCheck(self) -> None:
        if self._closed or self._startup_done:
            return
        self._startup_done = True
        if self.checkOnStartup:
            self._startup_auto_install = self.autoInstall
            self.detectAll()

    @Property(bool, notify=stateChanged)
    def busy(self) -> bool:
        return bool(self._operation)

    @Property(bool, notify=stateChanged)
    def updating(self) -> bool:
        return self._operation.startswith("update")

    @Property(int, notify=toolsChanged)
    def availableUpdateCount(self) -> int:
        return sum(record.can_update for record in self._records.values())

    @Property(str, notify=stateChanged)
    def checkSummary(self) -> str:
        return self._check_summary

    def _dispatch(self, work: Callable, finish: Callable) -> None:
        if not self._background:
            finish(work())
            return
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tool-update")
        future = self._executor.submit(work)

        def done(completed) -> None:
            if self._closed:
                return
            try:
                result, error = completed.result(), None
            except Exception as exc:
                result, error = None, type(exc).__name__
            try:
                self._workFinished.emit((finish, result, error))
            except RuntimeError:
                pass  # QObject was destroyed while the worker completed.

        future.add_done_callback(done)

    @Slot(object)
    def _finish_work(self, payload) -> None:
        if self._closed:
            return
        finish, result, error = payload
        if error is not None:
            operation, self._operation = self._operation, ""
            for record in self._records.values():
                if record.status in {ToolUpdateStatus.CHECKING, ToolUpdateStatus.UPDATING}:
                    record.status = (ToolUpdateStatus.CHECK_UNAVAILABLE if operation == "check"
                                     else ToolUpdateStatus.UPDATE_FAILED)
                    record.message = record.update_reason = f"工具操作失败：{error}"
            self._check_summary = "工具操作失败，请重试"
            self.toolsChanged.emit()
            self.stateChanged.emit()
            self.operationFinished.emit(operation, False)
            return
        finish(result)

    @Property(str, notify=logChanged)
    def logText(self) -> str:
        return "\n".join(self._log_lines)

    @Property(bool, notify=stateChanged)
    def checkOnStartup(self) -> bool:
        return bool(self._preferences().get("check_on_startup", True))

    @Property(bool, notify=stateChanged)
    def autoInstall(self) -> bool:
        return bool(self._preferences().get("auto_install", False))

    @Property(str, notify=stateChanged)
    def checkFrequency(self) -> str:
        return str(self._preferences().get("frequency", "daily"))

    @Property(str, notify=stateChanged)
    def ytDlpChannel(self) -> str:
        return str(self._preferences().get("yt_dlp_channel", "keep"))

    @Property(bool, notify=stateChanged)
    def shouldCheckOnStartup(self) -> bool:
        return self.checkOnStartup

    def _preferences(self) -> dict[str, Any]:
        value = self._preference_reader("tool_updates", {})
        values = dict(value) if isinstance(value, dict) else {}
        if not values.get("check_on_startup", True):
            values["auto_install"] = False
        return values

    @Slot(bool, bool, str, str)
    def savePreferences(self, check_on_startup: bool, auto_install: bool, frequency: str, channel: str) -> None:
        values = {
            "check_on_startup": bool(check_on_startup),
            "auto_install": bool(auto_install and check_on_startup),
            "frequency": frequency if frequency in {"daily", "weekly", "never"} else "daily",
            "yt_dlp_channel": channel if channel in {"keep", "stable", "nightly"} else "keep",
            "last_checked_at": self._preferences().get("last_checked_at", ""),
        }
        if self._preference_writer is not None:
            self._preference_writer("tool_updates", values)
        self.stateChanged.emit()

    @Slot()
    def detectAll(self) -> None:
        if self._closed or self.busy:
            return
        for key in self._records:
            if not self._supports_remote(key):
                self._prepare_unsupported(key)
        self.toolsChanged.emit()
        self._run_check([key for key in self._records if self._supports_remote(key)])

    @Slot(str)
    def detectTool(self, tool_key: str) -> None:
        if self._closed or self.busy:
            return
        if tool_key in self._records and not self._supports_remote(tool_key):
            self._prepare_unsupported(tool_key)
            self.toolsChanged.emit()
            self.operationFinished.emit("check", False)
            return
        self._run_check([tool_key] if tool_key in self._records else list(_UPDATABLE_KEYS))

    @Slot(str)
    def checkTool(self, tool_key: str) -> None:
        self.detectTool(tool_key)

    def _run_check(self, keys: list[str]) -> None:
        if self._closed or self.busy:
            self.toastRequested.emit("另一项工具操作正在进行", "warning")
            return
        keys = [key for key in keys if self._supports_remote(key)]
        if not keys:
            self._check_summary = "暂不支持在线检查"
            self.stateChanged.emit()
            self._startup_auto_install = False
            return
        self._operation = "check"
        self._check_summary = "正在检查远端版本…"
        pending = []
        for key in keys:
            self._releases.pop(key, None)
            if self._prepare_record(key):
                pending.append((key, self._records[key].current_version))
        self.toolsChanged.emit()
        self.stateChanged.emit()

        def work():
            results = []
            for key, current in pending:
                try:
                    release = self._provider.get_latest_version(key, current)
                    results.append((key, release, None))
                except Exception as exc:
                    message = (sanitize_log_line(str(exc)) if isinstance(exc, ToolUpdateProviderError)
                               else type(exc).__name__)
                    results.append((key, None, message))
            return results

        def finish(results):
            for key, release, error in results:
                self._apply_release(key, release, error)
            self._finish_check(keys)

        if pending:
            self._dispatch(work, finish)
        else:
            finish([])

    def _finish_check(self, keys: list[str]) -> None:
        successful = sum(self._records[key].status in {
            ToolUpdateStatus.UP_TO_DATE, ToolUpdateStatus.UPDATE_AVAILABLE,
        } for key in keys)
        self._operation = ""
        # Partial success means at least one validated remote release was compared.
        # Unsupported/failed records retain their own non-success status.
        self._check_summary = f"远端检查成功 {successful}/{len(keys)}；未完成 {len(keys) - successful}"
        if successful:
            preferences = self._preferences()
            preferences["last_checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if self._preference_writer is not None:
                self._preference_writer("tool_updates", preferences)
        self.toolsChanged.emit()
        self.stateChanged.emit()
        self.operationFinished.emit("check", bool(successful))
        auto_install, self._startup_auto_install = self._startup_auto_install, False
        if auto_install and self.checkOnStartup and self.autoInstall and not self._closed:
            available = [key for key in keys if self._records[key].can_update]
            if available:
                self._run_updates(available, "update_startup")

    def _configured(self) -> dict[str, str]:
        advanced = self._settings_provider().advanced
        return {
            "yt-dlp": str(advanced.yt_dlp_path or ""),
            "ffmpeg": str(advanced.ffmpeg_path or ""),
            "ffprobe": str(advanced.ffmpeg_path or ""),
            "deno": str(advanced.deno_path or ""),
        }

    def _prepare_record(self, key: str) -> bool:
        record = self._records[key]
        previous = replace(record)
        self._reset(record)
        try:
            resolved = self._tool_resolver.resolve_many(self._configured())
            if key == "aria2":
                resolved[key] = self._tool_resolver.resolve(key)
        except Exception as exc:
            record.status = ToolUpdateStatus.MANUAL
            record.message = f"工具解析失败：{type(exc).__name__}"
            record.update_reason = record.message
            return False
        selected = resolved.get(key)
        record.resolved_source = selected.source if selected else None
        record.path = selected.path if selected else ""
        if key == "ffmpeg":
            secondary = resolved.get("ffprobe")
            record.secondary_path = secondary.path if secondary else ""
        record.source = _install_source(record.resolved_source)
        if record.path and (record.path, record.secondary_path) == (previous.path, previous.secondary_path):
            record.version = previous.version
            record.current_version = previous.current_version
            record.secondary_version = previous.secondary_version
        if selected is None or (key == "ffmpeg" and not record.secondary_path):
            record.status = ToolUpdateStatus.NOT_INSTALLED
            record.message = "未找到完整工具组件"
            record.update_reason = record.message
            record.update_button_label = "不可用"
            return False
        if key == "aria2":
            record.status = ToolUpdateStatus.MANUAL
            record.message = record.update_reason = "暂不支持在线检查"
            record.update_button_label = "仅检测"
            return False
        target = self._target_for(record.resolved_source)
        if target is None:
            record.status = ToolUpdateStatus.MANUAL
            record.message = self._source_reason(record.resolved_source)
            record.update_reason = record.message
            record.update_button_label = "仅检测"
            return False
        try:
            entries = self._manifest_entries(target, key)
        except ToolUpdateError as exc:
            record.status = ToolUpdateStatus.MANUAL
            record.message = str(exc)
            record.update_reason = record.message
            record.update_button_label = self._update_label(record.resolved_source)
            return False
        record.current_version = entries[0].version
        record.version = entries[0].version
        record.secondary_version = entries[1].version if len(entries) > 1 else ""
        return True

    def _prepare_unsupported(self, key: str) -> None:
        if self._prepare_record(key):
            self._apply_release(key, None, None)
        elif "暂不支持在线检查" not in self._records[key].message:
            record = self._records[key]
            record.message += "；暂不支持在线检查"
            record.update_reason = record.message

    def _apply_release(self, key: str, release: ToolUpdateRelease | None, error: str | None) -> None:
        record = self._records[key]
        if error is not None:
            record.status = ToolUpdateStatus.CHECK_UNAVAILABLE
            record.message = f"无法检查更新：{error}"
            record.update_reason = record.message
            record.update_button_label = self._update_label(record.resolved_source)
            return
        if release is None:
            record.status = ToolUpdateStatus.CHECK_UNAVAILABLE
            record.message = "暂不支持在线检查（未配置更新源或该工具不受支持）"
            record.update_reason = record.message
            record.update_button_label = self._update_label(record.resolved_source)
            return
        try:
            self._validate_release(key, release)
        except (ToolUpdateError, AttributeError, TypeError, ValueError):
            record.status = ToolUpdateStatus.CHECK_UNAVAILABLE
            record.message = "无法检查更新：远端 metadata 无效"
            record.update_reason = record.message
            record.update_button_label = self._update_label(record.resolved_source)
            return
        record.latest_version = release.version
        record.available_version = release.version
        self._releases[key] = release
        if _version_key(release.version) > _version_key(record.current_version):
            record.status = ToolUpdateStatus.UPDATE_AVAILABLE
            record.can_update = True
            record.message = f"可更新到 {release.version}"
        else:
            record.status = ToolUpdateStatus.UP_TO_DATE
            record.message = "当前版本已是最新"
        record.update_reason = record.message
        record.update_button_label = self._update_label(record.resolved_source)

    @staticmethod
    def _reset(record: ToolInfo) -> None:
        record.path = record.secondary_path = ""
        record.version = record.secondary_version = ""
        record.current_version = record.available_version = ""
        record.latest_version = ""
        record.source = ToolInstallSource.UNKNOWN
        record.resolved_source = None
        record.status = ToolUpdateStatus.CHECKING
        record.message = "正在检测工具来源与版本"
        record.update_reason = ""
        record.can_update = False
        record.progress = 0
        record.update_button_label = "更新"

    def _target_for(self, source: ToolSource | None) -> _UpdateTarget | None:
        if source is ToolSource.BUNDLED:
            root = self._tool_resolver.application_dir
        elif source is ToolSource.USER_LOCAL:
            root = self._tool_resolver.user_data_dir
        else:
            return None
        if root is None:
            return None
        root = root.resolve(strict=False)
        tools = root / "tools"
        return _UpdateTarget(source, root, tools, tools / "manifest.json")

    def _manifest_entries(self, target: _UpdateTarget, key: str) -> tuple[_ManifestEntry, ...]:
        if not target.manifest_path.is_file():
            raise ToolUpdateError("工具 manifest 不存在，无法安全更新")
        try:
            payload = json.loads(target.manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ToolUpdateError(f"工具 manifest 无效：{type(exc).__name__}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("tools"), list):
            raise ToolUpdateError("工具 manifest 缺少 tools 列表")
        scope = str(payload.get("scope") or "").upper()
        expected = _SCOPES[target.source]
        if scope and scope != expected:
            raise ToolUpdateError(f"工具 manifest scope 不匹配：{scope}")
        records: dict[str, dict[str, Any]] = {}
        for item in payload["tools"]:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("key") or "").casefold()
                if name:
                    records[name] = item
        entries: list[_ManifestEntry] = []
        for filename in _TOOL_FILENAMES[key]:
            name = filename.removesuffix(".exe").casefold()
            item = records.get(name)
            if item is None and key == "ffmpeg":
                grouped = records.get("ffmpeg")
                if grouped and isinstance(grouped.get("paths"), dict):
                    item = dict(grouped)
                    item["relative_path"] = grouped["paths"].get(name) or grouped["paths"].get(filename)
                    hashes = grouped.get("binary_sha256")
                    item["sha256"] = hashes.get(name) if isinstance(hashes, dict) else ""
            if item is None:
                raise ToolUpdateError(f"manifest 缺少 {filename} 条目")
            relative = str(item.get("relative_path") or item.get("path") or "").strip()
            if not relative or Path(relative).is_absolute():
                raise ToolUpdateError(f"manifest 路径无效：{filename}")
            path = (target.install_root / Path(relative)).resolve(strict=False)
            if not _within(path, target.install_root) or not path.is_file():
                raise ToolUpdateError(f"工具文件不存在或越界：{filename}")
            digest = str(item.get("sha256") or "").lower().strip()
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ToolUpdateError(f"manifest hash 无效：{filename}")
            entries.append(_ManifestEntry(name, str(item.get("version") or ""), relative.replace("\\", "/"), path, digest, str(item.get("license") or ""), str(item.get("source") or "")))
        if key == "ffmpeg" and entries[0].path.parent != entries[1].path.parent:
            raise ToolUpdateError("ffmpeg 与 ffprobe 不在同一目录")
        return tuple(entries)

    @staticmethod
    def _source_reason(source: ToolSource | None) -> str:
        return {
            ToolSource.PROJECT_LOCAL: "开发工具仅检测，不修改项目文件",
            ToolSource.SYSTEM_PATH: "系统工具仅检测，不修改系统安装",
            ToolSource.USER_EXPLICIT: "自定义路径仅检测，请在原安装方式中更新",
        }.get(source, "当前来源仅支持检测")

    @staticmethod
    def _update_label(source: ToolSource | None) -> str:
        return {ToolSource.BUNDLED: "更新内置工具", ToolSource.USER_LOCAL: "更新用户工具"}.get(source, "仅检测")

    @staticmethod
    def _validate_release(key: str, release: ToolUpdateRelease) -> None:
        if release.tool_key.casefold() != key.casefold() or not release.version.strip():
            raise ToolUpdateError("更新源返回的版本信息无效")
        if release.source:
            parsed = urlsplit(release.source)
            if (
                parsed.scheme.casefold() != "https"
                or not parsed.netloc
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
            ):
                raise ToolUpdateError("更新源地址必须是公开 HTTPS 地址")
        required = {name.casefold() for name in _TOOL_FILENAMES[key]}
        if {asset.name.casefold() for asset in release.assets} != required:
            raise ToolUpdateError(f"{key} 更新缺少完整工具文件")
        for asset in release.assets:
            if Path(asset.name).name != asset.name or not asset.name.casefold().endswith(".exe"):
                raise ToolUpdateError("更新源文件名无效")
            digest = asset.sha256.strip().lower()
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ToolUpdateError(f"更新源 hash 无效：{asset.name}")

    @Slot(str)
    def updateTool(self, tool_key: str) -> None:
        if tool_key in self._records:
            self._run_updates([tool_key], "update")

    @Slot()
    def updateAll(self) -> None:
        keys = [key for key in _UPDATABLE_KEYS if self._records[key].can_update]
        if keys:
            self._run_updates(keys, "update_all")
        else:
            self.toastRequested.emit("当前没有可用更新", "info")

    def _run_updates(self, keys: list[str], operation: str) -> None:
        if self._closed or self.busy:
            self.toastRequested.emit("另一项工具操作正在进行", "warning")
            return
        # Close admission before requesting stop. The callback processes native
        # acknowledgements; no component replacement starts until all queues
        # and analysis processes are safe.
        self._operation = operation
        self.stateChanged.emit()
        safe = True
        if self._stop_gate is not None:
            try:
                safe = bool(self._stop_gate())
            except Exception:
                safe = False
        if not safe or self._busy_provider():
            self._operation = ""
            message = "当前有媒体任务正在使用该组件，请等待任务结束后更新。"
            for key in keys:
                self._records[key].status = ToolUpdateStatus.IN_USE
                self._records[key].message = message
                self._records[key].update_reason = message
            self.toolsChanged.emit()
            self.stateChanged.emit()
            self.toastRequested.emit(message, "warning")
            return
        pending = []
        for key in keys:
            record = self._records[key]
            release = self._releases.get(key)
            if not record.can_update or release is None:
                continue
            record.status = ToolUpdateStatus.UPDATING
            record.message = "正在下载、校验并安全替换工具"
            record.update_reason = record.message
            pending.append((replace(record), release))
        self.toolsChanged.emit()
        self.stateChanged.emit()

        def work():
            results = []
            for record, release in pending:
                try:
                    self._transactional_update(record, release)
                    results.append((record.key, release, None))
                except Exception as exc:
                    message = str(exc) if isinstance(exc, ToolUpdateError) else type(exc).__name__
                    results.append((record.key, release, message))
            return results

        self._dispatch(work, lambda results: self._finish_updates(operation, results))

    def _finish_updates(self, operation: str, results: list) -> None:
        success = bool(results)
        for key, release, error in results:
            record = self._records[key]
            if error is not None:
                success = False
                record.status = ToolUpdateStatus.UPDATE_FAILED
                record.message = error
                record.update_reason = record.message
                # Keep the action available for a later retry; the failed
                # transaction has already restored the old files.
                record.can_update = True
                self._append_log(f"[{record.name}] {record.message}")
            else:
                record.version = record.current_version = release.version
                if key == "ffmpeg":
                    record.secondary_version = release.version
                record.latest_version = record.available_version = release.version
                record.status = ToolUpdateStatus.UPDATE_SUCCESS
                record.message = "更新完成，hash 与 manifest 验证通过"
                record.update_reason = record.message
                record.can_update = False
                record.progress = 100
        self._operation = ""
        self.toolsChanged.emit()
        self.stateChanged.emit()
        self.operationFinished.emit(operation, success)
        self.toastRequested.emit("工具更新完成" if success else "工具更新失败，请查看日志", "info" if success else "error")

    def _transactional_update(self, record: ToolInfo, release: ToolUpdateRelease) -> None:
        target = self._target_for(record.resolved_source)
        if target is None:
            raise ToolUpdateError(self._source_reason(record.resolved_source))
        entries = self._manifest_entries(target, record.key)
        self._validate_release(record.key, release)
        assets = release.asset_map()
        for entry in entries:
            if _file_sha256(entry.path) != entry.sha256:
                raise ToolUpdateError(f"更新前 hash 不匹配：{entry.path.name}")
        transaction_id = uuid4().hex
        stage = target.tools_root / f".mediadock-update-{transaction_id}"
        backup = target.tools_root / f".mediadock-backup-{transaction_id}"
        manifest_backup = backup / "manifest.json"
        replaced: list[tuple[Path, Path]] = []
        temp_manifest: Path | None = None
        try:
            stage.mkdir(parents=True, exist_ok=False)
            backup.mkdir(parents=True, exist_ok=False)
            shutil.copy2(target.manifest_path, manifest_backup)
            for entry in entries:
                shutil.copy2(entry.path, backup / entry.path.name)
                asset = assets[entry.path.name.casefold()]
                staged = stage / entry.path.name
                self._provider.download_asset(record.key, release, asset, staged)
                if not staged.is_file():
                    raise ToolUpdateError(f"更新源未生成文件：{asset.name}")
                if asset.size_bytes is not None and staged.stat().st_size != asset.size_bytes:
                    raise ToolUpdateError(f"文件大小校验失败：{asset.name}")
                if _file_sha256(staged) != asset.sha256.lower():
                    raise ToolUpdateError(f"下载 hash 校验失败：{asset.name}")
            payload = json.loads(target.manifest_path.read_text(encoding="utf-8"))
            self._update_manifest_payload(payload, record.key, release)
            temp_manifest = target.tools_root / f".mediadock-manifest-{transaction_id}.tmp"
            temp_manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            for entry in entries:
                os.replace(stage / entry.path.name, entry.path)
                replaced.append((entry.path, backup / entry.path.name))
            os.replace(temp_manifest, target.manifest_path)
            temp_manifest = None
            shutil.rmtree(stage, ignore_errors=True)
            shutil.rmtree(backup, ignore_errors=True)
        except Exception as exc:
            if temp_manifest is not None:
                temp_manifest.unlink(missing_ok=True)
            for destination, old in replaced:
                self._restore(old, destination)
            if manifest_backup.is_file():
                self._restore(manifest_backup, target.manifest_path)
            shutil.rmtree(stage, ignore_errors=True)
            shutil.rmtree(backup, ignore_errors=True)
            if isinstance(exc, ToolUpdateError):
                raise
            raise ToolUpdateError(f"更新事务失败，已回滚：{type(exc).__name__}") from exc

    @staticmethod
    def _restore(old: Path, destination: Path) -> None:
        if not old.is_file():
            return
        temporary = destination.with_name(f".{destination.name}.rollback-{uuid4().hex}")
        try:
            shutil.copy2(old, temporary)
            os.replace(temporary, destination)
        except OSError:
            temporary.unlink(missing_ok=True)
            shutil.copy2(old, destination)

    @staticmethod
    def _update_manifest_payload(payload: dict[str, Any], key: str, release: ToolUpdateRelease) -> None:
        records = payload.get("tools")
        if not isinstance(records, list):
            raise ToolUpdateError("工具 manifest 缺少 tools 列表")
        assets = release.asset_map()
        changed = 0
        for item in records:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("key") or "").casefold()
            if key == "ffmpeg" and name == "ffmpeg" and isinstance(item.get("binary_sha256"), dict):
                hashes = item["binary_sha256"]
                if all((asset.name.removesuffix(".exe").casefold() in hashes) for asset in assets.values()):
                    item["version"] = release.version
                    for asset in assets.values():
                        hashes[asset.name.removesuffix(".exe").casefold()] = asset.sha256.lower()
                    if release.source:
                        item["source"] = release.source
                    changed += len(assets)
                continue
            if key == "ffmpeg" and name not in {"ffmpeg", "ffprobe"}:
                continue
            if key != "ffmpeg" and name != key:
                continue
            asset = assets.get((name + ".exe").casefold())
            if asset is not None:
                item["version"] = release.version
                item["sha256"] = asset.sha256.lower()
                if release.source:
                    item["source"] = release.source
                changed += 1
        if changed != len(assets):
            raise ToolUpdateError("manifest 更新条目不完整")

    @Slot(str)
    def openToolDirectory(self, tool_key: str) -> None:
        record = self._records.get(tool_key)
        if record is None or not record.path:
            self.toastRequested.emit("工具路径不可用", "warning")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(record.path).parent)))

    @Slot()
    def clearLog(self) -> None:
        self._log_lines.clear()
        self.logChanged.emit()

    def close(self) -> None:
        self._closed = True
        cancel = getattr(self._provider, "cancel", None)
        if callable(cancel):
            cancel()
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
        self._operation = ""
        if self._manager is not None and hasattr(self._manager, "close"):
            self._manager.close()

    def _resolve_tool_paths(self, adapter: Any, configured: str) -> tuple[str, str, bool]:
        """Compatibility helper that delegates path selection to ToolResolver."""

        key = str(adapter.key)
        configured_tools = {key: str(configured or "")}
        if key == "ffmpeg":
            configured_tools["ffprobe"] = str(configured or "")
        resolved = self._tool_resolver.resolve_many(configured_tools)
        primary = resolved.get(key)
        secondary = resolved.get("ffprobe") if key == "ffmpeg" else None
        return (
            primary.path if primary is not None else "",
            secondary.path if secondary is not None else "",
            primary is not None and primary.source is ToolSource.USER_EXPLICIT,
        )

    def _capture_raw(self, _line: str) -> None:
        """Retained as a no-op for old injected ProcessManager test doubles."""

    def _process_log_line(self, line: str) -> None:
        self._append_log(line)

    def _process_finished(self, _exit_code: int, _exit_status: int) -> None:
        return

    def _failed_to_start(self, message: str) -> None:
        self._append_log(message)

    def _append_log(self, line: str) -> None:
        self._log_lines.append(sanitize_log_line(str(line)))
        if len(self._log_lines) > 500:
            del self._log_lines[:100]
        self.logChanged.emit()


__all__ = ["ToolUpdateError", "ToolUpdateService"]
