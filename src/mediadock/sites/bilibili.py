"""Bilibili and b23.tv adapter."""

from __future__ import annotations

from mediadock.models.enums import ProxyMode, SiteType
from mediadock.models.settings import AppSettings

from .base import SiteAdapter, SitePolicy


class BilibiliAdapter(SiteAdapter):
    site_type = SiteType.BILIBILI
    display_name = "Bilibili"
    domains = ("bilibili.com", "b23.tv")

    def policy(
        self, settings: AppSettings | None = None, hostname: str = ""
    ) -> SitePolicy:
        settings = settings or AppSettings()
        force_direct = settings.network.bilibili_force_direct
        return SitePolicy(
            site=self.site_type,
            display_name=self.display_name,
            proxy_mode=ProxyMode.DIRECT if force_direct else ProxyMode.AUTO,
            cookie_mode=settings.cookies.mode_for(self.site_type, hostname),
            proxy_required=False,
            proxy_url="",
        )


__all__ = ["BilibiliAdapter"]
