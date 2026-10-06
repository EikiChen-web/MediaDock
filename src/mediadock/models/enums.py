"""Shared enumerations used by MediaDock's domain and UI layers.

The values are deliberately stable, lower-case strings because they are also
persisted in SQLite and JSON.  Changing a display label must never require a
database migration.
"""

from __future__ import annotations

from enum import Enum


class StringEnum(str, Enum):
    """A small ``StrEnum`` compatible base with predictable string output."""

    def __str__(self) -> str:
        return self.value

    @classmethod
    def coerce(cls, value: "StringEnum | str") -> "StringEnum":
        if isinstance(value, cls):
            return value
        return cls(str(value).lower())


class SiteType(StringEnum):
    YOUTUBE = "youtube"
    BILIBILI = "bilibili"
    TIKTOK = "tiktok"
    GENERIC = "generic"


class TaskStatus(StringEnum):
    PENDING = "pending"
    ANALYZING = "analyzing"
    WAITING_NETWORK = "waiting_network"
    DOWNLOADING = "downloading"
    MERGING = "merging"
    CHECKING = "checking"
    SHARING = "sharing"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"

    @property
    def is_terminal(self) -> bool:
        return self in {
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
            TaskStatus.SKIPPED,
        }


class QualityPreset(StringEnum):
    ORIGINAL = "original"
    BEST = "original"  # Backwards-friendly alias used by early prototypes.
    UHD_4K = "2160p"
    QHD_2K = "1440p"
    FULL_HD = "1080p"
    HD = "720p"
    AUDIO_ONLY = "audio"
    CUSTOM = "custom"

    @property
    def label_zh(self) -> str:
        return {
            QualityPreset.ORIGINAL: "原始最高",
            QualityPreset.UHD_4K: "最高 4K",
            QualityPreset.QHD_2K: "最高 2K",
            QualityPreset.FULL_HD: "最高 1080p",
            QualityPreset.HD: "最高 720p",
            QualityPreset.AUDIO_ONLY: "仅音频",
            QualityPreset.CUSTOM: "自定义格式",
        }[self]


class ContainerFormat(StringEnum):
    AUTO = "auto"
    MKV = "mkv"
    MP4 = "mp4"
    WEBM = "webm"
    M4A = "m4a"
    MP3 = "mp3"


class ProxyMode(StringEnum):
    AUTO = "auto"
    PROXY = "proxy"
    DIRECT = "direct"


class CookieMode(StringEnum):
    NONE = "none"
    FIREFOX = "firefox"
    CHROME = "chrome"
    EDGE = "edge"
    FILE = "file"


class TaskKind(StringEnum):
    SINGLE = "single"
    PLAYLIST = "playlist"
    COLLECTION = "collection"
    CHANNEL = "channel"

    @property
    def uses_playlist_template(self) -> bool:
        return self is not TaskKind.SINGLE


class DownloadScope(StringEnum):
    """The user-selected extent of a YouTube URL containing a video."""

    CURRENT_VIDEO = "current_video"
    PLAYLIST = "playlist"


class Theme(StringEnum):
    DARK = "dark"
    LIGHT = "light"
    SYSTEM = "system"


class LogLevel(StringEnum):
    NORMAL = "normal"
    VERBOSE = "verbose"


# Friendly aliases for integrations that used these names before the schema was
# finalised.  They refer to the same enum type and do not create new values.
Site = SiteType
Quality = QualityPreset
Container = ContainerFormat


__all__ = [
    "Container",
    "ContainerFormat",
    "CookieMode",
    "DownloadScope",
    "LogLevel",
    "ProxyMode",
    "Quality",
    "QualityPreset",
    "Site",
    "SiteType",
    "StringEnum",
    "TaskKind",
    "TaskStatus",
    "Theme",
]
