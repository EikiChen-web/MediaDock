"""Bounded in-memory application log with mandatory redaction."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, Property, Signal, Slot

from mediadock.core.log_sanitizer import sanitize_log


class LogBuffer(QObject):
    changed = Signal()

    def __init__(self, max_lines: int = 2500, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._max_lines = max(100, int(max_lines))
        self._lines: list[str] = []
        self._verbose = False

    @Property(str, notify=changed)
    def text(self) -> str:
        return "\n".join(self._lines)

    @Property(str, notify=changed)
    def last_line(self) -> str:
        return self._lines[-1] if self._lines else ""

    @Property(bool, notify=changed)
    def verbose(self) -> bool:
        return self._verbose

    @Slot(bool)
    def set_verbose(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._verbose != enabled:
            self._verbose = enabled
            self.changed.emit()

    def append(self, message: str, *, level: str = "info", source: str = "app") -> None:
        cleaned = sanitize_log(message).strip()
        if not cleaned:
            return
        if not self._verbose and level.lower() in {"debug", "verbose", "stdout"}:
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        for line in cleaned.splitlines():
            self._lines.append(f"{stamp}  [{source}] {line}")
        if len(self._lines) > self._max_lines:
            del self._lines[: len(self._lines) - self._max_lines]
        self.changed.emit()

    @Slot()
    def clear(self) -> None:
        if self._lines:
            self._lines.clear()
            self.changed.emit()


__all__ = ["LogBuffer"]
