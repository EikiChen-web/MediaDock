from __future__ import annotations

import json

import pytest

from mediadock.core.progress_aggregator import TaskProgressAggregator
from mediadock.core.progress_parser import InfoEvent, ProgressParser, ProgressSnapshot


def _machine(prefix: str, payload: dict) -> str:
    return prefix + json.dumps(payload, ensure_ascii=False)


def test_fragment_fraction_ignores_a_growing_rolling_byte_estimate() -> None:
    parser = ProgressParser()
    before = parser.parse_info(
        _machine(
            "MEDIADOCK_BEFORE:",
            {
                "id": "trace-component",
                "title": "Trace component",
                # The captured single-component run did not expose either
                # requested_* list.  Its top-level format is the real plan.
                "format_id": "trace-401",
                "filepath": None,
                "filesize": None,
                "filesize_approx": None,
                "vcodec": "vp9",
                "acodec": "none",
            },
        )
    )
    assert isinstance(before, InfoEvent)

    aggregator = TaskProgressAggregator()
    aggregator.observe_info(before)
    first = parser.parse_progress(
        _machine(
            "MEDIADOCK_PROGRESS:",
            {
                "status": "downloading",
                "percent": "93.4%",
                "downloaded_bytes": 268_735_848,
                "total_bytes": None,
                "total_bytes_estimate": 287_863_200.83,
                "filename": r"D:\trace\video.webm",
                "fragment_index": 114,
                "fragment_count": 124,
            },
        )
    )
    second = parser.parse_progress(
        _machine(
            "MEDIADOCK_PROGRESS:",
            {
                "status": "downloading",
                "percent": "90.7%",
                "downloaded_bytes": 268_735_848,
                "total_bytes": None,
                "total_bytes_estimate": 296_192_947.2,
                "filename": r"D:\trace\video.webm",
                "fragment_index": 115,
                "fragment_count": 124,
            },
        )
    )
    assert isinstance(first, ProgressSnapshot)
    assert isinstance(second, ProgressSnapshot)
    assert first.percent > second.percent

    aggregated_first = aggregator.aggregate(first)
    aggregated_second = aggregator.aggregate(second)

    assert aggregated_first.percent == pytest.approx(114 / 124 * 100)
    assert aggregated_second.percent == pytest.approx(115 / 124 * 100)
    assert aggregated_second.percent > aggregated_first.percent
    assert aggregated_second.total_bytes_estimate is None


def test_component_finished_is_not_task_merging_until_every_component_finishes() -> None:
    parser = ProgressParser()
    before = parser.parse_info(
        _machine(
            "MEDIADOCK_BEFORE:",
            {
                "requested_downloads": [
                    {"format_id": "video", "filepath": "video.webm", "filesize": 900},
                    {"format_id": "audio", "filepath": "audio.m4a", "filesize": 100},
                ]
            },
        )
    )
    assert isinstance(before, InfoEvent)
    aggregator = TaskProgressAggregator()
    aggregator.observe_info(before)

    video_finished = parser.parse_progress(
        _machine(
            "MEDIADOCK_PROGRESS:",
            {
                "status": "finished",
                "percent": 100,
                "downloaded_bytes": 900,
                "total_bytes": 900,
                "filename": "video.webm",
                "format_id": "video",
            },
        )
    )
    audio_finished = parser.parse_progress(
        _machine(
            "MEDIADOCK_PROGRESS:",
            {
                "status": "finished",
                "percent": 100,
                "downloaded_bytes": 100,
                "total_bytes": 100,
                "filename": "audio.m4a",
                "format_id": "audio",
            },
        )
    )
    assert isinstance(video_finished, ProgressSnapshot)
    assert isinstance(audio_finished, ProgressSnapshot)

    after_video = aggregator.aggregate(video_finished)
    assert after_video.status == "downloading"
    assert after_video.percent == pytest.approx(90.0)

    duplicate_video = aggregator.aggregate(video_finished)
    assert duplicate_video.status == "downloading"
    assert duplicate_video.percent == pytest.approx(90.0)

    after_audio = aggregator.aggregate(audio_finished)
    assert after_audio.status == "merging"
    assert after_audio.percent == pytest.approx(100.0)
    assert after_audio.downloaded_bytes == 1_000


