"""Tiny deterministic yt-dlp stand-in used by QProcess integration tests."""

from __future__ import annotations

import json
import sys
import time


def emit(prefix: str, payload: dict[str, object]) -> None:
    print(prefix + json.dumps(payload, ensure_ascii=False), flush=True)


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


def run_long() -> None:
    print("long-running fixture ready", flush=True)
    time.sleep(60)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "single"
    if mode == "analysis-single":
        run_analysis(False)
    elif mode == "analysis-playlist":
        run_analysis(True)
    elif mode == "long":
        run_long()
    else:
        run_download(2 if mode == "playlist" else 1)
