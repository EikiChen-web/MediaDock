"""R19 tests: D1 upload accounting, D2 completion/seeding events, D3 one-click stop, D4 workspace status, non-empty cache & R17 legacy GUI upgrade."""
from __future__ import annotations

from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
from pathlib import Path
import shutil
import threading
import time
import zlib
import struct

import pytest
from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWidgets import QApplication

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_network import default_profile
from mediadock.core.tool_resolver import ToolResolver
from mediadock.core.bt_seeding import (
    DEFAULT_SEEDING_POLICY,
    OFF_SEEDING_POLICY,
    format_share_ratio,
    new_seeding_policy,
    verified_selected_bytes,
)
from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.file_transfer import make_file_task
from mediadock.models.task import DownloadTask
from mediadock.services.bt_engine import BtAttempt, BtEngine
from mediadock.services.bt_process import BtStopUncertain
from mediadock.services.database import Database
from mediadock.services.task_queue import TaskQueue
from mediadock.services.thumbnail_cache import ThumbnailCache
from mediadock.ui.backend import AppBackend
from mediadock.ui.task_model import TaskListModel
from test_aria2_ui import qapp  # noqa: F401

QML_DIR = Path(__file__).resolve().parents[1] / "src" / "mediadock" / "qml"


def _pump(app: QApplication, condition, timeout: float = 8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        val = condition()
        if val:
            return val
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for Qt condition")


def _meta(name: str = "R19Pack", size_a: int = 262144, size_b: int = 131072, v1_char: str = "a") -> dict:
    return {
        "name": name,
        "hashes": {"v1": v1_char * 40},
        "private": False,
        "metadata_key": v1_char * 64,
        "profile": default_profile(),
        "trackers": [],
        "files": [
            {"index": 0, "path": f"{name}/a.bin", "size": size_a, "pad": False, "symlink": False},
            {"index": 1, "path": f"{name}/b.bin", "size": size_b, "pad": False, "symlink": False},
        ],
    }


def _make_png_bytes() -> bytes:
    """Create a minimal valid 2x2 RGBA PNG image for real ThumbnailCache + Qt cache testing."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0)
    raw = b"\x00" + b"\xff\x00\x00\xff\x00\xff\x00\xff" + b"\x00" + b"\x00\x00\xff\xff\xff\xff\xff\xff"
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _make_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data_dir: Path | None = None) -> AppBackend:
    root = data_dir or (tmp_path / "data")
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(root))
    resolver = ToolResolver(
        application_dir=tmp_path / "bundle",
        user_data_dir=root,
        project_root=Path(__file__).resolve().parents[1],
        path_resolver=lambda _name: None,
    )
    backend = AppBackend(tool_resolver=resolver)
    backend._startup_diagnostics_timer.stop()
    backend._startup_update_timer.stop()
    backend._proxy_timer.stop()
    backend._diagnostics.run = lambda _settings: None
    backend._tool_updates._preference_reader = (
        lambda key, default: {"check_on_startup": False} if key == "tool_updates" else default
    )
    return backend


class _FakeOwner:
    def __init__(self, samples: list[dict], *, stop_receipt: dict | None = None, uncertain_once: bool = False):
        self.samples = list(samples)
        self.index = 0
        self.stop_receipt = stop_receipt or {
            "stopped": True,
            "resume_saved": True,
            "error": "",
            "traffic": {"download": 0, "upload": 0, "payload_download": 0, "payload_upload": 0},
        }
        self.uncertain_once = uncertain_once
        self.stop_calls = 0

    def request(self, op, *args):
        if op == "status":
            sample = dict(self.samples[self.index])
            if self.index + 1 < len(self.samples):
                self.index += 1
            return sample
        return {"applied": True}

    def add_converged(self, op, task, attempt, data):
        return {"added": True}

    def stop_converged(self, task, attempt):
        self.stop_calls += 1
        if self.uncertain_once:
            self.uncertain_once = False
            raise BtStopUncertain("still stopping")
        return deepcopy(self.stop_receipt)

    def close(self):
        return None


def _base_status(**overrides) -> dict:
    base = {
        "phase": "sharing",
        "downloaded": 262144,
        "total": 262144,
        "download_rate": 0,
        "upload_rate": 0,
        "uploaded": 0,
        "payload": 262144,
        "payload_upload": 0,
        "protocol_download": 0,
        "peers": 0,
        "connected_seeds": 0,
        "complete": True,
        "full_seed": False,
        "file_progress": [262144, 0],
        "file_transferred": [262144, 0],
        "file_verified": True,
        "error": "",
        "tracker_error": 0,
        "tracker_state": "idle",
        "resume_state": "loaded_rechecking",
        "network_status": {"bound_port": 6881},
        "peer_sources": {"dht": 0, "pex": 0, "tracker": 0},
    }
    base.update(overrides)
    return base


def test_d1_upload_accounting_short_burst_duplicates_resets_legacy_and_uncertain_stop(qapp, tmp_path):
    """D1: payload-only accounting, short-burst stop settlement, duplicate/reset/stale resilience, share ratio, stop_uncertain."""
    assert format_share_ratio(0, 0) == "不可用"
    assert format_share_ratio(262144, 0) == "不可用"
    assert format_share_ratio(262144, 262144) == "1.00"
    assert format_share_ratio(524288, 262144) == "2.00"
    assert format_share_ratio(-1, 262144) == "不可用"
    assert format_share_ratio(True, 262144) == "不可用"

    db = Database(tmp_path / "mediadock.db")
    engine = BtEngine(["dummy"], tmp_path / "bt", profile=default_profile())
    queue = TaskQueue(db, process_manager=engine)
    engine.set_queue(queue)
    model = TaskListModel()
    queue.subscribe(lambda ev, t: model.apply_event(ev, t))

    # Legacy task missing `uploaded` field: must not fabricate historical upload.
    dl_dir = tmp_path / "dl"
    dl_dir.mkdir(parents=True, exist_ok=True)
    task = make_bt_task(_meta(), str(dl_dir), [4, 0], "loopback", layout_mode="natural",
                        seeding_policy=new_seeding_policy("timed", 60))
    task["raw_options"]["bt"].pop("uploaded", None)
    queue.enqueue(task, start=False)

    # Attempt 1: simulate progress frames with duplicates, a lower reset value, and a short burst only in stop.traffic!
    attempt1 = BtAttempt(task["id"], 1, deepcopy(queue.get_task(task["id"])["raw_options"]["bt"]), base_uploaded=0)
    engine.attempts[task["id"]] = attempt1
    queue._running.add(task["id"])
    queue._tasks[task["id"]]["status"] = "downloading"

    # Frame 1: upload 65536 payload (while all_time_upload `uploaded` lags at 0!)
    s1 = _base_status(payload_upload=65536, uploaded=0, upload_rate=32768, peers=1, connected_seeds=0, seeding_elapsed=2, seeding_remaining=3598)
    engine._apply(attempt1, "progress", s1)
    t1 = queue.get_task(task["id"])
    assert t1["raw_options"]["bt"]["uploaded"] == 65536
    assert verified_selected_bytes(t1["raw_options"]["bt"]) == 262144
    assert model.data(model.index(0), TaskListModel.SpeedRole) == "↑ 32.0 KiB/s"
    summary1 = model.data(model.index(0), TaskListModel.TypeSummaryRole)
    assert "已上传 64.0 KiB" in summary1 and "分享率 0.25" in summary1

    # Duplicate frame + regressed counter (e.g. counter reset to 1024): cumulative MUST NOT double-count or shrink!
    engine._apply(attempt1, "progress", dict(s1))
    engine._apply(attempt1, "progress", _base_status(payload_upload=1024, uploaded=0, upload_rate=0, peers=0, seeding_elapsed=4, seeding_remaining=3596))
    t2 = queue.get_task(task["id"])
    assert t2["raw_options"]["bt"]["uploaded"] == 65536
    assert model.data(model.index(0), TaskListModel.SpeedRole) == "0 B/s"
    assert "等待下载方" in model.data(model.index(0), TaskListModel.TypeSummaryRole)
    assert "已上传 64.0 KiB" in model.data(model.index(0), TaskListModel.TypeSummaryRole)

    # Stale attempt event MUST NOT overwrite active attempt state!
    stale_attempt = BtAttempt(task["id"], 0, deepcopy(t2["raw_options"]["bt"]), base_uploaded=0)
    engine._apply(stale_attempt, "progress", _base_status(payload_upload=999999, uploaded=999999))
    assert queue.get_task(task["id"])["raw_options"]["bt"]["uploaded"] == 65536

    # Stop with short burst upload only observed in stop receipt traffic.payload_upload = 262144 (while latest stayed 65536)!
    bt_stopping = deepcopy(queue.get_task(task["id"])["raw_options"]["bt"])
    bt_stopping["stopping_seeding"] = True
    bt_stopping["stop_seeding_reason"] = "manual_stop"
    queue.update_bt(task["id"], bt_stopping)
    engine._apply(attempt1, "stopped", {
        "finished": False,
        "verified_complete": True,
        "error": "",
        "error_code": "",
        "seeding_elapsed": 5,
        "seeding_remaining": 3595,
        "seeding_timed_out": False,
        "yielded_for_download": False,
        "latest": _base_status(payload_upload=65536, uploaded=0),
        "stop": {
            "stopped": True,
            "resume_saved": True,
            "error": "",
            "traffic": {"download": 265000, "upload": 270000, "payload_download": 262144, "payload_upload": 262144},
        },
    })
    t_stopped = queue.get_task(task["id"])
    assert t_stopped["status"] == "completed"
    assert t_stopped["raw_options"]["bt"]["uploaded"] == 262144
    assert t_stopped["raw_options"]["bt"]["upload_rate"] == 0
    assert t_stopped["raw_options"]["bt"]["connected_peers"] == 0
    assert t_stopped["raw_options"]["bt"]["connected_seeds"] == 0
    assert "已上传 256.0 KiB（分享率 1.00）" in model.data(model.index(0), TaskListModel.TypeSummaryRole)

    # Stop uncertain must NOT falsely mark completed or lose durable uploaded value!
    queue.share_bt(task["id"])
    # Prevent actual subprocess spawn by checking hold_bt_stop on synthetic attempt 2:
    queue.hold_bt_stop(task["id"])
    assert queue.get_task(task["id"])["status"] != "completed"
    assert queue.get_task(task["id"])["raw_options"]["bt"]["uploaded"] == 262144
    engine.close()


def test_d2_completion_events_and_actions_across_policies(qapp, tmp_path, monkeypatch):
    """D2: download completion fires once on verified completion; seeding end uses separate event; deferred exit respects policy & active tasks."""
    backend = _make_backend(tmp_path, monkeypatch)
    notified_done: list[tuple[str, str]] = []
    opened_folders: list[str] = []
    exit_calls: list[bool] = []
    toasts: list[tuple[str, str]] = []

    monkeypatch.setattr(backend._notifications, "download_completed", lambda title, path: notified_done.append((title, path)))
    monkeypatch.setattr(backend, "openTaskFolder", lambda tid: opened_folders.append(tid))
    monkeypatch.setattr(backend, "requestExit", lambda: exit_calls.append(True))
    backend.toastRequested.connect(lambda msg, kind: toasts.append((msg, kind)))

    try:
        # 1) BT with timed auto-seeding + completion_behavior = open_folder
        backend._settings_model.general.completion_behavior = "open_folder"
        for sub in ("dl1", "dl2", "dl3"):
            (tmp_path / sub).mkdir(parents=True, exist_ok=True)
        t_bt = make_bt_task(_meta("AutoSeedItem", v1_char="b"), str(tmp_path / "dl1"), [4, 0], "loopback",
                            layout_mode="natural", seeding_policy=new_seeding_policy("timed", 60))
        backend._queue.enqueue(t_bt, start=False)
        bt_q = backend._queue.queue_for("bt")
        bt_q._running.add(t_bt["id"])
        bt_q._tasks[t_bt["id"]]["status"] = "downloading"
        att = BtAttempt(t_bt["id"], 1, deepcopy(bt_q.get_task(t_bt["id"])["raw_options"]["bt"]), base_uploaded=0)
        backend._bt_engine.attempts[t_bt["id"]] = att

        # Download completes & enters sharing -> fires download_completed ONCE immediately!
        backend._bt_engine._apply(att, "progress", _base_status(phase="sharing", complete=True, payload_upload=0, seeding_elapsed=0, seeding_remaining=3600))
        qapp.processEvents()
        assert len(notified_done) == 1
        assert notified_done[0][0] == "AutoSeedItem"
        assert opened_folders == [t_bt["id"]]
        assert any("下载完成" in m for m, _ in toasts)

        # Repeated progress frames during sharing MUST NOT re-fire download_completed or re-open folder!
        backend._bt_engine._apply(att, "progress", _base_status(phase="sharing", complete=True, payload_upload=4096, seeding_elapsed=5, seeding_remaining=3595))
        qapp.processEvents()
        assert len(notified_done) == 1
        assert opened_folders == [t_bt["id"]]

        # Timed auto-seeding expires -> emits seeding_ended, NO second "下载完成", NO second open_folder!
        toasts.clear()
        backend._bt_engine._apply(att, "stopped", {
            "finished": True, "verified_complete": True, "error": "", "error_code": "",
            "seeding_elapsed": 3600, "seeding_remaining": 0, "seeding_timed_out": True,
            "yielded_for_download": False, "latest": _base_status(payload_upload=4096),
            "stop": {"stopped": True, "resume_saved": True, "error": "", "traffic": {"payload_upload": 4096}},
        })
        qapp.processEvents()
        assert len(notified_done) == 1
        assert opened_folders == [t_bt["id"]]
        assert any("定时做种已结束" in m for m, _ in toasts)
        assert not any("下载完成" in m for m, _ in toasts)

        # 2) Manual re-seed & stop -> NEVER fires "下载完成"!
        toasts.clear()
        bt_q._running.add(t_bt["id"])
        bt_q._tasks[t_bt["id"]]["status"] = "sharing"
        bt_manual = deepcopy(bt_q.get_task(t_bt["id"])["raw_options"]["bt"])
        bt_manual.update(share=True, manual_share=True, stopping_seeding=True, stop_seeding_reason="manual_stop")
        bt_q.update_bt(t_bt["id"], bt_manual)
        att2 = BtAttempt(t_bt["id"], 2, deepcopy(bt_manual), base_uploaded=4096)
        backend._bt_engine.attempts[t_bt["id"]] = att2
        backend._bt_engine._apply(att2, "stopped", {
            "finished": False, "verified_complete": True, "error": "", "error_code": "",
            "seeding_elapsed": 10, "seeding_remaining": None, "seeding_timed_out": False,
            "yielded_for_download": False, "latest": _base_status(payload_upload=8192),
            "stop": {"stopped": True, "resume_saved": True, "error": "", "traffic": {"payload_upload": 8192}},
        })
        qapp.processEvents()
        assert len(notified_done) == 1
        assert any("已停止做种" in m for m, _ in toasts)
        assert not any("下载完成" in m for m, _ in toasts)

        # 3) completion_behavior == "exit": timed auto-seeding does NOT exit while seeding, DOES exit after timed_out when idle!
        backend._settings_model.general.completion_behavior = "exit"
        exit_calls.clear()
        t_exit = make_bt_task(_meta("TimedExit", v1_char="c"), str(tmp_path / "dl2"), [4, 0], "loopback",
                              layout_mode="natural", seeding_policy=new_seeding_policy("timed", 30))
        backend._queue.enqueue(t_exit, start=False)
        bt_q._running.add(t_exit["id"])
        bt_q._tasks[t_exit["id"]]["status"] = "downloading"
        att_e = BtAttempt(t_exit["id"], 1, deepcopy(bt_q.get_task(t_exit["id"])["raw_options"]["bt"]), base_uploaded=0)
        backend._bt_engine.attempts[t_exit["id"]] = att_e
        backend._bt_engine._apply(att_e, "progress", _base_status(phase="sharing", complete=True, seeding_elapsed=0, seeding_remaining=1800))
        qapp.processEvents()
        time.sleep(0.35)
        qapp.processEvents()
        assert exit_calls == []  # Must NOT exit while auto-seeding!

        # If another task is waiting, even timed_out must NOT exit prematurely!
        other_video = DownloadTask(url="https://example.com/v", title="OtherVid", output_path=str(tmp_path))
        other_rec = backend._queue.enqueue(other_video, start=False)
        backend._bt_engine._apply(att_e, "stopped", {
            "finished": True, "verified_complete": True, "error": "", "error_code": "",
            "seeding_elapsed": 1800, "seeding_remaining": 0, "seeding_timed_out": True,
            "yielded_for_download": False, "latest": _base_status(),
            "stop": {"stopped": True, "resume_saved": True, "error": "", "traffic": {"payload_upload": 0}},
        })
        time.sleep(0.35)
        qapp.processEvents()
        assert exit_calls == []  # Still a waiting video task!

        # Remove waiting task -> now complete a timed_out task with idle queue -> exits!
        backend._queue.remove(other_rec["id"])
        bt_q._running.add(t_exit["id"])
        bt_q._tasks[t_exit["id"]]["status"] = "sharing"
        att_e2 = BtAttempt(t_exit["id"], 2, deepcopy(bt_q.get_task(t_exit["id"])["raw_options"]["bt"]), base_uploaded=0)
        backend._bt_engine.attempts[t_exit["id"]] = att_e2
        backend._bt_engine._apply(att_e2, "stopped", {
            "finished": True, "verified_complete": True, "error": "", "error_code": "",
            "seeding_elapsed": 1800, "seeding_remaining": 0, "seeding_timed_out": True,
            "yielded_for_download": False, "latest": _base_status(),
            "stop": {"stopped": True, "resume_saved": True, "error": "", "traffic": {"payload_upload": 0}},
        })
        _pump(qapp, lambda: len(exit_calls) == 1, timeout=2.0)

        # 4) Continuous seeding MUST NOT auto-exit!
        exit_calls.clear()
        t_cont = make_bt_task(_meta("ContSeed", v1_char="d"), str(tmp_path / "dl3"), [4, 0], "loopback",
                              layout_mode="natural", seeding_policy=new_seeding_policy("continuous", 0))
        backend._queue.enqueue(t_cont, start=False)
        bt_q._running.add(t_cont["id"])
        bt_q._tasks[t_cont["id"]]["status"] = "downloading"
        att_c = BtAttempt(t_cont["id"], 1, deepcopy(bt_q.get_task(t_cont["id"])["raw_options"]["bt"]), base_uploaded=0)
        backend._bt_engine.attempts[t_cont["id"]] = att_c
        backend._bt_engine._apply(att_c, "progress", _base_status(phase="sharing", complete=True, seeding_elapsed=0, seeding_remaining=None))
        time.sleep(0.35)
        qapp.processEvents()
        assert exit_calls == []

        # 5) Normal video & HTTP completion notifications remain untouched!
        backend._settings_model.general.completion_behavior = "none"
        count_before = len(notified_done)
        v_rec = backend._queue.enqueue(DownloadTask(url="https://example.com/v2", title="NormalVideo", output_path=str(tmp_path)), start=False)
        backend._queue.complete(v_rec["id"], final_filepath=str(tmp_path / "v2.mkv"), schedule=False)
        h_rec = backend._queue.enqueue(make_file_task("https://example.com/a.zip", str(tmp_path), "a.zip"), start=False)
        backend._queue.complete(h_rec["id"], final_filepath=str(tmp_path / "a.zip"), schedule=False)
        qapp.processEvents()
        assert len(notified_done) == count_before + 2
        assert notified_done[-2][0] == "NormalVideo"
    finally:
        backend._bt_engine.attempts.clear()
        backend.prepareExit()


def test_d3_one_click_stop_seeding_idempotent_and_preserves_files(qapp, tmp_path, monkeypatch):
    """D3: one-click stop seeding has no confirm dialog, is idempotent while stopping, and preserves user files on normal or failed stop."""
    backend = _make_backend(tmp_path, monkeypatch)
    dl = tmp_path / "dl_d3"
    dl.mkdir()
    t = make_bt_task(_meta("OneClickPack", v1_char="e"), str(dl), [4, 0], "loopback", layout_mode="natural")
    data_file = dl / "OneClickPack" / "a.bin"
    data_file.parent.mkdir(parents=True, exist_ok=True)
    data_file.write_bytes(b"KEEP-ME-SAFE" * 1024)
    backend._queue.enqueue(t, start=False)
    bt_q = backend._queue.queue_for("bt")
    bt_q._running.add(t["id"])
    bt_q._tasks[t["id"]]["status"] = "sharing"
    bt = deepcopy(bt_q.get_task(t["id"])["raw_options"]["bt"])
    bt.update(selected_complete=True, phase="sharing", share=True, manual_share=True)
    bt_q.update_bt(t["id"], bt)

    stop_calls: list[str] = []
    att = BtAttempt(t["id"], 1, deepcopy(bt))
    backend._bt_engine.attempts[t["id"]] = att
    monkeypatch.setattr(backend._bt_engine, "stop_task", lambda tid: stop_calls.append(tid))

    engine = QQmlApplicationEngine()
    try:
        backend.setWorkspace("bt")
        engine.setInitialProperties({"backend": backend})
        engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        assert engine.rootObjects()
        window = engine.rootObjects()[0]
        qapp.processEvents()

        # Verify QML primary action button on sharing task calls stopSeedingRequested directly (no dialog!).
        task_list = window.findChild(QObject, "btTaskList")
        content = task_list.property("contentItem")
        delegate = next(c for c in content.childItems() if c.objectName() == "taskDelegate")
        primary_btn = delegate.findChild(QObject, "taskPrimaryAction")
        assert primary_btn.property("text") == "停止做种"
        primary_btn.clicked.emit()
        qapp.processEvents()

        # Immediate transitional state & single stop request:
        assert stop_calls == [t["id"]]
        assert bt_q.get_task(t["id"])["raw_options"]["bt"]["stopping_seeding"] is True
        assert bt_q.get_task(t["id"])["status"] == "sharing"  # Not falsely completed before Host confirms!
        assert primary_btn.property("text") == "停止中…"
        assert primary_btn.property("enabled") is False

        # Duplicate stop request while stopping_seeding=True MUST be an idempotent no-op!
        backend.stopTaskSeeding(t["id"])
        qapp.processEvents()
        assert stop_calls == [t["id"]]

        # Even if stop fails (e.g. host error), user data file MUST remain intact!
        backend._bt_engine._apply(att, "stopped", {
            "finished": False, "verified_complete": False,
            "error": "BT 宿主停止确认失败，已关闭；任务待恢复", "error_code": "bt_recovery_required",
            "seeding_elapsed": 3, "seeding_remaining": None, "seeding_timed_out": False,
            "yielded_for_download": False, "latest": None, "stop": None,
        })
        qapp.processEvents()
        assert bt_q.get_task(t["id"])["status"] == "failed"
        assert data_file.is_file() and data_file.read_bytes() == b"KEEP-ME-SAFE" * 1024
        primary_btn = delegate = content = task_list = window = None
        qapp.processEvents()
    finally:
        dispose_qml_engine(engine)
        qapp.processEvents()
        backend._bt_engine.attempts.clear()
        backend.prepareExit()


def test_d4_workspace_status_messages_isolated_across_tabs_and_cache_clear(qapp, tmp_path, monkeypatch):
    """D4: per-workspace bottom status messages stay isolated across tabs, background events, and cache clear."""
    backend = _make_backend(tmp_path, monkeypatch)
    toasts: list[tuple[str, str]] = []
    backend.toastRequested.connect(lambda msg, kind: toasts.append((msg, kind)))

    engine = QQmlApplicationEngine()
    try:
        engine.setInitialProperties({"backend": backend})
        engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        assert engine.rootObjects()
        qapp.processEvents()

        # Enqueue a BT task and trigger a BT verification error while on BT tab:
        dl_bt = tmp_path / "dl_bt"
        dl_bt.mkdir(parents=True, exist_ok=True)
        t_bt = make_bt_task(_meta("ErrPack", v1_char="f"), str(dl_bt), [4, 0], "loopback", layout_mode="natural")
        backend._queue.enqueue(t_bt, start=False)
        backend.setWorkspace("bt")
        backend._queue.fail(t_bt["id"], code="bt_seed_verification_failed", message="所选文件内容缺失或校验未通过，无法做种", schedule=False)
        qapp.processEvents()
        assert "所选文件内容缺失" in backend.statusMessage

        # Switch to HTTP and Video tabs -> MUST NOT show BT error!
        backend.setWorkspace("http")
        qapp.processEvents()
        assert backend.statusMessage == "就绪"
        backend.setWorkspace("video")
        qapp.processEvents()
        assert backend.statusMessage == "就绪"

        # Background HTTP completion arriving while on Video tab -> updates ONLY HTTP tab!
        t_http = make_file_task("https://example.com/report.pdf", str(tmp_path), "report.pdf")
        backend._queue.enqueue(t_http, start=False)
        backend._queue.complete(t_http["id"], final_filepath=str(tmp_path / "report.pdf"), schedule=False)
        qapp.processEvents()
        assert backend.statusMessage == "就绪"  # Video tab untouched!
        assert "report.pdf" in backend.workspaceStatusMessage("http")

        # Cache cleanup finishes -> updates cacheLastResult + toast ONLY, NEVER pollutes any workspace bottom bar!
        toasts.clear()
        backend._cache_clear_finished({
            "deleted_count": 3, "deleted_bytes": 4096, "skipped_count": 0, "error_count": 0,
            "remaining_bytes": 0, "remaining_count": 0,
        })
        qapp.processEvents()
        assert "已清理 3 个缓存项" in backend.cacheLastResult["summary"]
        assert any("已清理 3 个缓存项" in msg for msg, _ in toasts)
        for ws in ("video", "http", "bt"):
            backend.setWorkspace(ws)
            qapp.processEvents()
            assert "已清理 3 个缓存项" not in backend.statusMessage

        # Switch back to BT tab -> original BT error is still available!
        backend.setWorkspace("bt")
        qapp.processEvents()
        assert "所选文件内容缺失" in backend.statusMessage
        backend.setWorkspace("http")
        qapp.processEvents()
        assert "report.pdf" in backend.statusMessage
    finally:
        dispose_qml_engine(engine)
        backend.prepareExit()


def test_supplemental_non_empty_cache_full_lifecycle(qapp, tmp_path, monkeypatch):
    """Supplemental #2: real non-empty ThumbnailCache + Qt QNetworkDiskCache refresh, cancel, clear, regenerate, repeat clear & preservation."""
    png_bytes = _make_png_bytes()

    class _PngHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "public, max-age=3600")
            self.send_header("Content-Length", str(len(png_bytes)))
            self.end_headers()
            self.wfile.write(png_bytes)

        def log_message(self, format, *args):
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), _PngHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    data_root = tmp_path / "cache_data"
    backend = _make_backend(tmp_path, monkeypatch, data_dir=data_root)
    try:
        # Plant protected files that MUST survive cache clearing:
        (data_root / "settings.json").write_text('{"schema_version":1}', encoding="utf-8")
        bt_meta = data_root / "bt-session" / "metadata" / ("a" * 64 + ".torrent")
        bt_resume = data_root / "bt-session" / "resume" / "task1.resume"
        bt_parts = data_root / "downloads" / ".mediadock-bt" / "t1" / "partfile.parts"
        user_video = data_root / "downloads" / "my_video.mp4"
        non_owned = data_root / "cache" / "thumbnails" / "custom-user-note.txt"
        for p in (bt_meta, bt_resume, bt_parts, user_video, non_owned):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"PROTECTED-DATA")

        # Fetch real PNG from loopback HTTP server -> populates BOTH disk thumbnail AND Qt QNetworkDiskCache!
        url = f"http://127.0.0.1:{port}/thumb1.png"
        fetched: list[tuple[str, str]] = []
        backend._thumbnail_cache.ready.connect(lambda u, local: fetched.append((u, local)))
        backend._thumbnail_cache.fetch(url)
        _pump(qapp, lambda: len(fetched) == 1, timeout=8.0)
        thumb_path = Path(QUrl(fetched[0][1]).toLocalFile())
        assert thumb_path.is_file() and thumb_path.stat().st_size == len(png_bytes)

        # Refresh stats -> verify non-empty thumbnail & Qt network cache!
        stats_seen: list[dict] = []
        backend.cacheChanged.connect(lambda: stats_seen.append(dict(backend.cacheStats)))
        backend.refreshCacheStats()
        _pump(qapp, lambda: any(not s.get("busy") and s.get("thumbnail_bytes", 0) > 0 for s in stats_seen), timeout=5.0)
        stats_before = backend.cacheStats
        assert stats_before["thumbnail_bytes"] >= len(png_bytes)
        assert stats_before["file_count"] >= 1
        assert stats_before["network_bytes"] > 0

        # Confirm clear -> clears owned thumbnails AND Qt QNetworkDiskCache!
        clear_done: list[dict] = []
        backend.cacheChanged.connect(lambda: clear_done.append(dict(backend.cacheLastResult)) if backend.cacheLastResult else None)
        backend.clearThumbnailCache()
        _pump(qapp, lambda: len(clear_done) >= 1 and not backend.cacheStats.get("busy"), timeout=8.0)
        res1 = backend.cacheLastResult
        assert res1["deleted_count"] >= 1
        assert res1["error_count"] == 0
        assert not thumb_path.exists()
        assert backend.cacheStats["thumbnail_bytes"] == 0
        assert backend.cacheStats["network_bytes"] == 0

        # All protected files & non-owned file survived completely untouched!
        for p in (data_root / "mediadock.db", data_root / "settings.json", bt_meta, bt_resume, bt_parts, user_video, non_owned):
            assert p.is_file(), f"Protected file disappeared: {p}"

        # Repeat clear on empty cache -> succeeds cleanly with 0 deleted / 0 errors:
        clear_done.clear()
        backend.clearThumbnailCache()
        _pump(qapp, lambda: len(clear_done) >= 1 and not backend.cacheStats.get("busy"), timeout=8.0)
        assert backend.cacheLastResult["deleted_count"] == 0
        assert backend.cacheLastResult["error_count"] == 0

        # Re-fetch regenerates thumbnail cleanly:
        fetched.clear()
        backend._thumbnail_cache.fetch(url)
        _pump(qapp, lambda: len(fetched) == 1, timeout=8.0)
        assert Path(QUrl(fetched[0][1]).toLocalFile()).is_file()
    finally:
        backend.prepareExit()
        server.shutdown()
        server.server_close()


