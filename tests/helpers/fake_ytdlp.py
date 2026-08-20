"""Tiny deterministic yt-dlp stand-in used by QProcess integration tests."""

from __future__ import annotations

import json
import sys
import time
from typing import TextIO


def emit(prefix: str, payload: dict[str, object]) -> None:
    print(prefix + json.dumps(payload, ensure_ascii=False), flush=True)


def emit_to(
    stream: TextIO,
    prefix: str,
    payload: dict[str, object] | str,
    terminator: str,
) -> None:
    body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    stream.buffer.write((prefix + body + terminator).encode("utf-8"))
    stream.buffer.flush()


def media_info(index: int, total: int) -> dict[str, object]:
    return {
        "id": f"demo-{index}",
        "title": f"模拟条目 {index}",
        "filepath": rf"G:\模拟下载\{index:03d} - 模拟条目.mkv",
        "resolution": "1920x1080",
        "vcodec": "avc1",
        "acodec": "aac",
        "ext": "mkv",
        "playlist_index": index,
        "n_entries": total,
    }


def run_download(total: int) -> None:
    for index in range(1, total + 1):
        info = media_info(index, total)
        emit("MEDIADOCK_BEFORE:", info)
        emit(
            "MEDIADOCK_PROGRESS:",
            {
                "status": "downloading",
                "percent": "50.0%",
                "downloaded_bytes": 512,
                "total_bytes": 1024,
                "total_bytes_estimate": None,
                "speed": 256000,
                "eta": 2,
                "filename": info["filepath"],
                "fragment_index": 1,
                "fragment_count": 2,
                "playlist_index": index,
                "n_entries": total,
            },
        )
        time.sleep(0.02)
        emit("MEDIADOCK_PROGRESS:", {"status": "finished", "percent": "100%"})
        emit("MEDIADOCK_AFTER:", info)


def run_analysis(playlist: bool) -> None:
    payload: dict[str, object] = {
        "id": "demo",
        "title": "模拟播放列表" if playlist else "模拟单视频",
        "extractor": "generic",
        "extractor_key": "Generic",
        "uploader": "MediaDock Test",
        "thumbnail": "",
        "duration": 62,
        "webpage_url": "https://example.com/demo",
        "formats": [{"format_id": "1080", "height": 1080, "ext": "mp4"}],
    }
    if playlist:
        payload["_type"] = "playlist"
        payload["entries"] = [
            {"id": "one", "title": "条目一"},
            {"id": "two", "title": "条目二"},
        ]
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def run_stream_progress() -> None:
    """Exercise both yt-dlp output channels and every supported delimiter."""

    info = media_info(1, 1)
    emit_to(sys.stdout, "MEDIADOCK_BEFORE:", info, "\r\n")
    emit_to(
        sys.stdout,
        "MEDIADOCK_PROGRESS:",
        {
            "status": "downloading",
            "percent": "10%",
            "downloaded_bytes": 100,
            "total_bytes": 1000,
            "speed": 100_000,
            "eta": 9,
            "channel": "stdout",
        },
        "\r",
    )
    time.sleep(0.03)
    emit_to(
        sys.stderr,
        "MEDIADOCK_PROGRESS:",
        {
            "status": "downloading",
            "percent": "25%",
            "downloaded_bytes": 250,
            "total_bytes": 1000,
            "speed": 125_000,
            "eta": 6,
            "channel": "stderr",
        },
        "\n",
    )
    time.sleep(0.03)
    emit_to(sys.stderr, "MEDIADOCK_PROGRESS:", "{malformed-json", "\r\n")
    emit_to(
        sys.stdout,
        "MEDIADOCK_PROGRESS:",
        {
            "status": "downloading",
            "percent": "NA",
            "downloaded_bytes": 500,
            "total_bytes": None,
            "total_bytes_estimate": 1000,
            "channel": "stdout",
        },
        "\r\n",
    )
    time.sleep(0.03)
    emit_to(
        sys.stderr,
        "MEDIADOCK_PROGRESS:",
        {
            "status": "downloading",
            "percent": "75%",
            "downloaded_bytes": 750,
            "total_bytes": 1000,
            "channel": "stderr",
        },
        "\r",
    )
    time.sleep(0.03)
    emit_to(
        sys.stdout,
        "MEDIADOCK_PROGRESS:",
        {"status": "finished", "percent": "100%", "channel": "stdout"},
        "\n",
    )
    emit_to(sys.stdout, "MEDIADOCK_AFTER:", info, "\r\n")


