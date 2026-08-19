from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from mediadock.services.database import Database
from mediadock.services.task_queue import TaskQueue
from mediadock.ui.task_model import TaskListModel


def test_progress_event_emits_only_changed_progress_speed_eta_roles() -> None:
    _app = QCoreApplication.instance() or QCoreApplication([])
    initial = {
        "id": "role-sentinel",
        "url": "https://example.com/role-sentinel",
        "title": "ROLE_SENTINEL",
        "status": "downloading",
        "progress": 1.0,
        "downloaded_bytes": 10,
        "total_bytes": 1000,
        "speed": None,
        "eta": None,
    }
    model = TaskListModel([initial])
    emissions: list[list[int]] = []
    model.dataChanged.connect(
        lambda _top_left, _bottom_right, roles: emissions.append(list(roles))
    )

    model.apply_event(
        "progress",
        {
            **initial,
            "progress": 20.0,
            "speed": 2048.0,
            "eta": 90,
        },
    )

    assert emissions == [
        [
            TaskListModel.ProgressRole,
            TaskListModel.SpeedRole,
            TaskListModel.EtaRole,
        ]
    ]
    index = model.index(0, 0)
    assert model.data(index, TaskListModel.ProgressRole) == 20.0
    assert model.data(index, TaskListModel.SpeedRole) == "2.0 KB/s"
    assert model.data(index, TaskListModel.EtaRole) == "01:30"


def test_indeterminate_progress_is_live_only_and_preserves_durable_numeric_value(
    tmp_path,
) -> None:
    _app = QCoreApplication.instance() or QCoreApplication([])
    database = Database(tmp_path / "indeterminate.db")
    queue = TaskQueue(database, restore=False)
    model = TaskListModel()
    queue.subscribe(model.apply_event)
    task = _task("indeterminate", "2026-08-19T00:00:00+00:00")
    task.update({"status": "downloading", "progress": 42.0})
    queue.enqueue(task)

    queue.update_progress(
        "indeterminate",
        percent=None,
        indeterminate=True,
        downloaded_bytes=1_024,
    )

    index = model.index(0, 0)
    assert model.data(index, TaskListModel.ProgressRole) == -1.0
    assert queue.get_task("indeterminate")["progress"] == 42.0
    assert database.get_task("indeterminate")["progress"] == 42.0

    queue.update_progress(
        "indeterminate",
        percent=50.0,
        indeterminate=False,
        downloaded_bytes=2_048,
    )

    assert model.data(index, TaskListModel.ProgressRole) == 50.0
    assert database.get_task("indeterminate")["progress"] == 50.0


def _task(task_id: str, created_at: str) -> dict:
    return {
        "id": task_id,
        "url": f"https://example.com/{task_id}",
        "title": task_id,
        "media_title": task_id,
        "site": "generic",
        "status": "pending",
        "created_at": created_at,
        "updated_at": created_at,
    }
