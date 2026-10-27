"""Safe yt-dlp argument construction.

This module never creates a shell command string.  Callers pass ``program`` and
``arguments`` from :class:`ProcessCommand` directly to ``QProcess.start``.
The list-returning compatibility methods likewise keep every path and URL in a
separate argument, including paths containing spaces or Chinese characters.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from mediadock.models.enums import (
    ContainerFormat,
    CookieMode,
    DownloadScope,
    ProxyMode,
    QualityPreset,
    SiteType,
    TaskKind,
)
from mediadock.models.settings import AppSettings
from mediadock.models.task import DownloadTask
from mediadock.sites import adapter_for_site, detect_site, inspect_youtube_url
from mediadock.sites.base import hostname_from_url, is_safe_http_url, parse_http_url


PROGRESS_PREFIX = "MEDIADOCK_PROGRESS:"
BEFORE_DOWNLOAD_PREFIX = "MEDIADOCK_BEFORE:"
AFTER_MOVE_PREFIX = "MEDIADOCK_AFTER:"

# ``%(progress)j`` is yt-dlp's strict JSON conversion for the progress mapping.
# Wrap it only with the selected format id from the safe ``info`` namespace so
# sequential bv+ba components can be identified without serialising extractor
# URLs, headers, cookies, or the complete info dictionary.
PROGRESS_TEMPLATE = (
    "download:"
    + PROGRESS_PREFIX
    + '{"progress":%(progress)j,"format_id":%(info.format_id|null)j}'
)


_SAFE_COMPONENT_FIELDS = (
    "format_id,filepath,filesize,filesize_approx,ext,tbr,duration,"
    "resolution,fps,dynamic_range,vcodec,acodec,protocol"
)
_REQUESTED_DOWNLOADS_JSON = (
    f"%(requested_downloads.:.{{{_SAFE_COMPONENT_FIELDS}}}|[])j"
)
_REQUESTED_FORMATS_JSON = (
    f"%(requested_formats.:.{{{_SAFE_COMPONENT_FIELDS}}}|[])j"
)

_MEDIA_INFO_JSON = (
    '{"id":%(id|null)j,'
    '"title":%(title|null)j,'
    '"thumbnail":%(thumbnail|null)j,'
    '"uploader":%(uploader|null)j,'
    '"uploader_id":%(uploader_id|null)j,'
    '"webpage_url":%(webpage_url|null)j,'
    '"extractor_key":%(extractor_key|null)j,'
    '"playlist_id":%(playlist_id|null)j,'
    '"filepath":%(filepath|null)j,'
    '"format_id":%(format_id|null)j,'
    '"filesize":%(filesize|null)j,'
    '"filesize_approx":%(filesize_approx|null)j,'
    '"duration":%(duration|null)j,'
    '"tbr":%(tbr|null)j,'
    '"protocol":%(protocol|null)j,'
    '"resolution":%(resolution|null)j,'
    '"width":%(width|null)j,'
    '"height":%(height|null)j,'
    '"fps":%(fps|null)j,'
    '"dynamic_range":%(dynamic_range|null)j,'
    '"color_space":%(color_space|null)j,'
    '"color_transfer":%(color_transfer|null)j,'
    '"color_primaries":%(color_primaries|null)j,'
    '"vcodec":%(vcodec|null)j,'
    '"acodec":%(acodec|null)j,'
    '"ext":%(ext|null)j,'
    '"playlist_index":%(playlist_index|null)j,'
    '"n_entries":%(n_entries|null)j,'
    '"requested_downloads":' + _REQUESTED_DOWNLOADS_JSON + ','
    '"requested_formats":' + _REQUESTED_FORMATS_JSON + '}'
)
BEFORE_DOWNLOAD_TEMPLATE = "before_dl:" + BEFORE_DOWNLOAD_PREFIX + _MEDIA_INFO_JSON
AFTER_MOVE_TEMPLATE = "after_move:" + AFTER_MOVE_PREFIX + _MEDIA_INFO_JSON

SINGLE_OUTPUT_TEMPLATE = (
    "%(uploader)s/%(upload_date)s - %(title).150B [%(id)s].%(ext)s"
)
PLAYLIST_OUTPUT_TEMPLATE = (
    "%(playlist_title)s/%(playlist_index)03d - %(title).150B "
    "[%(id)s].%(ext)s"
)

FORMAT_SELECTORS: dict[QualityPreset, str] = {
    QualityPreset.ORIGINAL: "bv*+ba/b",
    QualityPreset.UHD_4K: "bv*[height<=2160]+ba/b[height<=2160]",
    QualityPreset.QHD_2K: "bv*[height<=1440]+ba/b[height<=1440]",
    QualityPreset.FULL_HD: "bv*[height<=1080]+ba/b[height<=1080]",
    QualityPreset.HD: "bv*[height<=720]+ba/b[height<=720]",
}


class UnsafeCustomArgumentError(ValueError):
    pass


@dataclass(frozen=True)
class ProcessCommand:
    """The two values required by ``QProcess.start(program, arguments)``."""

    program: str
    arguments: tuple[str, ...]

    @property
    def args(self) -> list[str]:
        return list(self.arguments)

    def as_list(self) -> list[str]:
        return [self.program, *self.arguments]


@dataclass(frozen=True)
class DownloadOptions:
    url: str
    site: SiteType | str | None = None
    quality: QualityPreset | str | None = None
    container: ContainerFormat | str | None = None
    output_directory: str | os.PathLike[str] | None = None
    cookie_mode: CookieMode | str | None = None
    cookie_file: str | os.PathLike[str] | None = None
    proxy_mode: ProxyMode | str | None = None
    proxy_url: str | None = None
    archive_enabled: bool | None = None
    archive_path: str | os.PathLike[str] | None = None
    force_redownload: bool = False
    task_kind: TaskKind | str = TaskKind.SINGLE
    is_playlist: bool | None = None
    download_scope: DownloadScope | str | None = None
    audio_format: str | None = None
    custom_format: str | None = None
    custom_args: Sequence[str] = field(default_factory=tuple)

    @classmethod
    def from_task(cls, task: DownloadTask) -> "DownloadOptions":
        raw = task.raw_options
        return cls(
            url=task.url,
            site=task.site,
            quality=task.quality,
            container=task.container,
            output_directory=task.output_path or None,
            cookie_mode=task.cookie_mode,
            cookie_file=task.cookie_file or None,
            proxy_mode=task.proxy_mode,
            proxy_url=raw.get("proxy_url"),
            archive_enabled=raw.get("archive_enabled"),
            archive_path=raw.get("archive_path"),
            force_redownload=raw.get("force_redownload") is True,
            task_kind=task.kind,
            is_playlist=task.is_playlist,
            download_scope=raw.get("download_scope"),
            audio_format=raw.get("audio_format"),
            custom_format=raw.get("custom_format"),
            custom_args=raw.get("custom_args", ()),
        )


def _coerce_quality(value: QualityPreset | str | None, default: QualityPreset) -> QualityPreset:
    if value is None:
        return default
    if isinstance(value, QualityPreset):
        return value
    aliases = {
        "best": QualityPreset.ORIGINAL,
        "最高": QualityPreset.ORIGINAL,
        "4k": QualityPreset.UHD_4K,
        "uhd": QualityPreset.UHD_4K,
        "2k": QualityPreset.QHD_2K,
        "qhd": QualityPreset.QHD_2K,
        "1080": QualityPreset.FULL_HD,
        "720": QualityPreset.HD,
        "audio_only": QualityPreset.AUDIO_ONLY,
    }
    text = str(value).strip().lower()
    if text in aliases:
        return aliases[text]
    return QualityPreset(text)


def _coerce_container(
    value: ContainerFormat | str | None, default: ContainerFormat
) -> ContainerFormat:
    if value is None:
        return default
    return value if isinstance(value, ContainerFormat) else ContainerFormat(str(value).lower())


def _coerce_optional_enum(enum_type: type, value: Any) -> Any:
    if value is None:
        return None
    return value if isinstance(value, enum_type) else enum_type(str(value).lower())


def _path_argument(value: str | os.PathLike[str], label: str) -> str:
    result = os.fspath(value)
    if not result or "\x00" in result or "\r" in result or "\n" in result:
        raise ValueError(f"{label}无效")
    return result


def _validate_proxy_url(proxy_url: str) -> str:
    parsed = parse_http_url(proxy_url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("代理地址必须使用 http 或 https")
    return proxy_url


def _validate_custom_args(custom_args: Sequence[str]) -> list[str]:
    if isinstance(custom_args, (str, bytes)):
        raise UnsafeCustomArgumentError("自定义参数必须是参数数组，不能是命令字符串")
    # These options execute commands, add inputs, or override invariants owned
    # by MediaDock (routing, cookies, progress protocol, output and archives).
    denied = {
        "--exec",
        "--exec-before-download",
        "--batch-file",
        "-a",
        "--config-locations",
        "--alias",
        "--load-info-json",
        "--proxy",
        "--encoding",
        "--cookies",
        "--cookies-from-browser",
        "--no-cookies",
        "--paths",
        "-p",
        "--output",
        "-o",
        "--format",
        "-f",
        "--merge-output-format",
        "--remux-video",
        "--recode-video",
        "--download-archive",
        "--no-download-archive",
        "--progress-template",
        "--print",
        "--newline",
        "--no-progress",
        "--ffmpeg-location",
        "--js-runtimes",
        "--no-js-runtimes",
        "--no-playlist",
        "--yes-playlist",
        "--playlist-items",
        "-i",
    }
    validated: list[str] = []
    for item in custom_args:
        if not isinstance(item, str):
            raise UnsafeCustomArgumentError("每个自定义参数都必须是字符串")
        if not item or any(character in item for character in ("\x00", "\r", "\n")):
            raise UnsafeCustomArgumentError("自定义参数为空或包含控制字符")
        option_name = item.split("=", 1)[0].lower()
        short_conflict = option_name.startswith(("-o", "-p", "-f")) and not option_name.startswith("--")
        if item == "--" or option_name in denied or short_conflict:
            raise UnsafeCustomArgumentError(f"出于安全原因不允许自定义参数 {option_name}")
        if not item.startswith("-") and (
            is_safe_http_url(item)
            or item.lower().startswith(
                ("ytsearch:", "ytsearchdate:", "gvsearch:", "bilisearch:")
            )
        ):
            raise UnsafeCustomArgumentError("自定义参数不能添加额外下载 URL")
        validated.append(item)
    return validated


def validate_custom_arguments(custom_args: Sequence[str]) -> list[str]:
    """Public validator shared by settings UI and command construction."""

    return _validate_custom_args(custom_args)


def _without_legacy_rate(arguments: Sequence[str]) -> list[str]:
    """Project validated history into argv using the single video default."""
    from mediadock.core.ytdlp_custom_options import CUSTOM_OPTION_ARITY
    result: list[str] = []
    index = 0
    while index < len(arguments):
        token = arguments[index]
        name, equal, inline = token.partition("=")
        # Accept the verified attached short rate form, but do not interpret
        # arbitrary short clusters or long abbreviations. Unknown forms fail
        # visibly rather than keeping an undiscoverable per-task cap.
        if token.startswith("-r") and not token.startswith("--") and len(token) > 2:
            name, equal, inline = "-r", "=", token[2:]
        if name not in CUSTOM_OPTION_ARITY:
            raise UnsafeCustomArgumentError("自定义参数需要使用当前支持的完整选项名称：" + name)
        count = CUSTOM_OPTION_ARITY[name]
        if equal:
            if count != 1 or not inline:
                raise UnsafeCustomArgumentError("自定义参数的内联数值格式无效：" + name)
            end = index + 1
        else:
            end = index + 1 + count
            if end > len(arguments):
                raise UnsafeCustomArgumentError("自定义参数缺少数值：" + name)
        if name not in {"--limit-rate", "--rate-limit", "-r"}:
            # Values are opaque, including regexes beginning with '-r'.
            result.extend(arguments[index:end])
        index = end
    return result


class CommandBuilder:
    """Build deterministic argument arrays for yt-dlp."""

    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or AppSettings()

    def _normalise_request(
        self,
        request: DownloadOptions | DownloadTask | str | None,
        overrides: Mapping[str, Any],
    ) -> DownloadOptions:
        clean_overrides = dict(overrides)
        if "output_dir" in clean_overrides and "output_directory" not in clean_overrides:
            clean_overrides["output_directory"] = clean_overrides.pop("output_dir")
        if "playlist" in clean_overrides and "is_playlist" not in clean_overrides:
            clean_overrides["is_playlist"] = clean_overrides.pop("playlist")

        if request is None:
            try:
                url = clean_overrides.pop("url")
            except KeyError as error:
                raise TypeError("必须提供下载 URL") from error
            options = DownloadOptions(url=url)
        elif isinstance(request, DownloadOptions):
            options = request
        elif isinstance(request, DownloadTask):
            options = DownloadOptions.from_task(request)
        elif isinstance(request, str):
            options = DownloadOptions(url=request)
        else:
            raise TypeError("request 必须是 URL、DownloadTask 或 DownloadOptions")

        allowed = DownloadOptions.__dataclass_fields__.keys()
        unknown = set(clean_overrides).difference(allowed)
        if unknown:
            raise TypeError(f"未知命令选项: {', '.join(sorted(unknown))}")
        return replace(options, **clean_overrides)

    def _resolve_site(self, url: str, requested: SiteType | str | None) -> SiteType:
        detected = detect_site(url)
        if requested is None:
            return detected
        requested_site = SiteType(requested)
        # Never let a known YouTube/Bilibili URL be relabelled generic to bypass
        # its route policy.  A conflicting known site is almost certainly a bug.
        if detected is not SiteType.GENERIC:
            if requested_site not in {detected, SiteType.GENERIC}:
                raise ValueError("URL 与指定站点类型不匹配")
            return detected
        return requested_site

    @staticmethod
    def _youtube_scope(
        url: str,
        site: SiteType,
        requested: DownloadScope | str | None,
    ) -> DownloadScope | None:
        if site is not SiteType.YOUTUBE:
            return None
        info = inspect_youtube_url(url)
        if info.is_pure_playlist:
            return DownloadScope.PLAYLIST
        if not info.has_video:
            return DownloadScope.PLAYLIST if info.has_playlist else None
        if requested is None:
            return DownloadScope.CURRENT_VIDEO
        selected = (
            requested
            if isinstance(requested, DownloadScope)
            else DownloadScope(str(requested).lower())
        )
        if selected is DownloadScope.PLAYLIST and not info.has_playlist:
            return DownloadScope.CURRENT_VIDEO
        return selected

    def _routing_and_cookie_args(
        self,
        *,
        url: str,
        site: SiteType,
        proxy_mode: ProxyMode | str | None,
        proxy_url: str | None,
        cookie_mode: CookieMode | str | None,
        cookie_file: str | os.PathLike[str] | None,
    ) -> list[str]:
        hostname = hostname_from_url(url)
        policy = adapter_for_site(site).policy(self.settings, hostname)
        requested_route = _coerce_optional_enum(ProxyMode, proxy_mode)

        if requested_route in {None, ProxyMode.AUTO}:
            route = policy.proxy_mode
        else:
            route = requested_route

        from mediadock.core.network_routing import resolve_route

        effective_proxy = resolve_route(url, route.value, proxy_url or self.settings.network.proxy_url)
        arguments: list[str] = ["--encoding", "utf-8", "--proxy", _validate_proxy_url(effective_proxy) if effective_proxy else ""]

        effective_cookie = _coerce_optional_enum(CookieMode, cookie_mode)
        if effective_cookie is None:
            effective_cookie = policy.cookie_mode
        if effective_cookie in {CookieMode.FIREFOX, CookieMode.CHROME, CookieMode.EDGE}:
            arguments.extend(["--cookies-from-browser", effective_cookie.value])
        elif effective_cookie is CookieMode.FILE:
            effective_file = cookie_file or self.settings.cookies.cookie_file
            if not effective_file:
                raise ValueError("使用 Cookie 文件时必须指定 cookies.txt 路径")
            arguments.extend(["--cookies", _path_argument(effective_file, "Cookie 文件路径")])
        return arguments

    def build_process_command(
        self,
        request: DownloadOptions | DownloadTask | str | None = None,
        **overrides: Any,
    ) -> ProcessCommand:
        options = self._normalise_request(request, overrides)
        parse_http_url(options.url)
        site = self._resolve_site(options.url, options.site)
        download_scope = self._youtube_scope(
            options.url, site, options.download_scope
        )
        quality = _coerce_quality(options.quality, self.settings.general.quality)
        container = _coerce_container(
            options.container, self.settings.general.container
        )
        output_directory = _path_argument(
            options.output_directory or self.settings.directory_for("video"),
            "下载目录",
        )

        arguments = self._routing_and_cookie_args(
            url=options.url,
            site=site,
            proxy_mode=options.proxy_mode,
            proxy_url=options.proxy_url,
            cookie_mode=options.cookie_mode,
            cookie_file=options.cookie_file,
        )
        arguments.extend(adapter_for_site(site).command_options())
        if download_scope is DownloadScope.CURRENT_VIDEO:
            arguments.append("--no-playlist")

        network = self.settings.network
        if site is SiteType.YOUTUBE:
            arguments.extend(
                [
                    "--sleep-requests",
                    str(network.sleep_requests),
                    "--sleep-interval",
                    str(network.sleep_interval_min),
                    "--max-sleep-interval",
                    str(max(network.sleep_interval_min, network.sleep_interval_max)),
                ]
            )
        arguments.extend(
            [
                "--socket-timeout",
                str(network.connection_timeout),
                "--retries",
                str(network.retries),
                "--fragment-retries",
                str(network.fragment_retries),
            ]
        )

        archive_enabled = (
            self.settings.advanced.archive_enabled
            if options.archive_enabled is None
            else options.archive_enabled
        )
        if options.force_redownload is True:
            arguments.append("--no-download-archive")
        elif archive_enabled:
            archive_path = options.archive_path or self.settings.advanced.archive_path(site)
            arguments.extend(
                ["--download-archive", _path_argument(archive_path, "archive 路径")]
            )

        if self.settings.advanced.ffmpeg_path:
            arguments.extend(
                [
                    "--ffmpeg-location",
                    _path_argument(self.settings.advanced.ffmpeg_path, "FFmpeg 路径"),
                ]
            )
        deno_path = self.settings.advanced.deno_path.strip()
        if deno_path and deno_path.lower() != "deno":
            arguments.extend(
                [
                    "--js-runtimes",
                    "deno:" + _path_argument(deno_path, "Deno 路径"),
                ]
            )
        if self.settings.advanced.fragment_concurrency > 1:
            arguments.extend(
                ["--concurrent-fragments", str(self.settings.advanced.fragment_concurrency)]
            )

        arguments.extend(
            [
                "--newline",
                "--progress",
                "--no-color",
                "--continue",
                "--part",
                "--progress-template",
                PROGRESS_TEMPLATE,
                "--print",
                BEFORE_DOWNLOAD_TEMPLATE,
                "--print",
                AFTER_MOVE_TEMPLATE,
                "--windows-filenames",
            ]
        )

        if quality is QualityPreset.AUDIO_ONLY:
            audio_format = (
                options.audio_format
                or (container.value if container in {ContainerFormat.M4A, ContainerFormat.MP3} else "m4a")
            ).lower()
            if audio_format not in {"best", "aac", "flac", "m4a", "mp3", "opus", "vorbis", "wav", "alac"}:
                raise ValueError("不支持的音频格式")
            arguments.extend(["-x", "--audio-format", audio_format, "--audio-quality", "0"])
        else:
            if container in {ContainerFormat.M4A, ContainerFormat.MP3}:
                raise ValueError("M4A/MP3 容器只能用于“仅音频”任务")
            if quality is QualityPreset.CUSTOM:
                if not options.custom_format or any(
                    character in options.custom_format for character in ("\x00", "\r", "\n")
                ):
                    raise ValueError("自定义画质必须提供有效的 yt-dlp 格式表达式")
                format_selector = options.custom_format
            else:
                format_selector = FORMAT_SELECTORS[quality]

            # MP4 preference uses extractor-provided streams only.  The final
            # fallback retains the requested resolution and never transcodes.
            if container is ContainerFormat.MP4:
                bounded = {
                    QualityPreset.ORIGINAL: "",
                    QualityPreset.UHD_4K: "[height<=2160]",
                    QualityPreset.QHD_2K: "[height<=1440]",
                    QualityPreset.FULL_HD: "[height<=1080]",
                    QualityPreset.HD: "[height<=720]",
                }.get(quality, "")
                if quality is not QualityPreset.CUSTOM:
                    format_selector = (
                        f"bv*{bounded}[ext=mp4]+ba[ext=m4a]/"
                        f"b{bounded}[ext=mp4]/" + format_selector
                    )

            arguments.extend(["-f", format_selector, "-S", "res,fps,hdr:12"])
            if container is not ContainerFormat.AUTO:
                arguments.extend(["--merge-output-format", container.value])

        task_kind = _coerce_optional_enum(TaskKind, options.task_kind) or TaskKind.SINGLE
        if download_scope is DownloadScope.CURRENT_VIDEO:
            task_kind = TaskKind.SINGLE
        elif download_scope is DownloadScope.PLAYLIST:
            task_kind = TaskKind.PLAYLIST
        if download_scope is DownloadScope.CURRENT_VIDEO:
            use_playlist_template = False
        elif download_scope is DownloadScope.PLAYLIST:
            use_playlist_template = True
        else:
            use_playlist_template = (
                options.is_playlist
                if options.is_playlist is not None
                else task_kind.uses_playlist_template
            )
        output_template = (
            PLAYLIST_OUTPUT_TEMPLATE if use_playlist_template else SINGLE_OUTPUT_TEMPLATE
        )
        arguments.extend(["-P", output_directory, "-o", output_template])

        # App-level and per-task custom arguments are kept as separate list
        # values and are never shell-split.
        arguments.extend(_without_legacy_rate(
            _validate_custom_args(self.settings.advanced.custom_yt_dlp_args)))
        arguments.extend(_without_legacy_rate(_validate_custom_args(options.custom_args)))
        # The fixed yt-dlp requires a positive rate. Omit it for unlimited,
        # after removing legacy aliases from the effective argv only.
        video_limit = self.settings.limit_for("video")
        if video_limit:
            arguments.extend(["--limit-rate", str(video_limit)])
        # ``--print`` (used above for the machine lifecycle records) implies
        # yt-dlp quiet mode.  Keep the human-readable archive/already-downloaded
        # result visible to Downloader, and place this after custom arguments so
        # an accidental ``--quiet`` cannot override the protocol invariant.
        arguments.append("--no-quiet")
        arguments.extend(["--", options.url])
        return ProcessCommand(
            program=_path_argument(self.settings.advanced.yt_dlp_path, "yt-dlp 路径"),
            arguments=tuple(arguments),
        )

    def build_download_command(
        self,
        request: DownloadOptions | DownloadTask | str | None = None,
        **overrides: Any,
    ) -> list[str]:
        """Return ``[program, *arguments]`` without shell quoting."""

        return self.build_process_command(request, **overrides).as_list()

    # Public compatibility names.  All return arrays, never a command string.
    build = build_download_command
    build_command = build_download_command

    def build_arguments(
        self,
        request: DownloadOptions | DownloadTask | str | None = None,
        **overrides: Any,
    ) -> list[str]:
        return self.build_process_command(request, **overrides).args

    build_download_args = build_arguments

    def build_analysis_process_command(
        self,
        url: str,
        *,
        site: SiteType | str | None = None,
        proxy_mode: ProxyMode | str | None = None,
        proxy_url: str | None = None,
        cookie_mode: CookieMode | str | None = None,
        cookie_file: str | os.PathLike[str] | None = None,
        flat_playlist: bool = True,
        download_scope: DownloadScope | str | None = None,
    ) -> ProcessCommand:
        parse_http_url(url)
        resolved_site = self._resolve_site(url, site)
        effective_scope = self._youtube_scope(url, resolved_site, download_scope)
        arguments = self._routing_and_cookie_args(
            url=url,
            site=resolved_site,
            proxy_mode=proxy_mode,
            proxy_url=proxy_url,
            cookie_mode=cookie_mode,
            cookie_file=cookie_file,
        )
        arguments.extend(adapter_for_site(resolved_site).command_options())
        if effective_scope is DownloadScope.CURRENT_VIDEO:
            arguments.append("--no-playlist")
        arguments.extend(
            [
                "--socket-timeout",
                str(self.settings.network.connection_timeout),
                "--retries",
                str(self.settings.network.retries),
                "--dump-single-json",
            ]
        )
        deno_path = self.settings.advanced.deno_path.strip()
        if deno_path and deno_path.lower() != "deno":
            arguments.extend(
                [
                    "--js-runtimes",
                    "deno:" + _path_argument(deno_path, "Deno 路径"),
                ]
            )
        if flat_playlist:
            arguments.append("--flat-playlist")
        arguments.extend(
            ["--skip-download", "--no-warnings", "--no-color", "--", url]
        )
        return ProcessCommand(
            program=_path_argument(self.settings.advanced.yt_dlp_path, "yt-dlp 路径"),
            arguments=tuple(arguments),
        )

    def build_analysis_command(self, url: str, **options: Any) -> list[str]:
        return self.build_analysis_process_command(url, **options).as_list()

    def build_analysis_args(self, url: str, **options: Any) -> list[str]:
        return self.build_analysis_process_command(url, **options).args

    def build_playlist_analysis_process_command(
        self,
        url: str,
        *,
        site: SiteType | str | None = None,
    ) -> ProcessCommand:
        """Build the explicit, flat playlist-discovery command.

        A video URL containing ``list=`` remains current-video by default in
        :meth:`build_analysis_process_command`.  This named entry point is the
        only caller that declares playlist intent and therefore deliberately
        omits ``--no-playlist``.  The auth-check opt-out is scoped to this
        cheap public/RD discovery command; it is not part of normal analysis
        or download commands.
        """

        resolved_site = self._resolve_site(url, site)
        if resolved_site is not SiteType.YOUTUBE:
            raise ValueError("Playlist Inspector 只支持 YouTube 播放列表")
        info = inspect_youtube_url(url)
        if not info.has_playlist:
            raise ValueError("URL 中没有 YouTube playlist 标识")
        command = self.build_analysis_process_command(
            url,
            site=resolved_site,
            flat_playlist=True,
            download_scope=DownloadScope.PLAYLIST,
        )
        arguments = list(command.arguments)
        separator = arguments.index("--")
        arguments[separator:separator] = [
            "--extractor-args",
            "youtubetab:skip=authcheck",
        ]
        return replace(command, arguments=tuple(arguments))

    def build_playlist_analysis_command(self, url: str, **options: Any) -> list[str]:
        return self.build_playlist_analysis_process_command(url, **options).as_list()

    def build_playlist_analysis_args(self, url: str, **options: Any) -> list[str]:
        return self.build_playlist_analysis_process_command(url, **options).args


def argument_value(command: Sequence[str], option: str) -> str:
    """Return an option's following value; useful in tests and diagnostics."""

    try:
        index = command.index(option)
        return command[index + 1]
    except (ValueError, IndexError) as error:
        raise KeyError(option) from error


__all__ = [
    "AFTER_MOVE_PREFIX",
    "AFTER_MOVE_TEMPLATE",
    "BEFORE_DOWNLOAD_PREFIX",
    "BEFORE_DOWNLOAD_TEMPLATE",
    "CommandBuilder",
    "DownloadOptions",
    "FORMAT_SELECTORS",
    "PLAYLIST_OUTPUT_TEMPLATE",
    "PROGRESS_PREFIX",
    "PROGRESS_TEMPLATE",
    "ProcessCommand",
    "SINGLE_OUTPUT_TEMPLATE",
    "UnsafeCustomArgumentError",
    "validate_custom_arguments",
    "argument_value",
]
