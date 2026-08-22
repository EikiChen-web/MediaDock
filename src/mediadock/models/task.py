"""Download task domain model.

The model intentionally has no Qt dependency, making queue and persistence
logic straightforward to test.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping
from uuid import uuid4

from .enums import (
    ContainerFormat,
    CookieMode,
    ProxyMode,
    QualityPreset,
    SiteType,
    TaskKind,
    TaskStatus,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _enum_or_default(enum_type: type, value: Any, default: Any) -> Any:
    if value is None and default is None:
        return None
    try:
        return enum_type(value)
    except (TypeError, ValueError):
        return default


@dataclass
class DownloadTask:
    url: str
    id: str = field(default_factory=lambda: str(uuid4()))
    enqueue_seq: int | None = None
    site: SiteType = SiteType.GENERIC
    title: str = ""
    media_title: str = ""
    thumbnail: str = ""
    thumbnail_url: str = ""
    author: str = ""
    status: TaskStatus = TaskStatus.PENDING
    progress: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    speed: float | None = None
    eta: int | None = None
    output_path: str = ""
    final_file_path: str = ""
    expected_filename: str = ""
    final_filepath: str = ""
    quality: QualityPreset = QualityPreset.ORIGINAL
    container: ContainerFormat = ContainerFormat.MKV
    proxy_mode: ProxyMode | None = None
    cookie_mode: CookieMode | None = None
    cookie_file: str = ""
    kind: TaskKind = TaskKind.SINGLE
    playlist_id: str = ""
    playlist_index: int | None = None
    current_item: int | None = None
    total_items: int | None = None
    resolution: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    error_code: str = ""
    error_message: str = ""
    raw_options: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.url = str(self.url).strip()
        self.site = _enum_or_default(SiteType, self.site, SiteType.GENERIC)
        self.status = _enum_or_default(TaskStatus, self.status, TaskStatus.PENDING)
        self.quality = _enum_or_default(
            QualityPreset, self.quality, QualityPreset.ORIGINAL
        )
        self.container = _enum_or_default(
            ContainerFormat, self.container, ContainerFormat.MKV
        )
        self.proxy_mode = _enum_or_default(ProxyMode, self.proxy_mode, None)
        self.cookie_mode = _enum_or_default(CookieMode, self.cookie_mode, None)
        self.kind = _enum_or_default(TaskKind, self.kind, TaskKind.SINGLE)
        self.playlist_id = str(self.playlist_id or "")
        if self.playlist_index is not None:
            try:
                self.playlist_index = int(self.playlist_index)
            except (TypeError, ValueError):
                self.playlist_index = None
        self.progress = min(100.0, max(0.0, float(self.progress)))
        self.media_title = self.media_title or self.title
        self.title = self.title or self.media_title
        self.thumbnail_url = self.thumbnail_url or self.thumbnail
        self.thumbnail = self.thumbnail or self.thumbnail_url
        self.final_filepath = self.final_filepath or self.final_file_path
        self.final_file_path = self.final_file_path or self.final_filepath

    @property
    def is_playlist(self) -> bool:
        return self.kind.uses_playlist_template

    @property
    def raw_options_json(self) -> str:
        return json.dumps(self.raw_options, ensure_ascii=False, separators=(",", ":"))

    def touch(self) -> None:
        self.updated_at = utc_now_iso()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in (
            "site",
            "status",
            "quality",
            "container",
            "proxy_mode",
            "cookie_mode",
            "kind",
        ):
            value = data[key]
            data[key] = value.value if value is not None else None
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DownloadTask":
        raw_options = data.get("raw_options", data.get("raw_options_json", {}))
        if isinstance(raw_options, str):
            try:
                raw_options = json.loads(raw_options)
            except (TypeError, ValueError):
                raw_options = {}
        if not isinstance(raw_options, dict):
            raw_options = {}
        playlist_context = raw_options.get("playlist_context")
        if not isinstance(playlist_context, Mapping):
            playlist_context = {}

        known_fields = {
            "url": str(data.get("url", "")),
            "id": str(data.get("id") or uuid4()),
            "enqueue_seq": data.get("enqueue_seq"),
            "site": _enum_or_default(
                SiteType, data.get("site"), SiteType.GENERIC
            ),
            "title": str(data.get("title", "")),
            "media_title": str(data.get("media_title") or data.get("title", "")),
            "thumbnail": str(data.get("thumbnail", "")),
            "thumbnail_url": str(data.get("thumbnail_url") or data.get("thumbnail", "")),
            "author": str(data.get("author", "")),
            "status": _enum_or_default(
                TaskStatus, data.get("status"), TaskStatus.PENDING
            ),
            "progress": float(data.get("progress") or 0.0),
            "downloaded_bytes": int(data.get("downloaded_bytes") or 0),
            "total_bytes": data.get("total_bytes"),
            "speed": data.get("speed"),
            "eta": data.get("eta"),
            "output_path": str(data.get("output_path", "")),
            "final_file_path": str(data.get("final_file_path", "")),
            "expected_filename": str(data.get("expected_filename") or data.get("filename", "")),
            "final_filepath": str(data.get("final_filepath") or data.get("final_file_path", "")),
            "quality": _enum_or_default(
                QualityPreset, data.get("quality"), QualityPreset.ORIGINAL
            ),
            "container": _enum_or_default(
                ContainerFormat, data.get("container"), ContainerFormat.MKV
            ),
            "proxy_mode": _enum_or_default(
                ProxyMode, data.get("proxy_mode"), None
            ),
            "cookie_mode": _enum_or_default(
                CookieMode, data.get("cookie_mode"), None
            ),
            "cookie_file": str(data.get("cookie_file", "")),
            "kind": _enum_or_default(
                TaskKind, data.get("kind"), TaskKind.SINGLE
            ),
            "playlist_id": str(
                data.get("playlist_id")
                or raw_options.get("playlist_id")
                or playlist_context.get("playlist_id")
                or ""
            ),
            "playlist_index": data.get("playlist_index")
            if data.get("playlist_index") is not None
            else raw_options.get("playlist_index"),
            "current_item": data.get("current_item"),
            "total_items": data.get("total_items"),
            "resolution": str(data.get("resolution", "")),
            "created_at": str(data.get("created_at") or utc_now_iso()),
            "updated_at": str(data.get("updated_at") or utc_now_iso()),
            "error_code": str(data.get("error_code", "")),
            "error_message": str(data.get("error_message", "")),
            "raw_options": raw_options,
        }
        return cls(**known_fields)


# A shorter alias is convenient in queue code and remains explicit at import.
Task = DownloadTask


__all__ = ["DownloadTask", "Task", "utc_now_iso"]
