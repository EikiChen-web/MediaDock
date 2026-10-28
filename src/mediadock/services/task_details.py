"""Read-only task details; one on-demand local ffprobe and one bounded stat worker."""

from __future__ import annotations
from mediadock.core.file_transfer import NAMESPACE, is_file_task
from mediadock.core.display_text import display_code, detail_code

from collections.abc import Mapping
from copy import deepcopy
import json
import ntpath
import os
from queue import Empty, Full, Queue
import re
import stat
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QObject, QProcess, QTimer, Qt, Signal, Slot

from mediadock.core.format_metadata import (
    FFPROBE_ENTRIES, measured_rows, selected_format_metadata, selected_rows,
)


def _mapping(value) -> dict:
    return dict(value) if isinstance(value, Mapping) else {}


def _local_absolute(path: str) -> bool:
    # Pure lexical check: never consult the filesystem on the GUI thread.
    if os.name == "nt" and not re.match(r"^[A-Za-z]:[\\/]", path):
        return False
    return bool(path) and not path.startswith(("\\\\", "//")) and "://" not in path and (
        os.path.isabs(path) or ntpath.isabs(path)
    )


def _file_signature(path: str) -> dict:
    """Worker-only I/O. Reject UNC, redirected and mapped network paths."""
    if not _local_absolute(path):
        return {"state": "无法检查（仅支持本地绝对路径）"}
    try:
        if os.name == "nt":
            import ctypes

            # Reject unavailable, remote and unknown drives before filesystem access.
            def local_drive(value):
                drive = ntpath.splitdrive(value)[0]
                return bool(drive) and ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") in {2, 3, 6}

            if not local_drive(path):
                return {"state": "无法检查（非本地可用磁盘）"}
        resolved = os.path.realpath(path)
        if not _local_absolute(resolved) or (os.name == "nt" and not local_drive(resolved)):
            return {"state": "无法检查（非本地文件）"}
        info = os.stat(resolved)
        if not stat.S_ISREG(info.st_mode):
            return {"state": "无法检查（不是媒体文件）"}
        return {"state": "存在", "signature": (resolved, info.st_size, info.st_mtime_ns)}
    except FileNotFoundError:
        return {"state": "文件缺失"}
    except (OSError, ValueError):
        return {"state": "无法检查"}


def _stat_worker(jobs: Queue, stopped: Event, ready) -> None:
    while not stopped.is_set():
        job = jobs.get()
        if job is None or stopped.is_set():
            return
        generation, serial, path, context = job
        result = _file_signature(path)
        if not stopped.is_set():
            try:
                ready.emit(generation, serial, (result, context))
            except RuntimeError:  # Qt owner has been destroyed during application exit.
                return


def _markdown_text(text: str) -> str:
    """Encode plain text for a single diagnostic Markdown line."""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_{}\[\]()#!|])", r"\\\1", text)


# Exact literals defined by _refresh_rows, not a general label/path exemption.
_FIXED_SLASH_LABELS = frozenset({"停止 / 恢复", "速度（字节/秒）"})


def _diagnostic_label(value) -> str:
    if type(value) is str and value in _FIXED_SLASH_LABELS:
        return _markdown_text(value)
    return redact_text(value)


def redact_text(value) -> str:
    """Conservative text redaction, also applied to all exported labels/values."""
    text = str(value)[:8000]
    # A line containing credentials is not useful enough to risk partial redaction.
    text = re.sub(
        r"(?im)^.*(?:authorization|cookie|password|passwd|secret|token|po[_ -]?token|"
        r"api[_ -]?key|bearer|(?:auth|pwd|session|credentials)\s*[:=]|"
        r"[?&](?:sig|signature|key)=).*$", "[敏感文本已隐藏]", text,
    )
    text = re.sub(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s<>]+", "[URL 已隐藏]", text)
    text = re.sub(r"(?i)(?:[a-z]:[\\/]|\\\\|(?<!\w)/)[^\r\n]*", "[路径已隐藏]", text)
    text = re.sub(r"\b[A-Za-z0-9_=-]{32,}(?:\.[A-Za-z0-9_=-]+)*\b", "[标识已隐藏]", text)
    return _markdown_text(text)


