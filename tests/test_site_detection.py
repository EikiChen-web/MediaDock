from __future__ import annotations

import pytest

from mediadock.models.enums import CookieMode, ProxyMode, SiteType
from mediadock.models.settings import AppSettings
from mediadock.sites import (
    BilibiliAdapter,
    GenericAdapter,
    InvalidUrlError,
    YouTubeAdapter,
    detect_site,
    get_site_adapter,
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
        ("https://example.org/video/1", SiteType.GENERIC),
    ],
)
def test_site_detection(url: str, expected: SiteType) -> None:
    assert detect_site(url) is expected


def test_detection_uses_hostname_not_untrusted_substring() -> None:
    assert detect_site("https://youtube.com.attacker.example/watch?v=x") is SiteType.GENERIC
    assert detect_site("https://bilibili.com.attacker.example/video/x") is SiteType.GENERIC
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
    assert isinstance(get_site_adapter("https://example.com/x"), GenericAdapter)


def test_youtube_default_policy_requires_proxy_and_firefox_cookie() -> None:
    settings = AppSettings()
    policy = YouTubeAdapter().policy(settings, "www.youtube.com")
    assert policy.proxy_mode is ProxyMode.PROXY
    assert policy.proxy_required is True
    assert policy.proxy_url == "http://127.0.0.1:7897"
    assert policy.cookie_mode is CookieMode.FIREFOX


def test_bilibili_default_policy_is_direct_without_cookie() -> None:
    policy = BilibiliAdapter().policy(AppSettings(), "www.bilibili.com")
    assert policy.proxy_mode is ProxyMode.DIRECT
    assert policy.proxy_url == ""
    assert policy.cookie_mode is CookieMode.NONE


def test_generic_domain_route_is_remembered() -> None:
    settings = AppSettings()
    settings.network.domain_routes["media.example"] = ProxyMode.PROXY.value
    policy = GenericAdapter().policy(settings, "media.example")
    assert policy.proxy_mode is ProxyMode.PROXY
