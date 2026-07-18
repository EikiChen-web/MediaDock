"""Fallback adapter for URLs handled by yt-dlp extractors."""

from __future__ import annotations

from mediadock.models.enums import ProxyMode, SiteType
from mediadock.models.settings import AppSettings

from .base import SiteAdapter, SitePolicy, hostname_from_url, is_safe_http_url


class GenericAdapter(SiteAdapter):
    site_type = SiteType.GENERIC
    display_name = "通用站点"
    domains: tuple[str, ...] = ()

    def matches(self, url: str) -> bool:
        return is_safe_http_url(url)

    can_handle = matches

    def matches_hostname(self, hostname: str) -> bool:
        return bool(hostname)

    def policy(
        self, settings: AppSettings | None = None, hostname: str = ""
    ) -> SitePolicy:
        settings = settings or AppSettings()
        return SitePolicy(
            site=self.site_type,
            display_name=self.display_name,
            proxy_mode=settings.network.route_for(self.site_type, hostname),
            cookie_mode=settings.cookies.mode_for(self.site_type, hostname),
            proxy_required=False,
            proxy_url=settings.network.youtube_proxy,
        )

    def policy_for_url(
        self, url: str, settings: AppSettings | None = None
    ) -> SitePolicy:
        return self.policy(settings, hostname_from_url(url))


__all__ = ["GenericAdapter"]
