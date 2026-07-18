from mediadock.core.log_sanitizer import sanitize_log


def test_sanitizer_redacts_headers_and_signed_media_urls() -> None:
    raw = (
        "Authorization: Bearer secret-token\n"
        "Cookie: SID=secret\n"
        "GET https://r1.googlevideo.com/videoplayback?sig=secret&expire=1"
    )
    safe = sanitize_log(raw)
    assert "secret-token" not in safe
    assert "SID=secret" not in safe
    assert "sig=secret" not in safe
    assert "已脱敏媒体地址" in safe


def test_sanitizer_keeps_normal_diagnostics() -> None:
    assert sanitize_log("ERROR: ffmpeg not found") == "ERROR: ffmpeg not found"
