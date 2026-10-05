from __future__ import annotations

from pathlib import Path

import pytest

from mediadock.core.command_builder import (
    AFTER_MOVE_TEMPLATE,
    BEFORE_DOWNLOAD_TEMPLATE,
    PLAYLIST_OUTPUT_TEMPLATE,
    PROGRESS_PREFIX,
    PROGRESS_TEMPLATE,
    SINGLE_OUTPUT_TEMPLATE,
    CommandBuilder,
    UnsafeCustomArgumentError,
    argument_value,
)
from mediadock.models.enums import (
    ContainerFormat,
    CookieMode,
    ProxyMode,
    QualityPreset,
    SiteType,
    TaskKind,
)
from mediadock.models.settings import AppSettings
from mediadock.models.task import DownloadTask


YOUTUBE_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
BILIBILI_URL = "https://www.bilibili.com/video/BV1xx411c7mD"
TIKTOK_URL = "https://www.tiktok.com/@leedo0804_official/video/7665895821728025863"
GENERIC_URL = "https://example.org/video/1"


@pytest.fixture
def settings(tmp_path: Path) -> AppSettings:
    value = AppSettings()
    value.general.download_directory = str(tmp_path / "默认 下载目录")
    value.advanced.archive_directory = str(tmp_path / "archives")
    return value


