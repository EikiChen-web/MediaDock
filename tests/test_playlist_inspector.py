from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from mediadock.core.command_builder import CommandBuilder, argument_value
from mediadock.core.playlist import canonical_single_video_url, normalize_playlist_payload
from mediadock.core.process_manager import ProcessSpec
from mediadock.models.enums import TaskKind
from mediadock.models.settings import AppSettings
from mediadock.models.task import DownloadTask
from mediadock.services.playlist_analysis_service import PlaylistAnalysisService
from mediadock.ui.backend import AppBackend
from mediadock.ui.playlist_model import PlaylistEntryModel


HELPER = Path(__file__).parent / "helpers" / "fake_ytdlp.py"


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def wait_for_signal(start, connect, timeout_ms: int = 5000):
    loop = QEventLoop()
    received: list[tuple] = []

    def done(*args):
        received.append(args)
        loop.quit()

    connect(done)
    QTimer.singleShot(timeout_ms, loop.quit)
    start()
    loop.exec()
    return received


def playlist_payload() -> dict:
    return {
        "_type": "playlist",
        "id": "PL123",
        "title": "测试播放列表",
        "uploader": "测试频道",
        "webpage_url": "https://www.youtube.com/playlist?list=PL123",
        "n_entries": 3,
        "entries": [
            {
                "id": "AAA",
                "title": "第一首",
                "duration": 300,
                "uploader": "测试频道",
                "uploader_id": "UC123",
                "playlist_index": 1,
                "webpage_url": "https://www.youtube.com/watch?v=AAA&list=PL123&index=1",
                "thumbnail": "https://img.example/AAA.jpg",
            },
            {"id": "BBB", "title": "第二首", "playlist_index": 2},
            {"id": "CCC", "title": "第三首", "playlist_index": 3},
        ],
    }


def test_flat_playlist_payload_preserves_metadata_and_order() -> None:
    result = normalize_playlist_payload(playlist_payload())

    assert result.playlist_id == "PL123"
    assert result.title == "测试播放列表"
    assert result.uploader == "测试频道"
    assert result.total_entries == 3
    assert [entry.media_id for entry in result.entries] == ["AAA", "BBB", "CCC"]
    assert [entry.playlist_index for entry in result.entries] == [1, 2, 3]
    assert result.entries[0].thumbnail_url.endswith("AAA.jpg")
    assert result.entries[0].duration == 300

    url = canonical_single_video_url("AAA", result.entries[0].webpage_url)
    query = parse_qs(urlsplit(url).query)
    assert url == "https://www.youtube.com/watch?v=AAA"
    assert query == {"v": ["AAA"]}


def test_unavailable_entries_are_safe_and_not_selectable() -> None:
    payload = playlist_payload()
    payload["entries"] = [
        payload["entries"][0],
        None,
        {"id": "private", "availability": "private", "reason": "需要登录"},
    ]
    result = normalize_playlist_payload(payload)

    assert len(result.entries) == 3
    assert result.entries[1].title == "不可用条目"
    assert result.entries[1].selectable is False
    assert result.entries[2].title == "不可用条目"
    assert result.entries[2].selectable is False


def test_explicit_playlist_command_is_flat_and_does_not_force_current_video() -> None:
    settings = AppSettings()
    command = CommandBuilder(settings).build_playlist_analysis_command(
        "https://www.youtube.com/watch?v=AAA&list=PL123"
    )

    assert "--dump-single-json" in command
    assert "--flat-playlist" in command
    assert "--skip-download" in command
    assert argument_value(command, "--extractor-args") == "youtubetab:skip=authcheck"
    assert "--no-playlist" not in command
    assert command[-2:] == ["--", "https://www.youtube.com/watch?v=AAA&list=PL123"]


def test_playlist_authcheck_override_stays_out_of_normal_video_paths() -> None:
    settings = AppSettings()
    url = "https://www.youtube.com/watch?v=AAA&list=PL123"
    playlist = CommandBuilder(settings).build_playlist_analysis_command(url)
    analysis = CommandBuilder(settings).build_analysis_command(url)
    download = CommandBuilder(settings).build(url)

    assert "--extractor-args" in playlist
    assert "--extractor-args" not in analysis
    assert "--extractor-args" not in download
    assert "--no-playlist" in analysis
    assert "--no-playlist" in download


def test_rd_mix_keeps_warning_and_uses_playlist_discovery_override() -> None:
    settings = AppSettings()
    url = "https://youtu.be/5Jja39-69G8?list=RD5Jja39-69G8"
    result = normalize_playlist_payload(
        {
            "_type": "playlist",
            "id": "RD5Jja39-69G8",
            "title": "动态合辑",
            "entries": [{"id": "5Jja39-69G8", "title": "第一条"}],
        },
        source_url=url,
    )
    command = CommandBuilder(settings).build_playlist_analysis_command(url)

    assert result.is_mix is True
    assert "动态 Mix" in result.warning
    assert argument_value(command, "--extractor-args") == "youtubetab:skip=authcheck"


def test_playlist_service_runs_one_flat_extraction(qapp: QApplication) -> None:
    service = PlaylistAnalysisService(sys.executable)
    failures: list[tuple] = []
    service.analysisFailed.connect(lambda *args: failures.append(args))
    completed = wait_for_signal(
        lambda: service.analyze(
            "https://www.youtube.com/playlist?list=PLTEST",
            command=ProcessSpec.create(sys.executable, [str(HELPER), "analysis-playlist"]),
        ),
        service.analysisCompleted.connect,
    )

    assert completed
    assert failures == []
    result = completed[0][0]
    assert result["playlist_id"] == "PLTEST"
    assert result["total_entries"] == 2
    assert [entry["media_id"] for entry in result["entries"]] == ["one", "two"]
    service.close()


