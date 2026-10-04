"""Canonical playlist discovery models.

Playlist discovery is intentionally separate from :mod:`models.task`.  The
Inspector owns a cheap list of metadata entries; a selected entry becomes a
normal single-video download task only after the user confirms the selection.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


def availability_is_selectable(availability: str) -> bool:
    return availability in {"", "public", "unlisted"}


@dataclass(frozen=True, slots=True)
class PlaylistEntry:
    """One flat-playlist entry, including unavailable placeholders."""

    media_id: str = ""
    title: str = "未命名视频"
    webpage_url: str = ""
    duration: float | None = None
    uploader: str = ""
    uploader_id: str = ""
    playlist_index: int = 0
    thumbnail_url: str = ""
    availability: str = ""
    availability_message: str = ""

    @property
    def selectable(self) -> bool:
        return availability_is_selectable(self.availability) and bool(self.media_id or self.webpage_url)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["selectable"] = self.selectable
        result["is_available"] = availability_is_selectable(self.availability)
        return result


@dataclass(frozen=True, slots=True)
class PlaylistAnalysisResult:
    """The complete, flat playlist discovery result shown by the Inspector."""

    playlist_id: str = ""
    title: str = "未命名播放列表"
    uploader: str = ""
    webpage_url: str = ""
    site: str = "youtube"
    is_mix: bool = False
    total_entries: int = 0
    entries: tuple[PlaylistEntry, ...] = field(default_factory=tuple)
    warning: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "playlist_id": self.playlist_id,
            "title": self.title,
            "uploader": self.uploader,
            "webpage_url": self.webpage_url,
            "site": self.site,
            "is_mix": self.is_mix,
            "total_entries": self.total_entries,
            "entries": [entry.to_dict() for entry in self.entries],
            "warning": self.warning,
            "warning_state": "dynamic_mix" if self.is_mix else "",
        }


__all__ = ["PlaylistAnalysisResult", "PlaylistEntry", "availability_is_selectable"]
