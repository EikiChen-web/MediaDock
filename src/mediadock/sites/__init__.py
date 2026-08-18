"""Site adapter registry.

Recognition is deliberately local and side-effect free.  In particular,
``b23.tv`` links are only classified here; yt-dlp remains responsible for
following and resolving the short URL.
"""

from __future__ import annotations

from mediadock.models.enums import SiteType

from .base import InvalidUrlError, SiteAdapter, SitePolicy, parse_http_url
from .bilibili import BilibiliAdapter
from .generic import GenericAdapter
from .tiktok import TIKTOK_COMMAND_OPTIONS, TikTokAdapter
from .youtube import YouTubeAdapter, YouTubeUrlInfo, inspect_youtube_url


YOUTUBE_ADAPTER = YouTubeAdapter()
BILIBILI_ADAPTER = BilibiliAdapter()
GENERIC_ADAPTER = GenericAdapter()
TIKTOK_ADAPTER = TikTokAdapter()

# Specific adapters must precede the generic HTTP(S) fallback.
SITE_ADAPTERS: tuple[SiteAdapter, ...] = (
    YOUTUBE_ADAPTER,
    BILIBILI_ADAPTER,
    TIKTOK_ADAPTER,
    GENERIC_ADAPTER,
)


def get_site_adapter(url: str) -> SiteAdapter:
    parse_http_url(url)  # Raise a useful error instead of silently classifying.
    for adapter in SITE_ADAPTERS:
        if adapter.matches(url):
            return adapter
    # ``GenericAdapter`` currently handles every valid HTTP(S) URL.  Keeping an
    # explicit error protects the contract if that policy changes later.
    raise InvalidUrlError("没有可用于此 URL 的站点适配器")


def detect_site(url: str) -> SiteType:
    return get_site_adapter(url).site_type


def adapter_for_site(site: SiteType | str) -> SiteAdapter:
    site_type = SiteType(site)
    return {
        SiteType.YOUTUBE: YOUTUBE_ADAPTER,
        SiteType.BILIBILI: BILIBILI_ADAPTER,
        SiteType.TIKTOK: TIKTOK_ADAPTER,
        SiteType.GENERIC: GENERIC_ADAPTER,
    }[site_type]


# Compatibility aliases used by controller code and tests.
detect_site_type = detect_site
adapter_for_url = get_site_adapter


__all__ = [
    "BILIBILI_ADAPTER",
    "GENERIC_ADAPTER",
    "SITE_ADAPTERS",
    "TIKTOK_ADAPTER",
    "TIKTOK_COMMAND_OPTIONS",
    "YOUTUBE_ADAPTER",
    "BilibiliAdapter",
    "GenericAdapter",
    "InvalidUrlError",
    "SiteAdapter",
    "SitePolicy",
    "TikTokAdapter",
    "YouTubeAdapter",
    "YouTubeUrlInfo",
    "adapter_for_site",
    "adapter_for_url",
    "detect_site",
    "detect_site_type",
    "get_site_adapter",
    "inspect_youtube_url",
]
