"""Queue-owned BT adapter and preview controller. Native calls stay in a child."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread
import time
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Signal, Slot, Qt
from PySide6.QtWidgets import QFileDialog

from mediadock.core.bt_transfer import assert_unique, make_bt_task, priorities
from mediadock.services.bt_process import BtProcess
from mediadock.ui.bt_file_model import BtFileModel


def metadata_timeout_code(snapshot):
    discovery = snapshot.get("discovery", {})
    if snapshot.get("peers", 0):
        return "metadata_unavailable"
    if discovery.get("peer_error_code"):
        return "peer_connect_failed"
    if discovery.get("peer_connected_ms") is not None:
        return "metadata_unavailable"
    if snapshot.get("tracker_error"):
        return "tracker_unavailable"
    return "no_peer_found" if discovery else "metadata_timeout"


METADATA_MESSAGES = {
    "metadata_unavailable": "已连接节点，但对方未提供元数据；请确认资源支持磁力元数据交换",
    "peer_connect_failed": "无法连接提供元数据的节点",
    "tracker_unavailable": "Tracker 不可用，尚未找到元数据节点",
    "no_peer_found": "尚未找到可用元数据节点",
    "metadata_timeout": "等待元数据超时",
}


@dataclass
class BtAttempt:
    task: str
    attempt: int
    bt: dict
    stop: Event = field(default_factory=Event)
    thread: Thread | None = None


class BtEngine(QObject):
    stateChanged = Signal()
    eventReady = Signal(object, str, object)
    toastRequested = Signal(str)

    def __init__(self, command, root, parent=None, *, source_root=None):
        super().__init__(parent)
        self.owner = BtProcess(command, root, source_root=source_root)
        self.queue = None
        self.attempts = {}
        self.closed = Event()
        self.preview_cancel = Event()
        self.preview_thread = None
        self.preview_generation = 0
        self.preview_active = False
        self.creating = False
        self.preview = None
        self.network = "loopback"
        self._message = "请选择本地 torrent 或粘贴磁力链接"
        self._preview_diagnostics = {"error_code": ""}
        self.files = BtFileModel(self)
        self.files.selectionChanged.connect(self.stateChanged.emit)
        self.blocked = lambda: False
        self.eventReady.connect(self._apply, Qt.ConnectionType.QueuedConnection)
        closed, owner, cancel = self.closed, self.owner, self.preview_cancel
        def destroyed(*_):
            closed.set()
            cancel.set()
            Thread(target=owner.close, daemon=True, name="bt-destroyed-owner").start()
        self.destroyed.connect(destroyed)

    @Property(QObject, constant=True)
    def fileModel(self):
        return self.files

    @Property(str, notify=stateChanged)
    def message(self):
        return self._message

    @Property(bool, notify=stateChanged)
    def busy(self):
        return self.preview_active or self.creating

    @Property("QVariantMap", notify=stateChanged)
    def previewDiagnostics(self):
        return dict(self._preview_diagnostics)

    @Property(bool, notify=stateChanged)
    def ready(self):
        return self.preview is not None and not self.busy

    @Property(str, notify=stateChanged)
    def selectedSummary(self):
        count = sum(bool(v) for v in self.files.choices)
        size = sum(f["size"] for f, v in zip(self.files.files, self.files.choices) if v)
        return f"已选 {count} 个文件 · {size:,} 字节"

    def set_queue(self, queue):
        self.queue = queue

    @property
    def has_active_processes(self):
        return bool(self.attempts) or self.preview_active or self.creating

    def is_running(self, task_id):
        return str(task_id) in self.attempts

    def emit_event(self, token, kind, value):
        if not self.closed.is_set():
            self.eventReady.emit(token, kind, value)

    @Slot(result=str)
    def chooseTorrent(self):
        filename, _ = QFileDialog.getOpenFileName(None, "打开 Torrent", "", "Torrent (*.torrent)")
        return filename

    @Slot(str, str)
    def readSource(self, source, mode):
        if self.closed.is_set() or self.blocked() or self.busy:
            self._message = "BT 正在读取/停止，或组件正在更新"
            self.stateChanged.emit()
            return
        self.preview_generation += 1
        generation = self.preview_generation
        self.preview_cancel = Event()
        cancel = self.preview_cancel
        self.preview = None
        self.files.reset([])
        self.preview_active = True
        self.network = mode
        self._preview_diagnostics = {"error_code": "", "generation": generation}
        self._message = "正在获取元数据；没有节点时可取消"
        self.stateChanged.emit()
        task = str(uuid4())
        def work():
            result = None
            failure = ""
            added = False
            error_code = ""
            snapshot = {}
            began = time.monotonic()
            try:
                self.owner.request("hello")
                data = {"network": mode, "magnet": source if source.startswith("magnet:") else "",
                        "path": "" if source.startswith("magnet:") else source}
                self.owner.add_converged("preview", task, generation, data)
                added = True
                deadline = time.monotonic() + 60
                while not cancel.wait(.15) and not self.closed.is_set():
                    snapshot = self.owner.request("status", task, generation)
                    if snapshot["payload"] != 0:
                        raise RuntimeError("BT 元数据模式异常，已停止")
                    if snapshot.get("error"):
                        raise RuntimeError("BT 元数据宿主报告任务错误")
                    if snapshot["metadata"]:
                        result = snapshot["metadata"]
                        break
                    if time.monotonic() >= deadline:
                        error_code = metadata_timeout_code(snapshot)
                        raise RuntimeError(METADATA_MESSAGES[error_code])
            except Exception as error:
                failure = str(error)
                error_code = error_code or "host_failure"
            finally:
                if added:
                    try:
                        self.owner.stop_converged(task, generation)
                    except Exception:
                        self.owner.close()
                        failure = "BT 停止确认失败，宿主已关闭"
                        error_code = "host_failure"
                diagnostics = {"error_code": "cancelled" if cancel.is_set() else error_code,
                    "elapsed_ms": round((time.monotonic() - began) * 1000), "generation": generation,
                    "tracker_error_code": snapshot.get("tracker_error", 0)}
                diagnostics.update({key: value for key, value in snapshot.get("discovery", {}).items()
                    if key in {"created_ms", "connect_peer_ms", "peer_connected_ms", "metadata_received_ms",
                               "peer_error_code", "explicit_peer_count", "tracker_count"}})
                self.emit_event(generation, "preview", {"value": result, "error": failure,
                    "cancelled": cancel.is_set(), "diagnostics": diagnostics})
        self.preview_thread = Thread(target=work, daemon=True, name="bt-metadata")
        self.preview_thread.start()

    @Slot()
    def cancelPreview(self):
        self.preview_cancel.set()
        self.preview = None
        self._preview_diagnostics = {"error_code": "cancelled", "generation": self.preview_generation}
        self._message = "正在取消元数据读取" if self.preview_active else "已关闭预览"
        self.stateChanged.emit()

    @Slot(str, bool, int, int, result=bool)
    def enqueue(self, directory, start, down_limit, up_limit):
        if not self.ready or self.blocked() or self.closed.is_set():
            return False
        try:
            assert_unique(self.preview["hashes"], self.queue.tasks)
            selected = priorities(self.preview["files"], list(self.files.choices))
        except Exception as error:
            self._message = str(error)
            self.stateChanged.emit()
            return False
        self.creating = True
        metadata, mode = deepcopy(self.preview), self.network
        generation = self.preview_generation
        def work():
            try:
                task = make_bt_task(metadata, directory, selected, mode, down_limit, up_limit)
                self.emit_event(generation, "created", {"task": task, "start": start})
            except Exception as error:
                self.emit_event(generation, "created", {"error": str(error)})
        self.preview_thread = Thread(target=work, daemon=True, name="bt-reserve")
        self.preview_thread.start()
        self.stateChanged.emit()
        return True

    def start_task(self, task):
        if self.closed.is_set() or self.blocked() or task["id"] in self.attempts:
            raise ValueError("BT 暂不能启动")
        bt = deepcopy(task["raw_options"]["bt"])
        assert_unique(bt["hashes"], self.queue.tasks, task["id"])
        bt["attempt"] = int(bt.get("attempt", 0)) + 1
        bt["phase"] = "checking"
        self.queue.update_bt(task["id"], bt, phase="checking")
        attempt = BtAttempt(task["id"], bt["attempt"], bt)
        self.attempts[task["id"]] = attempt
        attempt.thread = Thread(target=self._run, args=(attempt,), daemon=True, name="bt-task")
        attempt.thread.start()
        return True

    def prepare_stop(self, task_id, mode):
        pass

    def stop_task(self, task_id):
        attempt = self.attempts.get(str(task_id))
        if attempt:
            attempt.stop.set()

    def _run(self, attempt):
        finished = False
        failure = ""
        latest = None
        stopped = None
        added = False
        try:
            self.owner.request("hello")
            self.owner.add_converged("add", attempt.task, attempt.attempt,
                                    {"bt": attempt.bt, "network": attempt.bt["network"]})
            added = True
            while not attempt.stop.wait(.25) and not self.closed.is_set():
                latest = self.owner.request("status", attempt.task, attempt.attempt)
                if latest["error"]:
                    raise RuntimeError(latest["error"])
                self.emit_event(attempt, "progress", latest)
                if latest["complete"] and not attempt.bt["share"]:
                    finished = True
                    break
        except Exception as error:
            failure = str(error)
        finally:
            if added:
                try:
                    stopped = self.owner.stop_converged(attempt.task, attempt.attempt)
                    if stopped.get("error"):
                        failure = stopped["error"]
                    elif not stopped["resume_saved"]:
                        failure = "BT 检查点保存失败；内容保留，恢复时将重新校验"
                except Exception:
                    self.owner.close()
                    failure = "BT 宿主停止确认失败，已关闭；任务待恢复"
            self.emit_event(attempt, "stopped", {"finished": finished and not failure, "error": failure,
                            "latest": latest, "stop": stopped})

    @Slot(object, str, object)
    def _apply(self, token, kind, value):
        if self.closed.is_set():
            return
        if kind == "preview":
            if token != self.preview_generation:
                return
            self.preview_active = False
            self._preview_diagnostics = dict(value.get("diagnostics", {}))
            if value["cancelled"] or self.preview_cancel.is_set():
                self._preview_diagnostics["error_code"] = "cancelled"
                self._message = "已取消"
            elif value["error"]:
                self._message = value["error"]
            else:
                try:
                    assert_unique(value["value"]["hashes"], self.queue.tasks)
                    self.preview = value["value"]
                    self.files.reset(self.preview["files"])
                    self._message = self.preview["name"]
                except Exception as error:
                    self._message = str(error)
            self.stateChanged.emit()
            return
        if kind == "created":
            self.creating = False
            try:
                if value.get("error"):
                    raise ValueError(value["error"])
                self.queue.enqueue(value["task"], start=bool(value["start"] and not self.blocked()))
                self.preview = None
                self._message = "BT 任务已加入队列"
            except Exception as error:
                self._message = str(error)
            self.stateChanged.emit()
            return
        attempt = token
        if self.attempts.get(attempt.task) is not attempt:
            return
        task = self.queue.get_task(attempt.task)
        if task is None:
            return
        bt = deepcopy(task["raw_options"]["bt"])
        if kind == "progress":
            if attempt.stop.is_set():
                return
            bt.update(phase=value["phase"], upload_rate=value["upload_rate"],
                      uploaded=value["uploaded"], connected_peers=value["peers"], connected_seeds=value["connected_seeds"],
                      full_seed=value["full_seed"], file_progress=value["file_progress"],
                      resume_state=value["resume_state"], tracker_error=value["tracker_error"])
            self.queue.update_bt(attempt.task, bt, phase=value["phase"])
            self.queue.update_progress(attempt.task, downloaded_bytes=value["downloaded"],
                total_bytes=value["total"], speed=value["download_rate"],
                progress=100 * value["downloaded"] / value["total"] if value["total"] else 0)
        elif kind == "stopped":
            del self.attempts[attempt.task]
            bt.update(phase="paused", share=False, upload_rate=0)
            if value["stop"] and value["stop"].get("resume_saved"):
                bt["resume_generation"] = bt.get("resume_generation", 0) + 1
            if value["finished"]:
                bt.update(selected_complete=True, phase="selected_complete")
            self.queue.update_bt(attempt.task, bt)
            if self.queue.finish_file_removal(attempt.task):
                return
            if value["error"]:
                self.queue.fail(attempt.task, code="bt_recovery_required", message=value["error"])
            elif value["finished"] and task["status"] not in {"paused", "cancelled"}:
                self.queue.complete(attempt.task, final_filepath=bt["root"])
            else:
                self.queue.process_stopped(attempt.task)

    @Slot(str)
    def share(self, task_id):
        if not self.blocked():
            try:
                self.queue.share_bt(task_id)
            except Exception as error:
                self.toastRequested.emit(str(error))

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.preview_cancel.set()
        for attempt in self.attempts.values():
            attempt.stop.set()
        deadline = time.monotonic() + 15
        for thread in [self.preview_thread, *(a.thread for a in self.attempts.values())]:
            if thread is not None:
                thread.join(timeout=max(0, deadline - time.monotonic()))
        self.owner.close()
