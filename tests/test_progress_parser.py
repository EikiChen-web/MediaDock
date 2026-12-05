from __future__ import annotations

import json

import pytest

from mediadock.core.progress_parser import (
    AFTER_PREFIX,
    BEFORE_PREFIX,
    PROGRESS_PREFIX,
    InfoEvent,
    ProgressParser,
    ProgressSnapshot,
    sanitize_log_line,
)


def machine_line(**values: object) -> str:
    return PROGRESS_PREFIX + json.dumps(values, ensure_ascii=False)


def test_parses_machine_progress_with_numeric_fields() -> None:
    event = ProgressParser().parse_line(
        machine_line(
            status="downloading",
            percent=" 42.5%",
            downloaded_bytes=4_250,
            total_bytes=10_000,
            total_bytes_estimate=None,
            speed=1_048_576,
            eta=8,
            filename=r"G:\中文 目录\video.part",
            fragment_index=3,
            fragment_count=10,
        )
    )

    assert isinstance(event, ProgressSnapshot)
    assert event.percent == pytest.approx(42.5)
    assert event.downloaded_bytes == 4_250
    assert event.effective_total_bytes == 10_000
    assert event.speed == pytest.approx(1_048_576)
    assert event.eta == 8
    assert event.fragment_index == 3
    assert event.filename.endswith("video.part")


def test_missing_total_and_na_percent_are_indeterminate() -> None:
    event = ProgressParser().parse_progress(
        machine_line(
            status="downloading",
            percent="NA",
            downloaded_bytes=900,
            total_bytes="NA",
            total_bytes_estimate=None,
        )
    )

    assert event is not None
    assert event.percent is None
    assert event.indeterminate is True
    assert event.downloaded_bytes == 900


def test_legacy_quoted_na_is_missing_for_string_fields() -> None:
    event = ProgressParser().parse_info(
        'MEDIADOCK_AFTER:{"id":"NA","title":"NA",'
        '"filepath":"NA","resolution":"NA","playlist_index":"NA",'
        '"n_entries":"NA"}'
    )

    assert event is not None
    assert event.video_id == ""
    assert event.title == ""
    assert event.filepath == ""
    assert event.resolution == ""
    assert event.playlist_index is None
    assert event.playlist_count is None


def test_real_trace_bare_na_progress_is_not_dropped() -> None:
    """The project yt-dlp emits bare NA in its hand-built JSON template."""

    line = (
        'MEDIADOCK_PROGRESS:{"status":"downloading","percent":"1.7%",'
        '"downloaded_bytes":31744,"total_bytes":NA,'
        '"total_bytes_estimate":1904640,"speed":4397.8849,"eta":13.0862,'
        '"filename":"D:\\\\Codex\\\\MediaDock\\\\.data\\\\downloads\\\\trace.mp4",'
        '"fragment_index":0,"fragment_count":124}'
    )

    event = ProgressParser().parse_progress(line)

    assert event is not None
    assert event.percent == pytest.approx(1.7)
    assert event.downloaded_bytes == 31744
    assert event.total_bytes is None
    assert event.effective_total_bytes == 1_904_640
    assert event.speed == pytest.approx(4397.8849)
    assert event.eta == 13


def test_ytdlp_overall_progress_json_mapping_is_consumed() -> None:
    """Capture the strict object emitted by the verified ``%(progress)j`` form."""

    line = (
        'MEDIADOCK_PROGRESS:{"status":"downloading","downloaded_bytes":1024,'
        '"total_bytes":2848208,"filename":"D:\\\\x.mp4","eta":6,'
        '"speed":453151.2,"_percent":0.0359,"_percent_str":"  0.0%",'
        '"ctx_id":null}'
    )

    event = ProgressParser().parse_progress(line)

    assert event is not None
    assert event.percent == pytest.approx(0.0)
    assert event.downloaded_bytes == 1024
    assert event.effective_total_bytes == 2_848_208
    assert event.speed == pytest.approx(453151.2)
    assert event.eta == 6


def test_wrapped_progress_mapping_preserves_safe_component_identity() -> None:
    line = (
        'MEDIADOCK_PROGRESS:{"progress":{"status":"downloading",'
        '"downloaded_bytes":1024,"total_bytes":2048,"tmpfilename":"x.part",'
        '"filename":"x.webm","_percent_str":"50.0%"},"format_id":"401"}'
    )

    event = ProgressParser().parse_progress(line)

    assert event is not None
    assert event.percent == pytest.approx(50.0)
    assert event.filename == "x.webm"
    assert event.raw["format_id"] == "401"


def test_ytdlp_per_field_null_info_json_is_strict_and_consumed() -> None:
    line = (
        'MEDIADOCK_BEFORE:{"id":"sample-5s","title":"sample-5s",'
        '"filepath":null,"resolution":null,"vcodec":null,"acodec":null,'
        '"ext":"mp4","playlist_index":null,"n_entries":null}'
    )
    payload = json.loads(line.split(":", 1)[1])
    event = ProgressParser().parse_info(line)

    assert payload["filepath"] is None
    assert payload["playlist_index"] is None
    assert event is not None
    assert event.filepath == ""
    assert event.playlist_index is None
    assert event.playlist_count is None


def test_real_trace_bare_na_speed_and_eta_are_missing_values() -> None:
    line = (
        'MEDIADOCK_PROGRESS:{"status":"downloading","percent":"25.0%",'
        '"downloaded_bytes":250,"total_bytes":NA,'
        '"total_bytes_estimate":1000,"speed":NA,"eta":NA,'
        '"filename":"D:\\\\Codex\\\\MediaDock\\\\.data\\\\downloads\\\\trace.mp4",'
        '"fragment_index":2,"fragment_count":4}'
    )

    event = ProgressParser().parse_progress(line)

    assert event is not None
    assert event.percent == pytest.approx(25.0)
    assert event.total_bytes is None
    assert event.speed is None
    assert event.eta is None


