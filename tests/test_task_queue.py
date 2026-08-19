from __future__ import annotations

from mediadock.models.task import DownloadTask
from mediadock.services.database import Database
from mediadock.services.task_queue import TaskQueue


class FakeProcessManager:
    def __init__(self) -> None:
        self.started: list[str] = []
        self.stopped: list[str] = []

    def start_task(self, task: dict[str, object]) -> bool:
        self.started.append(str(task["id"]))
        return True

    def stop_task(self, task_id: str) -> None:
        self.stopped.append(task_id)


class AsynchronousProcessManager(FakeProcessManager):
    def __init__(self) -> None:
        super().__init__()
        self.running: set[str] = set()

    def start_task(self, task: dict[str, object]) -> bool:
        task_id = str(task["id"])
        self.started.append(task_id)
        self.running.add(task_id)
        return True

    def is_running(self, task_id: str) -> bool:
        return task_id in self.running

    def finish_stop(self, task_id: str) -> None:
        self.running.discard(task_id)


def make_task(task_id: str, site: str, status: str = "pending") -> dict[str, object]:
    host = "youtube.com" if site == "youtube" else "bilibili.com"
    return {
        "id": task_id,
        "url": f"https://{host}/watch/{task_id}",
        "site": site,
        "status": status,
        "title": task_id,
    }


def test_concurrency_starts_next_task_after_completion(tmp_path) -> None:
    manager = FakeProcessManager()
    queue = TaskQueue(
        Database(tmp_path / "queue.db"),
        manager,
        network_checker=lambda: True,
        max_concurrent=1,
    )
    queue.enqueue(make_task("first", "bilibili"))
    queue.enqueue(make_task("second", "bilibili"))

    assert queue.pump() == ["first"]
    assert queue.get_task("first")["status"] == "downloading"
    assert queue.get_task("second")["status"] == "pending"

    queue.complete("first")
    assert manager.started == ["first", "second"]
    assert queue.get_task("second")["status"] == "downloading"


def test_rolling_total_estimate_is_not_promoted_to_an_exact_task_total() -> None:
    queue = TaskQueue(restore=False)
    queue.enqueue(make_task("estimate", "bilibili"))

    queue.update_progress(
        "estimate",
        downloaded_bytes=100,
        total_bytes=None,
        total_bytes_estimate=1_000,
    )
    queue.update_progress(
        "estimate",
        downloaded_bytes=200,
        total_bytes=None,
        total_bytes_estimate=2_000,
    )

    task = queue.get_task("estimate")
    assert task is not None
    assert task["total_bytes"] is None
    assert task["total_bytes_estimate"] == 2_000


def test_youtube_waits_for_proxy_without_blocking_bilibili(tmp_path) -> None:
    manager = FakeProcessManager()
    queue = TaskQueue(
        Database(tmp_path / "routes.db"),
        manager,
        network_checker=lambda: False,
        max_concurrent=1,
    )
    queue.enqueue(make_task("youtube", "youtube"))
    queue.enqueue(make_task("bilibili", "bilibili"))

    assert queue.pump() == ["bilibili"]
    assert queue.get_task("youtube")["status"] == "waiting_network"
    assert queue.get_task("youtube")["error_code"] == "proxy_unavailable"
    assert queue.get_task("bilibili")["status"] == "downloading"


def test_network_restore_starts_waiting_youtube(tmp_path) -> None:
    manager = FakeProcessManager()
    queue = TaskQueue(
        Database(tmp_path / "network.db"),
        manager,
        network_checker=lambda: False,
    )
    queue.enqueue(make_task("youtube", "youtube"))
    queue.pump()

    assert queue.set_proxy_available(True) == ["youtube"]
    assert queue.get_task("youtube")["status"] == "downloading"


def test_pause_resume_cancel_and_retry(tmp_path) -> None:
    manager = FakeProcessManager()
    queue = TaskQueue(Database(tmp_path / "states.db"), manager)
    queue.enqueue(make_task("one", "bilibili"))
    queue.pump()

    queue.pause("one", schedule=False)
    assert queue.get_task("one")["status"] == "paused"
    assert manager.stopped == ["one"]

    queue.resume("one")
    assert queue.get_task("one")["status"] == "downloading"
    queue.cancel("one", schedule=False)
    assert queue.get_task("one")["status"] == "cancelled"

    queue.retry("one", start=False)
    assert queue.get_task("one")["status"] == "pending"
    assert queue.get_task("one")["error_message"] is None


def test_pause_keeps_concurrency_slot_until_child_really_exits(tmp_path) -> None:
    manager = AsynchronousProcessManager()
    queue = TaskQueue(Database(tmp_path / "async-stop.db"), manager, max_concurrent=1)
    queue.enqueue(make_task("first", "bilibili"))
    queue.enqueue(make_task("second", "bilibili"))
    queue.pump()

    queue.pause("first")

    assert manager.started == ["first"]
    assert queue.get_task("second")["status"] == "pending"
    manager.finish_stop("first")
    queue.process_stopped("first")
    assert manager.started == ["first", "second"]


def test_full_queue_still_marks_youtube_waiting_when_proxy_is_down(tmp_path) -> None:
    manager = AsynchronousProcessManager()
    queue = TaskQueue(
        Database(tmp_path / "full-network.db"),
        manager,
        network_checker=lambda: False,
        max_concurrent=1,
    )
    queue.enqueue(make_task("active-bili", "bilibili"))
    queue.pump()
    queue.enqueue(make_task("queued-youtube", "youtube"))

    queue.pump()

    assert queue.get_task("queued-youtube")["status"] == "waiting_network"
    assert manager.started == ["active-bili"]


def test_restart_recovers_active_task_as_paused_and_keeps_pending(tmp_path) -> None:
    database = Database(tmp_path / "restore.db")
    database.upsert_task(make_task("active", "youtube", "downloading"))
    database.upsert_task(make_task("waiting", "bilibili", "pending"))

    restarted = TaskQueue(database, restore=True)

    assert restarted.get_task("active")["status"] == "paused"
    assert restarted.get_task("waiting")["status"] == "pending"
    assert database.get_task("active")["status"] == "paused"


def test_shutdown_stops_process_and_persists_pause(tmp_path) -> None:
    database = Database(tmp_path / "shutdown.db")
    manager = FakeProcessManager()
    queue = TaskQueue(database, manager)
    queue.enqueue(make_task("active", "bilibili"))
    queue.pump()

    queue.shutdown()

    assert manager.stopped == ["active"]
    assert database.get_task("active")["status"] == "paused"


def test_download_task_model_is_accepted_and_known_site_is_inferred(tmp_path) -> None:
    queue = TaskQueue(Database(tmp_path / "model.db"), network_checker=False)
    model = DownloadTask(
        id="model",
        url="https://music.youtube.com/watch?v=abc",
    )

    queued = queue.enqueue(model)
    queue.pump()

    assert queued["site"] == "youtube"
    assert queue.get_task("model")["status"] == "waiting_network"
