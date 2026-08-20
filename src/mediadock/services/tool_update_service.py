"""Asynchronous detection and WinGet updates for external media tools."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import shutil
from typing import Any, Callable

from PySide6.QtCore import QObject, Property, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from mediadock.core.process_manager import ProcessManager, ProcessSpec
from mediadock.core.progress_parser import sanitize_log_line
from mediadock.core.tool_resolver import (
    ToolResolver,
    ToolSource,
    development_project_root,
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


class ToolUpdateService(QObject):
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


__all__ = ["ToolUpdateService"]