def run_timed_bare_na() -> None:
    """Replay the real yt-dlp machine protocol, including bare ``NA`` values.

    The production trace showed yt-dlp flushing progress records over a long
    download rather than batching them at process exit.  Keep this helper
    deliberately byte-shaped like that trace: the JSON object is hand-built so
    unavailable fields are the invalid-but-real bare ``NA`` token, and records
    alternate channels and line endings.
    """

    filepath = r"D:\Codex\MediaDock\.data\downloads\Trace\trace-shaped [p0-bare-na].mp4"
    quoted_path = json.dumps(filepath, ensure_ascii=False)
    before = (
        '{"id":"p0-bare-na","title":"Trace shaped fixture",'
        '"filepath":NA,"resolution":"1920x1080",'
        '"vcodec":"avc1.64002A","acodec":"mp4a.40.2",'
        '"ext":"mp4","playlist_index":NA,"n_entries":NA}'
    )
    after = (
        '{"id":"p0-bare-na","title":"Trace shaped fixture",'
        f'"filepath":{quoted_path},"resolution":"1920x1080",'
        '"vcodec":"avc1.64002A","acodec":"mp4a.40.2",'
        '"ext":"mp4","playlist_index":NA,"n_entries":NA}'
    )

    emit_to(sys.stdout, "MEDIADOCK_BEFORE:", before, "\r\n")
    records = (
        (
            sys.stdout,
            '{"status":"downloading","percent":"10.0%",'
            '"downloaded_bytes":100,"total_bytes":NA,'
            '"total_bytes_estimate":1000,"speed":100000,"eta":9,'
            f'"filename":{quoted_path},"fragment_index":1,"fragment_count":4}}',
            "\n",
        ),
        (
            sys.stderr,
            '{"status":"downloading","percent":"25.0%",'
            '"downloaded_bytes":250,"total_bytes":NA,'
            '"total_bytes_estimate":1000,"speed":NA,"eta":NA,'
            f'"filename":{quoted_path},"fragment_index":2,"fragment_count":4}}',
            "\r",
        ),
        (
            sys.stdout,
            '{"status":"downloading","percent":"50.0%",'
            '"downloaded_bytes":500,"total_bytes":NA,'
            '"total_bytes_estimate":1000,"speed":125000,"eta":6,'
            f'"filename":{quoted_path},"fragment_index":3,"fragment_count":4}}',
            "\r\n",
        ),
        (
            sys.stderr,
            '{"status":"downloading","percent":"75.0%",'
            '"downloaded_bytes":750,"total_bytes":NA,'
            '"total_bytes_estimate":1000,"speed":125000,"eta":3,'
            f'"filename":{quoted_path},"fragment_index":4,"fragment_count":4}}',
            "\n",
        ),
    )
    for stream, body, terminator in records:
        emit_to(stream, "MEDIADOCK_PROGRESS:", body, terminator)
        # Keep every flush in the same 200-500 ms window as the forensic trace.
        time.sleep(0.3)

    finished = (
        '{"status":"finished","percent":"100.0%",'
        '"downloaded_bytes":1000,"total_bytes":1000,'
        '"total_bytes_estimate":NA,"speed":125000,"eta":NA,'
        f'"filename":{quoted_path},"fragment_index":NA,"fragment_count":NA}}'
    )
    emit_to(sys.stdout, "MEDIADOCK_PROGRESS:", finished, "\r\n")
    emit_to(sys.stdout, "MEDIADOCK_AFTER:", after, "\n")


def run_two_stage_components() -> None:
    """Emit the video-then-audio lifecycle selected by ``bv*+ba``.

    Sizes are deliberately asymmetric so the integration test can distinguish
    byte weighting from equal phase weighting.  Each component has its own
    yt-dlp ``finished`` progress record; only the child process exit represents
    the end of the whole task.
    """

    video = r"D:\MediaDock Regression\two-stage.f401.webm"
    audio = r"D:\MediaDock Regression\two-stage.f140.m4a"
    final = r"D:\MediaDock Regression\two-stage.mkv"
    info = {
        "id": "two-stage",
        "title": "Two-stage component fixture",
        "filepath": final,
        "resolution": "3840x2160",
        "vcodec": "vp09.00.50.08",
        "acodec": "opus",
        "ext": "mkv",
        "playlist_index": None,
        "n_entries": None,
        "format_id": "401+140",
        "requested_formats": [
            {
                "format_id": "401",
                "filepath": video,
                "filesize": 1_000,
                "filesize_approx": None,
                "vcodec": "vp09.00.50.08",
                "acodec": "none",
            },
            {
                "format_id": "140",
                "filepath": audio,
                "filesize": 200,
                "filesize_approx": None,
                "vcodec": "none",
                "acodec": "mp4a.40.2",
            },
        ],
    }
    emit("MEDIADOCK_BEFORE:", info)

    stages = (
        (video, "401", 1_000, 0, "0.0%"),
        (video, "401", 1_000, 500, "50.0%"),
        (video, "401", 1_000, 1_000, "100.0%"),
        (audio, "140", 200, 0, "0.0%"),
        (audio, "140", 200, 100, "50.0%"),
        (audio, "140", 200, 200, "100.0%"),
    )
    for index, (filename, format_id, total, downloaded, percent) in enumerate(stages):
        component_finished = index in {2, 5}
        emit(
            "MEDIADOCK_PROGRESS:",
            {
                "progress": {
                    "status": "finished" if component_finished else "downloading",
                    "_percent_str": percent,
                    "downloaded_bytes": downloaded,
                    "total_bytes": total,
                    "total_bytes_estimate": None,
                    "speed": 100,
                    "eta": max(0, (total - downloaded) // 100),
                    "filename": filename,
                    "tmpfilename": filename + ".part" if not component_finished else None,
                    "fragment_index": None,
                    "fragment_count": None,
                },
                "format_id": format_id,
            },
        )
        time.sleep(0.03)

    emit("MEDIADOCK_AFTER:", {**info, "requested_formats": []})


def run_long() -> None:
    print("long-running fixture ready", flush=True)
    time.sleep(60)


def run_archive_skip() -> None:
    print(
        "[download] demo-id: has already been recorded in the archive",
        file=sys.stderr,
        flush=True,
    )


def run_silent_success() -> None:
    return


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "single"
    if mode == "analysis-single":
        run_analysis(False)
    elif mode == "analysis-playlist":
        run_analysis(True)
    elif mode == "long":
        run_long()
    elif mode == "stream-progress":
        run_stream_progress()
    elif mode == "timed-bare-na":
        run_timed_bare_na()
    elif mode == "two-stage-components":
        run_two_stage_components()
    elif mode == "archive-skip":
        run_archive_skip()
    elif mode == "silent-success":
        run_silent_success()
    else:
        run_download(2 if mode == "playlist" else 1)
