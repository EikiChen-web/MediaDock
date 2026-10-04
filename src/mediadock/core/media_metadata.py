"""Small canonical metadata mapping shared by analysis and downloads."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .format_metadata import selected_format_metadata


CANONICAL_METADATA_FIELDS = (
    "title",
    "thumbnail_url",
    "uploader",
    "uploader_id",
    "media_id",
    "duration",
    "webpage_url",
    "site",
    "playlist_id",
    "playlist_index",
    "is_playlist",
    "selected_formats",
)
_EMPTY_TEXT_VALUES = {"", "na", "n/a", "none", "null", "--", "-"}


def metadata_value_present(value: Any) -> bool:
    """Return whether a value may replace an older metadata value."""

    return value is not None and (
        not isinstance(value, str)
        or value.strip().casefold() not in _EMPTY_TEXT_VALUES
    )


def _first_present(source: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = source.get(key)
        if metadata_value_present(value):
            return value
    return None


def _text(value: Any) -> str:
    return str(value).strip() if metadata_value_present(value) else ""


def normalize_site_name(value: Any) -> str:
    text = _text(getattr(value, "value", value)).lower()
    if "youtube" in text or text in {"youtu.be", "yt"}:
        return "youtube"
    if "bilibili" in text or text == "b23.tv":
        return "bilibili"
    if text in {"", "unknown", "other"}:
        return "generic"
    return text


def canonical_media_metadata(
    source: Mapping[str, Any] | None,
    *,
    source_url: str = "",
    site: Any = "",
) -> dict[str, Any]:
    """Normalize the small metadata subset persisted or rendered by MediaDock."""

    values = source or {}
    result: dict[str, Any] = {}
    aliases = {
        "title": ("title", "media_title", "fulltitle"),
        "thumbnail_url": ("thumbnail_url", "thumbnail"),
        "uploader": ("uploader", "author", "channel", "creator"),
        "uploader_id": ("uploader_id", "channel_id", "creator_id"),
        "media_id": ("media_id", "video_id", "id"),
        "webpage_url": ("webpage_url", "original_url", "sourceUrl"),
        "site": ("site", "extractor_key", "extractor"),
        "playlist_id": ("playlist_id",),
        "playlist_index": ("playlist_index",),
    }
    for destination, keys in aliases.items():
        value = _first_present(values, *keys)
        if value is not None:
            if destination == "site":
                result[destination] = normalize_site_name(value)
            elif destination == "playlist_index":
                try:
                    result[destination] = int(value)
                except (TypeError, ValueError):
                    continue
            else:
                result[destination] = _text(value)

    duration = _first_present(values, "duration")
    if duration is not None:
        result["duration"] = duration

    explicit_playlist = _first_present(values, "is_playlist")
    if explicit_playlist is not None:
        if isinstance(explicit_playlist, str):
            result["is_playlist"] = explicit_playlist.strip().lower() in {
                "1",
                "true",
                "yes",
                "playlist",
            }
        else:
            result["is_playlist"] = bool(explicit_playlist)
    else:
        media_type = _text(_first_present(values, "media_type", "_type")).lower()
        if media_type:
            result["is_playlist"] = media_type in {
                "playlist",
                "collection",
                "channel",
                "multi_video",
            }
        elif result.get("playlist_id") or _first_present(
            values, "playlist_count", "n_entries"
        ):
            result["is_playlist"] = True

    if not result.get("webpage_url") and source_url.strip():
        result["webpage_url"] = source_url.strip()
    if not result.get("site") and metadata_value_present(site):
        result["site"] = normalize_site_name(site)
    # Analysis info may contain a provisional selection for different settings.
    # Persist actual selection only from download lifecycle events (or our own
    # already projected summary passed through the queue's canonical merge).
    selected = selected_format_metadata(values) if (
        isinstance(values.get("selected_formats"), Mapping)
        or values.get("event") in ("before_dl", "before", "after_move", "after")
    ) else {}
    if selected:
        result["selected_formats"] = selected
    return {
        key: value
        for key, value in result.items()
        if key in CANONICAL_METADATA_FIELDS and metadata_value_present(value)
    }


def merge_nonempty_metadata(
    current: Mapping[str, Any] | None,
    incoming: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Apply newer non-empty values without allowing empty-value regressions."""

    merged = dict(current or {})
    for key, value in (incoming or {}).items():
        if key in CANONICAL_METADATA_FIELDS and metadata_value_present(value):
            if key == "selected_formats":
                previous = selected_format_metadata({"selected_formats": merged.get(key)})
                latest = selected_format_metadata({"selected_formats": value})
                if latest:
                    if (previous.get("format_id") and latest.get("format_id")
                            and previous["format_id"] != latest["format_id"]):
                        previous = {}
                    combined = {**previous, **latest}
                    if previous.get("components") and latest.get("components"):
                        # AFTER may omit fields reported in BEFORE. Merge the
                        # selected streams by exact format_id, never by row.
                        components = [dict(item) for item in previous["components"]]
                        positions = {item["format_id"]: index for index, item in enumerate(components)
                                     if item.get("format_id")}
                        for item in latest["components"]:
                            index = positions.get(item.get("format_id"))
                            if index is None:
                                components.append(item)
                            else:
                                components[index] = {**components[index], **item}
                        combined["components"] = components[:16]
                    merged[key] = combined
            else:
                merged[key] = value
    return merged


__all__ = [
    "CANONICAL_METADATA_FIELDS",
    "canonical_media_metadata",
    "merge_nonempty_metadata",
    "metadata_value_present",
    "normalize_site_name",
]
