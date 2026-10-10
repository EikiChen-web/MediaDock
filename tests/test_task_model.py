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
    assert model.data(index, TaskListModel.SpeedRole) == "2.0 KiB/s"
    assert model.data(index, TaskListModel.EtaRole) == "01:30"


def test_metadata_event_exposes_author_and_only_emits_changed_metadata_roles() -> None:
    _app = QCoreApplication.instance() or QCoreApplication([])
    initial = {
        "id": "metadata-role-sentinel",
        "url": "https://example.com/watch/metadata",
        "title": "Fallback",
        "media_title": "Fallback",
        "author": "",
        "site": "generic",
        "thumbnail": "",
        "thumbnail_url": "",
        "status": "pending",
    }
    model = TaskListModel([initial])
    emissions: list[list[int]] = []
    model.dataChanged.connect(
        lambda _top_left, _bottom_right, roles: emissions.append(list(roles))
    )

    model.apply_event(
        "metadata",
        {
            **initial,
            "title": "Real title",
            "media_title": "Real title",
            "author": "Real uploader",
            "thumbnail_url": "https://images.example.test/real.jpg",
        },
    )

    index = model.index(0, 0)
    assert model.data(index, TaskListModel.AuthorRole) == "Real uploader"
    assert emissions == [
        [
            TaskListModel.TitleRole,
            TaskListModel.MediaTitleRole,
            TaskListModel.ThumbnailUrlRole,
            TaskListModel.AuthorRole,
        ]
    ]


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


def _model_ids(model: TaskListModel) -> list[str]:
    return [
        str(model.data(model.index(row, 0), TaskListModel.TaskIdRole))
        for row in range(model.rowCount())
    ]


def test_new_tasks_are_newest_first_live_and_after_database_restart(tmp_path) -> None:
    _app = QCoreApplication.instance() or QCoreApplication([])
    database_path = tmp_path / "newest-first.db"
    database = Database(database_path)
    queue = TaskQueue(database, restore=False)
    model = TaskListModel()
    queue.subscribe(model.apply_event)

    queue.enqueue(_task("A", "2026-08-19T00:00:01+00:00"))
    queue.enqueue(_task("B", "2026-08-19T00:00:02+00:00"))
    queue.enqueue(_task("C", "2026-08-19T00:00:03+00:00"))

    assert _model_ids(model) == ["C", "B", "A"]
    # UI newest-first must not change the queue's FIFO scheduling order.
    assert [task["id"] for task in queue.tasks] == ["A", "B", "C"]
    assert [task["id"] for task in database.list_tasks()] == ["C", "B", "A"]

    queue.update_progress("B", progress=25.0)
    queue.complete("A", schedule=False)
    assert _model_ids(model) == ["C", "B", "A"]

    restarted = TaskQueue(Database(database_path), restore=True)
    assert [task["id"] for task in restarted.tasks] == ["A", "B", "C"]
    restarted_model = TaskListModel(restarted.tasks)
    assert _model_ids(restarted_model) == ["C", "B", "A"]
    restarted_model.reset_tasks(restarted.tasks)
    assert _model_ids(restarted_model) == ["C", "B", "A"]


def test_same_created_at_uses_durable_enqueue_order_live_and_after_restart(tmp_path) -> None:
    _app = QCoreApplication.instance() or QCoreApplication([])
    database = Database(tmp_path / "newest-first-tie.db")
    queue = TaskQueue(database, restore=False)
    model = TaskListModel()
    queue.subscribe(model.apply_event)
    created_at = "2026-08-19T00:00:00+00:00"
    expected_live: list[str] = []
    for task_id in ("z-first", "a-second", "m-third"):
        queue.enqueue(_task(task_id, created_at))
        expected_live.insert(0, task_id)
        assert _model_ids(model) == expected_live

    live_tasks = queue.tasks
    assert [task["id"] for task in live_tasks] == ["z-first", "a-second", "m-third"]
    assert [task["enqueue_seq"] for task in live_tasks] == sorted(
        task["enqueue_seq"] for task in live_tasks
    )
    assert [task["id"] for task in database.list_tasks()] == [
        "m-third",
        "a-second",
        "z-first",
    ]
    original_tokens = {task["id"]: task["enqueue_seq"] for task in live_tasks}
    queue.update_progress("z-first", progress=25.0)
    queue.complete("a-second", schedule=False)
    assert _model_ids(model) == ["m-third", "a-second", "z-first"]
    assert {
        task["id"]: task["enqueue_seq"] for task in queue.tasks
    } == original_tokens

    restarted = TaskQueue(Database(database.path), restore=True)
    assert [task["id"] for task in restarted.tasks] == [
        "z-first",
        "a-second",
        "m-third",
    ]
    restarted_model = TaskListModel(restarted.tasks)
    assert _model_ids(restarted_model) == ["m-third", "a-second", "z-first"]


def test_created_at_remains_the_primary_display_sort_key(tmp_path) -> None:
    _app = QCoreApplication.instance() or QCoreApplication([])
    database = Database(tmp_path / "newest-first-created-at.db")
    queue = TaskQueue(database, restore=False)
    model = TaskListModel()
    queue.subscribe(model.apply_event)

    queue.enqueue(_task("newer-created-first", "2026-08-19T00:00:02+00:00"))
    queue.enqueue(_task("older-created-second", "2026-08-19T00:00:01+00:00"))

    assert _model_ids(model) == ["newer-created-first", "older-created-second"]
    assert [task["id"] for task in database.list_tasks()] == [
        "newer-created-first",
        "older-created-second",
    ]
