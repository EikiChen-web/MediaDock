"""R18 scoped ThumbnailCache cleanup (R25) and workspace-scoped diagnostics tests."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import time

from PySide6.QtCore import QObject, QUrl
from PySide6.QtNetwork import QNetworkCacheMetaData
from PySide6.QtQml import QQmlApplicationEngine

from mediadock.app import dispose_qml_engine
from mediadock.services.diagnostics import SystemDiagnostics
from mediadock.services.thumbnail_cache import ThumbnailCache
from mediadock.ui.task_model import TaskListModel
from test_aria2_ui import ROOT, backend as ui_backend, qapp  # noqa: F401


def _wait_qt(qapp, condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("Qt condition timed out")


def test_thumbnail_cache_scoped_clear_preserves_user_and_db_files(qapp, tmp_path):
    data_dir = tmp_path / "data"
    cache = ThumbnailCache(str(data_dir / "cache"))
    thumb_dir = cache.cache_path
    net_dir = cache.network_cache_path
    net_dir.mkdir(parents=True, exist_ok=True)

    # Owned cache files (64-hex + image extension) and real QNetworkDiskCache entry.
    owned1 = thumb_dir / ("a" * 64 + ".jpg")
    owned2 = thumb_dir / ("b" * 64 + ".png")
    owned1.write_bytes(b"img1" * 100)
    owned2.write_bytes(b"img2" * 50)
    net_meta = QNetworkCacheMetaData()
    net_meta.setUrl(QUrl("https://example.test/thumb.jpg"))
    net_meta.setSaveToDisk(True)
    dev = cache._disk_cache.prepare(net_meta)
    assert dev is not None
    dev.write(b"net" * 80)
    cache._disk_cache.insert(dev)
    net_files = [p for p in net_dir.rglob("*") if p.is_file()]
    assert len(net_files) == 1
    expected_net_bytes = sum(p.stat().st_size for p in net_files)

    # Protected unrelated/non-owned files that MUST NEVER be deleted!
    db_file = data_dir / "mediadock.db"
    db_file.write_bytes(b"sqlite-db")
    settings_file = data_dir / "settings.json"
    settings_file.write_text("{}", encoding="utf-8")
    non_owned_img = thumb_dir / "custom-user-photo.jpg"
    non_owned_img.write_bytes(b"keep-me")
    other_cache = data_dir / "cache" / "other" / "resume.resume"
    other_cache.parent.mkdir(parents=True, exist_ok=True)
    other_cache.write_bytes(b"resume-bytes")
    bt_torrent = thumb_dir / ("c" * 64 + ".torrent")
    bt_torrent.write_bytes(b"torrent-bytes")

    # Optional reparse junction inside thumb_dir must be skipped safely!
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_secret = outside / ("d" * 64 + ".jpg")
    outside_secret.write_bytes(b"outside")
    junction = thumb_dir / ("e" * 64 + ".jpg")
    created_junction = False
    if os.name == "nt":
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)], capture_output=True)
        created_junction = proc.returncode == 0

    stats_list = []
    clears = []
    cache.statsReady.connect(stats_list.append)
    cache.clearFinished.connect(clears.append)

    assert cache.refresh_stats() is True
    _wait_qt(qapp, lambda: bool(stats_list))
    assert stats_list[-1]["file_count"] == 2
    assert stats_list[-1]["thumbnail_bytes"] == 600
    assert stats_list[-1]["network_count"] == 1
    assert stats_list[-1]["network_bytes"] == expected_net_bytes

    assert cache.clear_cache() is True
    _wait_qt(qapp, lambda: bool(clears))
    report = clears[-1]
    assert report["thumbnail_deleted_count"] == 2
    assert report["thumbnail_deleted_bytes"] == 600
    assert report["error_count"] == 0
    assert not owned1.exists()
    assert not owned2.exists()
    assert not any(p.is_file() for p in net_dir.rglob("*"))

    # Protected files stay untouched.
    assert db_file.read_bytes() == b"sqlite-db"
    assert settings_file.read_text(encoding="utf-8") == "{}"
    assert non_owned_img.read_bytes() == b"keep-me"
    assert other_cache.read_bytes() == b"resume-bytes"
    assert bt_torrent.read_bytes() == b"torrent-bytes"
    if created_junction:
        assert outside_secret.read_bytes() == b"outside"
        junction.rmdir()


def test_thumbnail_cache_late_callback_generation_guard(qapp, tmp_path):
    cache = ThumbnailCache(str(tmp_path / "cache"))
    failed = []
    ready = []
    cache.failed.connect(failed.append)
    cache.ready.connect(lambda u, p: ready.append((u, p)))

    dest = cache.cache_path / (hashlib.sha256(b"https://example.com/a.jpg").hexdigest() + ".jpg")
    clears = []
    cache.clearFinished.connect(clears.append)
    old_gen = cache._generation
    cache.clear_cache()
    _wait_qt(qapp, lambda: bool(clears))

    class _FakeReply:
        def error(self):
            return 0
        def readAll(self):
            return b"fake-jpeg"
        def header(self, _):
            return "image/jpeg"
        def deleteLater(self):
            pass

    # Late callback from pre-clear generation must NOT write destination or emit ready!
    cache._finished(_FakeReply(), "https://example.com/a.jpg", dest, generation=old_gen)
    assert not dest.exists()
    assert ready == []
    assert failed == ["https://example.com/a.jpg"]


def test_workspace_diagnostics_isolates_bt_direct_from_http_proxy_and_video_dir(ui_backend, qapp, tmp_path):
    bt_dir = tmp_path / "bt_valid"
    bt_dir.mkdir()
    missing_video = str(tmp_path / "missing_video")

    # Simulate broken video dir, missing yt-dlp, dead HTTP proxy port, valid BT dir.
    diag = {
        "app_version": "0.3.0-beta2",
        "ok": False,
        "summary": "缺少 yt-dlp；代理端口不可用；下载目录不存在或不可写",
        "tools": {
            "yt-dlp": {"available": False, "path": "", "version": "", "hint": "missing", "source": ""},
            "ffmpeg": {"available": True, "path": "ffmpeg", "version": "7", "hint": "", "source": "bundled"},
            "ffprobe": {"available": True, "path": "ffprobe", "version": "7", "hint": "", "source": "bundled"},
            "deno": {"available": True, "path": "deno", "version": "2", "hint": "", "source": "bundled"},
            "aria2": {"available": True, "path": "aria2c", "version": "aria2 version 1.37.0", "hint": "", "source": "bundled"},
        },
        "proxy_available": False,
        "download_writable": False,
        "disk_free": "未知",
        "directories": {
            "video": {"path": missing_video, "writable": False, "disk_free": "未知"},
            "http": {"path": str(bt_dir), "writable": True, "disk_free": "10.0 GiB"},
            "bt": {"path": str(bt_dir), "writable": True, "disk_free": "10.0 GiB"},
        },
    }
    ui_backend._settings_model.transfers["video"]["directory"] = missing_video
    ui_backend._settings_model.transfers["bt"]["directory"] = str(bt_dir)
    ui_backend._diagnostics_completed(diag)

    # Global diagnostics still preserves the real video failure for Settings -> 组件与诊断.
    assert ui_backend.diagnosticsOk is False
    assert "yt-dlp" in ui_backend.diagnosticsSummary

    # Video workspace surfaces video errors cleanly.
    ui_backend.setWorkspace("video")
    assert ui_backend.workspaceDiagnosticsOk is False
    assert "yt-dlp" in ui_backend.workspaceDiagnosticsSummary

    # Switching to BT (direct / loopback) must NOT warn on unrelated video dir or HTTP proxy!
    ui_backend._bt_engine.network = "direct"
    ui_backend.setWorkspace("bt")
    assert ui_backend.workspaceDiagnosticsOk is True
    assert ui_backend.workspaceDiagnosticsSummary == "BT 下载环境正常"
    assert ui_backend.currentWorkspaceUsesHttpProxy is False

    # Real BT failure (unwritable BT dir or dead BT socks5) STILL surfaces!
    bad_diag = {**diag, "directories": {**diag["directories"], "bt": {"path": missing_video, "writable": False, "disk_free": "未知"}}}
    ui_backend._diagnostics_completed(bad_diag)
    assert ui_backend.workspaceDiagnosticsOk is False
    assert "BT 下载目录" in ui_backend.workspaceDiagnosticsSummary


def test_bt_tracker_error_and_partial_tracker_error_labels(tmp_path):
    base_bt = {
        "schema": 1,
        "layout_schema": 2,
        "layout_mode": "natural",
        "save_path": str(tmp_path),
        "display_path": str(tmp_path / "Sample"),
        "hashes": {"v1": "a" * 40},
        "files": [{"index": 0, "path": "Sample/a.bin", "size": 100}],
        "priorities": [4],
        "phase": "waiting_peers",
        "connected_peers": 0,
        "connected_seeds": 0,
    }
    no_error = {"id": "t0", "status": "downloading", "queue_kind": "bt", "raw_options": {"bt": {**base_bt, "tracker_error": 0}}}
    single_fail = {
        "id": "t1",
        "status": "downloading",
        "queue_kind": "bt",
        "raw_options": {
            "bt": {
                **base_bt,
                "tracker_error": 10061,
                "tracker_status": [{"url": "http://t1.example/announce", "status": "error"}],
            }
        },
    }
    partial_fail = {
        "id": "t2",
        "status": "downloading",
        "queue_kind": "bt",
        "raw_options": {
            "bt": {
                **base_bt,
                "tracker_error": 10061,
                "tracker_status": [
                    {"url": "http://t1.example/announce", "status": "ok"},
                    {"url": "http://t2.example/announce", "status": "error"},
                ],
            }
        },
    }
    model = TaskListModel([no_error, single_fail, partial_fail])
    texts = [model.data(model.index(i, 0), model.RecoveryTextRole) for i in range(3)]
    by_id = {model.data(model.index(i, 0), model.TaskIdRole): texts[i] for i in range(3)}
    assert "不能据此判断无人分享" in by_id["t0"]
    assert "Tracker 返回错误，仍在尝试寻找节点" in by_id["t1"]
    assert "部分" not in by_id["t1"]
    assert "部分 Tracker 返回错误，仍在尝试寻找节点" in by_id["t2"]


def test_qml_cache_management_ui(ui_backend, qapp, tmp_path):
    owned = ui_backend._thumbnail_cache.cache_path / ("f" * 64 + ".jpg")
    owned.write_bytes(b"x" * 2048)

    engine = QQmlApplicationEngine()
    engine.setInitialProperties({"backend": ui_backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        assert engine.rootObjects()
        window = engine.rootObjects()[0]
        settings_dialog = window.findChild(QObject, "settingsDialog")
        assert settings_dialog is not None
        settings_dialog.open()
        _wait_qt(qapp, lambda: ui_backend.cacheStats.get("file_count") == 1)

        summary = settings_dialog.findChild(QObject, "cacheSizeSummary")
        clear_btn = settings_dialog.findChild(QObject, "cacheClearButton")
        confirm = window.findChild(QObject, "cacheClearConfirmDialog") or settings_dialog.findChild(QObject, "cacheClearConfirmDialog")
        assert summary is not None and clear_btn is not None and confirm is not None
        assert "缩略图 1 项" in summary.property("text")

        confirm.accepted.emit()
        _wait_qt(qapp, lambda: ui_backend.cacheLastResult.get("thumbnail_deleted_count") == 1)
        assert not owned.exists()
    finally:
        dispose_qml_engine(engine)
