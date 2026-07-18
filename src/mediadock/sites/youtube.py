"""YouTube and YouTube Music adapter."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qs

from mediadock.models.enums import DownloadScope, ProxyMode, SiteType
from mediadock.models.settings import AppSettings

from .base import SiteAdapter, SitePolicy, domain_matches, parse_http_url


@dataclass(frozen=True)
class YouTubeUrlInfo:
    """Local, side-effect-free context for a YouTube URL."""

    video_id: str = ""
    playlist_id: str = ""
    is_pure_playlist: bool = False

    @property
    def has_video(self) -> bool:
        return bool(self.video_id)

    @property
    def has_playlist(self) -> bool:
        return bool(self.playlist_id)

    @property
    def is_mix(self) -> bool:
        return self.playlist_id.upper().startswith("RD")

    @property
    def default_scope(self) -> DownloadScope:
        return (
            DownloadScope.CURRENT_VIDEO
            if self.has_video
            else DownloadScope.PLAYLIST
        )


def inspect_youtube_url(url: str) -> YouTubeUrlInfo:
    """Inspect video/list identifiers without resolving redirects or fetching pages."""

    parsed = parse_http_url(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not (
        domain_matches(hostname, "youtube.com")
        or domain_matches(hostname, "youtu.be")
    ):
        raise ValueError("URL 不是 YouTube 链接")

    query = parse_qs(parsed.query, keep_blank_values=False)
    playlist_id = str((query.get("list") or [""])[0]).strip()
    video_id = ""
    path = parsed.path.rstrip("/")
    if domain_matches(hostname, "youtu.be"):
        video_id = path.lstrip("/").split("/", 1)[0].strip()
    elif path.lower() == "/watch":
        video_id = str((query.get("v") or [""])[0]).strip()

    return YouTubeUrlInfo(
        video_id=video_id,
        playlist_id=playlist_id,
        is_pure_playlist=bool(playlist_id and not video_id),
    )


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


__all__ = ["YouTubeAdapter", "YouTubeUrlInfo", "inspect_youtube_url"]
