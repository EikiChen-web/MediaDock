"""Non-fatal first-run environment diagnostics."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from urllib.parse import urlsplit
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

from mediadock.core.network_checker import NetworkChecker, is_loopback_host
from mediadock.core.tool_resolver import ResolvedTool, ToolResolver
from mediadock.models.settings import default_download_directory


_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class SystemDiagnostics(QObject):
    """Check local dependencies off the UI thread and emit a JSON-safe result."""

    completed = Signal(dict)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        tool_resolver: ToolResolver | None = None,
    ) -> None:
        super().__init__(parent)
        self._running = False
        self._tool_resolver = tool_resolver or ToolResolver()

    @Slot(dict)
    def run(self, settings: dict[str, Any]) -> None:
        if self._running:
            return
        self._running = True
        snapshot = dict(settings)
        threading.Thread(
            target=self._collect_and_emit,
            args=(snapshot,),
            name="MediaDockDiagnostics",
            daemon=True,
        ).start()

    def _collect_and_emit(self, settings: dict[str, Any]) -> None:
        try:
            result = self.collect(settings, tool_resolver=self._tool_resolver)
        except Exception as exc:  # Diagnostics must never take the app down.
            result = {
                "ok": False,
                "summary": f"环境检测失败：{type(exc).__name__}",
                "tools": {},
                "proxy_available": False,
                "download_writable": False,
                "disk_free": "未知",
            }
        self._running = False
        self.completed.emit(result)

    @staticmethod
    def _probe(tool: ResolvedTool | None, arguments: list[str]) -> dict[str, Any]:
        if tool is None:
            return {
                "available": False,
                "path": "",
                "version": "",
                "hint": "未找到可执行文件",
                "source": "",
            }
        path = tool.path
        try:
            proc = subprocess.run(
                [path, *arguments],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=6,
                shell=False,
                creationflags=_NO_WINDOW,
            )
            output = (proc.stdout or proc.stderr or "").splitlines()
            return {
                "available": proc.returncode == 0,
                "path": path,
                "version": output[0].strip() if output else "",
                "hint": "" if proc.returncode == 0 else f"退出码 {proc.returncode}",
                "source": tool.source.value,
            }
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {
                "available": False,
                "path": path,
                "version": "",
                "hint": "无法执行或检测超时" if isinstance(exc, subprocess.TimeoutExpired) else str(exc),
                "source": tool.source.value,
            }

    @staticmethod
    def _proxy_available(proxy_url: str, timeout: float = 0.7) -> bool | None:
        # Startup diagnostics must never contact an arbitrary remote host.  The
        # shared checker accepts loopback only; remote proxy connectivity is an
        # explicit, user-triggered action in the settings page.
        try:
            host = urlsplit(proxy_url).hostname or ""
        except ValueError:
            return False
        if host and not is_loopback_host(host):
            return None
        return NetworkChecker(timeout).check_proxy(proxy_url).available

    @staticmethod
    def _directory_status(raw_path: str) -> tuple[bool, str]:
        try:
            text = str(raw_path or "").strip()
            if not text or "\x00" in text:
                return False, "未知"
            path = Path(text).expanduser()
        except (OSError, RuntimeError, TypeError, ValueError):
            return False, "未知"
        if not path.is_dir():
            return False, "未知"
        try:
            with tempfile.NamedTemporaryFile(prefix=".mediadock-write-test-", dir=path, delete=True):
                pass
            free = shutil.disk_usage(path).free
            return True, _format_bytes(free)
        except OSError:
            return False, "未知"

    @staticmethod
    def _nearest_existing_directory(raw_path: str) -> Path | None:
        """Return the closest existing directory without touching the filesystem."""

        try:
            text = str(raw_path or "").strip()
            if not text or "\x00" in text:
                return None
            candidate = Path(text).expanduser()
            while True:
                if candidate.is_dir():
                    return candidate
                parent = candidate.parent
                if parent == candidate:
                    return None
                candidate = parent
        except (OSError, RuntimeError, TypeError, ValueError):
            return None

    @classmethod
    def free_space_text(cls, raw_path: str) -> str:
        """Read free space for a path or its nearest existing parent safely."""

        path = cls._nearest_existing_directory(raw_path)
        if path is None:
            return "未知"
        try:
            return _format_bytes(shutil.disk_usage(path).free)
        except (AttributeError, OSError, TypeError, ValueError):
            return "未知"

    @classmethod
    def collect(
        cls,
        settings: dict[str, Any],
        *,
        tool_resolver: ToolResolver | None = None,
    ) -> dict[str, Any]:
        resolver = tool_resolver or ToolResolver()
        ffmpeg_config = settings.get("ffmpegPath", "")
        resolved = resolver.resolve_many(
            {
                "yt-dlp": settings.get("ytDlpPath", ""),
                "ffmpeg": ffmpeg_config,
                "ffprobe": ffmpeg_config,
                "deno": settings.get("denoPath", ""),
            }
        )
        tools = {
            "yt-dlp": cls._probe(resolved["yt-dlp"], ["--version"]),
            "ffmpeg": cls._probe(resolved["ffmpeg"], ["-version"]),
            "ffprobe": cls._probe(resolved["ffprobe"], ["-version"]),
            "deno": cls._probe(resolved["deno"], ["--version"]),
            "aria2": cls._probe(resolver.resolve("aria2"), ["--version"]),
        }
        if tools["aria2"]["available"] and tools["aria2"]["version"] != "aria2 version 1.37.0":
            tools["aria2"].update(available=False, hint="需要 aria2 1.37.0")
        proxy_ok = cls._proxy_available(settings.get("proxyUrl", "http://127.0.0.1:7897"))
        default_dir = settings.get("downloadDirectory", default_download_directory())
        writable, disk_free = cls._directory_status(default_dir)
        directories: dict[str, dict[str, Any]] = {}
        for workspace, keys in (
            ("video", ("videoDownloadDirectory", "videoDirectory")),
            ("http", ("fileDownloadDirectory", "fileDirectory")),
            ("bt", ("btDownloadDirectory", "btDirectory")),
        ):
            target = next((str(settings[k]) for k in keys if settings.get(k)), str(default_dir))
            ws_writable, ws_free = cls._directory_status(target)
            directories[workspace] = {"path": target, "writable": ws_writable, "disk_free": ws_free}
        missing = [name for name, probe in tools.items() if name != "aria2" and not probe["available"]]
        problems: list[str] = []
        if missing:
            problems.append("缺少 " + "、".join(missing))
        if proxy_ok is False and settings.get("defaultRoute", "proxy") == "proxy":
            problems.append("代理端口不可用")
        if not writable:
            problems.append("下载目录不存在或不可写")
        from mediadock.version import APP_VERSION
        return {
            "app_version": APP_VERSION,
            "ok": not missing and writable,
            "summary": "；".join(problems) if problems else "本机工具与下载目录检测正常",
            "tools": tools,
            "proxy_available": proxy_ok,
            "download_writable": writable,
            "disk_free": disk_free,
            "directories": directories,
        }


def _format_bytes(value: int | float | None) -> str:
    if value is None:
        return "未知"
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return "未知"


__all__ = ["SystemDiagnostics"]