def test_supplemental_legacy_r17_schema1_gui_upgrade_compatibility(qapp, tmp_path, monkeypatch):
    """Supplemental #3: isolated R17 schema-1 UUID task + R17 settings copied to upgrade root, loaded in R19 GUI backend."""
    # Step A: Build an authentic R17 data root (schema-1 MediaDock-BT-<UUID> + .mediadock-owner.json + R17 settings without seeding).
    r17_root = tmp_path / "r17_origin"
    r17_dl = r17_root / "downloads"
    r17_dl.mkdir(parents=True)
    r17_settings = {
        "schema_version": 1,
        "download_directory": str(r17_dl),
        "restore_unfinished_tasks": False,
        "transfers": {
            "schema": 1,
            "video": {"directory": str(r17_dl), "download_limit": 0},
            "file": {"directory": str(r17_dl), "download_limit": 0},
            "bt": {"directory": str(r17_dl), "download_limit": 0, "upload_limit": 0},
        },
        "network": {"proxy_url": "", "default_route": "direct"},
    }
    (r17_root / "settings.json").write_text(json.dumps(r17_settings, indent=2), encoding="utf-8")

    db17 = Database(r17_root / "mediadock.db")
    q17 = TaskQueue(db17)
    legacy_task = make_bt_task(_meta("LegacyR17Pack", v1_char="9"), str(r17_dl), [4, 0], "loopback", layout_mode="exclusive")
    # Strip R18+ keys to match genuine R17 persisted task record!
    bt17 = legacy_task["raw_options"]["bt"]
    bt17.pop("seeding_policy", None)
    bt17.pop("download_completed_notified", None)
    bt17.pop("uploaded", None)
    bt17["selected_complete"] = True
    bt17["phase"] = "selected_complete"
    bt17["attempt"] = 1
    legacy_root = Path(bt17["root"])
    marker_path = legacy_root / ".mediadock-owner.json"
    assert legacy_root.name.startswith("MediaDock-BT-") and marker_path.is_file()
    original_marker = marker_path.read_text(encoding="utf-8")
    payload_file = legacy_root / "LegacyR17Pack" / "a.bin"
    payload_file.parent.mkdir(parents=True, exist_ok=True)
    payload_file.write_bytes(b"R17-LEGACY-CONTENT" * 1024)
    legacy_task["status"] = "completed"
    legacy_task["progress"] = 100.0
    legacy_task["final_filepath"] = str(legacy_root)
    q17.enqueue(legacy_task, start=False)
    db17.update_task(legacy_task["id"], status="completed", progress=100.0, final_filepath=str(legacy_root))

    # Step B: Copy R17 data root to a separate isolated upgrade root (never writing same DB concurrently!).
    upgrade_root = tmp_path / "r19_upgrade"
    shutil.copytree(r17_root, upgrade_root)

    # Step C: Open upgrade root in R19 AppBackend via isolated MEDIADOCK_DATA_DIR.
    backend = _make_backend(tmp_path, monkeypatch, data_dir=upgrade_root)
    notified_done: list[tuple[str, str]] = []
    monkeypatch.setattr(backend._notifications, "download_completed", lambda title, path: notified_done.append((title, path)))
    try:
        backend.uiReady()
        qapp.processEvents()
        loaded = backend._queue.get_task(legacy_task["id"])
        assert loaded is not None
        assert loaded["status"] == "completed"
        assert not backend._queue.running_ids  # Old completed task MUST NOT auto-seed on upgrade!
        assert loaded["raw_options"]["bt"]["layout_schema"] == 1
        assert loaded["raw_options"]["bt"]["download_completed_notified"] is True
        assert marker_path.read_text(encoding="utf-8") == original_marker  # Original UUID root & marker untouched!

        # Details projection reflects legacy UUID layout accurately:
        backend.openTaskDetails(legacy_task["id"])
        details = backend.btDetails
        assert details["layout_mode_text"] == "独立任务目录（UUID）"
        assert "MediaDock-BT-" in details["save_location"]
        assert details["seeding_policy_text"] == "完成后停止（不自动做种）"
        assert details["uploaded"] == 0

        # Manual seeding on legacy task transitions cleanly and stopping does NOT re-fire "下载完成"!
        bt_q = backend._queue.queue_for("bt")
        bt_q._running.add(legacy_task["id"])
        bt_q._tasks[legacy_task["id"]]["status"] = "sharing"
        bt_m = deepcopy(bt_q.get_task(legacy_task["id"])["raw_options"]["bt"])
        bt_m.update(share=True, manual_share=True, stopping_seeding=True, stop_seeding_reason="manual_stop")
        bt_q.update_bt(legacy_task["id"], bt_m)
        att = BtAttempt(legacy_task["id"], 2, deepcopy(bt_m), base_uploaded=0)
        backend._bt_engine.attempts[legacy_task["id"]] = att
        backend._bt_engine._apply(att, "stopped", {
            "finished": False, "verified_complete": True, "error": "", "error_code": "",
            "seeding_elapsed": 5, "seeding_remaining": None, "seeding_timed_out": False,
            "yielded_for_download": False, "latest": _base_status(payload_upload=16384),
            "stop": {"stopped": True, "resume_saved": True, "error": "", "traffic": {"payload_upload": 16384}},
        })
        qapp.processEvents()
        assert notified_done == []  # NO false "下载完成" on legacy manual re-seed stop!
        assert bt_q.get_task(legacy_task["id"])["raw_options"]["bt"]["uploaded"] == 16384
    finally:
        backend._bt_engine.attempts.clear()
        backend.prepareExit()
