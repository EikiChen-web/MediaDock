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

from PySide6.QtCore import QObject, Qt, Signal, Slot, Property

from mediadock.core.file_transfer import HTTP_RETRY_POLICY, NAMESPACE, assert_target_available
from mediadock.services.aria2_process import Aria2Process, RpcError
from mediadock.services.http_file_source import FileTransferError, RelayState, probe_source
from mediadock.services.file_resume import inspect_control


def number(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def transient_result(status, relay_failure):
    code = number(status.get("errorCode"))
    if code in {2, 5, 6, 19, 29}:
        return True
    if relay_failure is None or not relay_failure.transient:
        return False
    # aria2 1.37 reports an exhausted premature EOF as UNKNOWN_ERROR (1).
    # Match its exact transport message; other unknown failures stay terminal.
    return code == 22 or (code == 1 and status.get("errorMessage") in {
        "Got EOF from the server.", "No URI available."})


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
    epoch: int = 0
    restart_intent: tuple | None = None
    reconciling: bool = False
    stop_requested: bool = False


class Aria2Engine(QObject):
    eventReady = Signal(object, str, object)
    engineUnavailable = Signal(str)
    rateChanged = Signal()
    rateReady = Signal(int, object)

    def __init__(self, executable: str, data_root: Path, parent=None):
        super().__init__(parent)
        self.owner = Aria2Process(executable, data_root)
        self.queue = None
        self.attempts = {}
        self._closed = Event()
        self.closed = False
        self._rate_revision = 0
        self._download_limit = 0
        self._rate_status = {"state": "pending", "download": 0, "scope": "aria2_daemon"}
        self._rate_threads = []
        self.rateReady.connect(self._rate_ack, Qt.ConnectionType.QueuedConnection)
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

    @Property("QVariantMap", notify=rateChanged)
    def rateStatus(self):
        return dict(self._rate_status)

    def set_global_limit(self, value):
        from mediadock.models.settings import rate_limit
        value = rate_limit(value)
        if self._rate_revision and value == self._download_limit and self._rate_status.get("state") != "failed":
            return
        self._download_limit = value
        self._rate_revision += 1
        revision = self._rate_revision
        self._rate_status = {"state": "pending", "download": value, "scope": "aria2_daemon"}
        self.rateChanged.emit()
        if self.owner.process is None:
            self.owner.download_limit = value
            return
        def apply_live():
            with self.owner.mutex:
                current, limit = self._rate_revision, self._download_limit
                try:
                    ack = self.owner.set_download_limit(limit)
                except Exception:
                    ack = {"state": "failed", "download": limit, "scope": "aria2_daemon"}
                self.rateReady.emit(current, ack)
        thread = Thread(target=apply_live, daemon=True, name="aria2-global-limit")
        self._rate_threads = [t for t in self._rate_threads if t.is_alive()]
        self._rate_threads.append(thread)
        thread.start()

    @Slot(int, object)
    def _rate_ack(self, revision, value):
        if not self.closed and revision == self._rate_revision:
            self._rate_status = value
            self.rateChanged.emit()

    @Slot(str)
    def _engine_unavailable(self, code):
        if not self.closed:
            for task_id in tuple(self.attempts):
                self.stop_task(task_id)

    def start_task(self, task):
        if self.closed or task["id"] in self.attempts:
            raise ValueError("文件引擎正在停止，暂不能启动")
        assert_target_available(task, self.queue.tasks)
        from mediadock.core.rate_policy import adopt_global_rates
        transfer = adopt_global_rates(task["raw_options"][NAMESPACE], "file")
        if not re.fullmatch(r"[0-9a-f]{16}", transfer.get("gid", "")) or transfer["gid"] == "0" * 16:
            raise ValueError("文件任务 GID 无效")
        transfer["attempt"] = number(transfer.get("attempt")) + 1
        transfer["session"] = self.owner.session
        transfer.update(retry_policy=dict(HTTP_RETRY_POLICY), recovery_count=0, reconnecting=False)
        self.queue.update_file_transfer(task["id"], transfer)
        attempt = Attempt(task["id"], transfer["attempt"], self.owner.session, transfer, self.queue.max_concurrent)
        self.attempts[task["id"]] = attempt
        self.owner.task_active(task["id"])
        attempt.thread = Thread(target=self._run, args=(attempt,), daemon=True, name="aria2-file-" + task["id"][:8])
        attempt.thread.start()
        return True

    def prepare_stop(self, task_id, mode):
        attempt = self.attempts.get(task_id)
        if attempt:
            attempt.restart_intent = None
            attempt.stop_requested = True

    def resume_after_stop(self, task_id, mode, start=True):
        attempt = self.attempts.get(task_id)
        if attempt is None or self.closed or mode not in {"resume", "retry"}:
            return False
        task = self.queue.get_task(task_id)
        if not task or task["status"] not in {"paused", "failed", "waiting_network", "cancelled"}:
            return False
        if attempt.restart_intent and attempt.reconciling:
            return True
        attempt.restart_intent = (mode, bool(start), attempt.generation, attempt.epoch,
                                  attempt.session, attempt.transfer["gid"])
        self.stop_task(task_id)
        if attempt.reconciling:
            self.queue.hold_file_stop(task_id, confirming=True)
        return True

    def stop_task(self, task_id):
        attempt = self.attempts.get(task_id)
        if attempt:
            attempt.stopped.set()
            if attempt.uncertain and not attempt.reconciling:
                attempt.reconciling = True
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
                self.eventReady.emit((attempt, attempt.epoch), kind, payload)
            except RuntimeError:
                # Parent QObject can be destroyed while a worker is in I/O.
                self.closed = True
                for running in tuple(self.attempts.values()):
                    running.stopped.set()
                Thread(target=self.owner.close, daemon=True, name="aria2-destroyed-owner").start()

    def _reconcile_stop(self, attempt):
        try:
            confirmed = self.owner.confirm_stopped(attempt.transfer["gid"])
        except Exception:
            confirmed = False
        self.owner.diagnostics.record("stop_reconcile", task_id=attempt.task_id,
            gid_sha256=hashlib.sha256(attempt.transfer["gid"].encode()).hexdigest(),
            generation=attempt.generation, epoch=attempt.epoch, confirmed=bool(confirmed),
            process_alive=self.owner.process is not None and self.owner.process.poll() is None)
        self._emit(attempt, "stopped" if confirmed else "uncertain")

    def _run(self, attempt):
        try:
            self.owner.start(attempt.cap)
            with self.owner.mutex:
                self.rateReady.emit(self._rate_revision, self.owner.set_download_limit(self._download_limit))
            while not self.closed and not attempt.stopped.is_set():
                try:
                    self._transfer_once(attempt)
                    break
                except FileTransferError as exc:
                    if attempt.uncertain or not exc.transient:
                        raise
                    count = attempt.transfer["recovery_count"]
                    if count >= HTTP_RETRY_POLICY["recoveries"]:
                        raise FileTransferError(exc.category, "网络连接多次中断，自动续传失败；已保留断点，可稍后继续。", code="retry_exhausted") from None
                    if self.closed or attempt.stopped.is_set():
                        break
                    if not self.owner.check_health():
                        raise RpcError(code=self.owner.unavailable_code or "engine_control_unavailable")
                    # The previous GID is inactive and its relay registration has
                    # been revoked. Validate before reserving another attempt.
                    self._resume_info(attempt)
                    attempt.epoch += 1
                    attempt.transfer["recovery_count"] = count + 1
                    attempt.transfer["attempt"] += 1
                    attempt.transfer["reconnecting"] = True
                    self._checkpoint(attempt)
                    self.owner.diagnostics.record("http_recovery", task_id=attempt.task_id,
                        recovery=count+1, code=exc.code, process_alive=True)
                    if attempt.stopped.wait(max(count+1, exc.retry_after)) or self.closed:
                        break
        except FileTransferError as exc:
            code = exc.code if isinstance(exc, RpcError) else exc.category
            attempt.transfer["last_failure"] = {"category": exc.category, "code": exc.code}
            self._emit(attempt, "error_pending", (code, str(exc)))
        except (OSError, ValueError, KeyError, TypeError):
            self._emit(attempt, "error_pending", ("disk", "文件任务错误：无法读取或保存工作数据"))
        finally:
            attempt.transfer["reconnecting"] = False
            self._emit(attempt, "transfer", deepcopy(attempt.transfer))
            self._emit(attempt, "uncertain" if attempt.uncertain else "stopped")

    def _checkpoint(self, attempt):
        attempt.persisted.clear()
        self._emit(attempt, "prepared", deepcopy(attempt.transfer))
        while not attempt.persisted.wait(.05):
            if self.closed or attempt.stopped.is_set():
                return False
        return not self.closed and not attempt.stopped.is_set()

    def _probe(self, attempt, resuming):
        for index in range(HTTP_RETRY_POLICY["max_tries"]):
            if self.closed or attempt.stopped.is_set():
                raise FileTransferError("cancelled", "任务已停止")
            try:
                return probe_source(attempt.transfer, resuming)
            except FileTransferError as exc:
                if not exc.transient:
                    raise
                if index+1 == HTTP_RETRY_POLICY["max_tries"]:
                    raise FileTransferError(exc.category, "网络连接多次失败，自动重连已停止；现有断点已保留，可稍后继续。",
                                            code="probe_retry_exhausted") from None
                self.owner.diagnostics.record("http_probe_retry", task_id=attempt.task_id, retry=index+1, code=exc.code)
                attempt.transfer["reconnecting"] = True
                self._emit(attempt, "transfer", deepcopy(attempt.transfer))
                if attempt.stopped.wait(max(HTTP_RETRY_POLICY["retry_wait"], exc.retry_after)):
                    raise FileTransferError("cancelled", "任务已停止")

    def _resume_info(self, attempt):
        transfer = attempt.transfer
        if Path(transfer["target"]).exists():
            raise FileTransferError("target", "目标冲突：文件已存在；已保留断点")
        control = inspect_control(Path(transfer["part"]), transfer.get("validator", {}).get("size"))
        info = self._probe(attempt, True)
        if info["size"] != control["size"]:
            raise FileTransferError("resume", "无法续传：资源大小已变化；已保留断点")
        return info

    def _transfer_once(self, attempt):
        transfer = attempt.transfer
        gid = transfer["gid"]
        relay_url = ""
        relay_stopped = Event()
        registered = False
        try:
            part = Path(transfer["part"])
            control = Path(str(part) + ".aria2")
            resuming = part.exists() or control.exists()
            info = self._resume_info(attempt) if resuming else self._probe(attempt, False)
            transfer["validator"] = info
            part.parent.mkdir(parents=True, exist_ok=True)
            if not self._checkpoint(attempt):
                return
            state = RelayState(lambda summary, generation=transfer["attempt"]: self.owner.diagnostics.record(
                               "http_range", task_id=attempt.task_id, attempt=generation, **summary))
            relay_url = self.owner.relay.register(deepcopy(transfer), relay_stopped, state)
            options = {"dir": str(part.parent), "out": part.name,
                       "max-download-limit": "0",
                       "split": str(transfer["connections"] if info["ranges"] else 1),
                       "max-connection-per-server": str(transfer["connections"] if info["ranges"] else 1),
                       "min-split-size": "1M", "http-accept-gzip": "false", "always-resume": "true",
                       "max-tries": str(HTTP_RETRY_POLICY["max_tries"]), "timeout": str(HTTP_RETRY_POLICY["timeout"]),
                       "connect-timeout": str(HTTP_RETRY_POLICY["connect_timeout"]),
                       "retry-wait": str(HTTP_RETRY_POLICY["retry_wait"])}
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
            attempt.permitted.clear()
            self._emit(attempt, "ready")
            while not attempt.permitted.wait(.05):
                if self.closed or attempt.stopped.is_set():
                    return
            if self.closed or attempt.stopped.is_set():
                return
            self.owner.unpause_once(gid)
            transfer["reconnecting"] = False
            self._emit(attempt, "transfer", deepcopy(transfer))
            while not attempt.stopped.wait(.15):
                if self.closed:
                    return
                status = self.owner.status(gid)
                current_state = status["status"]
                fatal = state.failure()
                if fatal:
                    raise fatal
                total = number(status.get("totalLength"))
                done = number(status.get("completedLength"))
                speed = number(status.get("downloadSpeed"))
                self._emit(attempt, "progress", {"downloaded_bytes": done, "total_bytes": total or None,
                    "speed": speed, "eta": max(0, total-done)//speed if speed and total else None,
                    "progress": min(99.9, done*100/total) if total else None, "indeterminate": not total})
                if current_state == "complete":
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
                if current_state == "error":
                    code = number(status.get("errorCode"))
                    last, tail = state.snapshot()
                    transfer["last_http_error"] = {"aria2_code": code, "message_present": bool(status.get("errorMessage")),
                        "message_sha256": hashlib.sha256(str(status.get("errorMessage", "")).encode()).hexdigest(),
                        "relay_code": last.code if last else "unknown", "range_tail": tail}
                    self.owner.diagnostics.record("http_gid_error", task_id=attempt.task_id,
                        attempt=transfer["attempt"], **transfer["last_http_error"])
                    transient = transient_result(status, last)
                    category = "resume" if code in {8, 10, 13} else "disk" if code in {9, 14, 15, 16, 17, 18} else "http"
                    raise FileTransferError(category, f"HTTP 传输错误：aria2 code {code}；工作文件已保留",
                        transient=transient, code=last.code if last else f"aria2_{code}", retry_after=last.retry_after if last else 0)
                if current_state in {"paused", "removed"}:
                    return
        finally:
            # Any malformed/failed control reply is uncertainty, never an ACK.
            # Assign before relay cleanup so a cleanup exception cannot release
            # an unconfirmed writer in the outer finally block.
            confirmed = not registered
            if registered:
                try:
                    confirmed = self.owner.confirm_stopped(gid)
                except Exception:
                    confirmed = False
            attempt.uncertain = not confirmed
            self.owner.diagnostics.record("stop_confirmation", task_id=attempt.task_id,
                gid_sha256=hashlib.sha256(gid.encode()).hexdigest(), generation=attempt.generation,
                epoch=attempt.epoch, confirmed=bool(confirmed), registered=registered,
                process_alive=self.owner.process is not None and self.owner.process.poll() is None)
            relay_stopped.set()
            if relay_url and self.owner.relay:
                self.owner.relay.unregister(relay_url)
            # Retain the slot and attempt until inactivity is confirmed. Only the
            # application shutdown owns the shared daemon's exit.

    @Slot(object, str, object)
    def _apply(self, attempt, kind, payload):
        if isinstance(attempt, tuple):
            attempt, epoch = attempt
            if epoch != attempt.epoch:
                return
        if self.closed or self.attempts.get(attempt.task_id) is not attempt or attempt.session != self.owner.session:
            return
        task_id = attempt.task_id
        task = self.queue.get_task(task_id)
        if kind == "uncertain":
            attempt.reconciling = False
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
            self.queue.update_progress(task_id)
            attempt.persisted.set()
        elif kind == "transfer":
            self.queue.update_file_transfer(task_id, payload)
            self.queue.update_progress(task_id)
        elif kind == "ready":
            if self.queue.scheduling_blocked:
                attempt.stopped.set()
                self.queue.pause(task_id, user_initiated=False)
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
        intent = attempt.restart_intent
        if (intent and intent[2:] == (attempt.generation, attempt.epoch, attempt.session, attempt.transfer["gid"])
                and task["status"] in {"paused", "failed", "waiting_network", "cancelled"}
                and not self.queue.scheduling_blocked):
            # The old attempt has positively stopped and is already removed.
            # Queue alone releases/adopts the slot and admits the next writer.
            self.queue.process_stopped(task_id, schedule=False)
            if task["status"] == "cancelled" and intent[0] == "resume":
                return
            getattr(self.queue, intent[0])(task_id, start=intent[1])
            return
        if attempt.stopped.is_set():
            error = getattr(attempt, "error", None)
            if error and not attempt.stop_requested:
                self.queue.fail(task_id, code=error[0], message=error[1])
                return
            if task.get("error_code") == "rpc_stop_uncertain" and task["status"] == "paused":
                self.queue.pause(task_id, schedule=False, user_initiated=False)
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

    def begin_close(self):
        existing = getattr(self, "_close_thread", None)
        if existing is not None and (existing.is_alive() or not self._close_error):
            return existing
        self.closed = True
        for attempt in self.attempts.values():
            attempt.restart_intent = None
            attempt.stopped.set()
        attempts = list(self.attempts.values())
        self._close_error = ""
        result = {'finished': False, 'error': ''}
        def cleanup():
            try:
                self.owner.close()
                for attempt in attempts:
                    if attempt.thread:
                        attempt.thread.join(timeout=.1)
                for thread in self._rate_threads:
                    thread.join(timeout=.2)
            except Exception as error:
                self._close_error = type(error).__name__
                result['error'] = self._close_error
            finally:
                result['finished'] = True
        self._close_thread = Thread(target=cleanup, daemon=True, name="aria2-shutdown")
        self._close_thread.cleanup_result = result
        self._close_thread.start()
        return self._close_thread

    def close(self):
        self.begin_close().join(timeout=5)
        self.attempts.clear()