def _share_url(task: dict) -> str:
    raw = _mapping(task.get("raw_options"))
    metadata = _mapping(raw.get("metadata"))
    # Absence of a privacy record is not evidence that a historical URL is public.
    if metadata.get("availability", task.get("availability")) != "public":
        return "已隐藏（未确认公开网页）"
    if task.get("is_private") or metadata.get("is_private"):
        return "已隐藏（非公开网页）"
    try:
        parsed = urlsplit(str(metadata.get("webpage_url") or task.get("url") or ""))
        if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password:
            return "已隐藏"
        if parsed.hostname in {"youtube.com", "www.youtube.com", "music.youtube.com", "m.youtube.com"} and parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif parsed.hostname == "youtu.be":
            video_id = parsed.path.strip("/")
        else:
            return "已隐藏"
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            return "https://www.youtube.com/watch?v=" + video_id
    except ValueError:
        pass
    return "已隐藏"


class TaskDetailsService(QObject):
    """Call open explicitly, update_task for live data, close on task deletion.

    snapshot contains display-only plain text rows. A caller must render them as
    plain text. All I/O results are delivered via queued signals to this object's
    thread. close is reusable; shutdown permanently releases owned resources.
    """

    updated = Signal()
    _statReady = Signal(int, int, object)

    def __init__(self, parent=None, *, timeout_ms=10_000, stat_timeout_ms=2500,
                 process_factory=QProcess):
        super().__init__(parent)
        self._task = {}
        self._snapshot = {}
        self._generation = 0
        self._serial = 0
        self._closed = False
        self._ffprobe_path = ""
        self._file_state = "尚未检查"
        self._cache = {}
        self._pending = None
        self._running = None
        self._output = bytearray()
        self._probe_error = ""
        self._jobs = Queue(maxsize=1)
        self._stopped = Event()
        self._worker = None
        self._process = process_factory(self)
        self._process.readyReadStandardOutput.connect(self._read_stdout)
        self._process.readyReadStandardError.connect(self._discard_stderr)
        self._process.finished.connect(self._finished)
        self._process.errorOccurred.connect(self._error)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(timeout_ms)
        self._timer.timeout.connect(self._timeout)
        self._stat_timer = QTimer(self)
        self._stat_timer.setSingleShot(True)
        self._stat_timer.setInterval(stat_timeout_ms)
        self._stat_timer.timeout.connect(self._stat_timeout)
        self._statReady.connect(self._stat_done, Qt.ConnectionType.QueuedConnection)

    @property
    def snapshot(self) -> dict:
        return deepcopy(self._snapshot)

    def open(self, task: dict, ffprobe_path: str) -> None:
        if self._closed:
            return
        self.close()
        self._task = deepcopy(task)
        self._ffprobe_path = str(ffprobe_path or "")
        self._file_state = "尚未检查"
        self._snapshot = {"task_id": str(task.get("id") or task.get("task_id") or ""),
                          "basic": [], "requested": [], "selected": [], "measured": [],
                          "probe_status": "下载完成后可测量"}
        self._refresh_rows()
        if is_file_task(task):
            self._snapshot["probe_status"] = "普通文件不执行 ffprobe；仅报告传输完整性，不保证来源真实性"
            self.updated.emit()
            return
        if str(task.get("status")) != "completed":
            return
        path = str(task.get("final_filepath") or task.get("final_file_path") or "")
        if not path:
            self._set_status("文件未定位")
        elif not _local_absolute(path):
            self._file_state = "无法检查（仅支持本地文件）"
            self._refresh_rows()
            self._set_status(self._file_state)
        else:
            self._set_status("正在检查本地文件")
            self._submit_stat(path, None)

    def update_task(self, task: dict) -> None:
        if not self._snapshot or str(task.get("id") or task.get("task_id") or "") != self._snapshot["task_id"]:
            return
        def identity(value):
            return (value.get("status"), value.get("final_filepath") or value.get("final_file_path"))

        if identity(task) != identity(self._task):
            # Live updates never start another probe. Changed targets invalidate
            # both cached presentation and any outstanding completion callbacks.
            self._generation += 1
            self._serial += 1
            self._pending = None
            self._timer.stop()
            self._stat_timer.stop()
            if self._process.state() != QProcess.ProcessState.NotRunning:
                self._process.kill()
            self._snapshot["measured"] = []
            self._snapshot["probe_status"] = ("普通文件仅报告传输完整性，不保证来源真实性"
                                               if is_file_task(task) else "任务已变化，重新打开详情可测量")
            self._file_state = "尚未检查"
        self._task = deepcopy(task)
        self._refresh_rows()

    def refresh_file(self) -> None:
        """Revalidate on an existing task-file watcher event, never on progress."""
        if self._task:
            self.open(deepcopy(self._task), self._ffprobe_path)

    def close(self) -> None:
        self._generation += 1
        self._serial += 1
        self._pending = None
        self._timer.stop()
        self._stat_timer.stop()
        try:
            self._jobs.get_nowait()
        except Empty:
            pass
        self._task = {}
        self._snapshot = {}
        if self._process.state() != QProcess.ProcessState.NotRunning:
            self._process.kill()
        self.updated.emit()

    def shutdown(self) -> None:
        self.close()
        self._closed = True
        self._stopped.set()
        self._replace_job(None)
        # Bound process cleanup; stat worker is daemonized and can never block exit.
        if self._process.state() != QProcess.ProcessState.NotRunning:
            self._process.waitForFinished(1000)
        self._cache.clear()

    def _refresh_rows(self):
        task = self._task
        raw = _mapping(task.get("raw_options"))
        metadata = _mapping(raw.get("metadata"))
        context = _mapping(raw.get("playlist_context"))
        transfer = _mapping(raw.get(NAMESPACE))
        self._snapshot['diagnostics'] = {key: task.get(key) for key in ('status', 'error_code', 'failure_stage')}
        self._snapshot['diagnostics'].update({key: transfer.get(key) for key in ('gid', 'attempt', 'last_failure')})

        def rows(pairs):
            return [{"label": label, "value": str(value)} for label, value in pairs
                    if value is not None and value != ""]

        if is_file_task(task):
            transfer = raw[NAMESPACE]
            failure = _mapping(transfer.get("last_failure"))
            code = str(task.get("error_code") or "")
            recovery = ("停止确认中；原写入任务名额和工作文件仍保留" if code == "rpc_stop_uncertain" else
                        "引擎进程不可用；工作文件保留" if code.startswith("engine_") else
                        "RPC 通信失败；工作文件保留" if code.startswith("rpc_") else
                        "HTTP 传输失败；工作文件保留" if task.get("status") == "failed" and failure.get("category") == "http" else "")
            self._snapshot["is_file"] = True
            self._snapshot["basic"] = rows([
                ("文件名", transfer.get("filename")), ("任务标识", task.get("id")),
                ("状态", display_code('status', task.get("status"))), ("直链", transfer.get("display_url")),
                ("任务下载目录", task.get("output_path")), ("最终文件", task.get("final_filepath")),
                ("工作文件", transfer.get("part") if not task.get("final_filepath") else None),
                ("错误摘要", task.get("error_message")),
                ("错误原因", detail_code('failure', code, status=task.get('status'))
                 if code else None), ("停止 / 恢复", recovery),
                ("上次错误分类", detail_code('failure', failure.get("category"), status=task.get('status'))
                 if failure or task.get('status') == 'failed' else None),
            ])
            self._snapshot["requested"] = rows([
                ("引擎", "aria2 HTTP"), ("连接数", transfer.get("connections")),
                ("文件大小（字节）", task.get("total_bytes")),
                ("已下载（字节）", task.get("downloaded_bytes")),
                ("速度（字节/秒）", task.get("speed")), ("预计剩余时间（秒）", task.get("eta")),
                ("ETag", transfer.get("validator", {}).get("etag")),
                ("Last-Modified", transfer.get("validator", {}).get("modified")),
                ("网络", "配置代理" if transfer.get("network", {}).get("proxy") else "直连"),
                ("重试策略", "aria2 最多 8 次，间隔 1 s，超时 60 s；自动恢复最多 2 次"
                 if transfer.get("retry_policy") else "未记录"),
                ("自动恢复次数", transfer.get("recovery_count", 0)),
                ("完整性", transfer.get("integrity", "尚未完成")), ("SHA256", transfer.get("sha256")),
            ])
            self._snapshot["selected"] = []
            self._snapshot["measured"] = []
            return

        self._snapshot["basic"] = rows([
            ("标题", task.get("media_title") or task.get("title") or metadata.get("title")),
            ("作者", task.get("author") or metadata.get("uploader")),
            ("站点", task.get("site") or metadata.get("site")),
            ("媒体标识", task.get("media_id") or metadata.get("media_id")),
            ("任务标识", self._snapshot["task_id"]), ("状态", display_code('status', task.get("status"))),
            ("原始网页", task.get("url")), ("规范网页", metadata.get("webpage_url")),
            ("播放列表", task.get("playlist_id") or metadata.get("playlist_id") or context.get("playlist_id")),
            ("列表标题", context.get("playlist_title") or context.get("title")),
            ("原始序号", task.get("playlist_index") or metadata.get("playlist_index")),
            ("任务下载目录", task.get("output_path")),
            ("最终文件", task.get("final_filepath") or task.get("final_file_path")),
            ("文件状态", self._file_state), ("创建时间", task.get("created_at") or "未记录"),
            ("更新时间", task.get("updated_at") or "未记录"),
            ("开始时间", task.get("started_at") or "未记录"),
            ("完成时间", task.get("completed_at") or "未记录"),
            ("失败阶段", detail_code('failure', task.get("failure_stage") or raw.get("failure_stage"), status=task.get('status'))
             if task.get("failure_stage") or raw.get("failure_stage") else None),
            ("错误原因", detail_code('failure', task.get("error_code"), status=task.get('status'))
             if task.get("error_code") or task.get('status') == 'failed' else None),
            ("错误摘要", task.get("error_message")),
        ])
        self._snapshot["requested"] = rows([
            ("画质", task.get("quality") or "未记录"),
            ("目标容器", task.get("container") or "未记录"),
            ("Archive", {True: "启用", False: "未启用"}.get(raw.get("archive_enabled"), "未记录")
             if isinstance(raw.get("archive_enabled"), bool) else "未记录"),
            ("强制重新下载", str(raw["force_redownload"]) if isinstance(raw.get("force_redownload"), bool) else "未记录"),
        ])
        self._snapshot["selected"] = selected_rows(selected_format_metadata(metadata)) or [
            {"label": "本次 yt-dlp 选择", "value": "下载后可见 / 未获取"}]
        self.updated.emit()

    def _set_status(self, value):
        if self._snapshot:
            self._snapshot["probe_status"] = value
            self.updated.emit()

    def _replace_job(self, job):
        try:
            self._jobs.get_nowait()
        except Empty:
            pass
        try:
            self._jobs.put_nowait(job)
        except Full:
            pass

    def _submit_stat(self, path, context):
        self._serial += 1
        self._replace_job((self._generation, self._serial, path, context))
        if self._worker is None:
            self._worker = Thread(target=_stat_worker, args=(self._jobs, self._stopped, self._statReady), daemon=True)
            self._worker.start()
        self._stat_timer.start()

    def _stat_timeout(self):
        self._serial += 1
        self._file_state = "无法检查（超时）"
        self._refresh_rows()
        self._set_status(self._file_state)

    @Slot(int, int, object)
    def _stat_done(self, generation, serial, packet):
        if generation != self._generation or serial != self._serial or not self._snapshot:
            return
        self._stat_timer.stop()
        result, context = packet
        self._file_state = result["state"]
        self._refresh_rows()
        signature = result.get("signature")
        if not signature:
            self._set_status(result["state"])
        elif context is not None:
            original, rows = context
            if signature != original:
                self._cache.pop(original, None)
                self._set_status("文件已变化，请重新打开详情")
            else:
                if len(self._cache) >= 32:
                    self._cache.pop(next(iter(self._cache)))
                self._cache[signature] = rows
                self._snapshot["measured"] = rows
                self._set_status("本地文件实测")
        elif signature in self._cache:
            self._snapshot["measured"] = deepcopy(self._cache[signature])
            self._set_status("本地文件实测（缓存）")
        elif not _local_absolute(self._ffprobe_path):
            self._set_status("ffprobe 不可用（需要 ToolResolver 绝对路径）")
        else:
            self._pending = (generation, signature, self._ffprobe_path)
            self._start_pending()

    def _start_pending(self):
        if self._pending is None or self._process.state() != QProcess.ProcessState.NotRunning:
            return
        self._running, self._pending = self._pending, None
        self._output.clear()
        self._probe_error = ""
        self._set_status("正在测量本地文件")
        self._timer.start()
        _, signature, program = self._running
        self._process.start(program, ["-v", "error", "-protocol_whitelist", "file",
                                     "-show_entries", FFPROBE_ENTRIES, "-of", "json",
                                     "-i", signature[0]])

    def _read_stdout(self):
        data = bytes(self._process.readAllStandardOutput())
        if len(self._output) + len(data) > 1_048_576:
            self._probe_error = "ffprobe 输出超过限制"
            self._process.kill()
        else:
            self._output.extend(data)

    def _discard_stderr(self):
        self._process.readAllStandardError()  # Never expose tool stderr with paths/URLs.

    def _timeout(self):
        self._probe_error = "ffprobe 超时"
        self._process.kill()

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._probe_error = "ffprobe 启动失败"
            self._finished(-1, QProcess.ExitStatus.CrashExit)

    def _finished(self, code, exit_status):
        self._timer.stop()
        self._read_stdout()
        running, self._running = self._running, None
        if running is not None and running[0] == self._generation and self._snapshot:
            if self._probe_error or code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
                self._set_status(self._probe_error or "ffprobe 读取失败")
            else:
                try:
                    payload = json.loads(self._output)
                    if not isinstance(payload, dict):
                        raise ValueError("not an object")
                    rows = measured_rows(payload)
                    if not rows:
                        raise ValueError("no measured fields")
                except (ValueError, TypeError, UnicodeError):
                    self._set_status("ffprobe 未返回有效格式信息")
                else:
                    # Recheck the task's original path as well as its resolved
                    # target, so a replaced local link invalidates this result.
                    path = str(self._task.get("final_filepath") or self._task.get("final_file_path") or "")
                    self._submit_stat(path, (running[1], rows))
        self._start_pending()

    def diagnostic_markdown(self) -> str:
        if not self._snapshot:
            return "# MediaDock 任务诊断\n\n任务未打开。"
        lines = ["# MediaDock 任务诊断", "", "所有文件实测均为当前本地测量，不代表历史下载记录。"]
        for section, label in (("basic", "基本信息"), ("requested", "请求设置"),
                               ("selected", "本次 yt-dlp 选择"), ("measured", "本地文件实测")):
            if section == "selected" and is_file_task(self._task):
                continue
            lines.extend(["", "## " + label])
            for row in self._snapshot[section]:
                row_label = str(row['label'])
                if row_label in {"原始网页", "规范网页"}:
                    continue
                value = "[路径已隐藏]" if row_label in {"任务下载目录", "最终文件", "工作文件"} else redact_text(row["value"])
                lines.append(f"- {_diagnostic_label(row['label'])}：{value}")
        lines.extend(['', '## 诊断字段（原始代码，已脱敏）',
                      redact_text(json.dumps(self._snapshot.get('diagnostics', {}), ensure_ascii=False))])
        proxy = {"direct": "直连", "proxy": "启用", "auto": "自动策略（历史实际路由未记录）"}.get(str(self._task.get("proxy_mode")), "未记录")
        cookie = {"none": "无", "file": "文件模式", "firefox": "Firefox", "chrome": "Chrome", "edge": "Edge"}.get(str(self._task.get("cookie_mode")), "未记录")
        lines.extend(["", "- 网页：" + _share_url(self._task), "- 代理模式：" + proxy,
                      "- Cookie 模式：" + cookie,
                      "- 实测状态：" + redact_text(self._snapshot["probe_status"])])
        return "\n".join(lines)


__all__ = ["TaskDetailsService"]
