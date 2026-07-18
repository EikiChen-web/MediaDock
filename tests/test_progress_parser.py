from __future__ import annotations

import json

import pytest

from mediadock.core.progress_parser import (
    AFTER_PREFIX,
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
        "filepath": r"G:\YouTube\作者\测试标题 [abc123].mkv",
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
