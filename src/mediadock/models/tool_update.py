"""Typed state exposed by the media-tool update manager."""

from __future__ import annotations

from dataclasses import dataclass

from mediadock.core.tool_resolver import ToolSource

from .enums import StringEnum


class ToolInstallSource(StringEnum):
    PROJECT_LOCAL = "project_local"
    WINGET = "winget"
    STANDALONE_BINARY = "standalone_binary"
    PIP = "pip"
    CUSTOM_PATH = "custom_path"
    UNKNOWN = "unknown"


class ToolUpdateStatus(StringEnum):
    NOT_INSTALLED = "not_installed"
    CHECKING = "checking"
    UP_TO_DATE = "up_to_date"
    UPDATE_AVAILABLE = "update_available"
    UPDATING = "updating"
    UPDATE_SUCCESS = "update_success"
    UPDATE_FAILED = "update_failed"
    IN_USE = "in_use"
    MANUAL = "manual"


_SOURCE_LABELS = {
    ToolInstallSource.PROJECT_LOCAL: "项目本地工具",
    ToolInstallSource.WINGET: "WinGet",
    ToolInstallSource.STANDALONE_BINARY: "独立程序",
    ToolInstallSource.PIP: "pip",
    ToolInstallSource.CUSTOM_PATH: "自定义路径",
    ToolInstallSource.UNKNOWN: "未知",
}

_TOOL_SOURCE_LABELS = {
    ToolSource.BUNDLED: "内置工具",
    ToolSource.USER_LOCAL: "用户工具",
    ToolSource.PROJECT_LOCAL: "开发工具",
    ToolSource.SYSTEM_PATH: "系统工具",
    ToolSource.USER_EXPLICIT: "自定义路径",
}

_STATUS_LABELS = {
    ToolUpdateStatus.NOT_INSTALLED: "未安装",
    ToolUpdateStatus.CHECKING: "检查中",
    ToolUpdateStatus.UP_TO_DATE: "已是最新",
    ToolUpdateStatus.UPDATE_AVAILABLE: "有新版本",
    ToolUpdateStatus.UPDATING: "更新中",
    ToolUpdateStatus.UPDATE_SUCCESS: "更新成功",
    ToolUpdateStatus.UPDATE_FAILED: "更新失败",
    ToolUpdateStatus.IN_USE: "正被任务使用",
    ToolUpdateStatus.MANUAL: "需手动更新",
}


@dataclass
class ToolInfo:
    key: str
    name: str
    package_id: str
    path: str = ""
    secondary_path: str = ""
    version: str = ""
    secondary_version: str = ""
    source: ToolInstallSource = ToolInstallSource.UNKNOWN
    channel: str = "保持当前"
    latest_version: str = ""
    status: ToolUpdateStatus = ToolUpdateStatus.CHECKING
    message: str = ""
    progress: int = 0
    resolved_source: ToolSource | None = None

    def to_qml(self) -> dict[str, object]:
        source = self.resolved_source
        return {
            "key": self.key,
            "name": self.name,
            "path": self.path,
            "secondaryPath": self.secondary_path,
            "secondaryVersion": self.secondary_version or "未知",
            "version": self.version or "未知",
            "installSource": self.source.value,
            "installSourceLabel": _SOURCE_LABELS[self.source],
            "source": source.value if source is not None else "",
            "sourceLabel": _TOOL_SOURCE_LABELS.get(source, "来源未知"),
            "channel": self.channel,
            "latestVersion": self.latest_version or "尚未检查",
            "status": self.status.value,
            "statusLabel": _STATUS_LABELS[self.status],
            "message": self.message,
            "progress": self.progress,
            "canUpdate": self.source is ToolInstallSource.WINGET
            and self.status is ToolUpdateStatus.UPDATE_AVAILABLE,
            "canOpenDirectory": bool(self.path),
        }


__all__ = ["ToolInfo", "ToolInstallSource", "ToolSource", "ToolUpdateStatus"]
