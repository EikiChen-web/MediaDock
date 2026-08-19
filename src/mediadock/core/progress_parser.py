"""Parsers for MediaDock's machine-readable yt-dlp output.

yt-dlp output intended for people changes over time and between locales.  The
download command therefore emits records with an explicit prefix.  This module
accepts JSON records (the preferred representation) and a conservative
``key=value`` fallback so a malformed optional field never takes the whole
download down.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
import re
from typing import Any, Mapping
from urllib.parse import urlsplit

from .media_metadata import canonical_media_metadata


PROGRESS_PREFIX = "MEDIADOCK_PROGRESS:"
INFO_PREFIX = "MEDIADOCK_INFO:"
BEFORE_PREFIX = "MEDIADOCK_BEFORE:"
AFTER_PREFIX = "MEDIADOCK_AFTER:"

# This form asks yt-dlp to JSON-encode its complete progress mapping.  Keeping
# the prefix outside the JSON makes records easy to identify in mixed logs.
PROGRESS_TEMPLATE = f"download:{PROGRESS_PREFIX}%(progress)j"

_NA_VALUES = {"", "na", "n/a", "none", "null", "unknown", "--", "-"}
_NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_SIGNED_MEDIA_URL_RE = re.compile(
    r"https?://[^\s\"'<>]*googlevideo\.com/[^\s\"'<>]*",
    re.IGNORECASE,
)
_AUTH_RE = re.compile(
    r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?[^\s,;]+"
)
_COOKIE_RE = re.compile(
    r"(?i)((?:set-)?cookie\s*[:=]\s*)[^\r\n]+"
)
_SENSITIVE_QUERY_RE = re.compile(
    r"(?i)([?&](?:sig|signature|lsig|token|expire|ei|ip|ipbits|source|requiressl|"
    r"xpc|spc|sparams|key|auth|authorization)=)[^&\s]+"
)
_ENV_SECRET_RE = re.compile(
    r"(?i)\b(([A-Z0-9_]*(?:API[_-]?KEY|ACCESS[_-]?KEY|TOKEN|SECRET|PASSWORD|"
    r"PASSWD)[A-Z0-9_]*)\s*[:=]\s*)[^\s,;]+"
)
_URL_CREDENTIAL_RE = re.compile(
    r"(?i)(https?://)[^:/@\s]+:[^@\s]+@"
)
_COOKIE_OPTION_RE = re.compile(
    r"(?i)(--cookies(?:-from-browser)?(?:=|\s+))(?:\"[^\"]*\"|'[^']*'|\S+)"
)


@dataclass(slots=True)
class ProgressSnapshot:
    """A tolerant, UI-ready progress record."""

    status: str = "downloading"
    percent: float | None = None
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    total_bytes_estimate: int | None = None
    speed: float | None = None
    eta: int | None = None
    filename: str = ""
    tmpfilename: str = ""
    fragment_index: int | None = None
    fragment_count: int | None = None
    playlist_index: int | None = None
    playlist_count: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def effective_total_bytes(self) -> int | None:
        return self.total_bytes or self.total_bytes_estimate

    @property
    def indeterminate(self) -> bool:
        return self.percent is None

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["effective_total_bytes"] = self.effective_total_bytes
        value["indeterminate"] = self.indeterminate
        return value


@dataclass(slots=True)
class InfoEvent:
    """Metadata printed before a download or after the final move."""

    event: str = "info"
    video_id: str = ""
    media_id: str = ""
    title: str = ""
    thumbnail_url: str = ""
    uploader: str = ""
    uploader_id: str = ""
    duration: float | None = None
    webpage_url: str = ""
    site: str = ""
    playlist_id: str = ""
    is_playlist: bool = False
    filepath: str = ""
    resolution: str = ""
    vcodec: str = ""
    acodec: str = ""
    ext: str = ""
    playlist_index: int | None = None
    playlist_count: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


MachineEvent = ProgressSnapshot | InfoEvent


class ProgressParser:
    """Parse records emitted by ``--progress-template`` and ``--print``."""

    def parse_line(self, line: str | bytes) -> MachineEvent | None:
        text = _decode(line).strip()
        if not text:
            return None

        prefix, event = self._find_prefix(text)
        if prefix is None:
            return None

        payload = text[text.index(prefix) + len(prefix) :].strip()
        data = _parse_payload(payload)
        if data is None:
            return None

        if prefix == PROGRESS_PREFIX:
            return self._progress_from_mapping(data)

        data.setdefault("event", event)
        return self._info_from_mapping(data)

    def parse_progress(self, line: str | bytes) -> ProgressSnapshot | None:
        parsed = self.parse_line(line)
        return parsed if isinstance(parsed, ProgressSnapshot) else None

    def parse_info(self, line: str | bytes) -> InfoEvent | None:
        parsed = self.parse_line(line)
        return parsed if isinstance(parsed, InfoEvent) else None

    # Short compatibility name used by stream consumers.
    parse = parse_line

    @staticmethod
    def _find_prefix(text: str) -> tuple[str | None, str]:
        positions: list[tuple[int, str, str]] = []
        for prefix, event in (
            (PROGRESS_PREFIX, "progress"),
            (INFO_PREFIX, "info"),
            (BEFORE_PREFIX, "before_dl"),
            (AFTER_PREFIX, "after_move"),
        ):
            position = text.find(prefix)
            if position >= 0:
                positions.append((position, prefix, event))
        if not positions:
            return None, ""
        _, prefix, event = min(positions, key=lambda item: item[0])
        return prefix, event

    @staticmethod
    def _progress_from_mapping(data: Mapping[str, Any]) -> ProgressSnapshot:
        # ``%(progress)j`` yields direct keys.  Hand-authored templates often
        # use display-name keys, so both spellings are accepted.
        downloaded = _protocol_first(data, "downloaded_bytes", "downloaded", "bytes")
        total = _protocol_first(data, "total_bytes", "total")
        estimate = _protocol_first(data, "total_bytes_estimate", "estimated_total")
        percent = _as_percent(
            _protocol_first(data, "percent", "_percent_str", "percent_str")
        )
        downloaded_int = _as_int(downloaded)
        total_int = _as_int(total)
        estimate_int = _as_int(estimate)
        effective_total = total_int or estimate_int
        if percent is None and downloaded_int is not None and effective_total:
            percent = max(0.0, min(100.0, downloaded_int * 100.0 / effective_total))

        status = str(_protocol_first(data, "status") or "downloading").strip().lower()
        # Once yt-dlp reports its download as finished it may still be remuxing
        # or merging.  Represent that explicitly in the task state machine.
        status = {
            "finished": "merging",
            "postprocessing": "merging",
            "error": "failed",
        }.get(status, status)

        return ProgressSnapshot(
            status=status,
            percent=percent,
            downloaded_bytes=downloaded_int,
            total_bytes=total_int,
            total_bytes_estimate=estimate_int,
            speed=_as_float(_protocol_first(data, "speed", "_speed_str", "speed_str")),
            eta=_as_duration(_protocol_first(data, "eta", "_eta_str", "eta_str")),
            filename=str(_protocol_first(data, "filename", "filepath", "_filename") or ""),
            tmpfilename=str(_protocol_first(data, "tmpfilename", "_tmpfilename") or ""),
            fragment_index=_as_int(
                _protocol_first(data, "fragment_index", "fragment", "frag_index")
            ),
            fragment_count=_as_int(
                _protocol_first(data, "fragment_count", "fragments", "frag_count")
            ),
            playlist_index=_as_int(
                _protocol_first(data, "playlist_index", "playlist_autonumber")
            ),
            playlist_count=_as_int(
                _protocol_first(data, "playlist_count", "n_entries", "playlist_n_entries")
            ),
            raw=dict(data),
        )

    @staticmethod
    def _info_from_mapping(data: Mapping[str, Any]) -> InfoEvent:
        metadata = canonical_media_metadata(data)
        media_id = str(metadata.get("media_id") or "")
        duration = _as_float(metadata.get("duration"))
        return InfoEvent(
            event=str(_protocol_first(data, "event", "phase", "status") or "info"),
            video_id=media_id,
            media_id=media_id,
            title=str(metadata.get("title") or ""),
            thumbnail_url=str(metadata.get("thumbnail_url") or ""),
            uploader=str(metadata.get("uploader") or ""),
            uploader_id=str(metadata.get("uploader_id") or ""),
            duration=duration,
            webpage_url=str(metadata.get("webpage_url") or ""),
            site=str(metadata.get("site") or ""),
            playlist_id=str(metadata.get("playlist_id") or ""),
            is_playlist=bool(metadata.get("is_playlist")),
            filepath=str(
                _protocol_first(
                    data,
                    "filepath",
                    "filename",
                    "requested_downloads.0.filepath",
                    "__finaldir",
                )
                or ""
            ),
            resolution=str(_protocol_first(data, "resolution", "format_note") or ""),
            vcodec=str(_protocol_first(data, "vcodec") or ""),
            acodec=str(_protocol_first(data, "acodec") or ""),
            ext=str(_protocol_first(data, "ext") or ""),
            playlist_index=_as_int(_protocol_first(data, "playlist_index")),
            playlist_count=_as_int(_protocol_first(data, "playlist_count", "n_entries")),
            raw=dict(data),
        )


def parse_progress_line(line: str | bytes) -> ProgressSnapshot | None:
    """Convenience API used by tests and lightweight callers."""

    return ProgressParser().parse_progress(line)


def parse_info_line(line: str | bytes) -> InfoEvent | None:
    return ProgressParser().parse_info(line)


def sanitize_log_line(line: str | bytes) -> str:
    """Remove credentials and signed media URLs before a line reaches logs."""

    text = _decode(line)

    def redact_media_url(match: re.Match[str]) -> str:
        url = match.group(0)
        try:
            parsed = urlsplit(url)
            host = parsed.hostname or "googlevideo.com"
        except ValueError:
            host = "googlevideo.com"
        return f"https://{host}/[REDACTED_MEDIA_URL]"

    text = _SIGNED_MEDIA_URL_RE.sub(redact_media_url, text)
    text = _AUTH_RE.sub(r"\1[REDACTED]", text)
    text = _COOKIE_RE.sub(r"\1[REDACTED]", text)
    text = _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", text)
    text = _ENV_SECRET_RE.sub(r"\1[REDACTED]", text)
    text = _URL_CREDENTIAL_RE.sub(r"\1[REDACTED]@", text)
    text = _COOKIE_OPTION_RE.sub(r"\1[REDACTED]", text)
    return text


# A clearer alias for modules that treat redaction as a logging concern.
redact_sensitive_output = sanitize_log_line


def _decode(value: str | bytes) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _parse_payload(payload: str) -> dict[str, Any] | None:
    if not payload:
        return {}
    try:
        decoded = json.loads(payload)
    except (TypeError, ValueError, json.JSONDecodeError):
        decoded = None

    # yt-dlp versions used by older MediaDock commands can render an
    # unavailable ``%(field)j`` value as the bare token ``NA``.  That is not
    # JSON, but it is safe to recover when the token is exactly a JSON value
    # (never text inside a quoted string or an arbitrary fallback record).
    if decoded is None:
        normalized = _normalize_bare_na(payload)
        if normalized != payload:
            try:
                decoded = json.loads(normalized)
            except (TypeError, ValueError, json.JSONDecodeError):
                decoded = None

    if isinstance(decoded, Mapping):
        # Some templates wrap the progress dictionary in a named field.
        nested = decoded.get("progress")
        if isinstance(nested, Mapping):
            merged = dict(nested)
            merged.update({k: v for k, v in decoded.items() if k != "progress"})
            return merged
        return dict(decoded)
    if isinstance(decoded, str):
        payload = decoded

    # Tolerate pipe/tab/semicolon-delimited key=value records.  Values may
    # contain spaces and Windows drive-letter colons.
    result: dict[str, Any] = {}
    for token in re.split(r"[|\t;]", payload):
        token = token.strip()
        if not token:
            continue
        if "=" in token:
            key, value = token.split("=", 1)
        elif ":" in token and re.match(r"^[A-Za-z_][\w. -]*:", token):
            key, value = token.split(":", 1)
        else:
            continue
        result[key.strip()] = value.strip()
    return result or None


def _normalize_bare_na(payload: str) -> str:
    """Turn only JSON-value ``NA`` sentinels into ``null``.

    This lexical pass intentionally does not use a global replacement: a
    title/path containing ``NA`` must remain byte-for-byte unchanged, and
    pipe/tab/semicolon key-value records should continue through their legacy
    parser untouched.
    """

    output: list[str] = []
    in_string = False
    escaped = False
    length = len(payload)
    index = 0
    while index < length:
        character = payload[index]
        if in_string:
            output.append(character)
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            index += 1
            continue

        if character == '"':
            in_string = True
            output.append(character)
            index += 1
            continue

        if payload.startswith("NA", index):
            before = index - 1
            while before >= 0 and payload[before].isspace():
                before -= 1
            after = index + 2
            while after < length and payload[after].isspace():
                after += 1
            previous = payload[before] if before >= 0 else ""
            following = payload[after] if after < length else ""
            if previous in ":,[" and following in ",}]":
                output.append("null")
                index += 2
                continue

        output.append(character)
        index += 1
    return "".join(output)


def _first(data: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
        if "." in key:
            current: Any = data
            for segment in key.split("."):
                if isinstance(current, Mapping):
                    current = current.get(segment)
                elif isinstance(current, list) and segment.isdigit():
                    index = int(segment)
                    current = current[index] if index < len(current) else None
                else:
                    current = None
                if current is None:
                    break
            if current is not None:
                return current
    return None


def _protocol_first(data: Mapping[str, Any], *keys: str) -> Any:
    """Read a machine field, treating legacy quoted ``NA`` as unavailable."""

    value = _first(data, *keys)
    if isinstance(value, str) and value.strip().upper() == "NA":
        return None
    return value


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
        return result if math.isfinite(result) else None
    text = str(value).strip().replace(",", "")
    if text.lower() in _NA_VALUES:
        return None
    match = _NUMBER_RE.search(text)
    if not match:
        return None
    result = float(match.group(0))
    # Human-readable speed values occasionally appear in fixture logs.
    lower = text.lower()
    multiplier = 1.0
    if "kib" in lower or "kb" in lower:
        multiplier = 1024.0
    elif "mib" in lower or "mb" in lower:
        multiplier = 1024.0**2
    elif "gib" in lower or "gb" in lower:
        multiplier = 1024.0**3
    return result * multiplier


def _as_int(value: Any) -> int | None:
    parsed = _as_float(value)
    return int(parsed) if parsed is not None else None


def _as_percent(value: Any) -> float | None:
    parsed = _as_float(value)
    if parsed is None:
        return None
    return max(0.0, min(100.0, parsed))


def _as_duration(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in _NA_VALUES:
        return None
    if ":" not in text:
        return _as_int(value)
    try:
        pieces = [int(float(part)) for part in text.split(":")]
    except ValueError:
        return None
    seconds = 0
    for piece in pieces:
        seconds = seconds * 60 + piece
    return seconds


__all__ = [
    "AFTER_PREFIX",
    "BEFORE_PREFIX",
    "INFO_PREFIX",
    "PROGRESS_PREFIX",
    "PROGRESS_TEMPLATE",
    "InfoEvent",
    "MachineEvent",
    "ProgressParser",
    "ProgressSnapshot",
    "parse_info_line",
    "parse_progress_line",
    "redact_sensitive_output",
    "sanitize_log_line",
]
