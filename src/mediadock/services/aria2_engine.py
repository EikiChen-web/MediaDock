"""Qt-owned file task lifecycle; blocking HTTP/RPC/hash work stays in workers."""
from __future__ import annotations
from mediadock.services.file_commit import commit_download

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
from threading import Event, Thread
import time

from PySide6.QtCore import QObject, Qt, Signal, Slot

from mediadock.core.file_transfer import NAMESPACE, assert_target_available
from mediadock.services.aria2_process import Aria2Process, RpcError
from mediadock.services.http_file_source import FileTransferError, probe_source


def number(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


@dataclass
class Attempt:
    task_id: str
    generation: int
    session: str
    transfer: dict
    cap: int
    stopped: Event = field(default_factory=Event)
    persisted: Event = field(default_factory=Event)
    permitted: Event = field(default_factory=Event)
    thread: Thread | None = None
    uncertain: bool = False


class Aria2Engine(QObject):
    eventReady = Signal(object, str, object)
    engineUnavailable = Signal(str)

    def __init__(self, executable: str, data_root: Path, parent=None):
        super().__init__(parent)
        self.owner = Aria2Process(executable, data_root)
        self.queue = None
        self.attempts = {}
        self._closed = Event()
        self.closed = False
        self.eventReady.connect(self._apply, Qt.ConnectionType.QueuedConnection)
        self.engineUnavailable.connect(self._engine_unavailable, Qt.ConnectionType.QueuedConnection)
        self.owner.failure_callback = self.engineUnavailable.emit
        closed, owner = self._closed, self.owner
        def release_owner(*_):
            closed.set()
            Thread(target=owner.close, daemon=True, name="aria2-destroyed-owner").start()
        self.destroyed.connect(release_owner)

    @property
    def closed(self):
        return self._closed.is_set()

    @closed.setter
    def closed(self, value):
        if value:
            self._closed.set()
        else:
            self._closed.clear()

    def set_queue(self, queue):
        self.queue = queue

    @Slot(str)
    def _engine_unavailable(self, code):
        if not self.closed:
            for task_id in tuple(self.attempts):
                self.stop_task(task_id)

    def start_task(self, task):
        if self.closed or task["id"] in self.attempts:
            raise ValueError("文件引擎正在停止，暂不能启动")
        assert_target_available(task, self.queue.tasks)
        transfer = deepcopy(task["raw_options"][NAMESPACE])
        if not re.fullmatch(r"[0-9a-f]{16}", transfer.get("gid", "")) or transfer["gid"] == "0" * 16:
            raise ValueError("文件任务 GID 无效")
        transfer["attempt"] = number(transfer.get("attempt")) + 1
        transfer["session"] = self.owner.session
        self.queue.update_file_transfer(task["id"], transfer)
        attempt = Attempt(task["id"], transfer["attempt"], self.owner.session, transfer, self.queue.max_concurrent)
        self.attempts[task["id"]] = attempt
        self.owner.task_active(task["id"])
        attempt.thread = Thread(target=self._run, args=(attempt,), daemon=True, name="aria2-file-" + task["id"][:8])
        attempt.thread.start()
        return True

    def prepare_stop(self, task_id, mode):
        # Pause and cancel both preserve the task's private part/control files.
        pass

    def stop_task(self, task_id):
        attempt = self.attempts.get(task_id)
        if attempt:
            attempt.stopped.set()
            if attempt.uncertain:
                attempt.uncertain = False
                attempt.thread = Thread(target=self._reconcile_stop, args=(attempt,), daemon=True, name="aria2-stop-reconcile")
                attempt.thread.start()

    def is_running(self, task_id):
        return task_id in self.attempts

    @property
    def has_active_processes(self):
        return bool(self.attempts)

    def _emit(self, attempt, kind, payload=None):
        if not self.closed:
            try:
                self.eventReady.emit(attempt, kind, payload)
            except RuntimeError:
                # Parent QObject can be destroyed while a worker is in I/O.
                self.closed = True
                for running in tuple(self.attempts.values()):
                    running.stopped.set()
                Thread(target=self.owner.close, daemon=True, name="aria2-destroyed-owner").start()

    def _reconcile_stop(self, attempt):
        confirmed = self.owner.confirm_stopped(attempt.transfer["gid"])
        self._emit(attempt, "stopped" if confirmed else "uncertain")

    def _run(self, attempt):
        transfer = attempt.transfer
        gid = transfer["gid"]
        relay_url = ""
        relay_stopped = Event()
        registered = False
        try:
            self.owner.start(attempt.cap)
            part = Path(transfer["part"])
            control = Path(str(part) + ".aria2")
            resuming = part.exists() or control.exists()
            if resuming and (not part.is_file() or not control.is_file() or control.stat().st_size < 16):
                raise FileTransferError("resume", "无法续传：部分文件或 .aria2 控制文件缺失/损坏，已保留现有数据")
            info = probe_source(transfer, resuming)
            transfer["validator"] = info
            part.parent.mkdir(parents=True, exist_ok=True)
            self._emit(attempt, "prepared", transfer)
            while not attempt.persisted.wait(.05):
                if self.closed or attempt.stopped.is_set():
                    return
            if self.closed or attempt.stopped.is_set():
                return
            errors = []
            relay_url = self.owner.relay.register(transfer, relay_stopped, errors)
            options = {"dir": str(part.parent), "out": part.name,
                       "split": str(transfer["connections"] if info["ranges"] else 1),
                       "max-connection-per-server": str(transfer["connections"] if info["ranges"] else 1),
                       "min-split-size": "1M", "http-accept-gzip": "false"}
            # Old paused GIDs carry expired relay URLs. Remove only after stop;
            # new submission retains the same persisted GID and engine control file.
            try:
                prior = self.owner.status(gid)
            except RpcError as exc:
                if not exc.rejected:
                    raise
            else:
                if prior["status"] in {"active", "waiting"}:
                    raise FileTransferError("rpc", "RPC 失败：任务 GID 已活动，拒绝重复写入")
                if prior["status"] == "paused":
                    self.owner.rpc("forceRemove", gid)
                    for _ in range(30):
                        try:
                            after_remove = self.owner.status(gid)
                        except RpcError as exc:
                            if not exc.rejected:
                                raise
                            # aria2 removes a paused reserved group outright;
                            # unlike an active group it creates no stopped result.
                            prior = None
                            break
                        if after_remove["status"] == "removed":
                            prior = after_remove
                            break
                        time.sleep(.1)
                    else:
                        raise RpcError()
                if prior is not None:
                    self.owner.rpc("removeDownloadResult", gid)
            registered = True  # includes ambiguous accepted addUri timeouts
            self.owner.add_once(gid, relay_url, options)
            self._emit(attempt, "ready")
            while not attempt.permitted.wait(.05):
                if self.closed or attempt.stopped.is_set():
                    return
            if self.closed or attempt.stopped.is_set():
                return
            self.owner.unpause_once(gid)
            while not attempt.stopped.wait(.15):
                if self.closed:
                    return
                status = self.owner.status(gid)
                state = status["status"]
                total = number(status.get("totalLength"))
                done = number(status.get("completedLength"))
                speed = number(status.get("downloadSpeed"))
                self._emit(attempt, "progress", {"downloaded_bytes": done, "total_bytes": total or None,
                    "speed": speed, "eta": max(0, total-done)//speed if speed and total else None,
                    "progress": min(99.9, done*100/total) if total else None, "indeterminate": not total})
                if state == "complete":
                    if not part.is_file():
                        raise FileTransferError("disk", "磁盘错误：完成文件不存在")
                    digest = hashlib.sha256()
                    with part.open("rb") as stream:
                        for block in iter(lambda: stream.read(1024*1024), b""):
                            if self.closed or attempt.stopped.is_set():
                                return
                            digest.update(block)
                    value = digest.hexdigest()
                    expected = transfer.get("expected_sha256")
                    if expected and expected != value:
                        raise FileTransferError("integrity", "完整性错误：SHA256 不匹配，工作文件已保留")
                    if total and part.stat().st_size != total:
                        raise FileTransferError("integrity", "完整性错误：实际大小不匹配")
                    self._emit(attempt, "complete", {"sha256": value, "size": part.stat().st_size})
                    return
                if state == "error":
                    if errors:
                        raise FileTransferError(*errors[-1])
                    code = number(status.get("errorCode"))
                    category = "resume" if code in {8, 10, 13} else "disk" if code in {9, 14, 16, 17, 18, 19} else "http"
                    raise FileTransferError(category, f"{ {'resume':'无法续传','disk':'磁盘错误','http':'HTTP 传输错误'}[category]}：aria2 code {code}；工作文件已保留")
                if state in {"paused", "removed"}:
                    return
        except FileTransferError as exc:
            self._emit(attempt, "error_pending", (exc.category, str(exc)))
        except (OSError, ValueError, KeyError, TypeError):
            self._emit(attempt, "error_pending", ("disk", "文件任务错误：无法读取或保存工作数据"))
        finally:
            confirmed = not registered or self.owner.confirm_stopped(gid)
            relay_stopped.set()
            if relay_url and self.owner.relay:
                self.owner.relay.unregister(relay_url)
            # Retain the slot and attempt until inactivity is confirmed. Only the
            # shared process owner may decide to terminate an unhealthy daemon.
            self._emit(attempt, "stopped" if confirmed else "uncertain")

    @Slot(object, str, object)
    def _apply(self, attempt, kind, payload):
        if self.closed or self.attempts.get(attempt.task_id) is not attempt or attempt.session != self.owner.session:
            return
        task_id = attempt.task_id
        task = self.queue.get_task(task_id)
        if kind == "uncertain":
            # Owner death can be delivered before this older worker event.
            # A dead process has no writer left; do not park its slot forever.
            if self.owner.process is not None and self.owner.process.poll() is not None:
                kind = "stopped"
            else:
                attempt.uncertain = True
                attempt.stopped.set()
                if task is not None:
                    self.queue.hold_file_stop(task_id)
                return
        if task is None:
            attempt.stopped.set()
        elif kind == "prepared" and not attempt.stopped.is_set():
            self.queue.update_file_transfer(task_id, payload)
            attempt.persisted.set()
        elif kind == "ready":
            if self.queue.scheduling_blocked:
                attempt.stopped.set()
                self.queue.pause(task_id)
            else:
                attempt.permitted.set()
        elif kind == "progress" and not attempt.stopped.is_set():
            self.queue.update_progress(task_id, **payload)
        elif kind == "error_pending":
            attempt.error = payload
        elif kind == "complete" and not attempt.stopped.is_set():
            attempt.completion = payload
        if kind != "stopped":
            return
        self.attempts.pop(task_id, None)
        self.owner.task_active(task_id, False)
        if self.queue.finish_file_removal(task_id):
            return
        if task is None:
            self.queue.process_stopped(task_id)
            return
        self.queue.update_progress(task_id, speed=None, eta=None)
        failure = self.owner.unavailable_code
        if failure:
            self.queue.fail(task_id, code=failure, message="引擎不可用：文件引擎已停止，请重新打开应用后继续")
            return
        if attempt.stopped.is_set():
            if task.get("error_code") == "rpc_stop_uncertain" and task["status"] == "paused":
                self.queue.pause(task_id, schedule=False)
            self.queue.process_stopped(task_id)
            return
        completed = getattr(attempt, "completion", None)
        if completed:
            try:
                transfer = deepcopy(attempt.transfer)
                part, target = Path(transfer["part"]), Path(transfer["target"])
                commit_download(part, target)
                transfer.update(completed)
                transfer["final_filepath"] = str(target)
                transfer["integrity"] = "预期 SHA256 匹配" if transfer.get("expected_sha256") else "下载完成（未验证内容真实性）"
                self.queue.update_file_transfer(task_id, transfer)
                self.queue.complete(task_id, final_filepath=str(target))
                return
            except FileExistsError:
                attempt.error = ("target", "目标冲突：最终文件已存在，工作文件已保留")
            except OSError:
                attempt.error = ("disk", "当前目标文件系统不支持安全完成或文件被占用；工作文件已保留")
        error = getattr(attempt, "error", ("engine", "引擎传输已停止，未报告完成"))
        self.queue.fail(task_id, message=error[1], code=error[0])

    def close(self):
        self.closed = True
        for attempt in self.attempts.values():
            attempt.stopped.set()
        # Shutdown is bounded and delegated; no HTTP/RPC is issued on the UI thread.
        shutdown = Thread(target=self.owner.close, daemon=True, name="aria2-shutdown")
        shutdown.start()
        shutdown.join(timeout=5)
        for attempt in self.attempts.values():
            attempt.thread.join(timeout=.1)
        self.attempts.clear()
