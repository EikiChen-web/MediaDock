"""R18 auto-seeding, manual seeding controls, monotonic timer, and slot yielding tests."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from threading import Event
import time

import pytest
from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_errors import BtInputError
from mediadock.core.bt_seeding import (
    DEFAULT_SEEDING_POLICY,
    MAX_SEEDING_MINUTES,
    OFF_SEEDING_POLICY,
    format_seeding_duration,
    format_seeding_policy,
    new_seeding_policy,
    task_seeding_policy,
    validate_seeding_policy,
)
from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.queue_policy import RECOMMENDED, validate_policy
from mediadock.models.settings import AppSettings
from mediadock.services import bt_engine as bt_engine_module
from mediadock.services.database import Database
from mediadock.services.settings_service import SettingsService
from mediadock.services.task_queue import TaskQueue
from mediadock.ui.task_model import TaskListModel
from test_aria2_ui import backend as ui_backend, qapp, ROOT  # noqa: F401
from test_bt_core import metadata


class FakeBtManager:
    def __init__(self):
        self.started = []
        self.stops = []
        self.running = set()

    def start_task(self, task):
        self.started.append(task["id"])
        self.running.add(task["id"])
        return True

    def stop_task(self, task_id):
        self.stops.append(task_id)

    def is_running(self, task_id):
        return task_id in self.running


def _wait(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError("condition timed out")


class _ScriptedBtOwner:
    def __init__(self, steps):
        self._steps = list(steps)
        self._index = 0
        self.stop_calls = []
        self.requests = []

    def request(self, op, *args):
        self.requests.append((op, args))
        if op == "status":
            if self._index < len(self._steps):
                sample = self._steps[self._index]
                if self._index + 1 < len(self._steps):
                    self._index += 1
                return dict(sample)
            return dict(self._steps[-1])
        return {"applied": True}

    def add_converged(self, op, task, attempt, data):
        self.requests.append((op, (task, attempt, data)))
        return {"added": True}

    def stop_converged(self, task, attempt):
        self.stop_calls.append((task, attempt))
        return {"stopped": True, "resume_saved": True, "error": ""}

    def close(self):
        return None


def test_seeding_policy_validation_and_formatting():
    assert validate_seeding_policy(DEFAULT_SEEDING_POLICY) == {"schema": 1, "mode": "timed", "duration_minutes": 60}
    assert new_seeding_policy("off", 60) == OFF_SEEDING_POLICY
    assert new_seeding_policy("continuous", 99) == {"schema": 1, "mode": "continuous", "duration_minutes": 0}
    assert new_seeding_policy("timed", 30) == {"schema": 1, "mode": "timed", "duration_minutes": 30}
    assert new_seeding_policy("timed", MAX_SEEDING_MINUTES)["duration_minutes"] == MAX_SEEDING_MINUTES

    assert task_seeding_policy({}) == OFF_SEEDING_POLICY
    assert format_seeding_policy(DEFAULT_SEEDING_POLICY) == "完成后做种 1 小时"
    assert format_seeding_policy(new_seeding_policy("timed", 30)) == "完成后做种 30 分钟"
    assert format_seeding_policy(OFF_SEEDING_POLICY) == "完成后停止（不自动做种）"
    assert format_seeding_policy(new_seeding_policy("continuous", 0)) == "完成后持续做种"
    assert format_seeding_duration(65) == "01:05"
    assert format_seeding_duration(3665) == "1:01:05"

    for bad in (
        {"schema": 2, "mode": "off", "duration_minutes": 0},
        {"schema": 1, "mode": "timed", "duration_minutes": 0},
        {"schema": 1, "mode": "timed", "duration_minutes": MAX_SEEDING_MINUTES + 1},
        {"schema": 1, "mode": "timed", "duration_minutes": True},
        {"schema": 1, "mode": "off", "duration_minutes": 10},
        {"schema": 1, "mode": "unknown", "duration_minutes": 0},
    ):
        with pytest.raises(BtInputError):
            validate_seeding_policy(bad)


def test_r17_settings_migrate_to_r18_default_without_retroactive_legacy_task_seeding(tmp_path):
    settings_path = tmp_path / "settings.json"
    r17_payload = {
        "schema_version": 1,
        "general": {"download_directory": str(tmp_path / "dl")},
        "transfers": {
            "schema": 1,
            "bt": {"directory": str(tmp_path / "bt"), "download_limit": 0, "upload_limit": 0},
        },
    }
    import json
    settings_path.write_text(json.dumps(r17_payload), encoding="utf-8")
    service = SettingsService(settings_path)
    model = service.load_model()
    assert model.bt_seeding_policy() == DEFAULT_SEEDING_POLICY

    model.transfers["bt"]["seeding"] = new_seeding_policy("timed", 45)
    service.save_model(model)
    reloaded = SettingsService(settings_path).load_model()
    assert reloaded.bt_seeding_policy() == {"schema": 1, "mode": "timed", "duration_minutes": 45}

    legacy_meta = metadata()
    legacy_task = make_bt_task(legacy_meta, str(tmp_path), [4, 0], "loopback")
    del legacy_task["raw_options"]["bt"]["seeding_policy"]
    assert task_seeding_policy(legacy_task["raw_options"]["bt"]) == OFF_SEEDING_POLICY


def test_restore_clears_transient_seeding_flags_and_preserves_policy(tmp_path):
    db = Database(tmp_path / "mediadock.db")
    queue = TaskQueue(db)
    task = make_bt_task(
        metadata(),
        str(tmp_path),
        [4, 0],
        "loopback",
        layout_mode="natural",
        seeding_policy=new_seeding_policy("timed", 30),
    )
    queue.enqueue(task, start=False)
    bt = deepcopy(queue.get_task(task["id"])["raw_options"]["bt"])
    bt.update(share=True, manual_share=True, stopping_seeding=True, seeding_elapsed=42, seeding_remaining=100, phase="sharing")
    queue.update_bt(task["id"], bt)
    db.update_task(task["id"], status="sharing")

    restored_queue = TaskQueue(db, restore=True, auto_resume=True)
    restored = restored_queue.get_task(task["id"])
    rbt = restored["raw_options"]["bt"]
    assert restored["status"] == "paused"
    assert rbt["share"] is False
    assert rbt["manual_share"] is False
    assert rbt["stopping_seeding"] is False
    assert rbt["seeding_elapsed"] == 0
    assert rbt["seeding_remaining"] is None
    assert rbt["seeding_policy"] == {"schema": 1, "mode": "timed", "duration_minutes": 30}


def test_timed_auto_seeding_synthetic_clock_expiry_returns_to_completed(tmp_path):
    db = Database(tmp_path / "mediadock.db")
    fake_clock = [1000.0]
    status_samples = [
        {
            "phase": "downloading",
            "downloaded": 100,
            "total": 100,
            "download_rate": 0,
            "upload_rate": 2048,
            "uploaded": 512,
            "payload": 100,
            "payload_upload": 512,
            "peers": 1,
            "connected_seeds": 0,
            "complete": True,
            "full_seed": False,
            "file_progress": [100, 0],
            "file_transferred": [100, 0],
            "file_verified": True,
            "error": "",
            "tracker_error": 0,
            "resume_state": "loaded",
            "network_status": {},
            "peer_sources": {},
        },
        {
            "phase": "sharing",
            "downloaded": 100,
            "total": 100,
            "download_rate": 0,
            "upload_rate": 4096,
            "uploaded": 8192,
            "payload": 100,
            "payload_upload": 8192,
            "peers": 1,
            "connected_seeds": 0,
            "complete": True,
            "full_seed": False,
            "file_progress": [100, 0],
            "file_transferred": [100, 0],
            "file_verified": True,
            "error": "",
            "tracker_error": 0,
            "resume_state": "loaded",
            "network_status": {},
            "peer_sources": {},
        },
    ]
    owner = _ScriptedBtOwner(status_samples)
    engine = bt_engine_module.BtEngine(["echo"], tmp_path, read_seeding_policy=lambda: new_seeding_policy("timed", 60))
    engine.owner = owner
    engine._monotonic = lambda: fake_clock[0]
    events = []
    engine.emit_event = lambda token, kind, value: events.append((token, kind, value))
    queue = TaskQueue(db, process_manager=engine)
    engine.queue = queue

    task = make_bt_task(
        metadata(),
        str(tmp_path),
        [4, 0],
        "loopback",
        layout_mode="natural",
        seeding_policy=new_seeding_policy("timed", 60),
    )
    queue.enqueue(task, start=False)

    # First poll starts seeding clock at 1000.0 -> emits sharing phase; then advance synthetic clock 3600s.
    orig_emit = engine.emit_event

    def advancing_emit(token, kind, value):
        orig_emit(token, kind, value)
        if kind == "progress" and value.get("phase") == "sharing":
            fake_clock[0] = 4605.0

    engine.emit_event = advancing_emit
    attempt = bt_engine_module.BtAttempt(task["id"], 1, deepcopy(task["raw_options"]["bt"]))
    engine._run(attempt)

    progress_events = [val for _, kind, val in events if kind == "progress"]
    stopped_events = [val for _, kind, val in events if kind == "stopped"]
    assert any(p.get("phase") == "sharing" and p.get("seeding_remaining") == 3600 for p in progress_events)
    assert len(stopped_events) == 1
    stopped = stopped_events[0]
    assert stopped["finished"] is True
    assert stopped["seeding_timed_out"] is True
    assert stopped["seeding_elapsed"] == 3605
    assert stopped["seeding_remaining"] == 0
    assert owner.stop_calls == [(task["id"], 1)]

    # Apply final stopped event through BtEngine._apply as Qt does on main thread.
    engine.attempts[task["id"]] = attempt
    engine._apply(attempt, "stopped", stopped)
    final_task = queue.get_task(task["id"])
    assert final_task["status"] == "completed"
    assert final_task["raw_options"]["bt"]["uploaded"] == 8192
    assert final_task["raw_options"]["bt"]["selected_complete"] is True
    assert final_task["raw_options"]["bt"]["share"] is False


def test_manual_seeding_roles_and_stop_confirmation_boundary(tmp_path):
    db = Database(tmp_path / "mediadock.db")
    manager = FakeBtManager()
    queue = TaskQueue(db, process_manager=manager)
    dl = tmp_path / "downloads"
    dl.mkdir()
    task = make_bt_task(metadata(), str(dl), [4, 0], "loopback", layout_mode="natural")
    queue.enqueue(task, start=False)

    # Incomplete task cannot start manual seeding.
    with pytest.raises(ValueError):
        queue.share_bt(task["id"])

    # Mark selected_complete and complete cleanly.
    bt = deepcopy(queue.get_task(task["id"])["raw_options"]["bt"])
    bt.update(selected_complete=True, full_seed=False, uploaded=2048)
    queue.update_bt(task["id"], bt)
    queue.complete(task["id"], final_filepath=bt["display_path"])

    model = TaskListModel([queue.get_task(task["id"])])
    idx = model.index(0, 0)
    assert model.data(idx, model.CanStartSeedingRole) is True
    assert model.data(idx, model.CanStopSeedingRole) is False
    assert model.data(idx, model.StatusTextRole) == "所选内容已完成"
    assert "所选内容已完成" in model.data(idx, model.TypeSummaryRole)
    assert "已上传 2.0 KiB" in model.data(idx, model.TypeSummaryRole)

    # Start manual seeding via single backend queue writer -> transitions to sharing.
    queue.share_bt(task["id"])
    active = queue.get_task(task["id"])
    assert task["id"] in manager.started
    assert active["raw_options"]["bt"]["manual_share"] is True
    bt_sharing = deepcopy(active["raw_options"]["bt"])
    bt_sharing.update(phase="sharing", upload_rate=0, uploaded=2048, connected_peers=0, connected_seeds=0, seeding_elapsed=12)
    queue.update_bt(task["id"], bt_sharing, phase="sharing")
    model.reset_tasks([queue.get_task(task["id"])])
    idx = model.index(0, 0)
    assert model.data(idx, model.CanStartSeedingRole) is False
    assert model.data(idx, model.CanStopSeedingRole) is True
    assert model.data(idx, model.StatusTextRole) == "分享中"
    assert "部分内容做种" in model.data(idx, model.TypeSummaryRole)
    assert "等待下载方" in model.data(idx, model.TypeSummaryRole)

    # While process is still running, stop_seeding sets stopping_seeding=True and keeps sharing until stopped!
    manager.running.add(task["id"])
    queue.stop_seeding(task["id"])
    pending_stop = queue.get_task(task["id"])
    assert task["id"] in manager.stops
    assert pending_stop["status"] == "sharing"
    assert pending_stop["raw_options"]["bt"]["stopping_seeding"] is True
    model.reset_tasks([pending_stop])
    assert model.data(model.index(0, 0), model.StoppingSeedingRole) is True
    assert model.data(model.index(0, 0), model.CanStopSeedingRole) is False
    assert "正在停止做种" in model.data(model.index(0, 0), model.TypeSummaryRole)

    # Confirm stop -> completes back to completed cleanly.
    manager.running.discard(task["id"])
    bt_done = deepcopy(queue.get_task(task["id"])["raw_options"]["bt"])
    bt_done.update(share=False, manual_share=False, stopping_seeding=False, upload_rate=0)
    queue.update_bt(task["id"], bt_done)
    queue.complete(task["id"], final_filepath=bt_done["display_path"])
    assert queue.get_task(task["id"])["status"] == "completed"


def test_auto_seeding_yields_slot_when_bt_download_waits(tmp_path):
    db = Database(tmp_path / "mediadock.db")
    manager = FakeBtManager()
    policy = validate_policy({**RECOMMENDED, "bt": 1})
    queue = TaskQueue(db, process_manager=manager)
    queue.configure_policy(policy)
    dl1 = tmp_path / "dl1"
    dl2 = tmp_path / "dl2"
    dl1.mkdir()
    dl2.mkdir()

    meta1 = metadata()
    meta2 = deepcopy(metadata())
    meta2["hashes"] = {"v1": "b" * 40}
    meta2["files"] = [{"index": 0, "path": "Other/b.bin", "size": 50}]

    t1 = make_bt_task(meta1, str(dl1), [4, 0], "loopback", layout_mode="natural", seeding_policy=new_seeding_policy("timed", 60))
    t2 = make_bt_task(meta2, str(dl2), [4], "loopback", layout_mode="natural")

    queue.enqueue(t1, start=True)
    manager.running.add(t1["id"])
    bt1 = deepcopy(queue.get_task(t1["id"])["raw_options"]["bt"])
    bt1.update(selected_complete=True, phase="sharing", manual_share=False)
    queue.update_bt(t1["id"], bt1, phase="sharing")
    assert queue.get_task(t1["id"])["status"] == "sharing"
    assert queue.summary()["sharing_active"] == 1
    assert queue.summary()["downloading_active"] == 0

    # Enqueuing a new BT download triggers slot yield on the auto-seeding task without exceeding bt=1!
    queue.enqueue(t2, start=True)
    assert t1["id"] in manager.stops
    assert queue.get_task(t1["id"])["raw_options"]["bt"]["stopping_seeding"] is True
    assert queue.get_task(t2["id"])["status"] == "pending"
    assert t2["id"] not in manager.started

    # Once t1 finishes stopping cleanly, t2 starts in the freed slot.
    manager.running.discard(t1["id"])
    bt1_done = deepcopy(queue.get_task(t1["id"])["raw_options"]["bt"])
    bt1_done.update(share=False, manual_share=False, stopping_seeding=False)
    queue.update_bt(t1["id"], bt1_done)
    queue.complete(t1["id"], final_filepath=bt1_done["display_path"])
    assert queue.get_task(t1["id"])["status"] == "completed"
    assert t2["id"] in manager.started


def test_seeding_verification_failure_refuses_false_complete_or_seed(tmp_path):
    db = Database(tmp_path / "mediadock.db")
    missing_sample = {
        "phase": "downloading",
        "downloaded": 0,
        "total": 100,
        "download_rate": 0,
        "upload_rate": 0,
        "uploaded": 0,
        "payload": 0,
        "payload_upload": 0,
        "peers": 0,
        "connected_seeds": 0,
        "complete": False,
        "full_seed": False,
        "file_progress": [0, 0],
        "file_transferred": [0, 0],
        "file_verified": True,
        "error": "",
        "tracker_error": 0,
        "resume_state": "missing",
        "network_status": {},
        "peer_sources": {},
    }
    owner = _ScriptedBtOwner([missing_sample])
    engine = bt_engine_module.BtEngine(["echo"], tmp_path)
    engine.owner = owner
    events = []
    engine.emit_event = lambda token, kind, value: events.append((token, kind, value))
    queue = TaskQueue(db, process_manager=engine)
    engine.queue = queue

    task = make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback", layout_mode="natural")
    bt = deepcopy(task["raw_options"]["bt"])
    bt.update(selected_complete=True, share=True, manual_share=True)
    task["raw_options"]["bt"] = bt
    queue.enqueue(task, start=False)

    attempt = bt_engine_module.BtAttempt(task["id"], 1, deepcopy(bt))
    engine.attempts[task["id"]] = attempt
    engine._run(attempt)
    stopped = [val for _, kind, val in events if kind == "stopped"][0]
    assert stopped["finished"] is False
    assert stopped["error_code"] == "bt_seed_verification_failed"
    assert "缺失" in stopped["error"]

    engine._apply(attempt, "stopped", stopped)
    failed = queue.get_task(task["id"])
    assert failed["status"] == "failed"
    assert failed["raw_options"]["bt"]["selected_complete"] is False


def test_qml_seeding_controls_and_settings_round_trip(ui_backend, qapp, tmp_path):
    engine = QQmlApplicationEngine()
    engine.setInitialProperties({"backend": ui_backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        assert engine.rootObjects()
        window = engine.rootObjects()[0]
        settings_dialog = window.findChild(QObject, "settingsDialog")
        assert settings_dialog is not None
        assert ui_backend.settings["btSeedingMode"] == "timed"
        assert ui_backend.settings["btSeedingMinutes"] == 60

        settings_dialog.open()
        qapp.processEvents()
        preset = settings_dialog.findChild(QObject, "settingsBtSeedingPreset")
        spin = settings_dialog.findChild(QObject, "settingsBtSeedingMinutes")
        save_btn = settings_dialog.findChild(QObject, "settingsSave")
        assert preset is not None and spin is not None and save_btn is not None
        preset.setProperty("currentIndex", 5)  # Custom minutes
        spin.setProperty("value", 90)
        save_btn.clicked.emit()
        qapp.processEvents()
        assert ui_backend.settings["btSeedingMode"] == "timed"
        assert ui_backend.settings["btSeedingMinutes"] == 90
    finally:
        dispose_qml_engine(engine)