def test_playlist_service_exposes_authcheck_as_playlist_read_failure(
    qapp: QApplication,
) -> None:
    service = PlaylistAnalysisService(sys.executable)
    code, message, raw = service._classify_failure(
        "ERROR: [youtube:tab] RD123: Playlists that require authentication "
        'may not extract correctly; pass "--extractor-args '
        'youtubetab:skip=authcheck" to skip this check'
    )

    assert code == "playlist_authcheck"
    assert message.startswith("播放列表读取失败")
    assert "authcheck" in raw
    service.close()


def test_playlist_model_selection_search_and_range(qapp: QApplication) -> None:
    model = PlaylistEntryModel()
    entries = normalize_playlist_payload(playlist_payload()).to_dict()["entries"]
    model.set_entries(entries)

    assert model.rowCount() == 3
    model.selectAll()
    assert model.selectedCount == 3
    model.setSearchText("第二")
    assert model.rowCount() == 1
    assert model.selectedCount == 3
    model.clearSelection()
    model.setSearchText("")
    model.selectRange(1, 2)
    assert model.selectedCount == 2
    assert [entry["playlist_index"] for entry in model.selected_entries()] == [1, 2]
    model.invertSelection()
    assert model.selectedCount == 1
    assert model.selected_entries()[0]["playlist_index"] == 3


def test_large_playlist_model_does_not_create_entry_processes(qapp: QApplication) -> None:
    entries = [
        {"id": f"video-{index}", "title": f"视频 {index}", "playlist_index": index}
        for index in range(1, 501)
    ]
    result = normalize_playlist_payload(
        {
            "playlist_id": "PL500",
            "title": "500 条",
            "n_entries": 500,
            "entries": entries,
        }
    )
    model = PlaylistEntryModel()
    model.set_entries(result.to_dict()["entries"])

    assert result.total_entries == 500
    assert model.rowCount() == 500
    assert model.selectedCount == 0


def _make_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppBackend:
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "用户数据"))
    backend = AppBackend()
    backend._diagnostics.run = lambda _settings: None  # type: ignore[method-assign]
    monkeypatch.setattr(backend._thumbnail_cache, "fetch", lambda _url: None)
    return backend


def test_batch_selection_creates_independent_single_tasks_with_context(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = _make_backend(tmp_path, monkeypatch)
    backend.setCurrentDownloadDirectory(str(tmp_path / "当前目录"))
    backend._playlist_result = normalize_playlist_payload(playlist_payload()).to_dict()
    backend._playlist_model.set_result(backend._playlist_result)
    backend._playlist_model.setSelected("0", True)
    backend._playlist_model.setSelected("2", True)

    backend.enqueuePlaylistSelection(
        False,
        "最高 1080p",
        "MP4",
        str(tmp_path / "当前目录"),
        False,
        "auto",
        "",
    )
    tasks = backend._queue.tasks

    assert len(tasks) == 2
    assert [task["playlist_index"] for task in tasks] == [1, 3]
    assert all(task["playlist_id"] == "PL123" for task in tasks)
    assert all(task["kind"] == TaskKind.SINGLE.value for task in tasks)
    assert all("list=" not in task["url"] and "index=" not in task["url"] for task in tasks)
    assert all(task["output_path"] == str(tmp_path / "当前目录") for task in tasks)
    assert backend._settings_service.load_model(reload=True).transfers["video"]["last_download_directory"] == str(tmp_path / "当前目录")
    assert all(task["quality"] == "1080p" and task["container"] == "mp4" for task in tasks)
    assert all(task["raw_options"]["playlist_context"]["playlist_id"] == "PL123" for task in tasks)
    assert all(task["raw_options"]["download_scope"] == "current_video" for task in tasks)
    assert all(
        "--no-playlist"
        in CommandBuilder(backend._settings_model).build(DownloadTask.from_dict(task))
        for task in tasks
    )
    persisted = backend._database.get_task(tasks[0]["id"])
    assert persisted is not None
    assert persisted["playlist_id"] == "PL123"
    assert persisted["playlist_index"] == 1
    assert DownloadTask.from_dict(persisted).playlist_id == "PL123"
    backend.prepareExit()


def test_stale_playlist_result_cannot_replace_newer_or_closed_inspector(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = _make_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(backend._playlist_analyzer, "analyze", lambda *args, **kwargs: None)
    url_a = "https://www.youtube.com/playlist?list=PLA"
    url_b = "https://www.youtube.com/playlist?list=PLB"

    backend.openPlaylistInspector(url_a)
    request_a = backend._playlist_active_request
    backend.openPlaylistInspector(url_b)
    request_b = backend._playlist_active_request
    assert request_a is not None and request_b is not None

    backend._playlist_active_request = request_a
    backend._playlist_analysis_completed({"title": "A", "entries": [], "total_entries": 0})
    assert backend.playlistAnalysisResult == {}

    backend._playlist_active_request = request_b
    backend._playlist_analysis_completed({"title": "B", "entries": [], "total_entries": 0})
    assert backend.playlistAnalysisResult["title"] == "B"

    backend.closePlaylistInspector()
    backend._playlist_active_request = request_a
    backend._playlist_analysis_completed({"title": "late A", "entries": [], "total_entries": 0})
    assert backend.playlistAnalysisResult == {}
    assert backend.playlistInspectorOpen is False
    backend.prepareExit()
