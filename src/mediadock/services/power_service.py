"""Windows display/system wake lock used while downloads are active."""

from __future__ import annotations

import ctypes
import os


ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


class KeepAwakeService:
    """Apply and release a process-local Windows execution-state request."""

    def __init__(self) -> None:
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def set_active(self, active: bool) -> bool:
        active = bool(active)
        if active == self._active:
            return True
        if os.name != "nt":
            self._active = active
            return True
        flags = ES_CONTINUOUS
        if active:
            flags |= ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
        try:
            result = ctypes.windll.kernel32.SetThreadExecutionState(flags)
        except (AttributeError, OSError):
            return False
        if not result:
            return False
        self._active = active
        return True

    def close(self) -> None:
        self.set_active(False)


__all__ = ["KeepAwakeService"]