@pytest.mark.parametrize(
    ("prefix", "expected_event", "expected_filepath"),
    [
        (
            "MEDIADOCK_BEFORE:",
            "before_dl",
            "",
        ),
        (
            "MEDIADOCK_AFTER:",
            "after_move",
            r"D:\Codex\MediaDock\.data\downloads\trace.mp4",
        ),
    ],
)
def test_real_trace_info_bare_na_fields_are_tolerated(
    prefix: str, expected_event: str, expected_filepath: str
) -> None:
    filepath = "NA" if not expected_filepath else json.dumps(expected_filepath)
    line = (
        f'{prefix}{{"id":"p0-bare-na","title":"Trace shaped fixture",'
        f'"filepath":{filepath},"resolution":"1920x1080",'
        '"vcodec":"avc1.64002A","acodec":"mp4a.40.2",'
        '"ext":"mp4","playlist_index":NA,"n_entries":NA}'
    )

    event = ProgressParser().parse_info(line)

    assert event is not None
    assert event.event == expected_event
    assert event.filepath == expected_filepath
    assert event.playlist_index is None
    assert event.playlist_count is None


def test_bare_na_normalization_does_not_change_quoted_text() -> None:
    line = (
        'MEDIADOCK_AFTER:{"id":"p0-bare-na","title":"NA in a filename",'
        '"filepath":NA,"playlist_index":NA,"n_entries":NA}'
    )

    event = ProgressParser().parse_info(line)

    assert event is not None
    assert event.title == "NA in a filename"
    assert event.filepath == ""


def test_percent_can_be_calculated_from_estimated_total() -> None:
    event = ProgressParser().parse_progress(
        machine_line(downloaded_bytes=250, total_bytes_estimate=1000)
    )

    assert event is not None
    assert event.percent == pytest.approx(25)
    assert event.effective_total_bytes == 1000


def test_playlist_and_fragment_progress_are_preserved() -> None:
    event = ProgressParser().parse_progress(
        machine_line(
            status="downloading",
            playlist_index=2,
            n_entries=7,
            fragment_index=4,
            fragment_count=12,
        )
    )

    assert event is not None
    assert event.playlist_index == 2
    assert event.playlist_count == 7
    assert event.fragment_index == 4
    assert event.fragment_count == 12


def test_finished_download_enters_merging_phase() -> None:
    event = ProgressParser().parse_progress(machine_line(status="finished", percent=100))

    assert event is not None
    assert event.status == "merging"
    assert event.percent == 100


def test_after_move_info_contains_final_path() -> None:
    payload = {
        "id": "abc123",
        "title": "测试标题",
        "filepath": r"C:\Users\Alex\Downloads\作者\测试标题 [abc123].mkv",
        "resolution": "3840x2160",
        "vcodec": "vp9",
        "ext": "mkv",
        "playlist_index": 2,
        "n_entries": 5,
    }
    event = ProgressParser().parse_line(AFTER_PREFIX + json.dumps(payload, ensure_ascii=False))

    assert isinstance(event, InfoEvent)
    assert event.event == "after_move"
    assert event.video_id == "abc123"
    assert event.filepath.endswith(".mkv")
    assert event.playlist_count == 5


def test_info_event_normalizes_canonical_download_metadata() -> None:
    payload = {
        "id": "canonical-id",
        "title": "Canonical title",
        "thumbnail": "https://images.example.test/canonical.jpg",
        "uploader": "Canonical uploader",
        "uploader_id": "canonical-channel",
        "duration": 42,
        "webpage_url": "https://example.com/watch/canonical-id",
        "extractor_key": "Generic",
        "playlist_id": "playlist-1",
        "playlist_index": 3,
        "n_entries": 8,
    }

    event = ProgressParser().parse_line(
        BEFORE_PREFIX + json.dumps(payload, ensure_ascii=False)
    )

    assert isinstance(event, InfoEvent)
    assert event.media_id == "canonical-id"
    assert event.thumbnail_url.endswith("canonical.jpg")
    assert event.uploader == "Canonical uploader"
    assert event.uploader_id == "canonical-channel"
    assert event.duration == pytest.approx(42)
    assert event.webpage_url.endswith("canonical-id")
    assert event.site == "generic"
    assert event.playlist_id == "playlist-1"
    assert event.playlist_index == 3
    assert event.is_playlist is True


def test_tolerates_key_value_fallback_and_human_speed() -> None:
    event = ProgressParser().parse_progress(
        "prefix "
        + PROGRESS_PREFIX
        + "status=downloading|percent=12.5%|downloaded_bytes=128|speed=2.5MiB/s|eta=00:01:30"
    )

    assert event is not None
    assert event.percent == pytest.approx(12.5)
    assert event.speed == pytest.approx(2.5 * 1024**2)
    assert event.eta == 90


def test_non_machine_line_is_ignored() -> None:
    assert ProgressParser().parse_line("[download] Destination: ordinary text") is None


def test_log_redaction_removes_signed_url_cookie_and_authorization() -> None:
    line = (
        "GET https://rr1---sn.example.googlevideo.com/videoplayback?expire=1&sig=secret "
        "Authorization: Bearer abc Cookie: SID=secret"
    )
    safe = sanitize_log_line(line)

    assert "secret" not in safe
    assert "abc" not in safe
    assert "googlevideo.com/[REDACTED_MEDIA_URL]" in safe
    assert "Cookie: [REDACTED]" in safe
