"""Application lifecycle owner; scheduling belongs to three persistent queues."""
from copy import deepcopy
import time
from uuid import uuid4

from mediadock.core.bt_transfer import assert_bt_targets_available, is_bt_task
from mediadock.core.file_transfer import assert_target_available
from mediadock.core.queue_identity import task_identity
from mediadock.core.queue_policy import RECOMMENDED, validate_policy
from .task_queue import TaskQueue, ACTIVE_STATUSES


def independent_policy(value):
    result = validate_policy(value)
    # The old shared setting is accepted only as an internal migration input.
    return {**result, "mode": "independent", "independent_confirmed": True}


class WorkspaceQueue(TaskQueue):
    KIND = ""

    def __init__(self, *args, **kwargs):
        kwargs["queue_kind"] = self.KIND
        super().__init__(*args, **kwargs)
        self.configure_policy(RECOMMENDED, schedule=False)

    def configure_policy(self, value, *, shared_limit=None, schedule=True):
        policy = independent_policy(value)
        self.max_concurrent = policy["file" if self.KIND == "http" else self.KIND]
        super().configure_policy(policy, schedule=schedule)

    def request_safe_stop(self, *, exit_token=None):
        self.set_scheduling_blocked(True)
        errors = []
        for task in self.tasks:
            if task["id"] in self.running_ids or task["status"] in ACTIVE_STATUSES:
                try:
                    self.pause(task["id"], schedule=False, exit_token=exit_token)
                except Exception as exc:
                    errors.append((task["id"], type(exc).__name__))
        return errors

    @property
    def safe(self):
        # An uncertain stop retains its active slot, even if its displayed
        # state is paused. Only the engine's confirmation releases that slot.
        return not self.running_ids

    def shutdown(self):
        return self.request_safe_stop()


class VideoQueue(WorkspaceQueue):
    KIND = "video"


class HttpQueue(WorkspaceQueue):
    KIND = "http"


class BtQueue(WorkspaceQueue):
    KIND = "bt"


