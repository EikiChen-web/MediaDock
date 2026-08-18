"""TikTok site adapter and yt-dlp compatibility options."""

from __future__ import annotations

from mediadock.models.enums import SiteType
from mediadock.models.settings import AppSettings

from .base import SiteAdapter, SitePolicy


TIKTOK_COMMAND_OPTIONS = ("--referer", "https://www.tiktok.com/")


class TikTokAdapter(SiteAdapter):
    site_type = SiteType.TIKTOK
    display_name = "TikTok"
    domains = ("tiktok.com",)

    def policy(
        self, settings: AppSettings | None = None, hostname: str = ""
    ) -> SitePolicy:
        settings = settings or AppSettings()
        # Keep TikTok on the existing generic proxy/direct and Cookie strategy.
        return SitePolicy(
            site=self.site_type,
            display_name=self.display_name,
            proxy_mode=settings.network.route_for(SiteType.GENERIC, hostname),
            cookie_mode=settings.cookies.mode_for(SiteType.GENERIC, hostname),
            proxy_required=False,
            proxy_url=settings.network.youtube_proxy,
        )

    def command_options(self) -> tuple[str, ...]:
        # Temporary compatibility workaround for yt-dlp TikTok webpage fingerprint issue.
        return TIKTOK_COMMAND_OPTIONS


__all__ = ["TIKTOK_COMMAND_OPTIONS", "TikTokAdapter"]
