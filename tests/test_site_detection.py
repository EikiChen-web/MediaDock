from __future__ import annotations

import pytest

from mediadock.models.enums import CookieMode, ProxyMode, SiteType
from mediadock.models.settings import AppSettings
from mediadock.sites import (
    BilibiliAdapter,
    GenericAdapter,
    InvalidUrlError,
    TikTokAdapter,
    YouTubeAdapter,
    detect_site,
    get_site_adapter,
    inspect_youtube_url,
)
from mediadock.sites.base import hostname_from_url, is_safe_http_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://youtube.com/watch?v=dQw4w9WgXcQ", SiteType.YOUTUBE),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", SiteType.YOUTUBE),
        ("https://youtu.be/dQw4w9WgXcQ", SiteType.YOUTUBE),
        ("https://music.youtube.com/watch?v=dQw4w9WgXcQ", SiteType.YOUTUBE),
        ("https://www.bilibili.com/video/BV1xx411c7mD", SiteType.BILIBILI),
        ("https://m.bilibili.com/video/BV1xx411c7mD", SiteType.BILIBILI),
        ("https://b23.tv/AbCd123", SiteType.BILIBILI),
        ("https://www.tiktok.com/@creator/video/1234567890", SiteType.TIKTOK),
        ("https://example.org/video/1", SiteType.GENERIC),
    ],
)
def test_site_detection(url: str, expected: SiteType) -> None:
    assert detect_site(url) is expected


def test_detection_uses_hostname_not_untrusted_substring() -> None:
    assert detect_site("https://youtube.com.attacker.example/watch?v=x") is SiteType.GENERIC
    assert detect_site("https://bilibili.com.attacker.example/video/x") is SiteType.GENERIC
    assert detect_site("https://tiktok.com.attacker.example/video/x") is SiteType.GENERIC
    assert detect_site("https://attacker.example/?next=youtu.be/x") is SiteType.GENERIC


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///C:/cookies.txt",
        "https://user:password@example.com/video",
        "https://example.com/video\r\n--proxy http://evil",
        "https://example.com/video with spaces",
        "not a URL",
    ],
)
def test_unsafe_or_non_http_urls_are_rejected(url: str) -> None:
    assert not is_safe_http_url(url)
    with pytest.raises(InvalidUrlError):
        detect_site(url)


def test_hostname_is_normalised_without_network_access() -> None:
    assert hostname_from_url("HTTPS://WWW.YouTube.COM.:443/watch?v=x") == "www.youtube.com"


def test_registry_returns_specific_adapter_types() -> None:
    assert isinstance(get_site_adapter("https://youtu.be/x"), YouTubeAdapter)
    assert isinstance(get_site_adapter("https://b23.tv/x"), BilibiliAdapter)
    assert isinstance(get_site_adapter("https://www.tiktok.com/@creator/video/1"), TikTokAdapter)
    assert isinstance(get_site_adapter("https://example.com/x"), GenericAdapter)


def test_youtube_default_policy_requires_proxy_and_firefox_cookie() -> None:
    settings = AppSettings()
    policy = YouTubeAdapter().policy(settings, "www.youtube.com")
    assert policy.proxy_mode is ProxyMode.PROXY
    assert policy.proxy_required is True
    assert policy.proxy_url == "http://127.0.0.1:7897"
    assert policy.cookie_mode is CookieMode.FIREFOX


def test_bilibili_default_policy_inherits_global_cookie() -> None:
    policy = BilibiliAdapter().policy(AppSettings(), "www.bilibili.com")
    assert policy.proxy_mode is ProxyMode.DIRECT
    assert policy.proxy_url == ""
    assert policy.cookie_mode is CookieMode.FIREFOX


def test_tiktok_keeps_generic_route_and_cookie_policy() -> None:
    settings = AppSettings()
    settings.network.domain_routes["www.tiktok.com"] = ProxyMode.DIRECT.value

    policy = TikTokAdapter().policy(settings, "www.tiktok.com")

    assert policy.proxy_mode is ProxyMode.DIRECT
    assert policy.cookie_mode is CookieMode.NONE
    assert policy.proxy_required is False


def test_generic_domain_route_is_remembered() -> None:
    settings = AppSettings()
    settings.network.domain_routes["media.example"] = ProxyMode.PROXY.value
    policy = GenericAdapter().policy(settings, "media.example")
    assert policy.proxy_mode is ProxyMode.PROXY


@pytest.mark.parametrize(
    ("url", "video_id", "playlist_id", "is_pure_playlist", "is_mix", "default_scope"),
    [
        ("https://youtu.be/QJHqqXpmH_I", "QJHqqXpmH_I", "", False, False, "current_video"),
        (
            "https://youtu.be/QJHqqXpmH_I?list=PL123",
            "QJHqqXpmH_I",
            "PL123",
            False,
            False,
            "current_video",
        ),
        (
            "https://www.youtube.com/watch?v=QJHqqXpmH_I",
            "QJHqqXpmH_I",
            "",
            False,
            False,
            "current_video",
        ),
        (
            "https://music.youtube.com/watch?v=QJHqqXpmH_I&list=PL456",
            "QJHqqXpmH_I",
            "PL456",
            False,
            False,
            "current_video",
        ),
        (
            "https://youtu.be/QJHqqXpmH_I?list=RDQJHqqXpmH_I",
            "QJHqqXpmH_I",
            "RDQJHqqXpmH_I",
            False,
            True,
            "current_video",
        ),
        (
            "https://www.youtube.com/playlist?list=PL789",
            "",
            "PL789",
            True,
            False,
            "playlist",
        ),
    ],
)
def test_youtube_url_download_context(
    url: str,
    video_id: str,
    playlist_id: str,
    is_pure_playlist: bool,
    is_mix: bool,
    default_scope: str,
) -> None:
    info = inspect_youtube_url(url)

    assert info.video_id == video_id
    assert info.playlist_id == playlist_id
    assert info.has_video is bool(video_id)
    assert info.has_playlist is bool(playlist_id)
    assert info.is_pure_playlist is is_pure_playlist
    assert info.is_mix is is_mix
    assert info.default_scope.value == default_scope
