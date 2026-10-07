from __future__ import annotations

import pytest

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


def make_task(task_id: str, site: str, status: str = "pending", *, route: str = "direct") -> dict[str, object]:
    host = "youtube.com" if site == "youtube" else "bilibili.com"
    return {
        "id": task_id,
        "url": f"https://{host}/watch/{task_id}",
        "site": site,
        "status": status,
        "title": task_id,
        "proxy_mode": route,
    }


@pytest.mark.parametrize("trigger", [
    "pump", "start_pending", "enqueue", "network_restored", "remove",
    "set_max_concurrent", "process_stopped", "complete", "fail", "skip",
    "pause", "cancel", "resume", "retry", "start",
])
def test_scheduling_gate_blocks_every_queue_start_path(trigger):
    manager = FakeProcessManager()
    queue = TaskQueue(process_manager=manager, restore=False)
    first = make_task("first", "bilibili")
    queue.enqueue(first, start=True)
    queue.enqueue(make_task("pending", "bilibili"))
    queue.enqueue(make_task("completed", "bilibili", "completed"))
    queue.enqueue(make_task("paused", "bilibili", "paused"))
    queue.enqueue(make_task("failed", "bilibili", "failed"))
    assert queue.set_scheduling_blocked(True)
    assert queue.scheduling_blocked
    assert not queue.set_scheduling_blocked(True)
    if trigger not in {"complete", "fail", "skip", "pause", "cancel", "process_stopped"}:
        queue.complete("first", schedule=False)
    actions = {
        "pump": queue.pump,
        "start_pending": queue.start_pending,
        "enqueue": lambda: queue.enqueue(make_task("new", "bilibili"), start=True),
        "network_restored": lambda: queue.set_proxy_available(True),
        "remove": lambda: queue.remove("completed"),
        "set_max_concurrent": lambda: queue.set_max_concurrent(3),
        "process_stopped": lambda: queue.process_stopped("first"),
        "complete": lambda: queue.complete("first"),
        "fail": lambda: queue.fail("first"),
        "skip": lambda: queue.skip("first"),
        "pause": lambda: queue.pause("first"),
        "cancel": lambda: queue.cancel("first"),
        "resume": lambda: queue.resume("paused"),
        "retry": lambda: queue.retry("failed"),
        "start": lambda: queue.start("pending"),
    }
    events = []
    queue.subscribe(lambda event, task: events.append(event))
    actions[trigger]()
    assert queue.pump() == []
    assert manager.started == ["first"]
    assert queue.get_task("pending")["status"] == "pending"
    assert "started" not in events
    assert queue.set_scheduling_blocked(False)
    assert queue.pump()[0] == "pending"


def test_start_selected_pending_uses_admission_without_starting_other_tasks():
    manager = FakeProcessManager()
    queue = TaskQueue(process_manager=manager, restore=False, max_concurrent=1)
    queue.enqueue(make_task("other", "bilibili"))
    queue.enqueue(make_task("chosen", "bilibili"))
    queue.enqueue(make_task("later", "bilibili"))
    assert queue.start("chosen")["status"] == "downloading"
    assert manager.started == ["chosen"]
    assert queue.get_task("other")["status"] == "pending"
    assert queue.start("other")["status"] == "pending"
    assert manager.started == ["chosen"]
    queue.pause("chosen", schedule=False)
    assert queue.resume("chosen")["status"] == "pending"
    # Resume retains the existing queue-order contract.
    assert manager.started == ["chosen", "other"]


def test_start_selected_failure_does_not_admit_another_task():
    queue = TaskQueue(process_manager=lambda task: False, restore=False, max_concurrent=2)
    queue.enqueue(make_task("other", "bilibili"))
    queue.enqueue(make_task("chosen", "bilibili"))
    assert queue.start("chosen")["status"] == "failed"
    assert queue.get_task("other")["status"] == "pending"


def test_scheduling_gate_blocks_replenishment_after_synchronous_start_failure():
    started = []

    def start(task):
        started.append(task["id"])
        if task["id"] == "first":
            queue.set_scheduling_blocked(True)
            return False
        return True

    queue = TaskQueue(process_manager=start, restore=False)
    queue.enqueue(make_task("first", "bilibili"))
    queue.enqueue(make_task("pending", "bilibili"))
    assert queue.pump() == []
    assert queue.get_task("first")["status"] == "failed"
    assert queue.get_task("pending")["status"] == "pending"
    assert started == ["first"]
    queue.set_scheduling_blocked(False)
    assert queue.pump() == ["pending"]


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
    queue.enqueue(make_task("youtube", "youtube", route="proxy"))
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
    queue.enqueue(make_task("youtube", "youtube", route="proxy"))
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
    queue.enqueue(make_task("queued-youtube", "youtube", route="proxy"))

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
        proxy_mode="proxy",
    )

    queued = queue.enqueue(model)
    queue.pump()

    assert queued["site"] == "youtube"
    assert queue.get_task("model")["status"] == "waiting_network"
