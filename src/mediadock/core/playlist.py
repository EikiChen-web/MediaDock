"""Playlist discovery normalization and safe single-video URL handling."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from mediadock.models.playlist import PlaylistAnalysisResult, PlaylistEntry


_EMPTY_VALUES = {"", "na", "n/a", "none", "null", "--", "-"}
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "music.youtube.com", "youtu.be"}


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return default if text.casefold() in _EMPTY_VALUES else text


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _index(value: Any, fallback: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = fallback
    return number if number > 0 else fallback


def _thumbnail(payload: Mapping[str, Any]) -> str:
    direct = _text(payload.get("thumbnail"))
    if direct:
        return direct
    thumbnails = payload.get("thumbnails")
    if isinstance(thumbnails, list):
        for candidate in reversed(thumbnails):
            if isinstance(candidate, Mapping):
                value = _text(candidate.get("url"))
                if value:
                    return value
    return ""


def _entry_id(payload: Mapping[str, Any]) -> str:
    value = _text(payload.get("media_id") or payload.get("video_id") or payload.get("id"))
    if value.casefold() in {"deleted", "private", "unavailable", "removed"}:
        return ""
    return value


def _entry_url(payload: Mapping[str, Any]) -> str:
    for key in ("webpage_url", "original_url", "url"):
        value = _text(payload.get(key))
        if value:
            parsed = urlsplit(value)
            if parsed.scheme.lower() in {"http", "https"} and parsed.hostname:
                return value
    return ""


def _availability(payload: Mapping[str, Any]) -> tuple[str, str]:
    raw = _text(payload.get("availability") or payload.get("status"))
    if raw:
        return raw, _text(payload.get("availability_message") or payload.get("reason"))
    kind = _text(payload.get("_type")).casefold()
    if kind in {"unavailable", "error"}:
        return kind, _text(payload.get("reason") or payload.get("title"))
    return "", ""


def _video_id_from_url(url: str) -> str:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ""
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if hostname not in _YOUTUBE_HOSTS and not hostname.endswith(".youtube.com"):
        return ""
    query = parse_qs(parsed.query, keep_blank_values=False)
    if parsed.path.rstrip("/").lower() == "/watch":
        return _safe_video_id((query.get("v") or [""])[0])
    if hostname == "youtu.be":
        return _safe_video_id(parsed.path.strip("/").split("/", 1)[0])
    return ""


def _safe_video_id(value: Any) -> str:
    text = _text(value)
    return text if text and _VIDEO_ID_RE.fullmatch(text) else ""


def canonical_single_video_url(
    media_id: str = "", webpage_url: str = ""
) -> str:
    """Return a YouTube URL that cannot carry playlist query semantics."""

    video_id = _safe_video_id(media_id) or _video_id_from_url(webpage_url)
    if not video_id:
        return ""
    return "https://www.youtube.com/watch?v=" + quote(video_id, safe="")


def normalize_playlist_payload(
    payload: Mapping[str, Any], *, source_url: str = ""
) -> PlaylistAnalysisResult:
    """Normalize yt-dlp's flat playlist JSON without extracting entries again."""

    if not isinstance(payload, Mapping):
        raise TypeError("playlist analysis payload must be an object")

    playlist_id = _text(payload.get("playlist_id"))
    if not playlist_id:
        try:
            playlist_id = _text((parse_qs(urlsplit(source_url).query).get("list") or [""])[0])
        except ValueError:
            playlist_id = ""
    if not playlist_id and (
        _text(payload.get("_type")).casefold() in {"playlist", "multi_video"}
        or isinstance(payload.get("entries"), list)
    ):
        playlist_id = _text(payload.get("id"))

    raw_entries = payload.get("entries")
    raw_list = raw_entries if isinstance(raw_entries, list) else []
    entries: list[PlaylistEntry] = []
    for position, raw_entry in enumerate(raw_list, start=1):
        item = raw_entry if isinstance(raw_entry, Mapping) else {}
        availability, availability_message = _availability(item)
        if not isinstance(raw_entry, Mapping) and not availability:
            availability = "unavailable"
            availability_message = "yt-dlp 未返回该条目"
        media_id = _entry_id(item)
        if not media_id and not availability:
            raw_id = _text(item.get("id")).casefold()
            if raw_id in {"deleted", "private", "unavailable", "removed"}:
                availability = "unavailable"
                availability_message = _text(item.get("reason"))
        webpage_url = _entry_url(item)
        title = _text(item.get("title") or item.get("fulltitle"))
        if not title:
            title = "不可用条目" if availability else "未命名视频"
        if not media_id:
            media_id = _video_id_from_url(webpage_url)
        entries.append(
            PlaylistEntry(
                media_id=media_id,
                title=title,
                webpage_url=webpage_url,
                duration=_number(item.get("duration")),
                uploader=_text(item.get("uploader") or item.get("channel") or item.get("creator")),
                uploader_id=_text(item.get("uploader_id") or item.get("channel_id")),
                playlist_index=_index(item.get("playlist_index"), position),
                thumbnail_url=_thumbnail(item),
                availability=availability,
                availability_message=availability_message,
            )
        )

    declared = payload.get("total_entries") or payload.get("playlist_count") or payload.get("n_entries")
    try:
        declared_count = int(declared) if declared is not None else 0
    except (TypeError, ValueError):
        declared_count = 0
    total_entries = max(0, declared_count, len(entries))
    title = _text(payload.get("playlist_title") or payload.get("title"), "未命名播放列表")
    uploader = _text(payload.get("uploader") or payload.get("channel") or payload.get("creator"))
    webpage_url = _text(payload.get("webpage_url") or source_url)
    raw_site = _text(
        payload.get("site") or payload.get("extractor_key") or payload.get("extractor")
    )
    try:
        source_hostname = (urlsplit(source_url).hostname or "").lower().rstrip(".")
    except ValueError:
        source_hostname = ""
    site = (
        "youtube"
        if source_hostname == "youtu.be"
        or source_hostname == "youtube.com"
        or source_hostname.endswith(".youtube.com")
        or "youtube" in raw_site.casefold()
        else raw_site or "youtube"
    )
    is_mix = playlist_id.upper().startswith("RD")
    return PlaylistAnalysisResult(
        playlist_id=playlist_id,
        title=title,
        uploader=uploader,
        webpage_url=webpage_url,
        site=site,
        is_mix=is_mix,
        total_entries=total_entries,
        entries=tuple(entries),
        warning="这是动态 Mix，列表内容可能随时间变化" if is_mix else "",
    )


__all__ = ["canonical_single_video_url", "normalize_playlist_payload"]
