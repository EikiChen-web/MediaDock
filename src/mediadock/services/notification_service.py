"""Small, optional wrapper around desktop notifications."""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any


class NotificationService:
    """Show non-blocking notifications when a Qt tray icon is available.

    PySide6 is imported lazily so core tests and headless tools can use the
    service without initializing a GUI application.
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        tray_icon: Any | None = None,
        fallback: Callable[[str, str, str], None] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.enabled = enabled
        self.tray_icon = tray_icon
        self.fallback = fallback
        self.logger = logger or logging.getLogger("mediadock.notifications")

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def set_tray_icon(self, tray_icon: Any | None) -> None:
        self.tray_icon = tray_icon

    def notify(
        self,
        title: str,
        message: str,
        *,
        level: str = "info",
        timeout_ms: int = 5000,
    ) -> bool:
        if not self.enabled:
            return False
        if self.tray_icon is not None and hasattr(self.tray_icon, "showMessage"):
            icon = self._qt_icon(level)
            try:
                if icon is None:
                    self.tray_icon.showMessage(title, message, msecs=timeout_ms)
                else:
                    self.tray_icon.showMessage(title, message, icon, timeout_ms)
                return True
            except (RuntimeError, TypeError):
                self.logger.debug("Unable to show tray notification", exc_info=True)
        if self.fallback is not None:
            try:
                self.fallback(title, message, level)
                return True
            except Exception:
                self.logger.debug("Notification fallback failed", exc_info=True)
        return False

    @staticmethod
    def _qt_icon(level: str) -> Any | None:
        try:
            from PySide6.QtWidgets import QSystemTrayIcon
        except ImportError:
            return None
        return {
            "info": QSystemTrayIcon.MessageIcon.Information,
            "success": QSystemTrayIcon.MessageIcon.Information,
            "warning": QSystemTrayIcon.MessageIcon.Warning,
            "error": QSystemTrayIcon.MessageIcon.Critical,
        }.get(level.lower(), QSystemTrayIcon.MessageIcon.NoIcon)

    def download_completed(self, title: str, output_path: str = "") -> bool:
        detail = f"{title}\n{output_path}" if output_path else title
        return self.notify("下载完成", detail, level="success")

    def download_failed(self, title: str, reason: str) -> bool:
        detail = f"{title}\n{reason}" if reason else title
        return self.notify("下载失败", detail, level="error")


__all__ = ["NotificationService"]
