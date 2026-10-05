"""Resolve MediaDock media tools from explicit and application-owned roots."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import os
from pathlib import Path
import shutil
import sys
from typing import Callable, Mapping


PROJECT_ROOT_ENV = "MEDIADOCK_PROJECT_ROOT"


def application_tool_root(qt_application_dir: str | None) -> Path | None:
    """Sidecars live beside the launched EXE, outside Nuitka's onefile payload."""
    if "__compiled__" in globals():
        return Path(sys.argv[0]).resolve().parent
    return Path(qt_application_dir) if qt_application_dir else None

_LOCAL_TOOL_PATHS = {
    "aria2": Path("tools") / "aria2" / "aria2c.exe",
    "yt-dlp": Path("tools") / "yt-dlp" / "yt-dlp.exe",
    "ffmpeg": Path("tools") / "ffmpeg" / "ffmpeg.exe",
    "ffprobe": Path("tools") / "ffmpeg" / "ffprobe.exe",
    "deno": Path("tools") / "deno" / "deno.exe",
}

_EXECUTABLE_NAMES = {
    "aria2": "aria2c",
    "yt-dlp": "yt-dlp",
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffprobe",
    "deno": "deno",
}


class ToolSource(str, Enum):
    """The resolution layer that owns or selected a media-tool executable."""

    USER_EXPLICIT = "user_explicit"
    BUNDLED = "bundled"
    USER_LOCAL = "user_local"
    PROJECT_LOCAL = "project_local"
    SYSTEM_PATH = "system_path"


@dataclass(frozen=True, slots=True)
class ResolvedTool:
    """An absolute executable path paired with its deterministic source layer."""

    key: str
    path: str
    source: ToolSource

    @property
    def scope(self) -> ToolSource:
        """Compatibility alias for callers that describe the source as scope."""

        return self.source


