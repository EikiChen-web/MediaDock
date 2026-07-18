"""Small Qt-network thumbnail cache with timeout and a safe placeholder fallback."""

from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QObject, QSaveFile, QStandardPaths, QTimer, QUrl, Signal, Slot
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkReply, QNetworkRequest


class ThumbnailCache(QObject):
    ready = Signal(str, str)
    failed = Signal(str)

    def __init__(self, cache_directory: str = "", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._manager = QNetworkAccessManager(self)
        self._disk_cache = QNetworkDiskCache(self)
        base = cache_directory or QStandardPaths.writableLocation(QStandardPaths.CacheLocation)
        cache_path = Path(base) / "thumbnails"
        cache_path.mkdir(parents=True, exist_ok=True)
        self._cache_path = cache_path
        self._disk_cache.setCacheDirectory(str(cache_path / "network"))
        self._disk_cache.setMaximumCacheSize(64 * 1024 * 1024)
        self._manager.setCache(self._disk_cache)
        self._timers: dict[QNetworkReply, QTimer] = {}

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
        timer.start()
        reply.finished.connect(lambda: self._finished(reply, url, destination))

    def _finished(self, reply: QNetworkReply, original_url: str, destination: Path) -> None:
        timer = self._timers.pop(reply, None)
        if timer:
            timer.stop()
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


__all__ = ["ThumbnailCache"]
