"""Read-only playlist record snapshots. No downloader, archive writer or UI I/O.

Archive grammar verified against the bundled yt-dlp 2026.07.04 PYZ:
YoutubeDL._make_archive_id delegates to utils.make_archive_id, which joins
the lower-case extractor key and the case-sensitive media ID with one space.
"""
from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import CancelledError, Future, wait
from copy import deepcopy
import ctypes
import json
import os
from pathlib import Path
import queue
import re
import stat
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QObject, QTimer, Signal

from mediadock.core.playlist import canonical_single_video_url
from mediadock.services.database import Database


def _mapping(value: Any) -> Mapping:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    return value if isinstance(value, Mapping) else {}


def media_identity(value: Mapping) -> str:
    """Never treat a task's top-level id (UUID) as a video ID."""
    raw = _mapping(value.get("raw_options", value.get("raw_options_json")))
    if isinstance(raw.get("file_transfer"), Mapping):
        return ""
    metadata = _mapping(value.get("metadata")) or _mapping(raw.get("metadata"))
    sources = (value, metadata, raw)
    sites = {str(s.get("site") or s.get("extractor_key") or s.get("extractor") or "").lower()
             for s in sources}
    if sites - {"", "generic", "youtube", "youtube:tab", "youtubetab"}:
        return ""
    video_id = next((str(s.get("media_id") or s.get("video_id"))
                     for s in sources if s.get("media_id") or s.get("video_id")), "")
    if not video_id:
        video_id = str(metadata.get("id") or "")
    youtube_site = bool(sites & {"youtube", "youtube:tab", "youtubetab"})
    # Site-less playlist entries may default to YouTube. An explicitly generic
    # task needs extractor evidence or a reliable YouTube URL, not just ID shape.
    if (youtube_site or sites == {""}) and re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return "youtube:" + video_id
    for source in sources:
        for field in ("webpage_url", "original_url", "url"):
            url = str(source.get(field) or "")
            try:
                parsed = urlsplit(url)
                if parsed.scheme not in {"http", "https"}:
                    continue
                canonical = canonical_single_video_url(webpage_url=url)
                candidate = (parse_qs(urlsplit(canonical).query).get("v") or [""])[0]
                if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
                    return "youtube:" + candidate
            except ValueError:
                continue
    return ""


def active_identities(tasks: list[dict]) -> dict[str, str]:
    result: dict[str, str] = {}
    for task in tasks:
        status = str(task.get("status", ""))
        state = ("active" if status in {"analyzing", "downloading", "merging", "processing"}
                 else "queued" if status in {"pending", "queued", "waiting_network", "paused"} else "")
        identity = media_identity(task)
        if identity and state and result.get(identity) != "active":
            result[identity] = state
    return result


class _BoundedWorkers:
    """Bounded daemon workers that retire when idle and restart on demand.

    Queue admission is bounded as well. Futures never call Qt from worker threads.
    Unlike ThreadPoolExecutor these workers have no interpreter-exit join hook.
    """
    def __init__(self, count: int, capacity: int, *, idle_timeout: float = 1.0) -> None:
        self.jobs: queue.Queue = queue.Queue(capacity)
        self._limit = count
        self._idle_timeout = idle_timeout
        self._lock = threading.Lock()
        self._threads: set[threading.Thread] = set()

    def submit(self, function, *args) -> Future:
        future: Future = Future()
        with self._lock:
            try:
                self.jobs.put_nowait((future, function, args))
            except queue.Full:
                future.set_exception(TimeoutError("record workers busy"))
                return future
            # A worker stuck inside OS I/O remains in this set. Timeouts never
            # create replacements for it, so repeated refreshes cannot grow it.
            while len(self._threads) < self._limit:
                thread = threading.Thread(target=self._run, daemon=True, name="download-records")
                self._threads.add(thread)
                thread.start()
        return future

    def _run(self) -> None:
        while True:
            try:
                future, function, args = self.jobs.get(timeout=self._idle_timeout)
            except queue.Empty:
                with self._lock:
                    # Serialize retirement with submit: an accepted job always
                    # has a worker, even when the last worker just timed out.
                    if self.jobs.empty():
                        self._threads.discard(threading.current_thread())
                        return
                continue
            try:
                if future.set_running_or_notify_cancel():
                    try:
                        future.set_result(function(*args))
                    except Exception as error:
                        future.set_exception(error)
            finally:
                self.jobs.task_done()
                del future, function, args