def test_youtube_uses_proxy_and_firefox_cookie(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(YOUTUBE_URL)
    assert argument_value(command, "--proxy") == "http://127.0.0.1:7897"
    assert argument_value(command, "--cookies-from-browser") == "firefox"
    assert argument_value(command, "--sleep-requests") == "2"
    assert argument_value(command, "--sleep-interval") == "8"
    assert argument_value(command, "--max-sleep-interval") == "15"


def test_bilibili_inherits_global_cookie_by_default(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(BILIBILI_URL)
    proxy_index = command.index("--proxy")
    assert command[proxy_index + 1] == settings.network.proxy_url
    assert argument_value(command, "--cookies-from-browser") == "firefox"
    assert "--sleep-interval" not in command


def test_bilibili_explicit_none_override_disables_inherited_cookie(
    settings: AppSettings,
) -> None:
    settings.cookies.bilibili_mode = CookieMode.NONE
    command = CommandBuilder(settings).build(BILIBILI_URL)
    assert "--cookies-from-browser" not in command
    assert "--cookies" not in command


def test_bilibili_unset_override_inherits_global_none(settings: AppSettings) -> None:
    settings.cookies.youtube_mode = CookieMode.NONE
    settings.cookies.bilibili_mode = None
    command = CommandBuilder(settings).build(BILIBILI_URL)
    assert "--cookies-from-browser" not in command
    assert "--cookies" not in command


def test_cookie_modes_do_not_cross_contaminate_sites(settings: AppSettings) -> None:
    settings.cookies.bilibili_mode = CookieMode.FIREFOX
    assert argument_value(
        CommandBuilder(settings).build(BILIBILI_URL), "--cookies-from-browser"
    ) == "firefox"
    assert argument_value(
        CommandBuilder(settings).build(YOUTUBE_URL), "--cookies-from-browser"
    ) == "firefox"
    tiktok = CommandBuilder(settings).build(TIKTOK_URL)
    assert "--cookies-from-browser" not in tiktok
    assert "--cookies" not in tiktok


def test_bilibili_obeys_explicit_proxy(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(
        BILIBILI_URL, proxy_mode=ProxyMode.PROXY
    )
    assert argument_value(command, "--proxy") == settings.network.proxy_url


def test_youtube_can_be_explicitly_forced_direct(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(
        YOUTUBE_URL, proxy_mode=ProxyMode.DIRECT
    )
    assert argument_value(command, "--proxy") == ""


def test_original_best_format_and_mkv_merge(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(YOUTUBE_URL)
    assert argument_value(command, "-f") == "bv*+ba/b"
    assert argument_value(command, "-S") == "res,fps,hdr:12"
    assert argument_value(command, "--merge-output-format") == "mkv"


@pytest.mark.parametrize(
    ("quality", "expected"),
    [
        (QualityPreset.UHD_4K, "bv*[height<=2160]+ba/b[height<=2160]"),
        (QualityPreset.QHD_2K, "bv*[height<=1440]+ba/b[height<=1440]"),
        (QualityPreset.FULL_HD, "bv*[height<=1080]+ba/b[height<=1080]"),
        (QualityPreset.HD, "bv*[height<=720]+ba/b[height<=720]"),
    ],
)
def test_resolution_limit_format_generation(
    settings: AppSettings, quality: QualityPreset, expected: str
) -> None:
    command = CommandBuilder(settings).build(
        YOUTUBE_URL, quality=quality, container=ContainerFormat.MKV
    )
    assert argument_value(command, "-f") == expected


def test_audio_only_command(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(
        YOUTUBE_URL,
        quality=QualityPreset.AUDIO_ONLY,
        container=ContainerFormat.MP3,
    )
    assert "-x" in command
    assert argument_value(command, "--audio-format") == "mp3"
    assert argument_value(command, "--audio-quality") == "0"
    assert "-f" not in command
    assert "--merge-output-format" not in command


def test_cookie_file_is_one_qprocess_argument(settings: AppSettings, tmp_path: Path) -> None:
    cookie_file = tmp_path / "浏览器 Cookie" / "cookies.txt"
    command = CommandBuilder(settings).build(
        BILIBILI_URL,
        cookie_mode=CookieMode.FILE,
        cookie_file=cookie_file,
    )
    assert argument_value(command, "--cookies") == str(cookie_file)


def test_browser_cookie_modes_are_arrays(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(
        BILIBILI_URL, cookie_mode=CookieMode.FIREFOX
    )
    assert argument_value(command, "--cookies-from-browser") == "firefox"


def test_archive_uses_site_specific_path(settings: AppSettings) -> None:
    youtube = CommandBuilder(settings).build(YOUTUBE_URL)
    bilibili = CommandBuilder(settings).build(BILIBILI_URL)
    assert "--no-download-archive" not in youtube
    assert "--no-download-archive" not in bilibili
    assert argument_value(youtube, "--download-archive").endswith(
        "archive_youtube.txt"
    )
    assert argument_value(bilibili, "--download-archive").endswith(
        "archive_bilibili.txt"
    )


def test_force_redownload_disables_archive_for_task(settings: AppSettings) -> None:
    task = DownloadTask(
        url=YOUTUBE_URL,
        site=SiteType.YOUTUBE,
        raw_options={
            "archive_enabled": True,
            "archive_path": str(settings.advanced.archive_path(SiteType.YOUTUBE)),
            "force_redownload": True,
        },
    )

    command = CommandBuilder(settings).build(task)

    assert "--no-download-archive" in command
    assert "--download-archive" not in command


def test_archive_can_be_disabled(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(YOUTUBE_URL, archive_enabled=False)
    assert "--download-archive" not in command


def test_chinese_and_space_output_path_is_not_split(settings: AppSettings) -> None:
    output = r"D:\媒体 下载\周杰伦"
    command = CommandBuilder(settings).build(YOUTUBE_URL, output_directory=output)
    assert argument_value(command, "-P") == output
    assert output in command


def test_single_and_playlist_templates(settings: AppSettings) -> None:
    single = CommandBuilder(settings).build(YOUTUBE_URL)
    playlist = CommandBuilder(settings).build(
        "https://www.youtube.com/playlist?list=PL123",
        task_kind=TaskKind.PLAYLIST,
    )
    assert argument_value(single, "-o") == SINGLE_OUTPUT_TEMPLATE
    assert argument_value(playlist, "-o") == PLAYLIST_OUTPUT_TEMPLATE
    assert "%(title).150B" in PLAYLIST_OUTPUT_TEMPLATE
    assert "%(id)s" in PLAYLIST_OUTPUT_TEMPLATE
    assert "--windows-filenames" in single


def test_machine_progress_and_lifecycle_templates_are_present(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(YOUTUBE_URL)
    # --print implies --quiet in yt-dlp.  Keep both live machine records and
    # human-readable archive-skip output visible to the Downloader.
    assert "--progress" in command
    assert "--no-quiet" in command
    assert argument_value(command, "--progress-template") == PROGRESS_TEMPLATE
    assert PROGRESS_PREFIX in PROGRESS_TEMPLATE
    assert '"progress":%(progress)j' in PROGRESS_TEMPLATE
    assert '"format_id":%(info.format_id|null)j' in PROGRESS_TEMPLATE
    assert "%(info)j" not in PROGRESS_TEMPLATE
    assert "%(playlist_index|null)j" in BEFORE_DOWNLOAD_TEMPLATE
    assert "%(format_id|null)j" in BEFORE_DOWNLOAD_TEMPLATE
    assert "%(filesize|null)j" in BEFORE_DOWNLOAD_TEMPLATE
    assert "%(requested_formats.:.{format_id,filepath,filesize" in BEFORE_DOWNLOAD_TEMPLATE
    assert "%(requested_downloads.:.{format_id,filepath,filesize" in BEFORE_DOWNLOAD_TEMPLATE
    assert "requested_formats.0" not in BEFORE_DOWNLOAD_TEMPLATE
    assert "%(filepath|null)j" in AFTER_MOVE_TEMPLATE
    for canonical_field in (
        "thumbnail",
        "uploader",
        "uploader_id",
        "webpage_url",
        "extractor_key",
        "playlist_id",
    ):
        assert f"%({canonical_field}|null)j" in BEFORE_DOWNLOAD_TEMPLATE
        assert f"%({canonical_field}|null)j" in AFTER_MOVE_TEMPLATE
    print_values = [
        command[index + 1]
        for index, value in enumerate(command[:-1])
        if value == "--print"
    ]
    assert BEFORE_DOWNLOAD_TEMPLATE in print_values
    assert AFTER_MOVE_TEMPLATE in print_values
    assert not any("%(formats)" in value or "%(url)" in value for value in print_values)
    assert command.index("--no-quiet") > max(
        index for index, value in enumerate(command) if value == "--print"
    )


def test_machine_protocol_overrides_custom_quiet(settings: AppSettings) -> None:
    settings.advanced.custom_yt_dlp_args = ["--quiet"]
    command = CommandBuilder(settings).build(YOUTUBE_URL)

    assert command.index("--no-quiet") > command.index("--quiet")


def test_mp4_prefers_compatible_streams_without_recode(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(
        YOUTUBE_URL, container=ContainerFormat.MP4
    )
    selector = argument_value(command, "-f")
    assert "[ext=mp4]" in selector
    assert "ba[ext=m4a]" in selector
    assert argument_value(command, "--merge-output-format") == "mp4"
    assert "--recode-video" not in command


def test_custom_format_is_passed_as_one_argument(settings: AppSettings) -> None:
    selector = "bv*[height<=480]+ba/b[height<=480]"
    command = CommandBuilder(settings).build(
        YOUTUBE_URL,
        quality=QualityPreset.CUSTOM,
        custom_format=selector,
    )
    assert argument_value(command, "-f") == selector


def test_custom_arguments_must_not_be_a_shell_string(settings: AppSettings) -> None:
    with pytest.raises(UnsafeCustomArgumentError):
        CommandBuilder(settings).build(YOUTUBE_URL, custom_args="--limit-rate 1M")
    with pytest.raises(UnsafeCustomArgumentError):
        CommandBuilder(settings).build(YOUTUBE_URL, custom_args=["--exec", "calc.exe"])


@pytest.mark.parametrize(
    "custom_args",
    [
        ["--proxy", "http://example.com:8080"],
        ["--output=elsewhere.%(ext)s"],
        ["--cookies", "cookies.txt"],
        ["https://example.com/extra-video"],
        ["--", "https://example.com/extra-video"],
    ],
)
def test_custom_arguments_cannot_override_owned_policy_or_add_urls(
    settings: AppSettings, custom_args: list[str]
) -> None:
    with pytest.raises(UnsafeCustomArgumentError):
        CommandBuilder(settings).build(YOUTUBE_URL, custom_args=custom_args)


def test_bilibili_obeys_default_direct(settings: AppSettings) -> None:
    settings.network.default_route = ProxyMode.DIRECT
    command = CommandBuilder(settings).build(BILIBILI_URL)

    assert argument_value(command, "--proxy") == ""


def test_qprocess_contract_keeps_program_separate(settings: AppSettings) -> None:
    process_command = CommandBuilder(settings).build_process_command(YOUTUBE_URL)
    assert process_command.program == "yt-dlp"
    assert process_command.arguments[-2:] == ("--", YOUTUBE_URL)
    assert all(isinstance(argument, str) for argument in process_command.arguments)


def test_analysis_command_uses_same_site_routes(settings: AppSettings) -> None:
    builder = CommandBuilder(settings)
    youtube = builder.build_analysis_command(YOUTUBE_URL)
    bilibili = builder.build_analysis_command(BILIBILI_URL)
    assert argument_value(youtube, "--proxy") == settings.network.proxy_url
    assert argument_value(bilibili, "--proxy") == settings.network.proxy_url
    assert "--dump-single-json" in youtube
    assert "--flat-playlist" in youtube
    assert "--skip-download" in youtube


def test_tiktok_download_command_includes_temporary_referer(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(TIKTOK_URL)

    assert argument_value(command, "--referer") == "https://www.tiktok.com/"
    assert "--impersonate" not in command
    assert "--cookies-from-browser" not in command


def test_tiktok_analysis_command_includes_temporary_referer(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build_analysis_command(TIKTOK_URL)

    assert argument_value(command, "--referer") == "https://www.tiktok.com/"
    assert "--impersonate" not in command
    assert "--cookies-from-browser" not in command


def test_youtube_command_does_not_include_tiktok_referer(settings: AppSettings) -> None:
    assert "--referer" not in CommandBuilder(settings).build(YOUTUBE_URL)
    assert "--referer" not in CommandBuilder(settings).build_analysis_command(YOUTUBE_URL)


def test_bilibili_command_does_not_include_tiktok_referer(settings: AppSettings) -> None:
    assert "--referer" not in CommandBuilder(settings).build(BILIBILI_URL)
    assert "--referer" not in CommandBuilder(settings).build_analysis_command(BILIBILI_URL)


def test_generic_command_does_not_include_tiktok_referer(settings: AppSettings) -> None:
    assert "--referer" not in CommandBuilder(settings).build(GENERIC_URL)
    assert "--referer" not in CommandBuilder(settings).build_analysis_command(GENERIC_URL)


def test_spoofed_youtube_hostname_does_not_get_youtube_policy(settings: AppSettings) -> None:
    command = CommandBuilder(settings).build(
        "https://youtube.com.attacker.example/video"
    )
    assert "--cookies-from-browser" not in command
    assert "--sleep-interval" not in command


def test_manual_deno_path_is_forwarded_as_js_runtime(
    settings: AppSettings, tmp_path: Path
) -> None:
    deno_path = tmp_path / "Deno Runtime" / "deno.exe"
    settings.advanced.deno_path = str(deno_path)
    builder = CommandBuilder(settings)

    download = builder.build(YOUTUBE_URL)
    analysis = builder.build_analysis_command(YOUTUBE_URL)

    assert argument_value(download, "--js-runtimes") == f"deno:{deno_path}"
    assert argument_value(analysis, "--js-runtimes") == f"deno:{deno_path}"


def test_url_is_always_last_and_not_shell_quoted(settings: AppSettings) -> None:
    url = "https://example.com/watch?name=%E4%B8%AD%E6%96%87&x=1"
    command = CommandBuilder(settings).build(url)
    assert command[-2:] == ["--", url]
    assert '"' not in command[-1]


@pytest.mark.parametrize(
    "url",
    [
        "https://youtu.be/QJHqqXpmH_I",
        "https://youtu.be/QJHqqXpmH_I?list=PL123",
        "https://www.youtube.com/watch?v=QJHqqXpmH_I",
        "https://www.youtube.com/watch?v=QJHqqXpmH_I&list=PL123",
        "https://music.youtube.com/watch?v=QJHqqXpmH_I&list=RDQJHqqXpmH_I",
    ],
)
def test_youtube_video_urls_default_to_current_video(
    settings: AppSettings, url: str
) -> None:
    assert "--no-playlist" in CommandBuilder(settings).build(url)


def test_pure_youtube_playlist_does_not_force_current_video(
    settings: AppSettings,
) -> None:
    command = CommandBuilder(settings).build(
        "https://www.youtube.com/playlist?list=PL123"
    )

    assert "--no-playlist" not in command


def test_explicit_whole_playlist_scope_overrides_video_url_default(
    settings: AppSettings,
) -> None:
    command = CommandBuilder(settings).build(
        "https://youtu.be/QJHqqXpmH_I?list=RDQJHqqXpmH_I",
        download_scope="playlist",
    )

    assert "--no-playlist" not in command
    assert argument_value(command, "-o") == PLAYLIST_OUTPUT_TEMPLATE


def test_download_scope_has_priority_over_stale_playlist_flag(
    settings: AppSettings,
) -> None:
    playlist = CommandBuilder(settings).build(
        "https://youtu.be/QJHqqXpmH_I?list=PL123",
        download_scope="playlist",
        is_playlist=False,
    )
    current = CommandBuilder(settings).build(
        "https://youtu.be/QJHqqXpmH_I?list=PL123",
        download_scope="current_video",
        is_playlist=True,
    )

    assert argument_value(playlist, "-o") == PLAYLIST_OUTPUT_TEMPLATE
    assert argument_value(current, "-o") == SINGLE_OUTPUT_TEMPLATE


def test_explicit_current_video_scope_adds_no_playlist_to_analysis(
    settings: AppSettings,
) -> None:
    command = CommandBuilder(settings).build_analysis_command(
        "https://www.youtube.com/watch?v=QJHqqXpmH_I&list=PL123",
        download_scope="current_video",
    )

    assert "--no-playlist" in command
