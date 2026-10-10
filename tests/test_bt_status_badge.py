"""Native phase changes update card text and release the checking permit."""
from copy import deepcopy
from threading import Thread

import pytest
from PySide6.QtCore import QObject, QThread, QUrl
from PySide6.QtQml import QQmlApplicationEngine

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_transfer import make_bt_task
from mediadock.models.enums import Theme
from mediadock.services.bt_engine import BtAttempt
from mediadock.services.database import Database
from mediadock.services.task_queue import TaskQueue
from mediadock.ui.task_model import TaskListModel
from test_aria2_ui import backend, qapp, ROOT
from test_aria2_http import until
from test_bt_core import metadata


def find_badge(item):
    if item.objectName() == "taskStatusBadge":
        return item
    for child in item.childItems():
        found = find_badge(child)
        if found is not None:
            return found
    return None


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_queued_native_phase_updates_badge_without_payload(backend, qapp, tmp_path, theme):
    backend._settings_model.general.theme = theme
    task = backend._queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback"))
    task_id = task["id"]
    backend._queue.queue_for("bt")._tasks[task_id]["status"] = "checking"
    backend.setWorkspace("bt")
    bt = deepcopy(task["raw_options"]["bt"])
    bt["phase"] = "checking"
    backend._queue.update_bt(task_id, bt, phase="checking")
    attempt = BtAttempt(task_id, 1, bt)
    backend._bt_engine.attempts[task_id] = attempt
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    emissions = []
    model = backend.taskModel
    model.dataChanged.connect(lambda a, b, roles: emissions.append((list(roles), QThread.currentThread())))
    try:
        assert engine.rootObjects()
        root = engine.rootObjects()[0]
        until(qapp, lambda: find_badge(root.property("contentItem")) is not None)
        badge = find_badge(root.property("contentItem"))
        assert badge.property("text") == "校验中"
        def phase(value):
            event = {"phase": value, "upload_rate": 0, "uploaded": 0, "peers": 0,
                     "connected_seeds": 0, "full_seed": False, "file_progress": [0, 0],
                     "resume_state": "missing", "tracker_error": 0, "downloaded": 0,
                     "total": 100, "download_rate": 0, "file_verified": True}
            thread = Thread(target=lambda: backend._bt_engine.emit_event(attempt, "progress", event))
            thread.start()
            thread.join(2)
            assert not thread.is_alive()
        phase("waiting_peers")
        until(qapp, lambda: badge.property("text") == "等待节点")
        assert backend._queue.get_task(task_id)["status"] == "downloading"
        assert any(model.StatusTextRole in roles for roles, _ in emissions)
        assert all(thread == model.thread() for _, thread in emissions)
        phase("downloading")
        until(qapp, lambda: badge.property("text") == "下载中")
        bt = deepcopy(backend._queue.get_task(task_id)["raw_options"]["bt"])
        bt.update(phase="selected_complete", selected_complete=True, full_seed=False)
        backend._queue.update_bt(task_id, bt)
        backend._queue.complete(task_id, schedule=False)
        until(qapp, lambda: badge.property("text") == "所选内容已完成")
        assert not backend._queue.get_task(task_id)["raw_options"]["bt"]["full_seed"]
        # Sharing starts only after selected completion, as in the product.
        backend._queue.queue_for("bt")._tasks[task_id]["status"] = "downloading"
        phase("sharing")
        until(qapp, lambda: badge.property("text") == "分享中")
        backend._queue.pause(task_id)
        until(qapp, lambda: badge.property("text") == "已暂停")
        backend._queue.fail(task_id, code="fixture", message="fixture", schedule=False)
        until(qapp, lambda: badge.property("text") == "失败")
        assert not warnings, warnings
    finally:
        backend._bt_engine.attempts.pop(task_id, None)
        dispose_qml_engine(engine)


@pytest.mark.parametrize("phase,text", [("metadata", "获取元数据"), ("preview_metadata", "获取元数据"),
    ("waiting_selection", "等待选择"), ("pending", "等待"), ("checking", "校验中"),
    ("waiting_peers", "等待节点"), ("downloading", "下载中"), ("sharing", "分享中")])
def test_active_bt_phase_display_mapping(phase, text, qapp, tmp_path):
    task = make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback")
    task["status"] = "downloading"
    task["raw_options"]["bt"]["phase"] = phase
    model = TaskListModel([task])
    assert model.data(model.index(0), model.StatusTextRole) == text


def test_restart_paused_wins_over_saved_native_phase(qapp, tmp_path):
    database = Database(tmp_path / "tasks.db")
    queue = TaskQueue(database, restore=False)
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback"))
    queue._tasks[task["id"]]["status"] = "checking"
    bt = deepcopy(task["raw_options"]["bt"])
    bt["phase"] = "waiting_peers"
    queue.update_bt(task["id"], bt)
    restored = TaskQueue(Database(database.path), restore=True)
    model = TaskListModel(restored.tasks)
    assert model.data(model.index(0), model.StatusRole) == "paused"
    assert model.data(model.index(0), model.StatusTextRole) == "已暂停"


@pytest.mark.parametrize("engine", ["aria2_http", "yt_dlp"])
def test_other_engines_ignore_bt_like_phase(engine, qapp):
    task = {"id": "plain", "status": "downloading", "raw_options": {"engine": engine,
            "file_transfer": {"phase": "checking"}}}
    model = TaskListModel([task])
    assert model.data(model.index(0), model.StatusTextRole) == "下载中"
