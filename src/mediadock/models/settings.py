"""Typed application settings with JSON-safe serialisation helpers."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .enums import (
    ContainerFormat,
    CookieMode,
    ProxyMode,
    QualityPreset,
    SiteType,
    Theme,
)


def _default_data_directory() -> str:
    root = os.environ.get("LOCALAPPDATA")
    if root:
        return str(Path(root) / "MediaDock")
    return str(Path.home() / "AppData" / "Local" / "MediaDock")


def _enum_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _enum_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_enum_value(item) for item in value]
    if hasattr(value, "value") and isinstance(value.value, str):
        return value.value
    return value


def _coerce_enum(enum_type: type, value: Any, default: Any) -> Any:
    try:
        return enum_type(value)
    except (TypeError, ValueError):
        return default


def _coerce_optional_enum(enum_type: type, value: Any) -> Any:
    """Coerce an explicitly persisted enum while preserving an omitted value."""

    if value is None:
        return None
    try:
        return enum_type(value)
    except (TypeError, ValueError):
        return None


@dataclass
class GeneralSettings:
    download_directory: str = r"G:\YouTube"
    quality: QualityPreset = QualityPreset.ORIGINAL
    container: ContainerFormat = ContainerFormat.MKV
    theme: Theme = Theme.DARK
    completion_behavior: str = "none"
    show_notifications: bool = True
    keep_awake: bool = False
    restore_incomplete_tasks: bool = True

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "GeneralSettings":
        data = data or {}
        defaults = cls()
        return cls(
            download_directory=str(
                data.get("download_directory", defaults.download_directory)
            ),
            quality=_coerce_enum(
                QualityPreset, data.get("quality"), defaults.quality
            ),
            container=_coerce_enum(
                ContainerFormat, data.get("container"), defaults.container
            ),
            theme=_coerce_enum(Theme, data.get("theme"), defaults.theme),
            completion_behavior=str(
                data.get("completion_behavior", defaults.completion_behavior)
            ),
            show_notifications=bool(
                data.get("show_notifications", defaults.show_notifications)
            ),
            keep_awake=bool(data.get("keep_awake", defaults.keep_awake)),
            restore_incomplete_tasks=bool(
                data.get(
                    "restore_incomplete_tasks", defaults.restore_incomplete_tasks
                )
            ),
        )


@dataclass
class NetworkSettings:
    youtube_proxy: str = "http://127.0.0.1:7897"
    youtube_require_proxy: bool = True
    bilibili_force_direct: bool = True
    generic_default_mode: ProxyMode = ProxyMode.AUTO
    connection_timeout: int = 60
    retries: int = 5
    fragment_retries: int = 10
    sleep_requests: int = 2
    sleep_interval_min: int = 8
    sleep_interval_max: int = 15
    domain_routes: dict[str, str] = field(default_factory=dict)

    def route_for(self, site: SiteType, hostname: str = "") -> ProxyMode:
        """Return the effective route without performing a network request."""

        site = SiteType(site)
        if site is SiteType.YOUTUBE:
            return ProxyMode.PROXY if self.youtube_require_proxy else ProxyMode.AUTO
        if site is SiteType.BILIBILI and self.bilibili_force_direct:
            return ProxyMode.DIRECT
        saved = self.domain_routes.get(hostname.lower().rstrip("."))
        return _coerce_enum(
            ProxyMode, saved, self.generic_default_mode
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "NetworkSettings":
        data = data or {}
        defaults = cls()
        raw_routes = data.get("domain_routes", {})
        routes = {
            str(domain).lower().rstrip("."): str(mode)
            for domain, mode in raw_routes.items()
        } if isinstance(raw_routes, Mapping) else {}
        return cls(
            youtube_proxy=str(data.get("youtube_proxy", defaults.youtube_proxy)),
            youtube_require_proxy=bool(
                data.get("youtube_require_proxy", defaults.youtube_require_proxy)
            ),
            bilibili_force_direct=bool(
                data.get("bilibili_force_direct", defaults.bilibili_force_direct)
            ),
            generic_default_mode=_coerce_enum(
                ProxyMode,
                data.get("generic_default_mode"),
                defaults.generic_default_mode,
            ),
            connection_timeout=max(
                1, int(data.get("connection_timeout", defaults.connection_timeout))
            ),
            retries=max(0, int(data.get("retries", defaults.retries))),
            fragment_retries=max(
                0, int(data.get("fragment_retries", defaults.fragment_retries))
            ),
            sleep_requests=max(
                0, int(data.get("sleep_requests", defaults.sleep_requests))
            ),
            sleep_interval_min=max(
                0, int(data.get("sleep_interval_min", defaults.sleep_interval_min))
            ),
            sleep_interval_max=max(
                0, int(data.get("sleep_interval_max", defaults.sleep_interval_max))
            ),
            domain_routes=routes,
        )


@dataclass
class CookieSettings:
    youtube_mode: CookieMode = CookieMode.FIREFOX
    # ``None`` means that Bilibili has no site override and should inherit the
    # global cookie mode (the historical ``cookie_mode``/YouTube setting).
    # ``CookieMode.NONE`` remains a meaningful explicit opt-out.
    bilibili_mode: CookieMode | None = None
    generic_mode: CookieMode = CookieMode.NONE
    cookie_file: str = ""
    site_modes: dict[str, str] = field(default_factory=dict)

    def mode_for(self, site: SiteType, hostname: str = "") -> CookieMode:
        hostname = hostname.lower().rstrip(".")
        if hostname and hostname in self.site_modes:
            return _coerce_enum(CookieMode, self.site_modes[hostname], CookieMode.NONE)
        site = SiteType(site)
        if site is SiteType.YOUTUBE:
            return self.youtube_mode
        if site is SiteType.BILIBILI:
            return self.youtube_mode if self.bilibili_mode is None else self.bilibili_mode
        return self.generic_mode

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "CookieSettings":
        data = data or {}
        defaults = cls()
        raw_modes = data.get("site_modes", {})
        modes = {
            str(domain).lower().rstrip("."): str(mode)
            for domain, mode in raw_modes.items()
        } if isinstance(raw_modes, Mapping) else {}
        return cls(
            youtube_mode=_coerce_enum(
                CookieMode, data.get("youtube_mode"), defaults.youtube_mode
            ),
            bilibili_mode=_coerce_optional_enum(
                CookieMode, data.get("bilibili_mode")
            ),
            generic_mode=_coerce_enum(
                CookieMode, data.get("generic_mode"), defaults.generic_mode
            ),
            cookie_file=str(data.get("cookie_file", defaults.cookie_file)),
            site_modes=modes,
        )


@dataclass
class AdvancedSettings:
    yt_dlp_path: str = "yt-dlp"
    ffmpeg_path: str = ""
    deno_path: str = "deno"
    archive_directory: str = field(
        default_factory=lambda: str(Path(_default_data_directory()) / "archives")
    )
    archive_enabled: bool = True
    concurrent_downloads: int = 1
    fragment_concurrency: int = 1
    custom_yt_dlp_args: list[str] = field(default_factory=list)

    def archive_path(self, site: SiteType) -> str:
        site = SiteType(site)
        return str(Path(self.archive_directory) / f"archive_{site.value}.txt")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "AdvancedSettings":
        data = data or {}
        defaults = cls()
        raw_args = data.get("custom_yt_dlp_args", [])
        if isinstance(raw_args, str):
            # A single command string is intentionally never interpreted.
            raw_args = []
        return cls(
            yt_dlp_path=str(data.get("yt_dlp_path", defaults.yt_dlp_path)),
            ffmpeg_path=str(data.get("ffmpeg_path", defaults.ffmpeg_path)),
            deno_path=str(data.get("deno_path", defaults.deno_path)),
            archive_directory=str(
                data.get("archive_directory", defaults.archive_directory)
            ),
            archive_enabled=bool(
                data.get("archive_enabled", defaults.archive_enabled)
            ),
            concurrent_downloads=max(
                1, int(data.get("concurrent_downloads", defaults.concurrent_downloads))
            ),
            fragment_concurrency=max(
                1,
                int(
                    data.get("fragment_concurrency", defaults.fragment_concurrency)
                ),
            ),
            custom_yt_dlp_args=[str(argument) for argument in raw_args],
        )


@dataclass
class FileDownloadSettings:
    default_connections: int = 4
    proxy_mode: str = "direct"
    http_proxy: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "FileDownloadSettings":
        data = data if isinstance(data, Mapping) else {}
        connections = data.get("default_connections", 4)
        return cls(
            default_connections=connections if type(connections) is int and connections in {1, 4, 8} else 4,
            proxy_mode="configured" if data.get("proxy_mode") == "configured" else "direct",
            http_proxy=str(data.get("http_proxy") or ""),
        )


@dataclass
class AppSettings:
    general: GeneralSettings = field(default_factory=GeneralSettings)
    network: NetworkSettings = field(default_factory=NetworkSettings)
    cookies: CookieSettings = field(default_factory=CookieSettings)
    advanced: AdvancedSettings = field(default_factory=AdvancedSettings)
    file_downloads: FileDownloadSettings = field(default_factory=FileDownloadSettings)
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return _enum_value(asdict(self))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "AppSettings":
        data = data or {}
        return cls(
            general=GeneralSettings.from_dict(data.get("general")),
            network=NetworkSettings.from_dict(data.get("network")),
            cookies=CookieSettings.from_dict(data.get("cookies")),
            advanced=AdvancedSettings.from_dict(data.get("advanced")),
            file_downloads=FileDownloadSettings.from_dict(data.get("file_downloads")),
            schema_version=max(1, int(data.get("schema_version", 1))),
        )

    @property
    def download_directory(self) -> str:
        return self.general.download_directory

    @property
    def yt_dlp_path(self) -> str:
        return self.advanced.yt_dlp_path


# ``Settings`` is concise and useful at call sites while ``AppSettings`` keeps
# the public model self-describing.
Settings = AppSettings


__all__ = [
    "AdvancedSettings",
    "AppSettings",
    "CookieSettings",
    "GeneralSettings",
    "FileDownloadSettings",
    "NetworkSettings",
    "Settings",
]
