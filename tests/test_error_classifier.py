from __future__ import annotations

import pytest

from mediadock.core.error_classifier import ErrorClassifier, ErrorCode, classify_error


@pytest.mark.parametrize(
    ("detail", "code", "message_part"),
    [
        (
            "ERROR: HTTP Error 429: Too Many Requests",
            ErrorCode.RATE_LIMITED,
            "出口 IP 被站点限流",
        ),
        (
            "ERROR: Sign in to confirm you're not a bot",
            ErrorCode.LOGIN_VERIFICATION,
            "检查 Cookie 和代理出口",
        ),
        (
            "ERROR: Failed to decrypt with DPAPI",
            ErrorCode.COOKIE_DPAPI,
            "改用 Firefox",
        ),
        (
            "ERROR: Unable to copy Chrome cookie database",
            ErrorCode.COOKIE_DATABASE_LOCKED,
            "完全退出 Chrome",
        ),
        (
            "Read timed out while requesting https://r1.googlevideo.com/videoplayback?sig=secret",
            ErrorCode.GOOGLEVIDEO_TIMEOUT,
            "Google 视频 CDN",
        ),
        (
            "Connection refused by 127.0.0.1:7897",
            ErrorCode.PROXY_CONNECTION_REFUSED,
            "本地代理未启动",
        ),
        (
            "ERROR: ffmpeg not found. Please install or provide the path",
            ErrorCode.FFMPEG_MISSING,
            "无法合并视频和音频",
        ),
        (
            "ERROR: No video formats found!",
            ErrorCode.NO_FORMATS,
            "无法获取视频格式",
        ),
        (
            "ERROR: Video unavailable",
            ErrorCode.VIDEO_UNAVAILABLE,
            "视频已删除",
        ),
        (
            "This live event premieres in 2 hours",
            ErrorCode.PREMIERE_NOT_STARTED,
            "尚未开始",
        ),
    ],
)
def test_known_errors_have_chinese_explanations(
    detail: str, code: ErrorCode, message_part: str
) -> None:
    result = ErrorClassifier().classify(detail)

    assert result.code is code
    assert message_part in result.message


def test_googlevideo_timeout_has_priority_over_generic_timeout() -> None:
    result = classify_error(
        "HTTPSConnectionPool(host='rr.googlevideo.com'): Read timed out."
    )

    assert result.code is ErrorCode.GOOGLEVIDEO_TIMEOUT
    assert result.retryable is True


def test_raw_detail_is_redacted() -> None:
    result = classify_error(
        "Read timed out https://x.googlevideo.com/videoplayback?sig=very-secret-token"
    )

    assert "very-secret-token" not in result.raw_detail
    assert "REDACTED_MEDIA_URL" in result.raw_detail


def test_unknown_error_keeps_friendly_summary() -> None:
    result = classify_error("extractor produced an unfamiliar failure")

    assert result.code is ErrorCode.UNKNOWN
    assert "展开错误详情" in result.message
    assert "unfamiliar failure" in result.raw_detail