def test_requested_formats_are_used_when_requested_download_slots_are_empty() -> None:
    parser = ProgressParser()
    before = parser.parse_info(
        _machine(
            "MEDIADOCK_BEFORE:",
            {
                "requested_downloads": [{"format_id": None, "filesize": None}],
                "requested_formats": [
                    {"format_id": "video", "filesize_approx": 800},
                    {"format_id": "audio", "filesize_approx": 200},
                ],
            },
        )
    )
    assert isinstance(before, InfoEvent)
    aggregator = TaskProgressAggregator()
    aggregator.observe_info(before)

    assert aggregator.enabled


def test_unknown_rolling_estimate_is_indeterminate_instead_of_frozen_at_99_percent() -> None:
    aggregator = TaskProgressAggregator()
    aggregator.observe_info(
        InfoEvent(
            event="before_dl",
            raw={"format_id": "unknown-size", "vcodec": "avc1", "acodec": "mp4a"},
        )
    )

    first = aggregator.aggregate(
        ProgressSnapshot(
            percent=100.0,
            downloaded_bytes=1_024,
            total_bytes_estimate=1_024,
            raw={"format_id": "unknown-size"},
        )
    )
    second = aggregator.aggregate(
        ProgressSnapshot(
            percent=2.4,
            downloaded_bytes=3_072,
            total_bytes_estimate=126_976,
            raw={"format_id": "unknown-size"},
        )
    )

    assert first.percent is None
    assert second.percent is None
    assert first.total_bytes_estimate is None
    assert second.total_bytes_estimate is None


def test_captured_exact_total_remains_the_denominator_for_sparse_records() -> None:
    aggregator = TaskProgressAggregator()
    aggregator.observe_info(
        InfoEvent(
            event="before_dl",
            raw={"format_id": "single", "vcodec": "avc1", "acodec": "mp4a"},
        )
    )

    first = aggregator.aggregate(
        ProgressSnapshot(
            downloaded_bytes=250,
            total_bytes=1_000,
            raw={"format_id": "single"},
        )
    )
    sparse = aggregator.aggregate(
        ProgressSnapshot(
            percent=99.0,
            downloaded_bytes=500,
            total_bytes_estimate=505,
            raw={"format_id": "single"},
        )
    )

    assert first.percent == pytest.approx(25.0)
    assert sparse.percent == pytest.approx(50.0)
    assert sparse.total_bytes == 1_000
    assert sparse.total_bytes_estimate is None


def test_exact_format_id_wins_over_a_colliding_filename() -> None:
    aggregator = TaskProgressAggregator()
    aggregator.observe_info(
        InfoEvent(
            event="before_dl",
            raw={
                "requested_formats": [
                    {
                        "format_id": "video",
                        "filepath": r"D:\video\same.bin",
                        "filesize": 900,
                    },
                    {
                        "format_id": "audio",
                        "filepath": r"D:\audio\same.bin",
                        "filesize": 100,
                    },
                ]
            },
        )
    )

    result = aggregator.aggregate(
        ProgressSnapshot(
            status="merging",
            downloaded_bytes=100,
            total_bytes=100,
            filename=r"D:\video\same.bin",
            raw={"format_id": "audio"},
        )
    )

    assert result.status == "downloading"
    assert result.percent == pytest.approx(10.0)


