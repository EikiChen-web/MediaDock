"""Persistent, site-aware download queue.

This module contains no Qt types.  Controllers can subscribe to queue events and
mirror the plain task dictionaries into a QAbstractListModel on the UI thread.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from enum import Enum
import json
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from mediadock.core.media_metadata import (
    canonical_media_metadata,
    merge_nonempty_metadata,
    metadata_value_present,
)

from .database import Database
from mediadock.core.file_transfer import NAMESPACE, assert_target_available, is_file_task
from mediadock.core.bt_transfer import (
    assert_bt_targets_available,
    assert_unique,
    bt_display_path,
    is_bt_task,
)
from mediadock.core.queue_policy import category, validate_policy, legacy_policy
from mediadock.core.queue_identity import task_identity
from mediadock.core.recovery_intent import (
    EXIT_INTENT, STARTUP_HOLD, USER_START_HOLD, RECOVERABLE, interruption, mark_interruption,
    recoverable_exit, clear_interruption, sync_options,
)


TASK_STATUSES = frozenset(
    {
        "pending",
        "analyzing",
        "waiting_network",
        "downloading",
        "merging",
        "checking",
        "sharing",
        "paused",
        "completed",
        "failed",
        "cancelled",
        "skipped",
    }
)
ACTIVE_STATUSES = frozenset({"analyzing", "downloading", "merging", "checking", "sharing"})
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "skipped"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _enum_value(value: Any) -> Any:
    return value.value if isinstance(value, Enum) else value


def _object_mapping(task: Mapping[str, Any] | Any) -> dict[str, Any]:
    if isinstance(task, Mapping):
        return dict(task)
    if is_dataclass(task):
        return asdict(task)
    if hasattr(task, "to_dict"):
        result = task.to_dict()
        if isinstance(result, Mapping):
            return dict(result)
    if hasattr(task, "__dict__"):
        return {
            key: value
            for key, value in vars(task).items()
            if not key.startswith("_")
        }
    raise TypeError("task must be a mapping, dataclass, or object with to_dict()")


def _site_from_url(url: str) -> str:
    try:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return "generic"
    if hostname in {
        "youtube.com",
        "www.youtube.com",
        "music.youtube.com",
        "youtu.be",
    } or hostname.endswith(".youtube.com"):
        return "youtube"
    if hostname in {
        "bilibili.com",
        "www.bilibili.com",
        "m.bilibili.com",
        "b23.tv",
    } or hostname.endswith(".bilibili.com"):
        return "bilibili"
    return "generic"


def _normalise_site(value: Any, url: str) -> str:
    value = _enum_value(value)
    if value is None:
        return _site_from_url(url)
    text = str(value).strip().lower()
    if "youtube" in text or text in {"youtu.be", "yt"}:
        return "youtube"
    if "bilibili" in text or text == "b23.tv":
        return "bilibili"
    if text in {"", "unknown", "generic", "other"}:
        # DownloadTask intentionally defaults to GENERIC before an adapter has
        # run.  Still recognise the two first-class sites from a known URL.
        return _site_from_url(url)
    return text


class InvalidTaskTransition(ValueError):
    pass


class TaskQueue:
    """Coordinates persisted tasks and an optional asynchronous process manager.

    ``process_manager`` may be a callable or expose ``start_task`` /
    ``start_download`` and ``stop_task`` methods.  The queue never blocks while a
    task downloads; completion/progress callbacks should call the corresponding
    methods on this service.
    """

    def __init__(
        self,
        database: Database | None = None,
        process_manager: Any | None = None,
        network_checker: Any | None = None,
        *,
        max_concurrent: int = 1,
        restore: bool = True,
        auto_resume: bool = False,
        queue_kind: str | None = None,
    ) -> None:
        self.database = database
        self.queue_kind = queue_kind
        self.process_manager = process_manager
        self.network_checker = network_checker
        self.max_concurrent = max(1, int(max_concurrent))
        self._tasks: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._next_enqueue_seq = 0
        self._running: set[str] = set()
        self._file_removals: set[str] = set()
        self._listeners: list[Callable[[str, dict[str, Any]], None]] = []
        self._lock = threading.RLock()
        self._scheduling_blocked = False
        self._proxy_available_override: bool | None = None
        self.policy = legacy_policy()
        self._peer_wait = {}
        self._yielding = set()
        self._yield_cooldown = {}
        if restore and self.database is not None:
            self.restore_tasks(auto_resume=auto_resume)

    @property
    def tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            return [deepcopy(task) for task in self._tasks.values()]

    @property
    def task_count(self):
        with self._lock:
            return len(self._tasks)

    def contains(self, task_id):
        with self._lock:
            return str(task_id) in self._tasks

    def public_bt_names(self):
        with self._lock:
            return [{"id": task["id"], "name": task["title"]} for task in self._tasks.values()
                    if is_bt_task(task) and task["raw_options"]["bt"].get("private") is False]

    @property
    def running_ids(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self._running)

    @property
    def scheduling_blocked(self) -> bool:
        with self._lock:
            return self._scheduling_blocked

    def set_scheduling_blocked(self, blocked: bool) -> bool:
        """Set the scheduling gate and report whether its state changed."""
        with self._lock:
            changed = self._scheduling_blocked != bool(blocked)
            self._scheduling_blocked = bool(blocked)
            return changed

    def subscribe(self, callback: Callable[[str, dict[str, Any]], None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unsubscribe(self, callback: Callable[[str, dict[str, Any]], None]) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def _emit(self, event: str, task: Mapping[str, Any]) -> None:
        with self._lock:
            listeners = tuple(self._listeners)
        for listener in listeners:
            try:
                listener(event, deepcopy(dict(task)))
            except Exception:
                # UI observers must not corrupt queue state.
                continue

    @staticmethod
    def _prepare_task(task: Mapping[str, Any] | Any) -> dict[str, Any]:
        source = _object_mapping(task)
        now = _now()
        url = str(source.get("url", "")).strip()
        if not url:
            raise ValueError("task.url is required")
        raw_options = source.get("raw_options", source.get("raw_options_json", {}))
        if isinstance(raw_options, str):
            try:
                raw_options = json.loads(raw_options)
            except json.JSONDecodeError:
                raw_options = {}
        if not isinstance(raw_options, Mapping):
            raw_options = {}
        status = str(_enum_value(source.get("status", "pending"))).lower()
        if status not in TASK_STATUSES:
            status = "pending"
        proxy_mode = _enum_value(source.get("proxy_mode"))
        cookie_mode = _enum_value(source.get("cookie_mode"))
        record: dict[str, Any] = {
            "id": str(source.get("id") or uuid4()),
            "enqueue_seq": source.get("enqueue_seq"),
            "url": url,
            "site": _normalise_site(source.get("site"), url),
            "title": str(source.get("title", "")),
            "media_title": str(source.get("media_title") or source.get("title", "")),
            "thumbnail": str(source.get("thumbnail", "")),
            "thumbnail_url": str(source.get("thumbnail_url") or source.get("thumbnail", "")),
            "status": status,
            "progress": float(source.get("progress") or 0.0),
            "downloaded_bytes": int(source.get("downloaded_bytes") or 0),
            "total_bytes": source.get("total_bytes"),
            "speed": source.get("speed"),
            "eta": source.get("eta"),
            "output_path": str(source.get("output_path", "")),
            "expected_filename": str(source.get("expected_filename") or source.get("filename", "")),
            "final_filepath": str(source.get("final_filepath") or source.get("final_file_path", "")),
            "final_file_path": str(source.get("final_file_path") or source.get("final_filepath", "")),
            "quality": str(_enum_value(source.get("quality", "original"))),
            "container": str(_enum_value(source.get("container", "mkv"))),
            "proxy_mode": str(proxy_mode if proxy_mode is not None else "auto").lower(),
            "cookie_mode": str(
                cookie_mode if cookie_mode is not None else "default"
            ).lower(),
            "playlist_id": str(source.get("playlist_id") or ""),
            "playlist_index": source.get("playlist_index"),
            "created_at": source.get("created_at") or now,
            "updated_at": source.get("updated_at") or now,
            "error_code": source.get("error_code"),
            "error_message": source.get("error_message"),
            "raw_options": deepcopy(dict(raw_options)),
        }
        # Preserve non-storage metadata (playlist counters, resolution, etc.).
        storage_keys = set(record) | {"raw_options_json"}
        record.update(
            {
                key: deepcopy(_enum_value(value))
                for key, value in source.items()
                if key not in storage_keys
            }
        )
        record["engine"], record["queue_kind"] = task_identity(record)
        if 'total_bytes_estimate' not in record:
            record['total_bytes_estimate'] = record['raw_options'].get('progress_total_bytes_estimate')
        return record

    def _persist(self, task: Mapping[str, Any]) -> dict[str, Any]:
        if self.database is not None:
            return self.database.upsert_task(task)
        return dict(task)

    def _register_task(self, record):
        self._tasks[record["id"]] = record
        return deepcopy(record)

    def enqueue(
        self,
        task: Mapping[str, Any] | Any,
        *,
        start: bool = False,
    ) -> dict[str, Any]:
        record = self._prepare_task(task)
        if self.queue_kind and record["queue_kind"] != self.queue_kind:
            raise ValueError("任务不属于此工作区队列")
        with self._lock:
            if record["id"] in self._tasks:
                raise ValueError(f"task already exists: {record['id']}")
            assert_target_available(record, list(self._tasks.values()))
            if is_bt_task(record):
                assert_unique(record["raw_options"]["bt"]["hashes"], self._tasks.values(), record["id"])
                assert_bt_targets_available(record, list(self._tasks.values()))
            if self.database is not None:
                # Register while the existing SQLite write transaction is open.
                # A registration or commit failure rolls back both representations.
                try:
                    saved = self.database.upsert_task(record, before_commit=lambda row:
                        self._register_task({**record, **row}))
                    record.update(saved)
                except Exception:
                    self._tasks.pop(record["id"], None)
                    raise
                self._next_enqueue_seq = max(
                    self._next_enqueue_seq, int(record.get("enqueue_seq") or 0)
                )
            else:
                self._next_enqueue_seq += 1
                record["enqueue_seq"] = self._next_enqueue_seq
                self._register_task(record)
            snapshot = deepcopy(self._tasks[record["id"]])
        self._emit("added", snapshot)
        if start:
            self.pump()
        return snapshot

    add_task = enqueue

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(str(task_id))
            return deepcopy(task) if task else None

    def restore_tasks(self, *, auto_resume: bool = False) -> list[dict[str, Any]]:
        if self.database is None:
            return []
        rows = self.database.list_tasks()
        prepared_rows = [self._prepare_task(row) for row in rows]
        if self.queue_kind:
            prepared_rows = [row for row in prepared_rows if row["queue_kind"] == self.queue_kind]
        prepared_rows.sort(
            key=lambda task: (
                int(task.get("enqueue_seq") or 0),
                str(task.get("created_at") or ""),
                str(task.get("id") or ""),
            )
        )
        restored: list[dict[str, Any]] = []
        with self._lock:
            self._tasks.clear()
            self._running.clear()
            self._file_removals.clear()
            self._peer_wait.clear()
            self._yielding.clear()
            self._yield_cooldown.clear()
            self._next_enqueue_seq = 0
            for task in prepared_rows:
                original_status = task["status"]
                admitted_exit = auto_resume and recoverable_exit(task)
                clear_interruption(task)
                # Legacy/pending rows have no proof of normal-exit interruption.
                # Keep their visible state, but only an explicit Start can admit them.
                if original_status in {"pending", "waiting_network"}:
                    task["raw_options"][STARTUP_HOLD] = True
                if is_bt_task(task):
                    bt = task["raw_options"]["bt"]
                    bt["share"] = False
                    bt["manual_share"] = False
                    bt["stopping_seeding"] = False
                    bt["stop_seeding_reason"] = ""
                    bt["seeding_elapsed"] = 0
                    bt["seeding_remaining"] = None
                    bt["upload_rate"] = 0
                    bt["connected_peers"] = 0
                    bt["connected_seeds"] = 0
                    if original_status == "completed" or bt.get("selected_complete"):
                        bt["download_completed_notified"] = True
                    task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
                    if original_status not in {"completed", "cancelled", "failed"}:
                        task["status"] = "paused"
                    else:
                        self._persist(task)
                elif is_file_task(task) and original_status in ACTIVE_STATUSES | {"pending", "waiting_network"}:
                    task["status"] = "paused"
                elif original_status in ACTIVE_STATUSES:
                    task["status"] = "paused"
                if admitted_exit:
                    task["status"] = "pending"
                elif original_status == "pending" and task["raw_options"].get(USER_START_HOLD):
                    task["status"] = "pending"
                if is_bt_task(task) and task["raw_options"]["bt"].get("file_operation"):
                    task["status"] = "cancelled" if original_status == "cancelled" else "paused"
                    task["raw_options"]["bt"]["file_operation"]["phase"] = "interrupted"
                task["speed"] = task["eta"] = None
                sync_options(task)
                task["updated_at"] = _now()
                self._persist(task)
                self._tasks[task["id"]] = task
                self._next_enqueue_seq = max(
                    self._next_enqueue_seq, int(task.get("enqueue_seq") or 0)
                )
                restored.append(deepcopy(task))
        for task in restored:
            self._emit("restored", task)
        return restored

    restore = restore_tasks

    def _proxy_is_available(self) -> bool:
        if self._proxy_available_override is not None:
            return self._proxy_available_override
        checker = self.network_checker
        if checker is None:
            # Absence of a checker should not turn every YouTube task into a
            # permanent wait; application startup supplies the real checker.
            return True
        result: Any
        if isinstance(checker, bool):
            return checker
        if callable(checker):
            result = checker()
        else:
            method = None
            for name in ("is_proxy_available", "check_proxy", "proxy_available"):
                candidate = getattr(checker, name, None)
                if callable(candidate):
                    method = candidate
                    break
                if candidate is not None:
                    return bool(candidate)
            if method is None:
                return True
            try:
                result = method()
            except TypeError:
                result = method("http://127.0.0.1:7897")
        if isinstance(result, bool):
            return result
        for attribute in ("available", "ok", "success", "reachable"):
            if hasattr(result, attribute):
                return bool(getattr(result, attribute))
            if isinstance(result, Mapping) and attribute in result:
                return bool(result[attribute])
        return bool(result)

    @staticmethod
    def _requires_proxy(task: Mapping[str, Any]) -> bool:
        if is_file_task(task) or is_bt_task(task):
            return False
        proxy_mode = str(task.get("proxy_mode", "auto")).lower()
        if proxy_mode in {"direct", "none", "off", "force_direct"}:
            return False
        options = task.get("raw_options") or {}
        if isinstance(options, Mapping):
            if options.get("force_direct") is True:
                return False
        return proxy_mode == "proxy"

    def _set_status(
        self,
        task: dict[str, Any],
        status: str,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        if status not in TASK_STATUSES:
            raise InvalidTaskTransition(f"Unknown task status: {status}")
        task["status"] = status
        task["updated_at"] = _now()
        task["error_code"] = error_code
        task["error_message"] = error_message
        if status in TERMINAL_STATUSES or status == "pending":
            # Automatic network/scheduler transitions are not Start consent.
            clear_interruption(task, clear_hold=status in TERMINAL_STATUSES)
        self._persist(task)
        return deepcopy(task)

    def pump(self, *, only_task_id: str | None = None) -> list[str]:
        """Start as many runnable tasks as concurrency permits.

        A waiting YouTube job is skipped rather than occupying a concurrency
        slot, so a Bilibili direct job behind it can start immediately.
        """

        to_start: list[dict[str, Any]] = []
        changed: list[tuple[str, dict[str, Any]]] = []
        proxy_available: bool | None = None
        yield_auto_seeding_id: str | None = None
        bt_download_waiting = False
        with self._lock:
            if self._scheduling_blocked:
                for task in self._tasks.values():
                    if only_task_id is not None and task["id"] != only_task_id:
                        continue
                    if task["status"] == "pending" and task.get("wait_reason") != "等待更新结束":
                        task["wait_reason"] = "等待更新结束"
                        self._emit("waiting", task)
                return []
            slots = self.max_concurrent - len(self._running)
            for task in self._tasks.values():
                if only_task_id is not None and task["id"] != only_task_id:
                    continue
                if task["status"] not in {"pending", "waiting_network"}:
                    continue
                if (task["raw_options"].get(STARTUP_HOLD) or task["raw_options"].get(USER_START_HOLD)
                        or task["raw_options"].get("bt", {}).get("file_operation")):
                    continue
                if task["id"] in self._running:
                    continue
                reason = self._admission_reason(task)
                if reason:
                    if (is_bt_task(task) and not task["raw_options"]["bt"].get("share")
                            and reason in {"等待 BT 额度", "等待 BT 校验额度"}):
                        bt_download_waiting = True
                    if task.get("wait_reason") != reason:
                        task["wait_reason"] = reason
                        changed.append(("waiting", deepcopy(task)))
                    continue
                if self._requires_proxy(task):
                    if proxy_available is None:
                        try:
                            proxy_available = self._proxy_is_available()
                        except Exception:
                            proxy_available = False
                    if not proxy_available:
                        if task["status"] != "waiting_network":
                            snapshot = self._set_status(
                                task,
                                "waiting_network",
                                error_code="proxy_unavailable",
                                error_message="代理不可用",
                            )
                            changed.append(("waiting_network", snapshot))
                        continue
                if self.policy["mode"] == "shared" and slots <= 0:
                    # Still scan the rest of the queue so every YouTube task
                    # reflects a lost required proxy even while slots are full.
                    if is_bt_task(task) and not task["raw_options"]["bt"].get("share"):
                        bt_download_waiting = True
                    continue
                before_admission = deepcopy(task)
                task["wait_reason"] = ""
                if is_bt_task(task):
                    task["raw_options"]["bt"]["phase"] = "checking"
                    task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
                try:
                    snapshot = self._set_status(task, "checking" if is_bt_task(task) else "downloading")
                except Exception:
                    task.clear()
                    task.update(before_admission)
                    raise
                self._running.add(task["id"])
                self._yield_cooldown.pop(task["id"], None)
                to_start.append(snapshot)
                changed.append(("started", snapshot))
                slots -= 1
            if bt_download_waiting:
                for active_id in list(self._running):
                    active_task = self._tasks.get(active_id)
                    if not active_task or not is_bt_task(active_task):
                        continue
                    active_bt = active_task["raw_options"]["bt"]
                    if (active_task["status"] == "sharing"
                            and not active_bt.get("manual_share")
                            and not active_bt.get("stopping_seeding")):
                        yield_auto_seeding_id = active_id
                        break

        for event, task in changed:
            self._emit(event, task)

        successfully_started: list[str] = []
        for task in to_start:
            try:
                result = self._start_process(task)
                if result is False:
                    raise RuntimeError("process manager refused to start task")
                successfully_started.append(task["id"])
            except Exception as exc:
                self.fail(
                    task["id"],
                    code="process_start_failed",
                    message=str(exc),
                    schedule=False,
                )
        # Fill slots made available by synchronous start failures.
        if len(successfully_started) < len(to_start):
            successfully_started.extend(self.pump(only_task_id=only_task_id))
        if yield_auto_seeding_id is not None:
            try:
                self.stop_seeding(yield_auto_seeding_id, reason="yielded")
            except Exception:
                pass
        return successfully_started

    start_pending = pump

    def start_all(self):
        """Explicit consent for this queue's pending rows, through normal gates."""
        with self._lock:
            for task in self._tasks.values():
                if task["status"] in {"pending", "waiting_network"}:
                    self._admit_user_start(task)
        return self.pump()

    def _admit_user_start(self, task):
        if task["raw_options"].get("bt", {}).get("file_operation"):
            raise InvalidTaskTransition("文件操作未完成；请在文件管理中重试或取消，然后恢复")
        candidate = deepcopy(task)
        clear_interruption(candidate, clear_user_hold=True)
        self._persist(candidate)
        task["raw_options"] = candidate["raw_options"]
        task["raw_options_json"] = candidate["raw_options_json"]

    def start(self, task_id: str) -> dict[str, Any]:
        """Admit only the selected pending task through the usual queue gates."""
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            if task["status"] != "pending":
                raise InvalidTaskTransition(f"Cannot start task in {task['status']} state")
            self._admit_user_start(task)
        self.pump(only_task_id=task_id)
        return self.get_task(task_id)

    def _start_process(self, task: Mapping[str, Any]) -> Any:
        manager = self.process_manager
        if manager is None:
            return True
        snapshot = deepcopy(dict(task))
        if callable(manager):
            return manager(snapshot)
        for name in ("start_task", "start_download", "start"):
            method = getattr(manager, name, None)
            if callable(method):
                return method(snapshot)
        raise TypeError("process_manager has no supported start method")

    def _stop_process(self, task_id: str) -> None:
        manager = self.process_manager
        if manager is None:
            return
        for name in ("stop_task", "pause_task", "terminate_task", "stop", "terminate"):
            method = getattr(manager, name, None)
            if callable(method):
                method(str(task_id))
                return

    def _process_is_running(self, task_id: str) -> bool:
        manager = self.process_manager
        if manager is None:
            return False
        method = getattr(manager, "is_running", None)
        if callable(method):
            try:
                return bool(method(str(task_id)))
            except Exception:
                return True
        return False

    def process_stopped(self, task_id: str, *, schedule: bool = True) -> list[str]:
        """Release a concurrency slot after an asynchronous child has exited."""

        with self._lock:
            task = self._tasks.get(str(task_id))
            value = interruption(task) if task else None
            if value and not self._process_is_running(task_id):
                value["stop_confirmed"] = True
                if task["error_code"] in {"rpc_stop_uncertain", "bt_stop_uncertain"}:
                    task["error_code"] = task["error_message"] = None
                sync_options(task)
                self._persist(task)
            # If the recovery ACK cannot be saved, retain the conservative
            # permit. A same-owner safe-stop retry can persist it and release.
            self._running.discard(str(task_id))
            self._peer_wait.pop(str(task_id), None)
            if task_id in self._yielding:
                self._yielding.discard(task_id)
                task = self._tasks.get(task_id)
                if task and task["status"] == "paused":
                    task["wait_reason"] = "等待节点已让位"
                    task["raw_options"]["bt"]["scheduler_pause"] = False
                    task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
                    self._set_status(task, "pending")
                    self._tasks.move_to_end(task_id)
                    self._emit("yielded", task)
        return self.pump() if schedule else []

    def pause(self, task_id: str, *, schedule: bool = True, scheduler: bool = False,
              exit_token: str | None = None, user_initiated: bool = True) -> dict[str, Any]:
        task_id = str(task_id)
        prepare = getattr(self.process_manager, "prepare_stop", None)
        if prepare:
            prepare(task_id, "pause")
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            if not scheduler:
                self._yielding.discard(task_id)
                self._yield_cooldown.pop(task_id, None)
                if is_bt_task(task):
                    task["raw_options"]["bt"]["scheduler_pause"] = False
                    task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
            if task["status"] in TERMINAL_STATUSES:
                raise InvalidTaskTransition(
                    f"Cannot pause task in {task['status']} state"
                )
            if (exit_token and task_id in self._running and task["status"] in RECOVERABLE
                    and not task["raw_options"].get("bt", {}).get("file_operation")):
                mark_interruption(task, exit_token)
            elif not exit_token and not scheduler and user_initiated:
                clear_interruption(task)
            was_running = task_id in self._running or task["status"] in ACTIVE_STATUSES
            snapshot = self._set_status(task, "paused")
        if was_running:
            self._stop_process(task_id)
            if not self._process_is_running(task_id):
                self.process_stopped(task_id, schedule=False)
        self._emit("paused", snapshot)
        if schedule:
            self.pump()
        return snapshot

    pause_task = pause

    def hold_file_stop(self, task_id: str, *, confirming=False) -> None:
        """Expose a paused task while retaining its unconfirmed writer's slot."""
        with self._lock:
            task = self._tasks[str(task_id)]
            if not is_file_task(task):
                raise ValueError("Only file tasks have shared-engine stop confirmation")
            task["speed"] = task["eta"] = None
            snapshot = self._set_status(task, "cancelled" if task["status"] == "cancelled" else "paused",
                error_code="rpc_stop_uncertain",
                error_message="正在确认停止；确认后自动恢复，工作文件和任务名额仍保留" if confirming else
                    "停止状态尚未确认，工作文件和任务名额已保留；请稍后重试以确认停止")
        self._emit("paused", snapshot)

    def hold_bt_stop(self, task_id):
        with self._lock:
            task = self._tasks[task_id]
            snapshot = self._set_status(task, "cancelled" if task["status"] == "cancelled" else "paused",
                error_code="bt_stop_uncertain", error_message="停止未确认；保留 BT 名额与共享宿主，请重试暂停确认")
        self._emit("paused", snapshot)

    def resume(self, task_id: str, *, start: bool = True) -> dict[str, Any]:
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            if (is_file_task(task) or is_bt_task(task)) and task_id in self._running:
                self._admit_user_start(task)
                deferred = getattr(self.process_manager, "resume_after_stop", None)
                if is_file_task(task) and deferred and deferred(task_id, "resume", start):
                    return deepcopy(task)
                self._stop_process(task_id)
                return deepcopy(task)
            if task["status"] not in {"paused", "waiting_network", "failed"}:
                raise InvalidTaskTransition(
                    f"Cannot resume task in {task['status']} state"
                )
            self._admit_user_start(task)
            snapshot = self._set_status(task, "pending")
        self._emit("resumed", snapshot)
        if start:
            self.pump()
        return self.get_task(task_id) or snapshot

    resume_task = resume

    def cancel(self, task_id: str, *, schedule: bool = True) -> dict[str, Any]:
        task_id = str(task_id)
        prepare = getattr(self.process_manager, "prepare_stop", None)
        if prepare:
            prepare(task_id, "cancel")
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            self._yielding.discard(task_id)
            self._yield_cooldown.pop(task_id, None)
            if task["status"] == "completed":
                raise InvalidTaskTransition("Cannot cancel a completed task")
            was_running = task_id in self._running or task["status"] in ACTIVE_STATUSES
            snapshot = self._set_status(task, "cancelled")
        if was_running:
            self._stop_process(task_id)
            if not self._process_is_running(task_id):
                self.process_stopped(task_id, schedule=False)
        self._emit("cancelled", snapshot)
        if schedule:
            self.pump()
        return snapshot

    cancel_task = cancel

    def retry(self, task_id: str, *, start: bool = True) -> dict[str, Any]:
        task_id = str(task_id)
        with self._lock:
            self._yielding.discard(task_id)
            self._yield_cooldown.pop(task_id, None)
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            if (is_file_task(task) or is_bt_task(task)) and task_id in self._running:
                self._admit_user_start(task)
                deferred = getattr(self.process_manager, "resume_after_stop", None)
                if is_file_task(task) and deferred and deferred(task_id, "retry", start):
                    return deepcopy(task)
                self._stop_process(task_id)
                return deepcopy(task)
            if task["status"] not in {
                "failed",
                "cancelled",
                "skipped",
                "paused",
                "waiting_network",
            }:
                raise InvalidTaskTransition(
                    f"Cannot retry task in {task['status']} state"
                )
            self._admit_user_start(task)
            if not is_bt_task(task):
                task["progress"] = 0.0
                task["downloaded_bytes"] = 0
            task["speed"] = None
            task["eta"] = None
            task["progress_indeterminate"] = False
            snapshot = self._set_status(task, "pending")
        self._emit("retried", snapshot)
        if start:
            self.pump()
        return self.get_task(task_id) or snapshot

    retry_task = retry

    def prepare_bt_files(self, task_id, operation):
        """Persist maintenance intent before stopping; never grants transfer consent."""
        from mediadock.core.bt_transfer import priorities
        with self._lock:
            task = self._tasks[str(task_id)]
            if not is_bt_task(task) or task['status'] == 'cancelled':
                raise InvalidTaskTransition("此任务不可进行文件操作")
            bt = task['raw_options']['bt']
            if operation['revision'] != int(bt.get('file_revision', 0)) + 1:
                raise InvalidTaskTransition("文件配置已改变；请重新打开文件管理")
            selected = priorities(bt['files'], operation['priorities'])
            candidate = deepcopy(task)
            clear_interruption(candidate)
            candidate['raw_options']['bt']['file_operation'] = {**deepcopy(operation), 'priorities': selected}
            sync_options(candidate)
            self._persist(candidate)
            task.clear(); task.update(candidate)
            snapshot = deepcopy(task)
        self._emit('bt_state', snapshot)
        return snapshot

    def admit_bt_files(self, task_id, operation_id):
        """Reserve the same BT slot after positive writer stop; check existing gates."""
        with self._lock:
            task = self._tasks[str(task_id)]
            operation = task['raw_options']['bt'].get('file_operation', {})
            if task['status'] == 'cancelled':
                raise InvalidTaskTransition("任务已取消；不能启动文件维护")
            if operation.get('id') != operation_id or task_id in self._running or self._process_is_running(task_id):
                raise InvalidTaskTransition("仍在确认原写入者停止；名额保持占用")
            if self._scheduling_blocked:
                raise InvalidTaskTransition("等待退出或更新结束")
            reason = self._admission_reason(task)
            if reason:
                raise InvalidTaskTransition(reason)
            candidate = deepcopy(task)
            candidate['status'] = 'checking'
            candidate['speed'] = candidate['eta'] = None
            candidate['error_code'] = candidate['error_message'] = None
            candidate['raw_options']['bt']['file_operation']['phase'] = 'checking'
            sync_options(candidate)
            self._persist(candidate)
            task.clear(); task.update(candidate)
            self._running.add(str(task_id))
            snapshot = deepcopy(task)
        self._emit('bt_state', snapshot)
        return snapshot

    def finish_bt_files(self, task_id, operation_id, *, accepted=None, message=''):
        """Commit matching native ACK only after stop; persist before releasing slot."""
        with self._lock:
            task = self._tasks[str(task_id)]
            old = task['raw_options']['bt']
            operation = old.get('file_operation', {})
            if operation.get('id') != operation_id:
                raise InvalidTaskTransition("文件操作身份已过期")
            if self._process_is_running(task_id):
                raise InvalidTaskTransition("文件操作停止尚未确认")
            candidate = deepcopy(task)
            bt = candidate['raw_options']['bt']
            if accepted is not None and task['status'] != 'cancelled':
                bt.update(priorities=list(operation['priorities']), file_revision=operation['revision'],
                          file_progress=list(accepted['file_progress']), file_transferred=list(accepted['file_transferred']),
                          file_verified=True, selected_complete=False)
                total = sum(f['size'] for f, p in zip(bt['files'], bt['priorities']) if p)
                done = sum(n for n, p in zip(bt['file_progress'], bt['priorities']) if p)
                candidate.update(total_bytes=total, downloaded_bytes=done, progress=100 * done / total if total else 0)
            bt.pop('file_operation', None)
            bt.update(phase='paused', share=False, upload_rate=0)
            candidate.update(status='cancelled' if task['status'] == 'cancelled' else 'paused',
                             speed=None, eta=None, error_code=None, error_message=message or None)
            clear_interruption(candidate)
            self._persist(candidate)
            task.clear(); task.update(candidate)
            self._running.discard(str(task_id))
            snapshot = deepcopy(task)
        self._emit('bt_state', snapshot)
        return snapshot

    def update_bt(self, task_id, bt, *, phase=None):
        with self._lock:
            task = self._tasks[str(task_id)]
            if not is_bt_task(task):
                raise ValueError("Not a BT task")
            assert_unique(bt["hashes"], self._tasks.values(), str(task_id))
            task["raw_options"]["bt"] = deepcopy(bt)
            task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
            old_phase = task["status"]
            if phase in {"checking", "sharing", "downloading", "waiting_peers"} and task["status"] in ACTIVE_STATUSES:
                task["status"] = "downloading" if phase == "waiting_peers" else phase
            task["updated_at"] = _now()
            self._persist(task)
            snapshot = deepcopy(task)
        self._emit("bt_state", snapshot)
        if old_phase == "checking" and phase in {"sharing", "downloading", "waiting_peers"}:
            self.pump()

    def configure_policy(self, value, *, shared_limit=None, schedule=True):
        value = validate_policy(value)
        with self._lock:
            self.policy = value
            if shared_limit is not None:
                self.max_concurrent = max(1, int(shared_limit))
        if schedule:
            self.pump()

    def category_usage(self):
        with self._lock:
            counts = {"bt": 0, "file": 0, "video": 0}
            for identity in self._running:
                if identity in self._tasks:
                    counts[category(self._tasks[identity])] += 1
            return counts

    def _admission_reason(self, task):
        kind = category(task)
        if kind == "bt":
            admission = getattr(self.process_manager, "admission_reason", None)
            if admission:
                reason = admission(task)
                if reason:
                    return reason
            if self._yield_cooldown.get(task["id"], 0) > time.monotonic():
                return "等待节点已让位"
        if self.policy["mode"] == "independent":
            if self.category_usage()[kind] >= self.policy[kind]:
                return {"bt": "等待 BT 额度", "file": "等待普通下载额度", "video": "等待视频额度"}[kind]
        if kind == "bt" and any(is_bt_task(self._tasks[identity]) and
                self._tasks[identity]["raw_options"]["bt"].get("phase") == "checking" for identity in self._running):
            return "等待 BT 校验额度"
        return ""

    def observe_bt(self, task_id, attempt, profile, sample, *, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            task = self._tasks.get(task_id)
            valid = task and task_id in self._running and task["status"] in ACTIVE_STATUSES
            valid = valid and sample.get("phase") == "waiting_peers" and sample.get("peers") == 0
            counters = (sample.get("payload"), sample.get("payload_upload"))
            valid = valid and all(type(n) is int and n >= 0 for n in counters)
            if not valid:
                self._peer_wait.pop(task_id, None)
                return
            identity = (attempt, profile)
            previous = self._peer_wait.get(task_id)
            start = previous["start"] if previous and previous["identity"] == identity and previous["counters"] == counters and 0 <= now-previous["last"] <= 2 else now
            self._peer_wait[task_id] = {"start": start, "last": now, "counters": counters, "identity": identity}

    def rotate_waiting_bt(self, *, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            if self._scheduling_blocked or self.policy["mode"] != "independent" or not self.policy["rotation"]:
                return []
            for identity, sample in list(self._peer_wait.items()):
                task = self._tasks.get(identity)
                if (not task or identity not in self._running or task["status"] not in ACTIVE_STATUSES
                        or task["raw_options"]["bt"].get("phase") != "waiting_peers"
                        or sample["identity"] != (task["raw_options"]["bt"].get("attempt"), task["raw_options"]["bt"].get("profile", {}).get("generation"))
                        or not 0 <= now-sample["last"] <= 2 or now-sample["start"] < self.policy["rotation_seconds"]):
                    continue
                later = [item for item in self._tasks.values() if item["id"] != identity and is_bt_task(item)
                         and item["status"] == "pending" and item["id"] not in self._running
                         and self._yield_cooldown.get(item["id"], 0) <= now]
                remaining = [self._tasks[other] for other in self._running if other != identity]
                if (sum(is_bt_task(item) for item in remaining) >= self.policy["bt"]
                        or any(is_bt_task(item) and item["raw_options"]["bt"].get("phase") == "checking"
                               for item in remaining)):
                    continue
                admission = getattr(self.process_manager, "admission_reason", lambda _: "")
                if admission(task) or not any(not admission(item) for item in later):
                    continue
                self._yielding.add(identity)
                self._yield_cooldown[identity] = now + self.policy["rotation_seconds"]
                task["raw_options"]["bt"]["scheduler_pause"] = True
                task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
                self.pause(identity, scheduler=True)
                return [identity]
        if self._yield_cooldown:
            self.pump()
        return []

    def has_waiting_bt_download(self, exclude_task_id: str = "") -> bool:
        """Return True if another queued non-sharing BT download is waiting for a slot."""
        exclude = str(exclude_task_id)
        with self._lock:
            if self._scheduling_blocked:
                return False
            admission = getattr(self.process_manager, "admission_reason", lambda _: "")
            for task in self._tasks.values():
                if task["id"] == exclude or task["id"] in self._running:
                    continue
                if task["status"] not in {"pending", "waiting_network"}:
                    continue
                if not is_bt_task(task) or task["raw_options"]["bt"].get("share"):
                    continue
                if admission(task):
                    continue
                return True
            return False

    def share_bt(self, task_id):
        task_id = str(task_id)
        with self._lock:
            task = self._tasks[task_id]
            if (not is_bt_task(task) or task_id in self._running
                    or task["status"] != "completed"
                    or not task["raw_options"]["bt"].get("selected_complete")):
                raise ValueError("仅已完成且停止的 BT 任务可以分享")
            bt = task["raw_options"]["bt"]
            bt["share"] = True
            bt["manual_share"] = True
            bt["stopping_seeding"] = False
            bt["stop_seeding_reason"] = ""
            bt["seeding_elapsed"] = 0
            bt["seeding_remaining"] = None
            bt["download_completed_notified"] = True
            task["raw_options"].pop(STARTUP_HOLD, None)
            task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
            task["error_code"] = ""
            task["error_message"] = ""
            task["wait_reason"] = ""
            snapshot = self._set_status(task, "pending")
        self._emit("bt_state", snapshot)
        self.pump()
        return self.get_task(task_id) or snapshot

    def stop_seeding(self, task_id: str, *, reason: str = "manual_stop") -> dict[str, Any]:
        """Request an orderly stop for a seeding BT task, keeping sharing status until stopped."""
        task_id = str(task_id)
        stop_active = False
        cancelled_pending = False
        with self._lock:
            task = self._tasks[task_id]
            if not is_bt_task(task):
                raise ValueError("仅 BT 任务支持停止做种")
            bt = task["raw_options"]["bt"]
            if task_id in self._running and (task["status"] == "sharing" or bt.get("share")):
                if bt.get("stopping_seeding"):
                    return deepcopy(task)
                bt["stopping_seeding"] = True
                bt["stop_seeding_reason"] = str(reason or "manual_stop")
                task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
                task["updated_at"] = _now()
                self._persist(task)
                snapshot = deepcopy(task)
                stop_active = True
            elif task["status"] == "pending" and bt.get("share"):
                bt["share"] = False
                bt["manual_share"] = False
                bt["stopping_seeding"] = False
                bt["stop_seeding_reason"] = ""
                bt["last_seeding_end_reason"] = "cancelled_pending"
                bt["upload_rate"] = 0
                bt["connected_peers"] = 0
                bt["connected_seeds"] = 0
                bt["phase"] = "selected_complete"
                task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
                task["wait_reason"] = ""
                snapshot = self._set_status(task, "completed")
                cancelled_pending = True
            else:
                raise ValueError("仅正在做种的 BT 任务可停止做种")
        if stop_active:
            self._emit("bt_state", snapshot)
            self._stop_process(task_id)
            if not self._process_is_running(task_id):
                self.finish_bt_seeding(
                    task_id,
                    reason=str(reason or "manual_stop"),
                    final_filepath=bt_display_path(snapshot["raw_options"]["bt"]),
                )
            return self.get_task(task_id) or snapshot
        self._emit("seeding_ended", snapshot)
        if cancelled_pending:
            self.pump()
        return self.get_task(task_id) or snapshot

    def update_metadata(
        self,
        task_id: str,
        metadata: Mapping[str, Any] | None = None,
        **values: Any,
    ) -> dict[str, Any]:
        """Persist newer canonical metadata, never replacing truth with blanks."""

        incoming = dict(metadata or {})
        incoming.update(values)
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            canonical = canonical_media_metadata(
                incoming,
                source_url=str(task.get("url") or ""),
                site=task.get("site"),
            )
            title = canonical.get("title")
            if metadata_value_present(title):
                task["title"] = str(title)
                task["media_title"] = str(title)

            thumbnail_url = canonical.get("thumbnail_url")
            if metadata_value_present(thumbnail_url):
                previous_url = str(task.get("thumbnail_url") or "")
                current_thumbnail = str(task.get("thumbnail") or "")
                task["thumbnail_url"] = str(thumbnail_url)
                if (
                    str(thumbnail_url) != previous_url
                    or current_thumbnail == previous_url
                    or current_thumbnail.startswith(("http://", "https://"))
                ):
                    task["thumbnail"] = ""

            cached_thumbnail = incoming.get("cached_thumbnail")
            if metadata_value_present(cached_thumbnail):
                task["thumbnail"] = str(cached_thumbnail)

            uploader = canonical.get("uploader")
            if metadata_value_present(uploader):
                task["author"] = str(uploader)
            site = canonical.get("site")
            if metadata_value_present(site):
                task["site"] = str(site)

            raw_options = task.get("raw_options")
            if not isinstance(raw_options, Mapping):
                raw_options = {}
            raw_options = deepcopy(dict(raw_options))
            existing_metadata = raw_options.get("metadata")
            if not isinstance(existing_metadata, Mapping):
                existing_metadata = {}
            raw_options["metadata"] = merge_nonempty_metadata(
                existing_metadata, canonical
            )
            task["raw_options"] = raw_options
            # Database snapshots also carry the encoded compatibility column;
            # keep it synchronized so it cannot shadow the updated mapping.
            task["raw_options_json"] = json.dumps(
                raw_options, ensure_ascii=False, separators=(",", ":")
            )
            task["updated_at"] = _now()
            self._persist(task)
            snapshot = deepcopy(task)
        self._emit("metadata", snapshot)
        return snapshot

    def update_file_transfer(self, task_id: str, transfer: dict) -> None:
        """Persist an engine checkpoint without entering media metadata parsing."""
        json.dumps(transfer, allow_nan=False)
        with self._lock:
            task = self._tasks[str(task_id)]
            task["raw_options"][NAMESPACE] = deepcopy(transfer)
            task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
            task["updated_at"] = _now()
            self._persist(task)

    def update_progress(self, task_id: str, **progress: Any) -> dict[str, Any]:
        allowed = {
            "progress",
            "percent",
            "downloaded_bytes",
            "total_bytes",
            "total_bytes_estimate",
            "speed",
            "eta",
            "filename",
            "expected_filename",
            "output_path",
            "final_file_path",
            "final_filepath",
            "media_title",
            "title",
            "fragment_index",
            "fragment_count",
            "playlist_index",
            "playlist_count",
            "current_item",
            "total_items",
            "resolution",
            "indeterminate",
        }
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            for key, value in progress.items():
                if key not in allowed:
                    continue
                destination = {
                    "percent": "progress",
                    "playlist_index": "current_item",
                    "playlist_count": "total_items",
                    "filename": "expected_filename",
                }.get(key, key)
                if key == "indeterminate":
                    task["progress_indeterminate"] = bool(value)
                    continue
                if destination == "progress" and value is None:
                    # Keep the last durable numeric coordinate.  The transient
                    # indeterminate flag drives the live model's busy bar.
                    continue
                if destination in {
                    "expected_filename",
                    "output_path",
                    "final_file_path",
                    "final_filepath",
                    "media_title",
                    "title",
                }:
                    if value:
                        task[destination] = str(value)
                        if key == "filename":
                            task["filename"] = str(value)
                        elif destination in {"final_file_path", "final_filepath"}:
                            task["final_file_path"] = str(value)
                            task["final_filepath"] = str(value)
                        elif destination in {"media_title", "title"}:
                            task["media_title"] = str(value)
                            task["title"] = str(value)
                else:
                    task[destination] = value
            if 'total_bytes_estimate' in progress:
                estimate = task.get('total_bytes_estimate')
                if type(estimate) is int and estimate > 0:
                    task['raw_options']['progress_total_bytes_estimate'] = estimate
                else:
                    task['raw_options'].pop('progress_total_bytes_estimate', None)
                task['raw_options_json'] = json.dumps(task['raw_options'], ensure_ascii=False)
            task["updated_at"] = _now()
            self._persist(task)
            snapshot = deepcopy(task)
        self._emit("progress", snapshot)
        return snapshot

    def mark_merging(self, task_id: str) -> dict[str, Any]:
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            if task["status"] not in {"downloading", "merging"}:
                raise InvalidTaskTransition(
                    f"Cannot merge task in {task['status']} state"
                )
            snapshot = self._set_status(task, "merging")
        self._emit("merging", snapshot)
        return snapshot

    def complete(
        self,
        task_id: str,
        *,
        final_file_path: str | None = None,
        final_filepath: str | None = None,
        schedule: bool = True,
    ) -> dict[str, Any]:
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            final_path = final_filepath or final_file_path
            if final_path:
                task["final_filepath"] = str(final_path)
                task["final_file_path"] = str(final_path)
            task["progress"] = 100.0
            task["progress_indeterminate"] = False
            task["speed"] = None
            task["eta"] = 0
            self._running.discard(task_id)
            self._peer_wait.pop(task_id, None)
            self._yield_cooldown.pop(task_id, None)
            snapshot = self._set_status(task, "completed")
            if self.database is not None:
                self.database.add_history(snapshot)
        self._emit("completed", snapshot)
        if schedule:
            self.pump()
        return snapshot

    complete_task = complete

    def mark_bt_download_completed(
        self,
        task_id: str,
        *,
        final_filepath: str | None = None,
    ) -> dict[str, Any] | None:
        """Record verified BT download completion once while task enters auto-seeding."""
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None or not is_bt_task(task):
                return None
            bt = task["raw_options"]["bt"]
            if bt.get("download_completed_notified"):
                return None
            bt["selected_complete"] = True
            bt["download_completed_notified"] = True
            task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
            if final_filepath:
                task["final_filepath"] = str(final_filepath)
                task["final_file_path"] = str(final_filepath)
            task["progress"] = 100.0
            task["progress_indeterminate"] = False
            task["eta"] = 0
            task["updated_at"] = _now()
            self._persist(task)
            snapshot = deepcopy(task)
            if self.database is not None:
                history_snap = deepcopy(snapshot)
                history_snap["status"] = "completed"
                self.database.add_history(history_snap)
        self._emit("download_completed", snapshot)
        return snapshot

    def finish_bt_seeding(
        self,
        task_id: str,
        *,
        reason: str = "manual_stop",
        final_filepath: str | None = None,
        schedule: bool = True,
    ) -> dict[str, Any]:
        """Return a stopped BT seeding task to completed without re-firing download completion."""
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            if is_bt_task(task):
                bt = task["raw_options"]["bt"]
                bt["share"] = False
                bt["manual_share"] = False
                bt["stopping_seeding"] = False
                bt["stop_seeding_reason"] = ""
                bt["last_seeding_end_reason"] = str(reason or "manual_stop")
                bt["upload_rate"] = 0
                bt["connected_peers"] = 0
                bt["connected_seeds"] = 0
                bt["seeding_remaining"] = None
                bt["selected_complete"] = True
                bt["download_completed_notified"] = True
                bt["phase"] = "selected_complete"
                task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)
            if final_filepath:
                task["final_filepath"] = str(final_filepath)
                task["final_file_path"] = str(final_filepath)
            task["progress"] = 100.0
            task["progress_indeterminate"] = False
            task["speed"] = None
            task["eta"] = 0
            self._running.discard(task_id)
            self._peer_wait.pop(task_id, None)
            self._yield_cooldown.pop(task_id, None)
            snapshot = self._set_status(task, "completed")
        self._emit("seeding_ended", snapshot)
        if schedule:
            self.pump()
        return snapshot

    def skip(
        self,
        task_id: str,
        *,
        reason: str = "archive",
        schedule: bool = True,
    ) -> dict[str, Any]:
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            self._running.discard(task_id)
            snapshot = self._set_status(
                task, "skipped", error_code=reason, error_message=None
            )
        self._emit("skipped", snapshot)
        if schedule:
            self.pump()
        return snapshot

    def fail(
        self,
        task_id: str,
        *,
        code: str = "download_failed",
        message: str = "",
        schedule: bool = True,
    ) -> dict[str, Any]:
        task_id = str(task_id)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            self._running.discard(task_id)
            task["speed"] = None
            task["eta"] = None
            self._yielding.discard(task_id)
            self._yield_cooldown.pop(task_id, None)
            self._peer_wait.pop(task_id, None)
            snapshot = self._set_status(
                task, "failed", error_code=code, error_message=message
            )
        self._emit("failed", snapshot)
        if schedule:
            self.pump()
        return snapshot

    fail_task = fail

    def finish_file_removal(self, task_id: str) -> bool:
        """Called by the file engine only after the GID is confirmed inactive."""
        with self._lock:
            if task_id not in self._file_removals:
                return False
            self._file_removals.discard(task_id)
            self._running.discard(task_id)
        self.remove(task_id, cancel_running=False)
        return True

    def remove(self, task_id: str, *, cancel_running: bool = True) -> bool:
        task_id = str(task_id)
        current = self.get_task(task_id)
        if current and current['raw_options'].get('bt', {}).get('file_operation'):
            raise InvalidTaskTransition('文件操作期间不能删除；请先在文件管理中完成或取消操作')
        if cancel_running and self.process_manager is not None:
            prepare = getattr(self.process_manager, "prepare_stop", None)
            if prepare:
                prepare(task_id, "cancel")
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return False
            is_running = task_id in self._running or task["status"] in ACTIVE_STATUSES
            if is_running and not cancel_running:
                raise InvalidTaskTransition("Cannot remove a running task")
            if is_running and (is_file_task(task) or is_bt_task(task)) and self._process_is_running(task_id):
                # Retain a visible/reserved row if stop confirmation is uncertain.
                self._file_removals.add(task_id)
                snapshot = self._set_status(task, "paused")
                self._stop_process(task_id)
                self._emit("paused", snapshot)
                return True
            if not is_running:
                self._running.discard(task_id)
            removed = self._tasks.pop(task_id)
            self._peer_wait.pop(task_id, None)
            self._yielding.discard(task_id)
            self._yield_cooldown.pop(task_id, None)
            if self.database is not None:
                self.database.delete_task(task_id)
        if is_running:
            self._stop_process(task_id)
            if not self._process_is_running(task_id):
                self.process_stopped(task_id, schedule=False)
        self._emit("removed", removed)
        self.pump()
        return True

    remove_task = remove

    def set_proxy_available(self, available: bool | None) -> list[str]:
        self._proxy_available_override = available
        if available:
            with self._lock:
                changed: list[dict[str, Any]] = []
                for task in self._tasks.values():
                    if task["status"] == "waiting_network" and self._requires_proxy(
                        task
                    ):
                        changed.append(self._set_status(task, "pending"))
            for task in changed:
                self._emit("network_restored", task)
        return self.pump()

    network_changed = set_proxy_available

    def normal_exit_ids(self, token):
        with self._lock:
            return frozenset(task['id'] for task in self._tasks.values()
                             if recoverable_exit(task, token=token, confirmed=False))

    def set_max_concurrent(self, value: int) -> list[str]:
        new_value = int(value)
        if new_value < 1:
            raise ValueError("max_concurrent must be at least 1")
        self.max_concurrent = new_value
        return self.pump()

    def summary(self) -> dict[str, int | float]:
        with self._lock:
            counts = {status: 0 for status in TASK_STATUSES}
            total_speed = 0.0
            for task in self._tasks.values():
                counts[task["status"]] += 1
                if task["status"] == "downloading" and task.get("speed"):
                    try:
                        total_speed += float(task["speed"])
                    except (TypeError, ValueError):
                        pass
            sharing_active = counts["sharing"]
            downloading_active = counts["analyzing"] + counts["downloading"] + counts["merging"] + counts["checking"]
        return {
            **counts,
            "waiting": counts["pending"] + counts["waiting_network"],
            "active": counts["analyzing"]
            + counts["downloading"]
            + counts["merging"] + counts["checking"] + counts["sharing"],
            "downloading_active": downloading_active,
            "sharing_active": sharing_active,
            "total_speed": total_speed,
        }

    def shutdown(self) -> None:
        """Terminate child processes and persist active tasks as paused."""

        with self._lock:
            self._scheduling_blocked = True
            active_ids = [
                task_id
                for task_id, task in self._tasks.items()
                if task_id in self._running or task["status"] in ACTIVE_STATUSES
            ]
            snapshots: list[dict[str, Any]] = []
            for task_id in active_ids:
                task = self._tasks[task_id]
                self._running.discard(task_id)
                snapshots.append(self._set_status(task, "paused"))
        for task_id in active_ids:
            try:
                self._stop_process(task_id)
            except Exception:
                continue
        for snapshot in snapshots:
            self._emit("paused", snapshot)


__all__ = [
    "ACTIVE_STATUSES",
    "InvalidTaskTransition",
    "TASK_STATUSES",
    "TERMINAL_STATUSES",
    "TaskQueue",
]
