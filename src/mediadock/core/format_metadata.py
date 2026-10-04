"""Small, URL-free format projections for task history and local probes."""

from __future__ import annotations

from collections.abc import Mapping
import math
import re
from typing import Any


FORMAT_FIELDS = (
    "format_id", "ext", "resolution", "width", "height", "fps", "vcodec",
    "acodec", "protocol", "filesize", "filesize_approx", "tbr", "duration",
    "dynamic_range", "color_space", "color_transfer", "color_primaries",
)
_NUMERIC = {"width", "height", "fps", "filesize", "filesize_approx", "tbr", "duration"}
_LABELS = {
    "format_id": "格式 ID", "ext": "容器", "resolution": "分辨率",
    "width": "宽", "height": "高", "fps": "FPS", "vcodec": "视频编码",
    "acodec": "音频编码", "protocol": "协议", "filesize": "大小（字节）",
    "filesize_approx": "预计大小（字节）", "tbr": "码率（kbps）", "duration": "时长（秒）",
    "dynamic_range": "动态范围", "color_space": "色彩空间",
    "color_transfer": "传递函数", "color_primaries": "色彩原色",
}


def number(value: Any) -> float | None:
    """Handle ffprobe rational strings, including unknown and zero denominators."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        if isinstance(value, str) and "/" in value:
            numerator, denominator = value.split("/", 1)
            result = float(numerator) / float(denominator)
        else:
            result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None


def _token(value: Any) -> str:
    # Format descriptors are tokens, never URLs, paths, arbitrary objects or headers.
    if not isinstance(value, str) or value.lower() in {"n/a", "na", "null", "unknown"}:
        return ""
    return value if re.fullmatch(r"[\w .+(),@-]{1,120}", value, re.ASCII) else ""


def _format(source: Mapping) -> dict:
    result = {}
    for key in FORMAT_FIELDS:
        value = number(source.get(key)) if key in _NUMERIC else _token(source.get(key))
        if value is not None and value != "":
            result[key] = value
    return result


def selected_format_metadata(source: Mapping[str, Any]) -> dict:
    """Accept persisted summaries or InfoEvent.raw; never traverse a format catalog."""
    saved = source.get("selected_formats")
    values = saved if isinstance(saved, Mapping) else source
    if not isinstance(saved, Mapping) and isinstance(source.get("raw"), Mapping):
        values = source["raw"]
    result = _format(values)
    components = values.get("components") if isinstance(saved, Mapping) else (
        values.get("requested_formats") or values.get("requested_downloads")
    )
    if isinstance(components, list):
        safe = [_format(item) for item in components[:16] if isinstance(item, Mapping)]
        if any(safe):
            result["components"] = [item for item in safe if item]
    # Flat discovery may contain dimensions, but is not a download format selection.
    return result if result.get("format_id") or result.get("components") else {}


def selected_rows(summary: Mapping) -> list[dict[str, str]]:
    rows = [{"label": _LABELS[key], "value": str(summary[key])}
            for key in FORMAT_FIELDS if key in summary]
    for index, component in enumerate(summary.get("components", []), 1):
        rows.extend({"label": f"分流 {index} · {_LABELS[key]}", "value": str(component[key])}
                    for key in FORMAT_FIELDS if key in component)
    return rows


FFPROBE_ENTRIES = (
    "format=format_name,size,duration:"
    "stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,"
    "sample_rate,channels,pix_fmt,color_space,color_transfer,color_primaries:"
    "stream_disposition=attached_pic"
)


def measured_rows(payload: Mapping) -> list[dict[str, str]]:
    """Render only explicit evidence, ignoring cover images and private tags."""
    rows: list[dict[str, str]] = []

    def add(label, value):
        if value is not None and value != "":
            rows.append({"label": label, "value": str(value)})

    container = payload.get("format")
    if isinstance(container, Mapping):
        add("实际容器", _token(container.get("format_name")))
        add("文件大小（字节）", number(container.get("size")))
        add("时长（秒）", number(container.get("duration")))
    streams = payload.get("streams", [])
    if not isinstance(streams, list):
        streams = []
    video_count = audio_count = 0
    for stream in streams[:64]:
        if not isinstance(stream, Mapping):
            continue
        disposition = stream.get("disposition")
        if isinstance(disposition, Mapping) and str(disposition.get("attached_pic")) == "1":
            continue
        kind = stream.get("codec_type")
        if kind == "video":
            video_count += 1
            prefix = f"视频 {video_count} · "
            add(prefix + "编码", _token(stream.get("codec_name")))
            for key, label in (("width", "宽"), ("height", "高")):
                add(prefix + label, number(stream.get(key)))
            add(prefix + "FPS", number(stream.get("avg_frame_rate")) or number(stream.get("r_frame_rate")))
            add(prefix + "像素格式", _token(stream.get("pix_fmt")))
            for key in ("color_space", "color_transfer", "color_primaries"):
                add(prefix + _LABELS[key], _token(stream.get(key)))
            transfer = stream.get("color_transfer")
            add(prefix + "HDR", {"smpte2084": "PQ", "arib-std-b67": "HLG"}.get(_token(transfer), "未知"))
        elif kind == "audio":
            audio_count += 1
            prefix = f"音频 {audio_count} · "
            add(prefix + "编码", _token(stream.get("codec_name")))
            add(prefix + "采样率", number(stream.get("sample_rate")))
            add(prefix + "声道", number(stream.get("channels")))
    if audio_count and not video_count:
        add("媒体类型", "仅音频")
    return rows


__all__ = ["FFPROBE_ENTRIES", "FORMAT_FIELDS", "measured_rows", "number",
           "selected_format_metadata", "selected_rows"]
