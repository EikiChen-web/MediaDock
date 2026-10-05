"""Explicit HTTPS connectivity checks with an isolated Qt proxy policy."""

from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest

from mediadock.core.file_transfer import validate_http_proxy


class NetworkTest(QObject):
    completed = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._manager = QNetworkAccessManager(self)
        self._reply = None
        self._closed = False
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.setInterval(15000)
        self._deadline.timeout.connect(self._abort)

    def _abort(self) -> None:
        if self._reply is not None:
            self._reply.abort()

    def start(self, proxy_url: str) -> None:
        if self._closed or self._reply is not None:
            return
        proxy_url = validate_http_proxy(proxy_url)
        proxy = QNetworkProxy(QNetworkProxy.ProxyType.NoProxy)
        if proxy_url:
            parsed = urlsplit(proxy_url)
            proxy = QNetworkProxy(QNetworkProxy.ProxyType.HttpProxy, parsed.hostname, parsed.port or 80)
        self._manager.setProxy(proxy)
        request = QNetworkRequest(QUrl("https://www.gstatic.com/generate_204"))
        request.setTransferTimeout(15000)
        self._reply = self._manager.get(request)
        self._reply.finished.connect(lambda: self._finish(bool(proxy_url)))
        self._deadline.start()

    def _finish(self, proxied: bool) -> None:
        self._deadline.stop()
        reply, self._reply = self._reply, None
        if reply is None:
            return
        ok = reply.error() == QNetworkReply.NetworkError.NoError
        reply.deleteLater()
        if not self._closed:
            name = "代理端点连接及 HTTPS 请求" if proxied else "直连 HTTPS 请求（未使用代理）"
            self.completed.emit(name + ("成功" if ok else "失败"), "info" if ok else "warning")

    def close(self) -> None:
        self._closed = True
        self._deadline.stop()
        if self._reply is not None:
            self._reply.abort()