class DownloadCoordinator:
    _TASK_METHODS = frozenset({
        "start", "pause", "pause_task", "resume", "resume_task", "cancel", "cancel_task",
        "retry", "retry_task", "update_bt", "observe_bt", "share_bt", "stop_seeding",
        "mark_bt_download_completed", "finish_bt_seeding", "update_metadata",
        "update_file_transfer", "update_progress", "mark_merging", "complete", "skip", "fail",
        "process_stopped", "hold_file_stop", "hold_bt_stop", "finish_file_removal", "remove",
        "prepare_bt_files", "admit_bt_files", "finish_bt_files",
    })

    def __init__(self, database=None, process_manager=None, network_checker=None,
                 *, restore=True, auto_resume=False, policy=None):
        self.database = database
        self.process_manager = process_manager
        self.queues = {kind: cls(database, process_manager, network_checker,
                                restore=restore, auto_resume=auto_resume)
                       for kind, cls in (("video", VideoQueue), ("http", HttpQueue), ("bt", BtQueue))}
        self.configure_policy(policy or RECOMMENDED, schedule=False)
        self.stop_errors = []
        self.exit_token = None

    def queue_for(self, kind):
        return self.queues["http" if kind == "file" else kind]

    @property
    def tasks(self):
        # Read-only projection, never an admission order.
        return [task for queue in self.queues.values() for task in queue.tasks]

    @property
    def task_count(self):
        return sum(queue.task_count for queue in self.queues.values())

    def public_bt_names(self):
        return self.queue_for("bt").public_bt_names()

    @property
    def running_ids(self):
        return frozenset().union(*(queue.running_ids for queue in self.queues.values()))

    @property
    def policy(self):
        return deepcopy(self.queue_for("video").policy)

    @property
    def scheduling_blocked(self):
        return all(queue.scheduling_blocked for queue in self.queues.values())

    def get_task(self, task_id):
        for queue in self.queues.values():
            task = queue.get_task(task_id)
            if task is not None:
                return task
        return None

    def owner_of(self, task_id):
        for queue in self.queues.values():
            if queue.contains(task_id):
                return queue
        raise KeyError(task_id)

    def __getattr__(self, name):
        if name not in self._TASK_METHODS:
            raise AttributeError(name)
        def dispatch(task_id, *args, **kwargs):
            return getattr(self.owner_of(task_id), name)(task_id, *args, **kwargs)
        return dispatch

    def enqueue(self, task, *, start=False):
        if not isinstance(task, dict):
            task = TaskQueue._prepare_task(task)
        if task.get("id") and self.get_task(task["id"]) is not None:
            raise ValueError("task already exists")
        existing = self.tasks
        assert_target_available(task, existing)
        if is_bt_task(task):
            assert_bt_targets_available(task, existing)
        return self.queue_for(task_identity(task)[1]).enqueue(task, start=start)

    add_task = enqueue

    def subscribe(self, listener):
        for queue in self.queues.values():
            queue.subscribe(listener)

    def unsubscribe(self, listener):
        for queue in self.queues.values():
            queue.unsubscribe(listener)

    def configure_policy(self, value, *, shared_limit=None, schedule=True):
        policy = independent_policy(value)
        for queue in self.queues.values():
            queue.configure_policy(policy, schedule=False)
        if schedule:
            self.pump()

    def pump(self, *, kind=None, only_task_id=None):
        if only_task_id is not None:
            return self.owner_of(only_task_id).pump(only_task_id=only_task_id)
        queues = [self.queue_for(kind)] if kind else self.queues.values()
        return [identity for queue in queues for identity in queue.pump()]

    start_pending = pump

    def start_all(self, *, kind):
        return self.queue_for(kind).start_all()

    def category_usage(self):
        return {"file" if kind == "http" else kind: len(queue.running_ids)
                for kind, queue in self.queues.items()}

    def statistics(self):
        return {kind: {**queue.summary(), "total": queue.task_count, "active": len(queue.running_ids), "cap": queue.max_concurrent}
                for kind, queue in self.queues.items()}

    def has_waiting_bt_download(self, exclude_task_id=""):
        return self.queues["bt"].has_waiting_bt_download(exclude_task_id=exclude_task_id)

    def summary(self):
        result = {}
        for queue in self.queues.values():
            for key, count in queue.summary().items():
                result[key] = result.get(key, 0) + count
        result["active"] = len(self.running_ids)
        return result

    def set_scheduling_blocked(self, blocked):
        changed = [queue.set_scheduling_blocked(blocked) for queue in self.queues.values()]
        return any(changed)

    def set_proxy_available(self, available):
        return [identity for queue in self.queues.values() for identity in queue.set_proxy_available(available)]

    network_changed = set_proxy_available

    def rotate_waiting_bt(self, **kwargs):
        return self.queue_for("bt").rotate_waiting_bt(**kwargs)

    def request_safe_stop(self, *, for_exit=False):
        self.set_scheduling_blocked(True)
        if for_exit and self.exit_token is None:
            self.exit_token = uuid4().hex
        self.stop_errors = [(kind, *error) for kind, queue in self.queues.items()
                            for error in queue.request_safe_stop(exit_token=self.exit_token if for_exit else None)]

    @property
    def safe(self):
        return all(queue.safe for queue in self.queues.values()) and not bool(
            self.process_manager and self.process_manager.has_active_processes)

    def normal_exit_ids(self):
        return frozenset().union(*(queue.normal_exit_ids(self.exit_token) for queue in self.queues.values()))

    def drain(self, *, timeout=20, process_events=None, for_exit=False):
        self.request_safe_stop(for_exit=for_exit)
        deadline = time.monotonic() + timeout
        while not self.safe and time.monotonic() < deadline:
            if process_events:
                process_events()
            time.sleep(.01)
        return self.safe

    def shutdown(self, **kwargs):
        return self.drain(**kwargs)
