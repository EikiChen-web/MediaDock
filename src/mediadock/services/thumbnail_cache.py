"""Small Qt-network thumbnail cache with timeout, scoped stats, and safe cleanup."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
from threading import RLock, Thread
from typing import Any
from urllib.parse import urlparse

from PySide6.QtCore import QObject, QSaveFile, QStandardPaths, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkReply, QNetworkRequest

_OWNED_THUMBNAIL_RE = re.compile(r"^[0-9a-f]{64}\.(?:jpg|jpeg|png|webp)$")


def _is_reparse(path: Path) -> bool:
    info = path.lstat()
    return bool(
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


class ThumbnailCache(QObject):
    ready = Signal(str, str)
    failed = Signal(str)
    statsReady = Signal("QVariantMap")
    clearFinished = Signal("QVariantMap")
    _workerResult = Signal(str, int, object)

    def __init__(self, cache_directory: str = "", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._manager = QNetworkAccessManager(self)
        self._disk_cache = QNetworkDiskCache(self)
        base = cache_directory or QStandardPaths.writableLocation(QStandardPaths.CacheLocation)
        cache_path = Path(base) / "thumbnails"
        cache_path.mkdir(parents=True, exist_ok=True)
        self._cache_path = cache_path
        self._network_path = cache_path / "network"
        self._disk_cache.setCacheDirectory(str(self._network_path))
        self._disk_cache.setMaximumCacheSize(64 * 1024 * 1024)
        self._manager.setCache(self._disk_cache)
        self._timers: dict[QNetworkReply, QTimer] = {}
        self._in_flight: dict[QNetworkReply, tuple[int, Path]] = {}
        self._lock = RLock()
        self._generation = 0
        self._busy = False
        self._worker: Thread | None = None
        self._last_stats: dict[str, Any] = {
            "total_bytes": 0,
            "thumbnail_bytes": 0,
            "network_bytes": 0,
            "file_count": 0,
            "network_count": 0,
            "skipped_count": 0,
            "error_count": 0,
            "busy": False,
        }
        self._workerResult.connect(self._on_worker_result, Qt.QueuedConnection)

    @property
    def cache_path(self) -> Path:
        return self._cache_path

    @property
    def network_cache_path(self) -> Path:
        return self._network_path

    @Slot(str)
    def fetch(self, url: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            self.failed.emit(url)
            return
        suffix = Path(parsed.path).suffix.lower()
        suffix = suffix if suffix in {".jpg", ".jpeg", ".png", ".webp"} else ".jpg"
        destination = self._cache_path / f"{hashlib.sha256(url.encode('utf-8')).hexdigest()}{suffix}"
        if destination.is_file() and destination.stat().st_size > 0:
            self.ready.emit(url, QUrl.fromLocalFile(str(destination)).toString())
            return

        generation = self._generation
        request = QNetworkRequest(QUrl(url))
        request.setHeader(QNetworkRequest.UserAgentHeader, "MediaDock/0.1 (Qt)")
        request.setAttribute(QNetworkRequest.CacheLoadControlAttribute, QNetworkRequest.PreferCache)
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.NoLessSafeRedirectPolicy)
        reply = self._manager.get(request)
        timer = QTimer(reply)
        timer.setSingleShot(True)
        timer.setInterval(10_000)
        timer.timeout.connect(reply.abort)
        self._timers[reply] = timer
        self._in_flight[reply] = (generation, destination)
        timer.start()
        reply.finished.connect(lambda: self._finished(reply, url, destination, generation))

    def _finished(
        self,
        reply: QNetworkReply,
        original_url: str,
        destination: Path,
        generation: int | None = None,
    ) -> None:
        timer = self._timers.pop(reply, None)
        if timer:
            timer.stop()
        tracked = self._in_flight.pop(reply, None)
        if generation is None and tracked is not None:
            generation = tracked[0]
        if generation is not None and generation != self._generation:
            self.failed.emit(original_url)
            reply.deleteLater()
            return
        if reply.error() != QNetworkReply.NoError:
            self.failed.emit(original_url)
            reply.deleteLater()
            return
        data = bytes(reply.readAll())
        content_type = str(reply.header(QNetworkRequest.ContentTypeHeader) or "")
        if len(data) > 10 * 1024 * 1024 or not content_type.lower().startswith("image/"):
            self.failed.emit(original_url)
            reply.deleteLater()
            return
        output = QSaveFile(str(destination))
        if output.open(QSaveFile.WriteOnly) and output.write(data) == len(data) and output.commit():
            self.ready.emit(original_url, QUrl.fromLocalFile(str(destination)).toString())
        else:
            output.cancelWriting()
            self.failed.emit(original_url)
        reply.deleteLater()

    def _scan_scoped_files(self) -> dict[str, Any]:
        """Inspect only owned thumbnail files and Qt's network cache directory."""
        owned_files: list[tuple[Path, int]] = []
        network_bytes = 0
        network_count = 0
        skipped_count = 0
        error_count = 0
        errors: list[str] = []

        if self._cache_path.exists():
            try:
                if _is_reparse(self._cache_path) or not self._cache_path.is_dir():
                    return {
                        "owned_files": owned_files,
                        "thumbnail_bytes": 0,
                        "network_bytes": 0,
                        "total_bytes": 0,
                        "file_count": 0,
                        "network_count": 0,
                        "skipped_count": 0,
                        "error_count": 1,
                        "errors": ["缩略图缓存目录为链接或状态异常，已拒绝访问"],
                    }
                with os.scandir(self._cache_path) as entries:
                    for entry in entries:
                        candidate = Path(entry.path)
                        if candidate == self._network_path:
                            continue
                        if not _OWNED_THUMBNAIL_RE.fullmatch(entry.name):
                            continue
                        try:
                            info = candidate.lstat()
                            if (stat.S_ISLNK(info.st_mode)
                                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                                skipped_count += 1
                                continue
                            if stat.S_ISREG(info.st_mode):
                                owned_files.append((candidate, int(info.st_size)))
                        except OSError as exc:
                            error_count += 1
                            errors.append(f"{entry.name}: {exc}")
            except OSError as exc:
                error_count += 1
                errors.append(str(exc))

        if self._network_path.exists():
            try:
                if _is_reparse(self._network_path) or not self._network_path.is_dir():
                    skipped_count += 1
                else:
                    for root, dirs, names in os.walk(self._network_path, topdown=True, followlinks=False):
                        root_path = Path(root)
                        safe_dirs: list[str] = []
                        for dirname in dirs:
                            sub = root_path / dirname
                            try:
                                if not _is_reparse(sub):
                                    safe_dirs.append(dirname)
                                else:
                                    skipped_count += 1
                            except OSError:
                                error_count += 1
                        dirs[:] = safe_dirs
                        for filename in names:
                            fpath = root_path / filename
                            try:
                                info = fpath.lstat()
                                if (stat.S_ISLNK(info.st_mode)
                                        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                                    skipped_count += 1
                                    continue
                                if stat.S_ISREG(info.st_mode):
                                    network_bytes += int(info.st_size)
                                    network_count += 1
                            except OSError as exc:
                                error_count += 1
                                errors.append(f"network/{filename}: {exc}")
            except OSError as exc:
                error_count += 1
                errors.append(str(exc))

        thumb_bytes = sum(size for _, size in owned_files)
        return {
            "owned_files": owned_files,
            "thumbnail_bytes": thumb_bytes,
            "network_bytes": network_bytes,
            "total_bytes": thumb_bytes + network_bytes,
            "file_count": len(owned_files),
            "network_count": network_count,
            "skipped_count": skipped_count,
            "error_count": error_count,
            "errors": errors,
        }

    def measure_cache(self) -> dict[str, Any]:
        """Synchronously measure owned cache size (safe for non-Qt tests)."""
        scan = self._scan_scoped_files()
        return {
            "total_bytes": scan["total_bytes"],
            "thumbnail_bytes": scan["thumbnail_bytes"],
            "network_bytes": scan["network_bytes"],
            "file_count": scan["file_count"],
            "network_count": scan["network_count"],
            "skipped_count": scan["skipped_count"],
            "error_count": scan["error_count"],
            "busy": self._busy,
        }

    @Slot(result=bool)
    def refresh_stats(self) -> bool:
        """Measure owned thumbnail and Qt network cache sizes without blocking the GUI."""
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            generation = self._generation

        def work() -> None:
            stats = self.measure_cache()
            stats["busy"] = False
            self._workerResult.emit("stats", generation, stats)

        self._worker = Thread(target=work, daemon=True, name="thumb-cache-stats")
        self._worker.start()
        return True

    @Slot(result=bool)
    def clear_cache(self) -> bool:
        """Abort active thumbnail writes, clear Qt disk cache, and unlink owned image files."""
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self._generation += 1
            generation = self._generation
            active_replies = list(self._in_flight.keys())
            protected_names = {dest.name for _, dest in self._in_flight.values()}

        # Coordinate on Qt thread: abort active requests and clear QNetworkDiskCache safely.
        for reply in active_replies:
            reply.abort()
        try:
            self._disk_cache.clear()
        except Exception:
            pass

        def work() -> None:
            before = self._scan_scoped_files()
            deleted_count = 0
            deleted_bytes = 0
            skipped_count = before["skipped_count"]
            error_count = before["error_count"]
            errors = list(before["errors"])
            resolved_root = self._cache_path.resolve()

            for file_path, size in before["owned_files"]:
                if file_path.name in protected_names:
                    # Wait briefly; active reply already aborted on Qt thread, but skip if still locked.
                    pass
                try:
                    if _is_reparse(file_path):
                        skipped_count += 1
                        continue
                    if not file_path.resolve().is_relative_to(resolved_root):
                        skipped_count += 1
                        continue
                    file_path.unlink()
                    deleted_count += 1
                    deleted_bytes += size
                except PermissionError:
                    skipped_count += 1
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    error_count += 1
                    errors.append(f"{file_path.name}: {exc}")

            after = self.measure_cache()
            network_cleared = max(0, before["network_count"] - after["network_count"])
            network_freed = max(0, before["network_bytes"] - after["network_bytes"])
            result = {
                "deleted_count": deleted_count + network_cleared,
                "deleted_bytes": deleted_bytes + network_freed,
                "thumbnail_deleted_count": deleted_count,
                "thumbnail_deleted_bytes": deleted_bytes,
                "network_deleted_count": network_cleared,
                "network_deleted_bytes": network_freed,
                "skipped_count": skipped_count,
                "error_count": error_count,
                "errors": errors[:5],
                "remaining_bytes": after["total_bytes"],
                "remaining_files": after["file_count"] + after["network_count"],
                "stats": {**after, "busy": False},
            }
            self._workerResult.emit("clear", generation, result)

        self._worker = Thread(target=work, daemon=True, name="thumb-cache-clear")
        self._worker.start()
        return True

    @Slot(str, int, object)
    def _on_worker_result(self, kind: str, generation: int, payload: Any) -> None:
        with self._lock:
            self._busy = False
        if kind == "stats":
            self._last_stats = dict(payload)
            self.statsReady.emit(self._last_stats)
            return
        if kind == "clear":
            stats = dict(payload.get("stats") or {})
            self._last_stats = stats
            self.statsReady.emit(stats)
            self.clearFinished.emit(dict(payload))


__all__ = ["ThumbnailCache"]