def test_unknown_nonempty_component_id_fails_indeterminate_without_mutating_plan() -> None:
    aggregator = TaskProgressAggregator()
    aggregator.observe_info(
        InfoEvent(
            event="before_dl",
            raw={
                "requested_formats": [
                    {"format_id": "video", "filesize": 900},
                    {"format_id": "audio", "filesize": 100},
                ]
            },
        )
    )

    unknown = aggregator.aggregate(
        ProgressSnapshot(
            status="merging",
            downloaded_bytes=50,
            total_bytes=50,
            raw={"format_id": "subtitle"},
        )
    )
    video = aggregator.aggregate(
        ProgressSnapshot(
            status="merging",
            downloaded_bytes=900,
            total_bytes=900,
            raw={"format_id": "video"},
        )
    )

    assert unknown.percent is None
    assert unknown.status == "downloading"
    assert video.percent == pytest.approx(90.0)


def test_combined_top_level_format_uses_one_composite_progress_stream() -> None:
    aggregator = TaskProgressAggregator()
    aggregator.observe_info(
        InfoEvent(
            event="before_dl",
            raw={
                "format_id": "401+140",
                "filesize": 1_200,
                "requested_formats": [
                    {"format_id": "401", "filesize": 1_000},
                    {"format_id": "140", "filesize": 200},
                ],
            },
        )
    )

    halfway = aggregator.aggregate(
        ProgressSnapshot(
            downloaded_bytes=600,
            total_bytes=1_200,
            raw={"format_id": "401+140"},
        )
    )
    finished = aggregator.aggregate(
        ProgressSnapshot(
            status="merging",
            downloaded_bytes=1_200,
            total_bytes=1_200,
            raw={"format_id": "401+140"},
        )
    )

    assert halfway.percent == pytest.approx(50.0)
    assert halfway.raw["_mediadock_aggregation"]["mode"] == "composite"
    assert finished.status == "merging"
    assert finished.percent == pytest.approx(100.0)


def test_all_five_projected_components_must_finish_before_task_merging() -> None:
    components = [
        {"format_id": str(index), "filesize": 100} for index in range(5)
    ]
    aggregator = TaskProgressAggregator()
    aggregator.observe_info(
        InfoEvent(event="before_dl", raw={"requested_formats": components})
    )

    results = [
        aggregator.aggregate(
            ProgressSnapshot(
                status="merging",
                downloaded_bytes=100,
                total_bytes=100,
                raw={"format_id": str(index)},
            )
        )
        for index in range(5)
    ]

    assert [result.percent for result in results] == pytest.approx(
        [20.0, 40.0, 60.0, 80.0, 100.0]
    )
    assert all(result.status == "downloading" for result in results[:-1])
    assert results[-1].status == "merging"


def test_fixed_before_estimates_weight_components_without_using_rolling_estimates() -> None:
    aggregator = TaskProgressAggregator()
    aggregator.observe_info(
        InfoEvent(
            event="before_dl",
            raw={
                "requested_formats": [
                    {"format_id": "video", "filesize_approx": 800},
                    {"format_id": "audio", "filesize_approx": 200},
                ]
            },
        )
    )

    video_unknown = aggregator.aggregate(
        ProgressSnapshot(
            percent=99.0,
            downloaded_bytes=500,
            total_bytes_estimate=505,
            raw={"format_id": "video"},
        )
    )
    video_finished = aggregator.aggregate(
        ProgressSnapshot(status="merging", downloaded_bytes=800, raw={"format_id": "video"})
    )
    audio_unknown = aggregator.aggregate(
        ProgressSnapshot(
            percent=5.0,
            downloaded_bytes=10,
            total_bytes_estimate=200,
            raw={"format_id": "audio"},
        )
    )
    audio_finished = aggregator.aggregate(
        ProgressSnapshot(status="merging", downloaded_bytes=200, raw={"format_id": "audio"})
    )

    assert video_unknown.percent == pytest.approx(50.0)
    assert video_finished.percent == pytest.approx(80.0)
    assert audio_unknown.percent == pytest.approx(81.0)
    assert audio_finished.percent == pytest.approx(100.0)
