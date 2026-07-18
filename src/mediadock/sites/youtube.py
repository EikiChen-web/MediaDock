"""YouTube and YouTube Music adapter."""

from __future__ import annotations

from mediadock.models.enums import ProxyMode, SiteType
from mediadock.models.settings import AppSettings

from .base import SiteAdapter, SitePolicy


class YouTubeAdapter(SiteAdapter):
    site_type = SiteType.YOUTUBE
    display_name = "YouTube"
    domains = ("youtube.com", "youtu.be")

    def policy(
        self, settings: AppSettings | None = None, hostname: str = ""
    ) -> SitePolicy:
        settings = settings or AppSettings()
        proxy_mode = (
            ProxyMode.PROXY
            if settings.network.youtube_require_proxy
            else ProxyMode.AUTO
        )
        return SitePolicy(
            site=self.site_type,
            display_name=self.display_name,
            proxy_mode=proxy_mode,
            cookie_mode=settings.cookies.mode_for(self.site_type, hostname),
            proxy_required=settings.network.youtube_require_proxy,
            proxy_url=settings.network.youtube_proxy,
        )


__all__ = ["YouTubeAdapter"]
