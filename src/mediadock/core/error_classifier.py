"""Translate common yt-dlp/FFmpeg failures into concise Chinese messages."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
from typing import Iterable

from .progress_parser import sanitize_log_line


class ErrorCode(str, Enum):
    RATE_LIMITED = "rate_limited"
    LOGIN_VERIFICATION = "login_verification"
    COOKIE_DPAPI = "cookie_dpapi"
    COOKIE_DATABASE_LOCKED = "cookie_database_locked"
    GOOGLEVIDEO_TIMEOUT = "googlevideo_timeout"
    PROXY_CONNECTION_REFUSED = "proxy_connection_refused"
    FFMPEG_MISSING = "ffmpeg_missing"
    NO_FORMATS = "no_formats"
    VIDEO_UNAVAILABLE = "video_unavailable"
    PREMIERE_NOT_STARTED = "premiere_not_started"
    UNSUPPORTED_URL = "unsupported_url"
    NETWORK_TIMEOUT = "network_timeout"
    ACCESS_DENIED = "access_denied"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ClassifiedError:
    code: ErrorCode
    message: str
    raw_detail: str = ""
    retryable: bool = False

    @property
    def user_message(self) -> str:
        return self.message

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code.value,
            "message": self.message,
            "raw_detail": self.raw_detail,
            "retryable": self.retryable,
        }


@dataclass(frozen=True, slots=True)
class _Rule:
    code: ErrorCode
    message: str
    patterns: tuple[re.Pattern[str], ...]
    retryable: bool = False
    require_all: bool = False

    def matches(self, text: str) -> bool:
        matches = (pattern.search(text) is not None for pattern in self.patterns)
        return all(matches) if self.require_all else any(matches)


def _compile(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern, re.IGNORECASE | re.DOTALL) for pattern in patterns)


# Ordering matters: a googlevideo timeout is more useful than a generic timeout,
# and a localhost refusal is more useful than a generic network failure.
_RULES: tuple[_Rule, ...] = (
    _Rule(
        ErrorCode.COOKIE_DPAPI,
        "当前 Chrome Cookie 无法由 yt-dlp 解密，请改用 Firefox 或手动导入 cookies.txt。",
        _compile(r"failed\s+to\s+decrypt\s+with\s+dpapi", r"dpapi.+decrypt"),
    ),
    _Rule(
        ErrorCode.COOKIE_DATABASE_LOCKED,
        "Chrome 正在占用 Cookie 数据库，请完全退出 Chrome 后重试。",
        _compile(
            r"unable\s+to\s+copy\s+(?:the\s+)?chrome\s+cookie\s+database",
            r"could\s+not\s+copy.+cookie.+database",
        ),
        retryable=True,
    ),
    _Rule(
        ErrorCode.GOOGLEVIDEO_TIMEOUT,
        "YouTube 媒体线路超时，请检查代理节点到 Google 视频 CDN 的连接。",
        _compile(r"googlevideo\.com", r"read\s+timed?\s*out|readtimeout|timed\s*out"),
        retryable=True,
        require_all=True,
    ),
    _Rule(
        ErrorCode.PROXY_CONNECTION_REFUSED,
        "本地代理未启动或端口设置错误。",
        _compile(
            r"(?:connection|actively)\s+(?:was\s+)?refused.{0,160}(?:127\.0\.0\.1|localhost)",
            r"(?:127\.0\.0\.1|localhost).{0,160}(?:connection|actively)\s+(?:was\s+)?refused",
            r"failed\s+to\s+establish\s+a\s+new\s+connection.+(?:127\.0\.0\.1|localhost)",
        ),
        retryable=True,
    ),
    _Rule(
        ErrorCode.RATE_LIMITED,
        "当前出口 IP 被站点限流，请暂停一段时间或更换实际出口 IP。",
        _compile(
            r"http\s*(?:error\s*)?429\b",
            r"too\s+many\s+requests",
            r"status(?:\s+code)?\s*429\b",
        ),
        retryable=True,
    ),
    _Rule(
        ErrorCode.LOGIN_VERIFICATION,
        "站点要求验证登录状态，请检查 Cookie 和代理出口是否一致。",
        _compile(
            r"sign\s+in\s+to\s+confirm\s+(?:that\s+)?you(?:'|’)re\s+not\s+a\s+bot",
            r"confirm\s+you(?:'|’)re\s+not\s+a\s+bot",
        ),
    ),
    _Rule(
        ErrorCode.FFMPEG_MISSING,
        "未检测到 FFmpeg，无法合并视频和音频。",
        _compile(
            r"ffmpeg(?:\s+(?:or\s+)?ffprobe)?\s+(?:is\s+)?not\s+(?:found|installed)",
            r"postprocessing:\s*ffmpeg.+not\s+found",
            r"executable.+ffmpeg.+not\s+found",
        ),
    ),
    _Rule(
        ErrorCode.NO_FORMATS,
        "当前账号、地区、Cookie 或站点限制导致无法获取视频格式。",
        _compile(r"no\s+video\s+formats?\s+found", r"requested\s+format\s+is\s+not\s+available"),
    ),
    _Rule(
        ErrorCode.VIDEO_UNAVAILABLE,
        "视频已删除、设为私有或当前地区不可用。",
        _compile(
            r"video\s+unavailable",
            r"this\s+video\s+is\s+(?:private|not\s+available)",
            r"has\s+been\s+removed",
        ),
    ),
    _Rule(
        ErrorCode.PREMIERE_NOT_STARTED,
        "视频尚未开始播放。",
        _compile(
            r"premieres?\s+in\b",
            r"premiere.+has\s+not\s+started",
            r"this\s+live\s+event\s+will\s+begin",
        ),
        retryable=True,
    ),
    _Rule(
        ErrorCode.UNSUPPORTED_URL,
        "yt-dlp 当前无法识别此链接，请检查链接或更新 yt-dlp。",
        _compile(r"unsupported\s+url", r"no\s+suitable\s+extractor"),
    ),
    _Rule(
        ErrorCode.NETWORK_TIMEOUT,
        "连接站点超时，请检查网络、代理或稍后重试。",
        _compile(r"timed?\s*out", r"readtimeout", r"connection\s+timeout"),
        retryable=True,
    ),
    _Rule(
        ErrorCode.ACCESS_DENIED,
        "站点拒绝访问，请检查登录状态、Cookie、代理或地区限制。",
        _compile(r"http\s*(?:error\s*)?40[13]\b", r"forbidden", r"access\s+denied"),
    ),
)


class ErrorClassifier:
    """Classify complete stderr buffers or individual error messages."""

    def classify(
        self,
        detail: str | bytes | Iterable[str | bytes] | None,
        *,
        url: str | None = None,
    ) -> ClassifiedError:
        text = _coalesce(detail)
        if url:
            text = f"{text}\nTarget URL: {url}"
        sanitized = sanitize_log_line(text).strip()
        for rule in _RULES:
            if rule.matches(text):
                return ClassifiedError(
                    rule.code,
                    rule.message,
                    sanitized,
                    rule.retryable,
                )
        return ClassifiedError(
            ErrorCode.UNKNOWN,
            "下载失败，请展开错误详情查看 yt-dlp 输出。",
            sanitized,
            False,
        )


def classify_error(
    detail: str | bytes | Iterable[str | bytes] | None,
    *,
    url: str | None = None,
) -> ClassifiedError:
    return ErrorClassifier().classify(detail, url=url)


def _coalesce(detail: str | bytes | Iterable[str | bytes] | None) -> str:
    if detail is None:
        return ""
    if isinstance(detail, bytes):
        return detail.decode("utf-8", errors="replace")
    if isinstance(detail, str):
        return detail
    parts: list[str] = []
    for value in detail:
        if isinstance(value, bytes):
            parts.append(value.decode("utf-8", errors="replace"))
        else:
            parts.append(str(value))
    return "\n".join(parts)


__all__ = [
    "ClassifiedError",
    "ErrorClassifier",
    "ErrorCode",
    "classify_error",
]
