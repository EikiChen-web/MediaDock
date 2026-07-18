"""Redact secrets and signed media URLs before they reach UI or disk logs."""

from __future__ import annotations

import re
from urllib.parse import urlsplit


_HEADER_RE = re.compile(
    r"(?im)\b(authorization|cookie|set-cookie|x-goog-authuser)\s*[:=]\s*([^\r\n]+)"
)
_GOOGLEVIDEO_RE = re.compile(
    r"https?://[^\s\"'<>]*googlevideo\.com[^\s\"'<>]*", re.IGNORECASE
)
_SECRET_QUERY_RE = re.compile(
    r"(?i)([?&](?:sig|signature|lsig|token|auth|key|x-goog-signature)=)[^&\s]+"
)
_COOKIE_ARG_RE = re.compile(r"(?i)(--cookies(?:-from-browser)?\s+)([^\s]+)")


def _redact_googlevideo(match: re.Match[str]) -> str:
    raw = match.group(0)
    try:
        parsed = urlsplit(raw)
        return f"{parsed.scheme}://{parsed.netloc}/[已脱敏媒体地址]"
    except ValueError:
        return "[已脱敏 googlevideo 地址]"


def sanitize_log(text: str) -> str:
    """Return UI-safe text without changing ordinary yt-dlp diagnostics."""

    if not text:
        return ""
    cleaned = _HEADER_RE.sub(lambda m: f"{m.group(1)}: [已脱敏]", str(text))
    cleaned = _GOOGLEVIDEO_RE.sub(_redact_googlevideo, cleaned)
    cleaned = _SECRET_QUERY_RE.sub(lambda m: f"{m.group(1)}[已脱敏]", cleaned)
    # Browser names are useful for diagnosis; a cookies.txt location is not.
    cleaned = _COOKIE_ARG_RE.sub(lambda m: f"{m.group(1)}[路径已隐藏]", cleaned)
    return cleaned


__all__ = ["sanitize_log"]