# Lazily allocated, process-wide limits even if several inspectors are created.
_pool_lock = threading.Lock()
_pools: dict[str, _BoundedWorkers] = {}


def _pool(name: str) -> _BoundedWorkers:
    with _pool_lock:
        if name not in _pools:
            _pools[name] = _BoundedWorkers(4 if name == "files" else 2, 1024 if name == "files" else 8)
        return _pools[name]


def _signature(path: Path) -> tuple:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_archive(path: str, enabled: bool, cached: frozenset[str] | None):
    if not enabled:
        return frozenset(), "disabled", "", None
    if not path:
        return cached or frozenset(), "unreadable", "下载记录路径不可用", None
    archive = Path(path)
    changed = False
    for _ in range(2):
        try:
            before = _signature(archive)
            try:
                with archive.open("r", encoding="utf-8-sig") as stream:
                    lines = stream.read().splitlines()
                after = _signature(archive)
            except FileNotFoundError:
                changed = True
                continue
            if before != after:
                changed = True
                continue
            identities = set()
            for line in lines:
                if not line.strip():
                    continue
                match = re.fullmatch(r"([a-z0-9_.:-]+) ([^\s\x00-\x1f]+)", line)
                if not match:
                    raise ValueError("invalid archive record")
                extractor, media_id = match.groups()
                if extractor == "youtube":
                    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", media_id):
                        raise ValueError("invalid youtube archive record")
                    identities.add("youtube:" + media_id)
            snapshot = frozenset(identities)
            return snapshot, "loaded", "", snapshot
        except FileNotFoundError:
            if changed:
                break
            # Offline shares and inaccessible parents must not become an empty set.
            if _file_state(path) == "missing":
                return frozenset(), "missing", "", frozenset()
            return cached or frozenset(), "unreadable", "下载记录无法读取", None
        except (OSError, ValueError):
            return cached or frozenset(), "unreadable", "下载记录无法读取或内容损坏", None
    return cached or frozenset(), "updating", "下载记录正在更新，请稍后刷新", None


def _is_local_drive(path: str) -> bool:
    if path.startswith(("\\\\", "//")):
        return False
    if os.name == "nt":
        try:
            drive, _ = os.path.splitdrive(path)
            # Unknown/unavailable drives are also not evidence of file absence.
            return bool(drive) and ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") in {2, 3, 6}
        except (AttributeError, OSError):
            return False
    return True


def _file_state(path: str) -> str:
    if not path or not os.path.isabs(path) or "://" in path:
        return "unlocated"
    try:
        return "exists" if stat.S_ISREG(os.stat(path).st_mode) else "unlocated"
    except FileNotFoundError:
        # Only local missing paths with an accessible root are definite absence.
        # UNC/network mounts are deliberately conservative, including ERROR_PATH_NOT_FOUND.
        if not _is_local_drive(path):
            return "inaccessible"
        try:
            os.stat(Path(path).anchor)
        except OSError:
            return "inaccessible"
        return "missing"
    except OSError:
        return "inaccessible"


def _label(record: dict) -> str:
    if record["queue"] == "active":
        return "下载中"
    if record["queue"] == "queued":
        return "已在队列"
    if record["recorded"]:
        return {"exists": "已下载 · 文件可用", "missing": "已有下载记录 · 文件缺失",
                "unlocated": "已有下载记录 · 文件未定位"}.get(record["file"], "已有下载记录 · 文件无法检查")
    return "未发现下载记录" if record["known"] else "记录读取失败 · 无法判断"


def _snapshot(identities, archive, archive_state, history, history_known, files, active, error):
    records = {}
    for identity in identities:
        hit = identity in archive
        success = identity in history
        recorded = hit or success
        record = {
            "archive": "hit" if hit else "disabled" if archive_state == "disabled" else
                       "miss" if archive_state in {"loaded", "missing"} else "unreadable",
            "history": "success" if success else "none" if history_known else "unknown",
            "file": files.get(identity, "unlocated"),
            "queue": active.get(identity, "none"),
            "recorded": recorded,
            "known": recorded or (history_known and archive_state in {"loaded", "missing", "disabled"}),
        }
        record["label"] = _label(record)
        records[identity] = record
    return {"records": records, "archive_state": archive_state, "error": error}