def development_project_root(
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    """Return the explicit absolute development root, if isolation is active."""

    source = os.environ if environ is None else environ
    raw = str(source.get(PROJECT_ROOT_ENV, "")).strip().strip('"')
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        return None
    try:
        return path.resolve(strict=False)
    except OSError:
        return path.absolute()


def project_local_tool_path(
    tool_key: str,
    *,
    project_root: Path | None = None,
) -> Path | None:
    """Return the expected project-local executable path without probing PATH."""

    relative = _LOCAL_TOOL_PATHS.get(str(tool_key).lower())
    root = project_root or development_project_root()
    if relative is None or root is None:
        return None
    return root / relative


def _default_user_data_directory(
    environ: Mapping[str, str] | None = None,
) -> Path:
    source = os.environ if environ is None else environ
    override = str(source.get("MEDIADOCK_DATA_DIR", "")).strip().strip('"')
    if override:
        return Path(override).expanduser()
    base = str(source.get("LOCALAPPDATA") or source.get("APPDATA") or "").strip()
    if base:
        return Path(base).expanduser() / "MediaDock"
    return Path.home() / "AppData" / "Local" / "MediaDock"


def _canonical(path: Path) -> Path:
    try:
        return path.resolve(strict=False)
    except OSError:
        return path.absolute()


def _absolute_configured_candidate(tool_key: str, configured: str) -> Path | None:
    raw = str(configured or "").strip().strip('"')
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        return None
    executable_name = _EXECUTABLE_NAMES.get(tool_key, tool_key)
    if path.is_dir():
        return path / f"{executable_name}.exe"
    if tool_key == "ffprobe" and path.stem.casefold() == "ffmpeg":
        return path.with_name("ffprobe.exe")
    if tool_key == "ffmpeg" and path.stem.casefold() == "ffprobe":
        return path.with_name("ffmpeg.exe")
    return path


class ToolResolver:
    """Resolve tools using the fixed MediaDock release priority.

    The caller injects the directory containing ``MediaDock.exe``.  Keeping
    that path explicit avoids confusing Nuitka's payload ``__file__`` location
    with the directory that owns the external bundled tools.
    """

    def __init__(
        self,
        *,
        application_dir: str | Path | None = None,
        user_data_dir: str | Path | None = None,
        project_root: str | Path | None = None,
        environ: Mapping[str, str] | None = None,
        path_resolver: Callable[[str], str | None] | None = None,
    ) -> None:
        self.application_dir = self._root(application_dir)
        self.user_data_dir = self._root(
            user_data_dir if user_data_dir is not None else _default_user_data_directory(environ)
        )
        selected_project_root = (
            project_root
            if project_root is not None
            else development_project_root(environ)
        )
        if "__compiled__" in globals():
            selected_project_root = None
        self.project_root = self._root(selected_project_root)
        self._path_resolver = path_resolver or shutil.which

    @staticmethod
    def _root(value: str | Path | None) -> Path | None:
        if value is None:
            return None
        try:
            path = Path(value).expanduser()
        except (OSError, TypeError, ValueError):
            return None
        if not path.is_absolute():
            return None
        return _canonical(path)

    @staticmethod
    def _resolved(
        key: str, candidate: Path | None, source: ToolSource
    ) -> ResolvedTool | None:
        if candidate is None:
            return None
        try:
            if not candidate.is_file():
                return None
        except OSError:
            return None
        return ResolvedTool(key, str(_canonical(candidate)), source)

    def _root_candidate(self, key: str, root: Path | None) -> Path | None:
        relative = _LOCAL_TOOL_PATHS.get(key)
        if root is None or relative is None:
            return None
        return root / relative

    def _system_candidate(self, key: str, configured: str) -> ResolvedTool | None:
        raw = str(configured or "").strip().strip('"')
        default_name = _EXECUTABLE_NAMES.get(key, key)
        lookup = raw if raw and not Path(raw).expanduser().is_absolute() else default_name
        lookups = (lookup, default_name) if lookup != default_name else (default_name,)
        for name in lookups:
            resolved = self._path_resolver(name)
            if not resolved:
                continue
            tool = self._resolved(key, Path(resolved), ToolSource.SYSTEM_PATH)
            if tool is not None:
                return tool
        return None

    @staticmethod
    def _same_directory(first: ResolvedTool, second: ResolvedTool) -> bool:
        first_path = os.path.normcase(str(_canonical(Path(first.path))))
        second_path = os.path.normcase(str(_canonical(Path(second.path))))
        if first_path == second_path:
            return False
        first_parent = os.path.normcase(str(_canonical(Path(first.path).parent)))
        second_parent = os.path.normcase(str(_canonical(Path(second.path).parent)))
        return first_parent == second_parent

    def _resolved_ffmpeg_pair(
        self,
        ffmpeg_candidate: Path | None,
        ffprobe_candidate: Path | None,
        source: ToolSource,
    ) -> dict[str, ResolvedTool] | None:
        ffmpeg = self._resolved("ffmpeg", ffmpeg_candidate, source)
        ffprobe = self._resolved("ffprobe", ffprobe_candidate, source)
        if ffmpeg is None or ffprobe is None or not self._same_directory(ffmpeg, ffprobe):
            return None
        return {"ffmpeg": ffmpeg, "ffprobe": ffprobe}

    def _system_ffmpeg_pair(self, configured: str) -> dict[str, ResolvedTool] | None:
        raw = str(configured or "").strip().strip('"')
        ffmpeg_lookup = raw if raw and not Path(raw).expanduser().is_absolute() else "ffmpeg"
        ffmpeg_path = self._path_resolver(ffmpeg_lookup)
        if not ffmpeg_path and ffmpeg_lookup != "ffmpeg":
            ffmpeg_path = self._path_resolver("ffmpeg")
        ffprobe_path = self._path_resolver("ffprobe")
        return self._resolved_ffmpeg_pair(
            Path(ffmpeg_path) if ffmpeg_path else None,
            Path(ffprobe_path) if ffprobe_path else None,
            ToolSource.SYSTEM_PATH,
        )

    def resolve_ffmpeg_pair(self, configured: str = "") -> dict[str, ResolvedTool] | None:
        """Resolve FFmpeg and ffprobe together from one source and directory."""

        candidates = (
            (
                _absolute_configured_candidate("ffmpeg", configured),
                _absolute_configured_candidate("ffprobe", configured),
                ToolSource.USER_EXPLICIT,
            ),
            (
                self._root_candidate("ffmpeg", self.application_dir),
                self._root_candidate("ffprobe", self.application_dir),
                ToolSource.BUNDLED,
            ),
            (
                self._root_candidate("ffmpeg", self.user_data_dir),
                self._root_candidate("ffprobe", self.user_data_dir),
                ToolSource.USER_LOCAL,
            ),
            (
                self._root_candidate("ffmpeg", self.project_root),
                self._root_candidate("ffprobe", self.project_root),
                ToolSource.PROJECT_LOCAL,
            ),
        )
        for ffmpeg_candidate, ffprobe_candidate, source in candidates:
            resolved = self._resolved_ffmpeg_pair(
                ffmpeg_candidate, ffprobe_candidate, source
            )
            if resolved is not None:
                return resolved
        return self._system_ffmpeg_pair(configured)

    def resolve(self, tool_key: str, configured: str = "") -> ResolvedTool | None:
        """Return the first existing candidate in the approved priority order."""

        key = str(tool_key).lower()
        if key in {"ffmpeg", "ffprobe"}:
            pair = self.resolve_ffmpeg_pair(configured)
            return pair[key] if pair is not None else None
        candidates = (
            (
                _absolute_configured_candidate(key, configured),
                ToolSource.USER_EXPLICIT,
            ),
            (
                self._root_candidate(key, self.application_dir),
                ToolSource.BUNDLED,
            ),
            (
                self._root_candidate(key, self.user_data_dir),
                ToolSource.USER_LOCAL,
            ),
            (
                self._root_candidate(key, self.project_root),
                ToolSource.PROJECT_LOCAL,
            ),
        )
        for candidate, source in candidates:
            if key == "aria2" and source is ToolSource.USER_EXPLICIT:
                continue
            resolved = self._resolved(key, candidate, source)
            if resolved is not None:
                return resolved
        return None if key == "aria2" else self._system_candidate(key, configured)

    def resolve_many(
        self, configured: Mapping[str, str]
    ) -> dict[str, ResolvedTool | None]:
        """Resolve a snapshot of tool configuration with one shared policy."""

        ffmpeg_pair = self.resolve_ffmpeg_pair(
            configured.get("ffmpeg", "") or configured.get("ffprobe", "")
        )
        return {
            "yt-dlp": self.resolve("yt-dlp", configured.get("yt-dlp", "")),
            "ffmpeg": ffmpeg_pair["ffmpeg"] if ffmpeg_pair is not None else None,
            "ffprobe": ffmpeg_pair["ffprobe"] if ffmpeg_pair is not None else None,
            "deno": self.resolve("deno", configured.get("deno", "")),
        }


def resolve_tool_path(
    tool_key: str,
    configured: str = "",
    *,
    path_resolver: Callable[[str], str | None] | None = None,
) -> str:
    """Compatibility wrapper returning only the resolved absolute path.

    Only an existing file is returned.  Callers that need a launch-time error
    may retain their configured command name when this function returns empty.
    """

    resolved = ToolResolver(path_resolver=path_resolver).resolve(tool_key, configured)
    return resolved.path if resolved is not None else ""


def is_project_local_tool_path(tool_key: str, executable_path: str) -> bool:
    """Return whether the executable is the declared project-local tool."""

    expected = project_local_tool_path(tool_key)
    if expected is None or not executable_path:
        return False
    try:
        return os.path.normcase(str(_canonical(Path(executable_path)))) == os.path.normcase(
            str(_canonical(expected))
        )
    except (OSError, ValueError):
        return False


__all__ = [
    "PROJECT_ROOT_ENV",
    "application_tool_root",
    "ResolvedTool",
    "ToolResolver",
    "ToolSource",
    "development_project_root",
    "is_project_local_tool_path",
    "project_local_tool_path",
    "resolve_tool_path",
]
