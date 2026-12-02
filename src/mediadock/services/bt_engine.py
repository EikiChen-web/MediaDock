"""Queue-owned BT adapter and preview controller. Native calls stay in a child."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
import json
import logging
import tempfile
from threading import Event, Thread, RLock
import time
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Signal, Slot, Qt, QTimer
from PySide6.QtWidgets import QFileDialog

from mediadock.core.bt_seeding import DEFAULT_SEEDING_POLICY, task_seeding_policy, validate_seeding_policy
from mediadock.core.bt_transfer import (
    LAYOUT_LEGACY,
    LAYOUT_NATURAL,
    assert_unique,
    bt_display_path,
    discard_empty_reservation,
    make_bt_task,
    no_reparse,
    preview_bt_target,
    priorities,
)
from mediadock.core.bt_errors import BtInputError, BtRemoteError
from mediadock.core.bt_network import default_profile, new_profile, task_profile, validate_profile, HOST_VERSION
from mediadock.core.bt_component import verify_component
from mediadock.core.bt_trackers import configuration, edit as edit_trackers, status_rows
from mediadock.services.bt_process import BtProcess, BtStopUncertain
from mediadock.services.task_queue import TERMINAL_STATUSES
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
    "metadata_unavailable": "已连接节点，但对方未提供元数据；private 资源请使用原始 .torrent，不能从 info-hash 判断 private 属性",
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
    tracker_config: dict | None = None
    announce_revision: int | None = None
    retry_stop: Event = field(default_factory=Event)
    file_operation: dict | None = None
    base_uploaded: int = 0
    attempt_uploaded_payload: int = 0


class BtEngine(QObject):
    stateChanged = Signal()
    eventReady = Signal(object, str, object)
    toastRequested = Signal(str)
    metadataFinished = Signal(object, str)
    taskCreated = Signal(str, str)
    directoryAccepted = Signal(str)
    fileManagementChanged = Signal()
    fileManagementRequested = Signal()

    def __init__(self, command, root, parent=None, *, source_root=None, profile=None, save_profile=None, component_directory=None,
                 read_import_directory=None, save_import_directory=None, read_seeding_policy=None):
        super().__init__(parent)
        self._command, self._root, self._source_root = list(command), root, source_root
        self._read_import_directory = read_import_directory or (lambda: '')
        self._save_import_directory = save_import_directory or (lambda value: None)
        self._read_seeding_policy = read_seeding_policy or (lambda: deepcopy(DEFAULT_SEEDING_POLICY))
        self._monotonic = time.monotonic
        self._component_directory = component_directory
        self._component_status = {"state": "checking" if component_directory else "development",
            "source": "bundled" if component_directory else "development",
            "host_version": HOST_VERSION, "libtorrent": "2.1.1.0", "online_update": False}
        self._component_thread = None
        self._profile = validate_profile(profile) if profile is not None else default_profile()
        self._save_profile = save_profile or (lambda value: None)
        self._switching = False
        self._switch_thread = None
        self._next_profile = None
        self._network_status = {}
        self._rate_lock = RLock()
        self._rate_revision = 0
        self._rate_limits = {"download": 0, "upload": 0}
        self._rate_status = {"state": "pending", "scope": "session_including_local_peers"}
        self._rate_threads = []
        self.owner = BtProcess(command, root, source_root=source_root, component_directory=component_directory)
        self._owners = [self.owner]
        self.queue = None
        self.attempts = {}
        self.closed = Event()
        self.preview_cancel = Event()
        self.preview_retry_stop = Event()
        self.preview_thread = None
        self.preview_generation = 0
        self.preview_active = False
        self.creating = False
        self._reserved = None
        self._submission = {"operation_id": "", "phase": "idle", "result": "", "task_id": ""}
        self.submission_trace = []
        self.preview = None
        self.network = self._profile["mode"]
        self._message = "请选择本地 torrent 或粘贴磁力链接"
        self._preview_diagnostics = {"error_code": ""}
        self.files = BtFileModel(self)
        self.files.selectionChanged.connect(self.stateChanged.emit)
        self.managed_files = BtFileModel(self)
        self.managed_files.selectionChanged.connect(self.fileManagementChanged.emit)
        self._files_task = ''
        self._files_revision = 0
        self._files_message = ''
        self._file_pending, self._file_receipts = {}, {}
        self.blocked = lambda: False
        self.prepare_metadata = lambda metadata: metadata
        self.eventReady.connect(self._apply, Qt.ConnectionType.QueuedConnection)
        self._switch_timer = QTimer(self)
        self._switch_timer.setInterval(50)
        self._switch_timer.timeout.connect(self._await_switch)
        closed, owners = self.closed, self._owners
        def destroyed(*_):
            closed.set()
            def close_owners():
                for owner in owners:
                    owner.close()
            Thread(target=close_owners, daemon=True, name="bt-destroyed-owner").start()
        self.destroyed.connect(destroyed)
        if component_directory:
            def verify():
                state = "available"
                try:
                    verify_component(component_directory)
                except Exception:
                    state = "unavailable"
                self.emit_event(None, "component", state)
            self._component_thread = Thread(target=verify, daemon=True, name="bt-component-verify")
            self._component_thread.start()

    @Property("QVariantMap", notify=stateChanged)
    def componentStatus(self):
        return dict(self._component_status)

    @Property("QVariantMap", notify=stateChanged)
    def rateStatus(self):
        return {**self._rate_status, **self._rate_limits}

    def set_global_limits(self, download, upload):
        from mediadock.models.settings import rate_limit
        checked = {"download": rate_limit(download), "upload": rate_limit(upload)}
        if checked == self._rate_limits and self._rate_revision and self._rate_status.get("state") != "failed":
            return
        self._rate_limits = checked
        self._rate_revision += 1
        self._rate_status = {"state": "pending", "scope": "session_including_local_peers"}
        self.stateChanged.emit()
        owner = self.owner
        if owner.process is not None and not self.closed.is_set():
            def apply_live():
                try:
                    self._sync_limits(owner)
                except Exception:
                    pass  # Failure is reported through the revision-bound ACK.
            thread = Thread(target=apply_live, daemon=True, name="bt-session-limits")
            self._rate_threads = [t for t in self._rate_threads if t.is_alive()]
            self._rate_threads.append(thread)
            thread.start()

    def _sync_limits(self, owner):
        with self._rate_lock:
            if not self._rate_revision or owner is not self.owner or self.closed.is_set():
                return
            revision, limits = self._rate_revision, dict(self._rate_limits)
            try:
                ack = owner.request("limits", data={"revision": revision, **limits})
                if ack.get("revision") != revision or any(ack.get(k) != limits[k] for k in limits):
                    raise BtRemoteError("BT 会话速度限制未确认")
                self.eventReady.emit((owner, revision), "limits", {"state": "applied" if ack.get("applied") else "pending", **ack})
            except Exception:
                self.eventReady.emit((owner, revision), "limits", {"state": "failed", "scope": "session_including_local_peers"})
                raise

    @Property("QVariantMap", notify=stateChanged)
    def networkProfile(self):
        return deepcopy(self._profile)

    @Property("QVariantMap", notify=stateChanged)
    def networkStatus(self):
        return dict(self._network_status)

    @Property(bool, notify=stateChanged)
    def switching(self):
        return self._switching

    @Slot(str, str, int, int, bool, bool, bool, bool, result=bool)
    def applyNetwork(self, mode, host, port, listen, dht, pex, udp, consent):
        if self.closed.is_set() or self.blocked() or self.creating or self._switching:
            return False
        try:
            profile = new_profile(mode, consent=consent, proxy_host=host, proxy_port=port,
                                  listen_port=listen, dht=dht, pex=pex, udp_tracker=udp)
        except ValueError as error:
            self._message = str(error)
            self.stateChanged.emit()
            return False
        self._next_profile = profile
        self._switching = True
        self.cancelPreview()
        # Only BT is paused. The queue remains the sole owner of download slots.
        try:
            for task in self.queue.tasks if self.queue else []:
                if "bt" in (task.get("raw_options") or {}) and task["status"] not in TERMINAL_STATUSES:
                    self.queue.pause(task["id"], schedule=False)
        except Exception:
            self._next_profile = None
            self._switching = False
            self._message = "BT 暂停未完成；已暂停的任务保持暂停，旧网络未切换"
            self.stateChanged.emit()
            return False
        self._message = "正在保存 BT 并退出旧网络宿主；HTTP / 视频可继续"
        self._switch_timer.start()
        self.stateChanged.emit()
        return True

    def _await_switch(self):
        if self.closed.is_set() or self.attempts or self.preview_active or self.creating:
            return
        self._switch_timer.stop()
        owner = self.owner
        profile = deepcopy(self._next_profile)
        def work():
            failure = ""
            try:
                owner.close()
                if owner.process and owner.process.poll() is None:
                    raise RuntimeError()
            except Exception:
                failure = "旧 BT 宿主未确认退出；未切换网络"
            self.emit_event(profile["generation"], "profile", {"profile": profile, "error": failure})
        self._switch_thread = Thread(target=work, daemon=True, name="bt-profile-switch")
        self._switch_thread.start()

    @Slot(str, result=bool)
    def adoptCurrentProfile(self, task_id):
        if self.closed.is_set() or self.blocked() or self._switching or task_id in self.attempts:
            return False
        task = self.queue.get_task(task_id)
        if not task or "bt" not in (task.get("raw_options") or {}):
            return False
        bt = deepcopy(task["raw_options"]["bt"])
        bt.setdefault("creation_profile", deepcopy(bt.get("profile", {})))
        bt.update(profile=deepcopy(self._profile), network=self._profile["mode"], peers=[], share=False)
        self.queue.update_bt(task_id, bt)
        self._message = "已确认任务的新 profile；历史尝试记录保留，恢复时重新校验"
        self.stateChanged.emit()
        return True

    @Property(QObject, constant=True)
    def fileModel(self):
        return self.files

    @Property(QObject, constant=True)
    def managedFileModel(self):
        return self.managed_files

    @Property('QVariantMap', notify=fileManagementChanged)
    def fileManagementState(self):
        from mediadock.core.display_text import detail_code
        task = self.queue.get_task(self._files_task) if self.queue and self._files_task else None
        if not task:
            return {'task_id': '', 'busy': False, 'message': self._files_message}
        bt = task['raw_options']['bt']
        op = bt.get('file_operation', {})
        return {'task_id': task['id'], 'title': task['title'], 'revision': self._files_revision,
                'can_retry_save': task['id'] in self._file_receipts,
                'busy': bool(op), 'phase': op.get('phase', task['status']), 'message': self._files_message,
                'phase_text': detail_code('file_phase', op.get('phase', task['status'])),
                'profile_text': detail_code('network', bt['network']), 'private': bt.get('private', False),
                'selected': sum(bool(p) for p in self.managed_files.choices),
                'total_files': sum(not f.get('pad') for f in bt['files']),
                'profile': bt['network'], 'root': bt_display_path(bt)}

    @Slot(str, result=bool)
    def openFiles(self, task_id):
        task = self.queue.get_task(task_id)
        if not task or 'bt' not in task['raw_options']:
            return False
        bt = task['raw_options']['bt']
        self._files_task, self._files_revision = str(task_id), int(bt.get('file_revision', 0))
        self._files_message = '修改后先停止并校验，保存 native 确认；完成后请手动恢复。取消选择不会删除文件。'
        self.managed_files.reset(bt['files'], bt['priorities'])
        self.refresh_files(task)
        self.fileManagementRequested.emit()
        return True

    @Slot()
    def closeFiles(self):
        self._files_task = ''

    def _file_message(self, task_id, message):
        if task_id == self._files_task:
            self._files_message = message
            self.fileManagementChanged.emit()

    def refresh_files(self, task):
        if task['id'] != self._files_task:
            return
        bt = task['raw_options'].get('bt', {})
        self.managed_files.update_progress(bt.get('file_progress', []), bt.get('file_transferred', []), bt.get('file_verified', False))

    @Slot(str, int, str, result=bool)
    def applyFiles(self, task_id, revision, kind):
        if task_id != self._files_task or kind not in {'priorities', 'recheck'}:
            return False
        try:
            if self.closed.is_set() or self.blocked() or self._switching:
                raise BtInputError('退出或更新期间不能提交文件操作')
            if task_id in self._file_receipts:
                self._finish_files(task_id)
                return True
            task = self.queue.get_task(task_id)
            bt = task['raw_options']['bt']
            if int(bt.get('file_revision', 0)) != revision:
                raise BtInputError('文件配置已改变；请重新打开文件管理')
            if task_id in self._file_pending:
                raise BtInputError('文件操作正在处理，请等待或取消')
            if task_profile(bt) != self._profile:
                raise BtInputError('任务 profile 不匹配；请在任务设置中明确确认')
            selected = priorities(bt['files'], list(self.managed_files.choices) if kind == 'priorities' else list(bt['priorities']))
            operation = {'id': uuid4().hex, 'revision': revision + 1, 'kind': kind,
                         'priorities': selected, 'phase': 'pausing'}
            self.queue.prepare_bt_files(task_id, operation)
            self._file_pending[task_id] = deepcopy(operation)
            self._files_message = '正在确认原写入者停止；随后校验并确认文件优先级。'
            if task_id in self.attempts:
                self.queue.pause(task_id, schedule=False)
            else:
                self._start_files(task_id)
            self.fileManagementChanged.emit()
            return True
        except Exception as error:
            self._files_message = str(error)
            self.fileManagementChanged.emit()
            return False

    @Slot(str, result=bool)
    def cancelFiles(self, task_id):
        if task_id != self._files_task:
            return False
        operation = self._file_pending.get(task_id)
        if operation:
            operation['cancelled'] = True
            if task_id in self.attempts:
                self.stop_task(task_id)
                self._files_message = '正在取消并确认停止；保留文件及任务名额。'
                self.fileManagementChanged.emit()
                return True
        task = self.queue.get_task(task_id)
        if task and task['raw_options']['bt'].get('file_operation') and not self.is_running(task_id):
            try:
                op = task['raw_options']['bt']['file_operation']
                self.queue.finish_bt_files(task_id, op['id'], message='文件操作已取消；原优先级和文件保留')
                self._file_pending.pop(task_id, None)
                self._file_receipts.pop(task_id, None)
                self._files_message = '文件操作已取消；原优先级和文件保留'
                self.fileManagementChanged.emit()
                self._schedule_file_queue()
                return True
            except Exception:
                self._files_message = '取消结果未能保存；请重试，名额和文件保持保留'
                self.fileManagementChanged.emit()
        return False

    def _start_files(self, task_id):
        operation = self._file_pending[task_id]
        if operation.get('cancelled') or self.queue.get_task(task_id)['status'] == 'cancelled':
            self.queue.finish_bt_files(task_id, operation['id'], message='文件操作已取消')
            self._file_pending.pop(task_id, None)
            self._file_message(task_id, '文件操作已取消；原优先级和文件保留')
            self._schedule_file_queue()
            return
        try:
            task = self.queue.admit_bt_files(task_id, operation['id'])
            bt = deepcopy(task['raw_options']['bt'])
            bt['attempt'] = int(bt.get('attempt', 0)) + 1
            self.queue.update_bt(task_id, bt)
            bt.update(priorities=list(operation['priorities']), share=False)
            attempt = BtAttempt(task_id, bt['attempt'], bt, file_operation=deepcopy(operation))
            self.attempts[task_id] = attempt
            attempt.thread = Thread(target=self._run, args=(attempt,), daemon=True, name='bt-files')
            try:
                attempt.thread.start()
            except Exception:
                if attempt.thread.ident is None:
                    self.attempts.pop(task_id, None)
                else:
                    attempt.stop.set()
                raise
            self._file_message(task_id, '正在校验本任务文件；此操作不进行内容传输。')
        except Exception as error:
            if task_id in self.attempts:
                self._file_message(task_id, '文件操作启动异常；正在确认停止，名额保留。')
                return
            # No native writer was started. Leave old priorities authoritative.
            self._file_receipts[task_id] = {'accepted': None, 'message': str(error)}
            self._finish_files(task_id)
        self.fileManagementChanged.emit()

    def _finish_files(self, task_id):
        receipt = self._file_receipts[task_id]
        operation = self._file_pending[task_id]
        try:
            finished = self.queue.finish_bt_files(task_id, operation['id'], accepted=receipt['accepted'], message=receipt['message'])
            if task_id == self._files_task:
                self._files_revision = int(finished['raw_options']['bt'].get('file_revision', 0))
                self._files_message = receipt['message'] or '校验与文件优先级已由 native 确认并保存；请手动恢复传输。'
            self._file_receipts.pop(task_id, None)
            self._file_pending.pop(task_id, None)
            task = self.queue.get_task(task_id)
            if task_id == self._files_task and receipt['accepted'] is not None:
                self.managed_files.apply_priorities(task['raw_options']['bt']['priorities'], self.managed_files.generation)
            self.refresh_files(task)
        except Exception:
            self._file_message(task_id, 'native 已停止，但确认结果未能保存；请重试保存，名额保留，不启动新写入者。')
        else:
            self._schedule_file_queue()
        self.fileManagementChanged.emit()

    def _schedule_file_queue(self):
        # The maintenance commit has already succeeded. A different task's
        # admission failure must not resurrect its saved receipt.
        try:
            self.queue.pump()
        except Exception:
            self.toastRequested.emit('文件操作结果已保存；后续队列调度失败，请稍后重试。')

    @Property(str, notify=stateChanged)
    def message(self):
        return self._message

    @Property(bool, notify=stateChanged)
    def busy(self):
        return self.preview_active or self.creating or self._switching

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
        total = sum(not f.get("pad") for f in self.files.files)
        kind = f"多文件种子：{total} 个文件" if total > 1 else "单文件种子" if total == 1 else "未加载文件"
        return f"{kind} · 已选 {count} 个文件 · {size:,} 字节"

    def set_queue(self, queue):
        self.queue = queue

    @property
    def has_active_processes(self):
        return bool(self.attempts) or self.preview_active or self.creating or self._switching

    def is_running(self, task_id):
        return str(task_id) in self.attempts

    def admission_reason(self, task):
        if self.closed.is_set() or self.blocked():
            return "等待更新结束"
        if self._switching:
            return "需要确认网络配置"
        try:
            if task_profile(task["raw_options"]["bt"]) != self._profile:
                return "需要确认网络配置"
        except ValueError:
            return "需要确认网络配置"
        return ""

    def tracker_snapshot(self, task_id):
        task = self.queue.get_task(task_id)
        if not task or "bt" not in task["raw_options"]:
            return {}
        bt = task["raw_options"]["bt"]
        return self.project_trackers(task_id, bt, task_id in self.attempts,
            bool(self.attempts.get(task_id) and self.attempts[task_id].stop.is_set()),
            self.blocked(), self._switching, self.closed.is_set())

    @staticmethod
    def project_trackers(task_id, bt, active, stopping, blocked, switching, closed):
        """Pure projection, also usable by a worker without reading Qt objects."""
        config = configuration(bt)
        maintenance = bool(bt.get('file_operation'))
        matched = active and not maintenance and config["applied_revision"] == config["revision"]
        # ACK may arrive before the next status frame. Build row identity and
        # labels from the effective revision, never from an older cached frame.
        states = status_rows(config, [], bt["profile"])
        if matched and bt.get("tracker_status_revision") == config["revision"]:
            cached = {row["id"]: row for row in bt.get("tracker_status", [])}
            for row in states:
                previous = cached.get(row["id"], {})
                row.update({key: previous[key] for key in ("state", "error_code", "error_category", "next_allowed") if key in previous})
        return {"task_id": task_id, "rows": states, "revision": config["revision"],
                "applied_revision": config["applied_revision"], "private": bool(bt.get("private")),
                "editable": not bool(bt.get("private")) and (bt.get("private") is False or bool(bt.get("public_tracker_consent")))
                    and not blocked and not switching and not closed,
                "can_announce": bool(matched and not stopping and not blocked and not switching),
                "application": "文件维护期间不通告；已保存的 Tracker 在显式恢复传输时应用" if maintenance else "运行配置已确认生效" if matched else "已保存；等待运行配置确认" if active else "已保存；开始或恢复时应用"}

    @Slot(str, str, str, str, result=bool)
    def editTracker(self, task_id, action, identity, text):
        if self.closed.is_set() or self._switching or self.blocked():
            return False
        try:
            task = self.queue.get_task(task_id)
            if not task or "bt" not in task["raw_options"]:
                return False
            bt = deepcopy(task["raw_options"]["bt"])
            if "trackers" not in bt:
                raise ValueError("旧任务需要先恢复一次以读取原始 Tracker")
            bt["trackers"] = edit_trackers(bt, action, identity=identity, url=text, text=text)
            self.queue.update_bt(task_id, bt)
            attempt = self.attempts.get(task_id)
            if attempt and not attempt.file_operation and not attempt.stop.is_set():
                attempt.tracker_config = deepcopy(bt["trackers"])
            self._message = "Tracker 配置已保存"
            self.stateChanged.emit()
            return True
        except Exception as error:
            self._message = str(error)
            self.stateChanged.emit()
            return False

    def trackerUrl(self, task_id, revision, identity):
        snapshot = self.tracker_snapshot(task_id)
        if not snapshot.get("editable") or snapshot.get("revision") != revision:
            return ""
        bt = self.queue.get_task(task_id)["raw_options"]["bt"]
        return next((row["url"] for row in configuration(bt)["effective"] if row["id"] == identity), "")

    def saveTaskOptions(self, task_id, changes):
        if self.closed.is_set() or self.blocked() or self.busy or self.is_running(task_id):
            self._message = "请先暂停任务并等待保存完成，再修改任务设置"
            self.stateChanged.emit()
            return False
        try:
            task = self.queue.get_task(task_id)
            if not task or "bt" not in task["raw_options"]:
                return False
            bt = deepcopy(task["raw_options"]["bt"])
            selected = changes.get("priorities", bt["priorities"])
            if selected != bt["priorities"] and bt.get("attempt", 0) != 0:
                raise ValueError("已经开始的任务文件选择只读")
            selected = priorities(bt["files"], selected)
            down = changes.get("download_limit", bt.get("download_limit", 0))
            up = changes.get("upload_limit", bt.get("upload_limit", 0))
            if any(type(n) is not int or not 0 <= n <= 1024**3 for n in (down, up)):
                raise ValueError("限速范围为 0–1048576 KiB/s")
            bt.update(priorities=selected, download_limit=down, upload_limit=up)
            if "seeding_policy" in changes:
                bt["seeding_policy"] = validate_seeding_policy(dict(changes["seeding_policy"]))
            from mediadock.core.rate_policy import adopt_global_rates
            bt = adopt_global_rates(bt, "bt")
            self.queue.update_bt(task_id, bt)
            self.queue.update_progress(task_id, total_bytes=sum(f["size"] for f, p in zip(bt["files"], selected) if p))
            self._message = "任务设置已保存；开始或恢复时生效"
            self.stateChanged.emit()
            return True
        except (TypeError, ValueError, KeyError, OSError) as error:
            self._message = str(error)
            self.stateChanged.emit()
            return False

    @Slot(str, result=bool)
    def announceTrackers(self, task_id):
        snapshot = self.tracker_snapshot(task_id)
        if not snapshot.get("can_announce"):
            return False
        self.attempts[task_id].announce_revision = snapshot["revision"]
        self._message = "已请求重新通告；遵守最短间隔，尚不代表收到响应"
        self.stateChanged.emit()
        return True

    def emit_event(self, token, kind, value):
        if not self.closed.is_set():
            self.eventReady.emit(token, kind, value)

    @Slot(result=str)
    def chooseTorrent(self):
        root = Path(self._root).absolute()
        default = root / 'bt-import'
        saved = self._read_import_directory()
        preferred = root / saved if (isinstance(saved, str) and not Path(saved).is_absolute()
            and ':' not in saved and '..' not in Path(saved).parts
            and Path(saved).parts and Path(saved).parts[0] == 'bt-import') else default
        start = None
        for path in dict.fromkeys([preferred, default, root]):
            try:
                no_reparse(path)
                if path == default:
                    path.mkdir(parents=True, exist_ok=True)
                if not path.is_dir():
                    continue
                with tempfile.TemporaryFile(dir=path):
                    pass
                start = path
                break
            except (OSError, ValueError):
                continue
        if start is None:
            self._message = '无法使用本次数据目录，请检查目录写入权限后重试'
            self.stateChanged.emit()
            return ''
        filename, _ = QFileDialog.getOpenFileName(None, "打开 Torrent", str(start), "Torrent (*.torrent)")
        if filename:
            try:
                parent = no_reparse(Path(filename).absolute().parent)
                relative = parent.relative_to(root)
                if relative.parts and relative.parts[0] == 'bt-import' and parent.is_dir():
                    self._save_import_directory(relative.as_posix())
            except (OSError, ValueError):
                # A selection remains usable if its directory preference could
                # not be saved or the user deliberately browsed outside QA.
                pass
        return filename

    @Slot(str, str)
    def readSource(self, source, mode):
        self._read_source(source, mode, {})

    @Slot(str, str, str, bool, bool, result=bool)
    def readMagnet(self, source, mode, supplement, public_consent, disclosure_consent):
        if not source.startswith("magnet:?"):
            return False
        if supplement and not (public_consent and disclosure_consent):
            self._message = "未知 Magnet 需要公开声明及 Tracker 披露确认"
            self.stateChanged.emit()
            return False
        if supplement:
            try:
                edit_trackers({"private": None, "public_tracker_consent": True, "profile": self._profile},
                              "add", text=supplement)
            except ValueError as error:
                self._message = str(error)
                self.stateChanged.emit()
                return False
        return self._read_source(source, mode, {"supplement": supplement,
                                 "public_consent": public_consent, "disclosure_consent": disclosure_consent})

    def _read_source(self, source, mode, extra):
        if self.closed.is_set() or self.blocked() or self.busy:
            self._message = "BT 正在读取/停止，或组件正在更新"
            self.stateChanged.emit()
            return False
        if mode != self._profile["mode"]:
            self._message = "请先明确应用 BT 网络设置，再读取文件清单"
            self.stateChanged.emit()
            return False
        self.preview_generation += 1
        generation = self.preview_generation
        self.preview_cancel = Event()
        self.preview_retry_stop = Event()
        cancel = self.preview_cancel
        retry_stop = self.preview_retry_stop
        self.preview = None
        self.files.reset([])
        self.preview_active = True
        self.network = mode
        self._preview_diagnostics = {"error_code": "", "generation": generation}
        self._message = "正在获取磁力元数据" if source.startswith("magnet:") else "正在读取文件清单"
        self.stateChanged.emit()
        task = str(uuid4())
        profile = deepcopy(self._profile)
        def work():
            result = None
            failure = ""
            added = False
            error_code = ""
            snapshot = {}
            began = time.monotonic()
            try:
                self.owner.request("hello")
                self._sync_limits(self.owner)
                data = {"network": mode, "profile": profile, "magnet": source if source.startswith("magnet:") else "",
                        "path": "" if source.startswith("magnet:") else source}
                data.update(extra)
                self.owner.add_converged("preview", task, generation, data)
                added = True
                self._sync_limits(self.owner)
                deadline = time.monotonic() + 60
                while not cancel.wait(.15) and not self.closed.is_set():
                    snapshot = self.owner.request("status", task, generation)
                    if snapshot["payload"] != 0:
                        raise RuntimeError("BT 元数据模式异常，已停止")
                    if snapshot.get("error"):
                        raise BtRemoteError(snapshot["error"], snapshot.get("error_code"))
                    if snapshot["metadata"]:
                        result = snapshot["metadata"]
                        break
                    if time.monotonic() >= deadline:
                        error_code = metadata_timeout_code(snapshot)
                        raise RuntimeError(METADATA_MESSAGES[error_code])
            except Exception as error:
                failure = str(error)
                error_code = error_code or getattr(error, "code", "native_host_failure")
            finally:
                if added:
                    while not self.closed.is_set():
                        retry_stop.clear()
                        try:
                            self.owner.stop_converged(task, generation)
                            break
                        except BtStopUncertain:
                            self.emit_event(generation, "preview_stop_uncertain", {})
                            while not self.closed.is_set() and not retry_stop.wait(.25):
                                pass
                        except Exception:
                            failure = "BT 元数据停止确认失败；请关闭应用后恢复"
                            error_code = "native_host_failure"
                            break
                diagnostics = {"error_code": "cancelled" if cancel.is_set() else error_code,
                    "elapsed_ms": round((time.monotonic() - began) * 1000), "generation": generation,
                    "tracker_error_code": snapshot.get("tracker_error", 0)}
                diagnostics.update({key: value for key, value in snapshot.get("discovery", {}).items()
                    if key in {"created_ms", "connect_peer_ms", "peer_connected_ms", "metadata_received_ms",
                               "peer_error_code", "explicit_peer_count", "tracker_count"}})
                self.emit_event(generation, "preview", {"value": result, "error": failure,
                    "cancelled": cancel.is_set(), "diagnostics": diagnostics,
                    "network_status": snapshot.get("network_status", {})})
        self.preview_thread = Thread(target=work, daemon=True, name="bt-metadata")
        self.preview_thread.start()
        return True

    @Slot()
    def cancelPreview(self):
        self.preview_cancel.set()
        self.preview_retry_stop.set()
        self.preview = None
        self.files.reset([])
        self._preview_diagnostics = {"error_code": "cancelled", "generation": self.preview_generation}
        self._message = "正在取消元数据读取" if self.preview_active else "已关闭预览"
        self.stateChanged.emit()

    @Property("QVariantMap", notify=stateChanged)
    def submission(self):
        return dict(self._submission)

    def _submission_step(self, stage, result="", error_type="", task_id=""):
        self._submission.update(phase=stage, result=result, error_type=error_type)
        if task_id:
            self._submission["task_id"] = str(task_id)
        receipt = dict(self._submission)
        self.submission_trace.append(receipt)
        self.submission_trace = self.submission_trace[-64:]
        logging.getLogger(__name__).info("BT submission %s", json.dumps(receipt, ensure_ascii=False))

    def _submission_failure(self, error):
        message = str(error) if isinstance(error, (BtInputError, BtRemoteError)) else (
            "BT 任务未创建：保存或注册失败（" + type(error).__name__ + "）；请纠正后重试")
        self._message = message
        self._submission_step("rejected", "FAIL", type(error).__name__)
        self.toastRequested.emit(message)

    def _discard_reservation(self, task):
        if not task or (self.queue and self.queue.get_task(task["id"])):
            return
        try:
            discard_empty_reservation(task)
        except Exception as error:
            self._submission_step("reservation_cleanup", "FAIL", type(error).__name__)
        if self._reserved is task:
            self._reserved = None

    def task_visible(self, task_id):
        if self._submission.get("task_id") == str(task_id) and not self._submission.get("workspace_visible"):
            self._submission["workspace_visible"] = True
            if self._submission["phase"] in {"database_queue", "start_requested"}:
                self._submission_step("workspace_visible", "PASS", task_id=task_id)
            self.stateChanged.emit()
        self._notify_created()

    def _notify_created(self):
        if (self._submission.get("creation_accepted") and self._submission.get("workspace_visible")
                and not self._submission.get("window_ack")):
            self._submission["window_ack"] = True
            self.taskCreated.emit(self._submission["task_id"], self._submission["operation_id"])

    @Slot(str, bool, result="QVariantMap")
    def previewTarget(self, directory, exclusive=False):
        if not self.preview or not self.preview.get("files"):
            return {}
        try:
            return preview_bt_target(directory, self.preview["files"], exclusive=bool(exclusive))
        except (BtInputError, ValueError):
            return {
                "layout_mode": LAYOUT_LEGACY if exclusive else LAYOUT_NATURAL,
                "resource_kind": "",
                "fallback": False,
                "display_path": "",
                "note": "",
            }

    @Slot(str, bool, int, int, result=bool)
    @Slot(str, bool, int, int, bool, result=bool)
    def enqueue(self, directory, start, down_limit, up_limit, exclusive=False):
        if self.creating:
            self._message = "正在创建 BT 任务，请等待本次提交完成"
            self._submission_step("duplicate_click", "BUSY")
            self.stateChanged.emit()
            return False
        self._submission = {"operation_id": uuid4().hex, "phase": "clicked", "result": "",
                            "generation": self.preview_generation, "task_id": "",
                            "selected_files": sum(bool(v) for v in self.files.choices),
                            "action": "start" if start else "enqueue"}
        self._submission_step("qml_slot")
        try:
            if self.closed.is_set() or self.blocked():
                raise BtInputError("应用正在退出或组件正在更新，暂不能创建 BT 任务")
            if not self.ready:
                raise BtInputError("文件清单未就绪或预览已失效，请重新读取后提交")
            assert_unique(self.preview["hashes"], self.queue.tasks)
            self._submission_step("preview_identity", "PASS")
            selected = priorities(self.preview["files"], list(self.files.choices))
            self._submission_step("file_selection", "PASS")
            metadata = deepcopy(self.prepare_metadata(self.preview))
            if validate_profile(metadata.get("profile", default_profile())) != self._profile:
                raise BtInputError("BT 网络模式尚未确认，请应用网络设置并重新读取文件清单")
            metadata["layout_mode"] = LAYOUT_LEGACY if exclusive else LAYOUT_NATURAL
            policy_raw = self._read_seeding_policy()
            metadata["seeding_policy"] = validate_seeding_policy(dict(policy_raw))
            metadata["existing_tasks"] = list(self.queue.tasks)
            self._submission_step("confirmed_metadata", "PASS")
        except Exception as error:
            self._submission_failure(error)
            self.stateChanged.emit()
            return False
        self.creating = True
        mode = self.network
        generation = self.preview_generation
        operation_id = self._submission["operation_id"]
        self._message = "正在创建 BT 任务并保存到队列"
        def work():
            try:
                task = make_bt_task(metadata, directory, selected, mode, down_limit, up_limit)
                from mediadock.core.rate_policy import adopt_global_rates
                task["raw_options"]["bt"] = adopt_global_rates(task["raw_options"]["bt"], "bt")
                self._reserved = task
                if self.closed.is_set():
                    self._discard_reservation(task)
                    return
                self.emit_event(generation, "created", {"task": task, "start": start, "operation_id": operation_id,
                                                        "selected_parent": directory})
            except Exception as error:
                message = str(error) if isinstance(error, BtInputError) else "BT 保存目录不可用；请检查目录和写入权限后重试"
                self.emit_event(generation, "created", {"error": message, "error_type": type(error).__name__,
                    "operation_id": operation_id})
        self.preview_thread = Thread(target=work, daemon=True, name="bt-reserve")
        self.preview_thread.start()
        self.stateChanged.emit()
        return True

    def start_task(self, task):
        if self.closed.is_set() or self.blocked() or self._switching or task["id"] in self.attempts:
            raise ValueError("BT 暂不能启动")
        from mediadock.core.rate_policy import adopt_global_rates
        bt = adopt_global_rates(task["raw_options"]["bt"], "bt")
        if task_profile(bt) != self._profile:
            raise ValueError("BT 任务 profile 与当前网络不一致；请在任务设置 → BT 中明确确认后重试")
        assert_unique(bt["hashes"], self.queue.tasks, task["id"])
        bt["attempt"] = int(bt.get("attempt", 0)) + 1
        if "trackers" in bt:
            bt["trackers"]["applied_revision"] = None
        bt["phase"] = "checking"
        base_uploaded = max(0, int(bt.get("uploaded") or 0)) if type(bt.get("uploaded")) is int else 0
        bt.update(restoring=True, upload_rate=0, connected_peers=0, connected_seeds=0, file_verified=False,
                  uploaded=base_uploaded, seeding_elapsed=0, seeding_remaining=None,
                  stopping_seeding=False, stop_seeding_reason="")
        bt.setdefault("network_history", []).append({"attempt": bt["attempt"],
            "profile": deepcopy(self._profile), "requested_at": time.time(), "bound": False})
        self.queue.update_bt(task["id"], bt, phase="checking")
        attempt = BtAttempt(task["id"], bt["attempt"], bt, base_uploaded=base_uploaded)
        self.attempts[task["id"]] = attempt
        attempt.thread = Thread(target=self._run, args=(attempt,), daemon=True, name="bt-task")
        attempt.thread.start()
        return True

    def prepare_stop(self, task_id, mode):
        if mode == 'cancel' and task_id in self._file_pending:
            self._file_pending[task_id]['cancelled'] = True
            receipt = self._file_receipts.get(task_id)
            if receipt is not None:
                receipt.update(accepted=None, message='任务已取消；原优先级和文件保留')

    def stop_task(self, task_id):
        attempt = self.attempts.get(str(task_id))
        if attempt:
            attempt.stop.set()
            attempt.retry_stop.set()

    def _run(self, attempt):
        finished = False
        failure = ""
        error_code = ""
        latest = None
        stopped = None
        added = False
        seeding_started_at = None
        seeding_elapsed = 0
        seeding_remaining = None
        seeding_timed_out = False
        verified_complete = False
        yielded_for_download = False
        try:
            self.owner.request("hello")
            self._sync_limits(self.owner)
            self.owner.add_converged("add", attempt.task, attempt.attempt,
                                    {"bt": attempt.bt, "network": attempt.bt["network"], "profile": task_profile(attempt.bt),
                                     "maintenance": attempt.file_operation is not None})
            added = True
            self._sync_limits(self.owner)
            self.emit_event(attempt, "network_bound", {"bound_at": time.time()})
            while not attempt.stop.wait(.25) and not self.closed.is_set():
                config = attempt.tracker_config
                if config is not None and not attempt.file_operation and not self.blocked():
                    try:
                        receipt = self.owner.request("trackers", attempt.task, attempt.attempt, {"config": config})
                        self.emit_event(attempt, "tracker_applied", receipt)
                    except Exception:
                        self.emit_event(attempt, "tracker_error", {"revision": config["revision"]})
                    if attempt.tracker_config is config:
                        attempt.tracker_config = None
                announce = attempt.announce_revision
                if announce is not None and not attempt.file_operation and not self.blocked():
                    try:
                        self.owner.request("announce", attempt.task, attempt.attempt, {"revision": announce})
                    except Exception:
                        self.emit_event(attempt, "tracker_error", {"revision": announce})
                    if attempt.announce_revision == announce:
                        attempt.announce_revision = None
                latest = self.owner.request("status", attempt.task, attempt.attempt)
                if latest["error"]:
                    error_code = str(latest.get("error_code") or "")
                    raise RuntimeError(latest["error"])
                if attempt.file_operation:
                    self.emit_event(attempt, "progress", latest)
                    if latest.get('file_operation_complete'):
                        if latest.get('file_priorities') != attempt.bt['priorities'] or latest.get('payload') or latest.get('payload_upload'):
                            raise BtInputError('文件操作 native 确认或零传输边界校验失败')
                        finished = True
                        break
                    continue
                if attempt.bt.get("manual_share") and latest.get("file_verified") and not latest["complete"]:
                    error_code = "bt_seed_verification_failed"
                    raise RuntimeError("所选文件内容缺失或校验未通过，无法做种；请检查文件或重新下载")
                if latest["complete"]:
                    verified_complete = True
                    policy = task_seeding_policy(attempt.bt)
                    is_manual = bool(attempt.bt.get("manual_share") or attempt.bt.get("share"))
                    if not is_manual and policy["mode"] == "off":
                        self.emit_event(attempt, "progress", latest)
                        finished = True
                        break
                    if (not is_manual and seeding_started_at is None and self.queue is not None
                            and getattr(self.queue, "has_waiting_bt_download", lambda _="": False)(attempt.task)):
                        self.emit_event(attempt, "progress", latest)
                        yielded_for_download = True
                        finished = True
                        break
                    if seeding_started_at is None:
                        seeding_started_at = self._monotonic()
                    seeding_elapsed = max(0, int(self._monotonic() - seeding_started_at))
                    if not is_manual and policy["mode"] == "timed":
                        target_seconds = policy["duration_minutes"] * 60
                        seeding_remaining = max(0, target_seconds - seeding_elapsed)
                        sample = {
                            **latest,
                            "phase": "sharing",
                            "seeding_elapsed": seeding_elapsed,
                            "seeding_remaining": seeding_remaining,
                        }
                        self.emit_event(attempt, "progress", sample)
                        if seeding_elapsed >= target_seconds:
                            seeding_timed_out = True
                            finished = True
                            break
                    else:
                        seeding_remaining = None
                        sample = {
                            **latest,
                            "phase": "sharing",
                            "seeding_elapsed": seeding_elapsed,
                            "seeding_remaining": None,
                        }
                        self.emit_event(attempt, "progress", sample)
                else:
                    if seeding_started_at is not None:
                        error_code = "bt_seed_verification_failed"
                        raise RuntimeError("做种期间文件校验失效或内容缺失，已停止分享")
                    self.emit_event(attempt, "progress", latest)
        except Exception as error:
            failure = str(error)
        finally:
            if added:
                while True:
                    attempt.retry_stop.clear()
                    try:
                        stopped = self.owner.stop_converged(attempt.task, attempt.attempt)
                        if attempt.file_operation and stopped.get('stopped') is not True:
                            raise BtStopUncertain('文件操作停止未确认；保留尝试及名额')
                        if stopped.get("error"):
                            failure = stopped["error"]
                        elif attempt.file_operation and (not isinstance(stopped.get('traffic'), dict)
                                or any(type(stopped['traffic'].get(key)) is not int or stopped['traffic'][key] != 0
                                       for key in ('payload_download', 'payload_upload'))):
                            failure = '文件维护的最终零传输边界未确认；原优先级保留'
                        elif not stopped["resume_saved"]:
                            failure = "BT 检查点保存失败；内容保留，恢复时将重新校验"
                        break
                    except BtStopUncertain:
                        self.emit_event(attempt, "stop_uncertain", {})
                        while not self.closed.is_set() and not attempt.retry_stop.wait(.25):
                            pass
                        if self.closed.is_set():
                            return
                    except Exception:
                        self.owner.close()
                        failure = "BT 宿主停止确认失败，已关闭；任务待恢复"
                        break
            self.emit_event(attempt, "stopped", {
                "finished": finished and not failure,
                "verified_complete": verified_complete and not failure,
                "error": failure,
                "error_code": error_code if failure else "",
                "seeding_elapsed": seeding_elapsed,
                "seeding_remaining": seeding_remaining,
                "seeding_timed_out": seeding_timed_out,
                "yielded_for_download": yielded_for_download,
                "latest": latest,
                "stop": stopped,
            })

    @Slot(object, str, object)
    def _apply(self, token, kind, value):
        if self.closed.is_set():
            if kind == "created":
                self._discard_reservation(value.get("task"))
            return
        if kind == "limits":
            if token == (self.owner, self._rate_revision):
                self._rate_status = value
                self.stateChanged.emit()
            return
        if kind == "component":
            self._component_status["state"] = value
            self.stateChanged.emit()
            return
        if kind == "profile":
            if not self._next_profile or token != self._next_profile["generation"]:
                return
            failure = value["error"]
            if not failure:
                try:
                    self._save_profile(value["profile"])
                    self._profile = deepcopy(value["profile"])
                    self.network = self._profile["mode"]
                    self.owner = BtProcess(self._command, self._root, source_root=self._source_root,
                                           component_directory=self._component_directory)
                    self._owners.append(self.owner)
                    self._network_status = {}
                    self._rate_status = {"state": "pending", "scope": "session_including_local_peers"}
                except Exception:
                    failure = "BT 网络设置未能保存；未启用新网络，请重启后确认"
            self._next_profile = None
            self._switching = False
            self._message = failure or "BT 网络已应用；旧任务需要在任务设置 → BT 中明确确认新 profile"
            self.stateChanged.emit()
            return
        if kind == "preview_stop_uncertain":
            if token == self.preview_generation:
                self._message = "元数据停止未确认；读取额度保留，请再次取消重试；活动 BT 不受影响"
                self.stateChanged.emit()
            return
        if kind == "preview":
            if token != self.preview_generation:
                return
            self.preview_active = False
            self._preview_diagnostics = dict(value.get("diagnostics", {}))
            self._network_status = dict(value.get("network_status", {}))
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
                    self._message = self.preview["name"] + ("；" + self.preview["tracker_warning"] if self.preview.get("tracker_warning") else "")
                except Exception as error:
                    self._message = str(error)
            self.stateChanged.emit()
            self.metadataFinished.emit(deepcopy(self.preview), "" if self.preview is not None else self._message)
            return
        if kind == "created":
            if value.get("operation_id", self._submission["operation_id"]) != self._submission["operation_id"]:
                self._discard_reservation(value.get("task"))
                return
            self.creating = False
            if token != self.preview_generation or self.preview_cancel.is_set():
                self._discard_reservation(value.get("task"))
                self._submission_failure(BtInputError("本次预览已取消或输入已改变，任务未创建；请重新读取"))
                self.stateChanged.emit()
                return
            try:
                if value.get("error"):
                    raise BtInputError(value["error"])
                self._submission_step("directory_profile", "PASS", task_id=value["task"]["id"])
                if self.blocked():
                    raise BtInputError("组件正在更新或应用正在退出，本次任务未提交；请稍后重试")
                value["task"]["raw_options"]["bt"]["submission_id"] = self._submission["operation_id"]
                if not value["start"]:
                    from mediadock.core.recovery_intent import USER_START_HOLD
                    value["task"]["raw_options"][USER_START_HOLD] = True
                self.queue.enqueue(value["task"], start=False)
                self._reserved = None
                self.preview = None
                self._submission_step("database_queue", "PASS", task_id=value["task"]["id"])
                if value.get("selected_parent"):
                    self.directoryAccepted.emit(value["selected_parent"])
                if value["start"]:
                    try:
                        self.queue.start(value["task"]["id"])
                    except Exception as error:
                        self._message = "BT 任务已加入队列，但启动请求失败（" + type(error).__name__ + "）；请在任务卡中重试"
                        self._submission_step("start_failed", "FAIL", type(error).__name__)
                        self.toastRequested.emit(self._message)
                        self._submission["creation_accepted"] = True
                        self._notify_created()
                        self.stateChanged.emit()
                        return
                    self._submission_step("start_requested", "PASS")
                if self._submission.get("workspace_visible"):
                    self._submission_step("workspace_visible", "PASS")
                self._message = "BT 任务已加入队列"
                snapshot = value["task"]["raw_options"]["bt"].get("global_trackers_snapshot", {})
                if snapshot.get("url_status") == "NO_VALID_CACHE":
                    self._message += "；本次未附加 URL 来源：无有效缓存"
                if snapshot.get("skipped_limit"):
                    self._message += "；额外 Tracker 超过生效上限，已跳过 " + str(snapshot["skipped_limit"]) + " 项"
                if snapshot.get("skipped_unavailable"):
                    self._message += "；按任务 profile 跳过不可用 Tracker " + str(snapshot["skipped_unavailable"]) + " 项"
                self.toastRequested.emit(self._message)
                self._submission["creation_accepted"] = True
                self._notify_created()
            except Exception as error:
                self._discard_reservation(value.get("task"))
                self._submission_failure(error)
            self.stateChanged.emit()
            return
        attempt = token
        if self.attempts.get(attempt.task) is not attempt:
            return
        task = self.queue.get_task(attempt.task)
        if task is None:
            return
        bt = deepcopy(task["raw_options"]["bt"])
        if kind == "network_bound":
            for record in bt.get("network_history", []):
                if record["attempt"] == attempt.attempt:
                    record.update(bound=True, bound_at=value["bound_at"])
            self.queue.update_bt(attempt.task, bt)
        elif kind == "tracker_applied":
            config = configuration(bt)
            if value.get("applied") and value.get("revision") == config["revision"]:
                config["applied_revision"] = config["revision"]
                bt["trackers"] = config
                self.queue.update_bt(attempt.task, bt)
        elif kind == "tracker_error":
            if value["revision"] == configuration(bt)["revision"]:
                self._message = "Tracker 宿主操作未确认；配置保留，恢复时应用"
                self.stateChanged.emit()
        elif kind == "stop_uncertain":
            self.queue.hold_bt_stop(attempt.task)
        elif kind == "progress":
            if attempt.stop.is_set():
                return
            if attempt.file_operation:
                if attempt.task == self._files_task:
                    self.managed_files.update_progress(value['file_progress'], value.get('file_transferred', []), value.get('file_verified', False))
                return
            verified = value.get('file_verified') is True
            raw_payload_up = value.get("payload_upload")
            if type(raw_payload_up) is int and raw_payload_up >= 0:
                if raw_payload_up > attempt.attempt_uploaded_payload:
                    attempt.attempt_uploaded_payload = raw_payload_up
                total_uploaded = attempt.base_uploaded + attempt.attempt_uploaded_payload
            else:
                raw_up = value.get("uploaded")
                total_uploaded = max(
                    attempt.base_uploaded,
                    int(raw_up) if type(raw_up) is int and raw_up >= 0 else 0,
                )
            bt.update(phase=value["phase"], restoring=not verified, upload_rate=value["upload_rate"] if verified else 0,
                      uploaded=total_uploaded, connected_peers=value["peers"], connected_seeds=value["connected_seeds"],
                      full_seed=value["full_seed"],
                      resume_state=value["resume_state"], tracker_error=value["tracker_error"],
                      seeding_elapsed=value.get("seeding_elapsed", bt.get("seeding_elapsed", 0)),
                      seeding_remaining=value.get("seeding_remaining"))
            if value.get("complete"):
                bt["selected_complete"] = True
            bt['file_verified'] = verified
            if verified:
                bt.update(file_progress=value['file_progress'], file_transferred=value.get('file_transferred', []))
            bt.update(network_status=value.get("network_status", {}), peer_sources=value.get("peer_sources", {}),
                      protocol_download=value.get("protocol_download", 0), host_version=HOST_VERSION,
                      tracker_state=value.get("tracker_state", "idle"))
            config = configuration(bt) if "trackers" in bt else value.get("tracker_config")
            if config is not None and value.get("tracker_revision") == config["revision"]:
                config["applied_revision"] = config["revision"]
                bt.update(trackers=config, tracker_status=value.get("trackers", []), tracker_status_revision=config["revision"])
            self._network_status = dict(value.get("network_status", {}))
            self.stateChanged.emit()
            self.queue.update_bt(attempt.task, bt, phase=value["phase"])
            self.refresh_files({**task, 'raw_options': {**task['raw_options'], 'bt': bt}})
            self.queue.observe_bt(attempt.task, attempt.attempt, self._profile["generation"], value)
            if verified:
                rate = value['download_rate'] if value['phase'] == 'downloading' else 0
                remaining = max(0, value['total'] - value['downloaded'])
                self.queue.update_progress(attempt.task, downloaded_bytes=value['downloaded'],
                    total_bytes=value['total'], speed=rate,
                    eta=int(remaining / rate) if rate > 0 and remaining > 0 else None,
                    progress=100 * value['downloaded'] / value['total'] if value['total'] else 0)
            else:
                # A fresh native check has not established current piece state.
                # Keep persisted bytes/progress, but discard stale speed/ETA.
                self.queue.update_progress(attempt.task, speed=None, eta=None)
            if (value.get("complete") and value.get("phase") == "sharing"
                    and not bt.get("manual_share") and not bt.get("download_completed_notified")):
                self.queue.mark_bt_download_completed(attempt.task, final_filepath=bt_display_path(bt))
        elif kind == "stopped":
            del self.attempts[attempt.task]
            if attempt.file_operation:
                operation = self._file_pending.get(attempt.task)
                if not operation or operation['id'] != attempt.file_operation['id']:
                    return
                accepted = value['latest'] if value['finished'] and not operation.get('cancelled') else None
                message = value['error'] or ('文件操作已取消；原优先级和文件保留' if operation.get('cancelled') else '')
                if accepted is None and not message:
                    message = '文件操作已停止或未完成；原优先级和文件保留，请重试。'
                self._file_receipts[attempt.task] = {'accepted': accepted, 'message': message}
                self._finish_files(attempt.task)
                return
            was_stopping_seeding = bool(bt.get("stopping_seeding"))
            stop_reason = str(bt.get("stop_seeding_reason") or "")
            was_manual_share = bool(bt.get("manual_share") or bt.get("share"))
            already_notified_download = bool(bt.get("download_completed_notified")) or was_manual_share
            stop_complete = bool(value["finished"] or (value.get("verified_complete") and was_stopping_seeding))
            if value.get("seeding_timed_out"):
                end_reason = "timed_out"
            elif value.get("yielded_for_download") or stop_reason == "yielded":
                end_reason = "yielded"
            elif was_stopping_seeding:
                end_reason = stop_reason or "manual_stop"
            else:
                end_reason = "stopped"
            latest = value.get("latest")
            stop_receipt = value.get("stop")
            traffic = stop_receipt.get("traffic") if isinstance(stop_receipt, dict) else None
            latest_payload_up = latest.get("payload_upload") if isinstance(latest, dict) else None
            stop_payload_up = traffic.get("payload_upload") if isinstance(traffic, dict) else None
            saw_payload_counter = False
            for candidate in (latest_payload_up, stop_payload_up):
                if type(candidate) is int and candidate >= 0:
                    saw_payload_counter = True
                    if candidate > attempt.attempt_uploaded_payload:
                        attempt.attempt_uploaded_payload = candidate
            if saw_payload_counter or attempt.attempt_uploaded_payload > 0:
                settled_uploaded = attempt.base_uploaded + attempt.attempt_uploaded_payload
            elif isinstance(latest, dict) and type(latest.get("uploaded")) is int and latest["uploaded"] >= 0:
                settled_uploaded = max(attempt.base_uploaded, int(latest["uploaded"]))
            else:
                settled_uploaded = attempt.base_uploaded
            bt.update(
                phase="paused",
                share=False,
                manual_share=False,
                stopping_seeding=False,
                stop_seeding_reason="",
                upload_rate=0,
                connected_peers=0,
                connected_seeds=0,
                uploaded=settled_uploaded,
                seeding_elapsed=value.get("seeding_elapsed", bt.get("seeding_elapsed", 0)),
                seeding_remaining=None,
            )
            if value["stop"] and value["stop"].get("resume_saved"):
                bt["resume_generation"] = bt.get("resume_generation", 0) + 1
            if value["error"] and value.get("error_code") == "bt_seed_verification_failed":
                bt.update(selected_complete=False, full_seed=False, phase="failed")
            elif stop_complete and not value["error"]:
                bt.update(selected_complete=True, download_completed_notified=True, phase="selected_complete")
            self.queue.update_bt(attempt.task, bt)
            if self.queue.finish_file_removal(attempt.task):
                return
            if value["error"]:
                self.queue.fail(attempt.task, code=value.get("error_code") or "bt_recovery_required", message=value["error"])
            elif stop_complete and task["status"] not in {"paused", "cancelled"}:
                if already_notified_download:
                    self.queue.finish_bt_seeding(attempt.task, reason=end_reason, final_filepath=bt_display_path(bt))
                else:
                    self.queue.complete(attempt.task, final_filepath=bt_display_path(bt))
            else:
                self.queue.process_stopped(attempt.task, schedule=attempt.task not in self._file_pending)
            if attempt.task in self._file_pending:
                if value['error']:
                    self._file_receipts[attempt.task] = {'accepted': None, 'message': value['error']}
                    self._finish_files(attempt.task)
                else:
                    self._start_files(attempt.task)

    @Slot(str)
    def share(self, task_id):
        if not self.blocked():
            try:
                self.queue.share_bt(task_id)
            except Exception as error:
                self.toastRequested.emit(str(error))

    @Slot(str)
    def stop_seeding(self, task_id):
        if not self.blocked():
            try:
                self.queue.stop_seeding(task_id)
            except Exception as error:
                self.toastRequested.emit(str(error))

    def begin_close(self):
        existing = getattr(self, "_close_thread", None)
        if existing is not None and (existing.is_alive() or not self._close_error):
            return existing
        self.closed.set()
        self._switch_timer.stop()
        self.preview_cancel.set()
        for attempt in self.attempts.values():
            attempt.stop.set()
        threads = [self.preview_thread, self._switch_thread, self._component_thread, *self._rate_threads, *(a.thread for a in self.attempts.values())]
        self._close_error = ""
        result = {'finished': False, 'error': ''}
        def cleanup():
            try:
                deadline = time.monotonic() + 15
                for thread in threads:
                    if thread is not None:
                        thread.join(timeout=max(0, deadline - time.monotonic()))
                self._discard_reservation(self._reserved)
                for owner in self._owners:
                    owner.close()
            except Exception as error:
                self._close_error = type(error).__name__
                result['error'] = self._close_error
            finally:
                result['finished'] = True
        self._close_thread = Thread(target=cleanup, daemon=True, name="bt-shutdown")
        self._close_thread.cleanup_result = result
        self._close_thread.start()
        return self._close_thread

    def close(self):
        self.begin_close().join(timeout=30)