def _query(entries, archive_path, archive_enabled, database_path, tasks, cached, cancelled):
    if cancelled.is_set():
        raise CancelledError()
    identities = {identity for entry in entries if (identity := media_identity(entry))}
    archive, archive_state, error, new_cache = _read_archive(archive_path, archive_enabled, cached)
    if cancelled.is_set():
        raise CancelledError()
    history: dict[str, set[tuple[str, str]]] = {}
    history_known = True
    try:
        rows = Database.query_download_records(database_path, identities)
    except Exception:
        # Never expose exception text: database paths and payloads may contain secrets.
        history_known = False
        rows = []
        error = "下载历史无法读取" if not error else error + "；下载历史无法读取"
    for row in rows:
        history.setdefault(row["identity"], set()).add((row["path"] or "", row["path_kind"]))
    for task in tasks:
        identity = media_identity(task)
        if identity in identities and str(task.get("status")) == "completed":
            history.setdefault(identity, set()).add((str(task.get("final_filepath") or task.get("final_file_path") or ""), "file"))
    paths = {path for values in history.values() for path, _kind in values if path}
    jobs = {} if cancelled.is_set() else {path: _pool("files").submit(_file_state, path) for path in paths}
    deadline = time.monotonic() + 2.0
    pending = set(jobs.values())
    while pending and not cancelled.is_set() and time.monotonic() < deadline:
        _, pending = wait(pending, timeout=min(0.05, max(0, deadline - time.monotonic())))
    states = {}
    for path, job in jobs.items():
        try:
            states[path] = job.result(timeout=0) if job.done() else "inaccessible"
        except Exception:
            states[path] = "inaccessible"
        job.cancel()
    files = {}
    for identity, values in history.items():
        # Legacy history overloaded output_path with either a file or directory.
        # Without the task snapshot, a missing such path does not prove media loss.
        observed = {"unlocated" if kind == "unknown" and states.get(path) == "missing"
                    else states.get(path, "unlocated") for path, kind in values}
        files[identity] = next((state for state in ("exists", "inaccessible", "unchecked", "missing", "unlocated") if state in observed), "unlocated")
    return _snapshot(identities, archive, archive_state, history, history_known, files,
                     active_identities(tasks), error), new_cache


class DownloadRecordService(QObject):
    completed = Signal(int, dict)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(25)
        self._timer.timeout.connect(self._poll)
        self._pending = None
        self._cache: dict[str, frozenset[str]] = {}
        self._closed = False

    def refresh(self, generation: int, entries: list[dict], archive_path: str,
                archive_enabled: bool, database_path: str, tasks: list[dict]) -> None:
        if self._closed:
            return
        self._cancel()
        entries, tasks = deepcopy(entries), deepcopy(tasks)
        cancelled = threading.Event()
        # Exact effective path is supplied by the existing command/settings resolver.
        cached = self._cache.get(archive_path)
        future = _pool("queries").submit(_query, entries, archive_path, archive_enabled,
                                        database_path, tasks, cached, cancelled)
        self._pending = (generation, future, cancelled, time.monotonic(), archive_path,
                         archive_enabled, entries, tasks, cached)
        self._timer.start()

    def _poll(self) -> None:
        if self._pending is None:
            return
        generation, future, cancelled, started, path, enabled, entries, tasks, cached = self._pending
        if not future.done() and time.monotonic() - started < 5.0:
            return
        try:
            snapshot, new_cache = future.result(timeout=0)
        except Exception:
            identities = {key for entry in entries if (key := media_identity(entry))}
            snapshot = _snapshot(identities, (cached or ()) if enabled else (), "unreadable" if enabled else "disabled",
                                 {}, False, {}, active_identities(tasks), "下载记录查询超时或不可用")
            new_cache = None
        if new_cache is not None:
            self._cache[path] = new_cache
        self._cancel()
        self.completed.emit(generation, snapshot)

    def _cancel(self) -> None:
        self._timer.stop()
        if self._pending is not None:
            self._pending[2].set()
            self._pending[1].cancel()
        self._pending = None

    def invalidate(self, clear_cache: bool = True) -> None:
        """Cancel stale requests; queue events can retain valid archive evidence."""
        self._cancel()
        if clear_cache:
            self._cache.clear()

    def close(self) -> None:
        self._closed = True
        self.invalidate()


__all__ = ["DownloadRecordService", "active_identities", "media_identity"]
