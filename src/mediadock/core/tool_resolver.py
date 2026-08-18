"""Resolve MediaDock media tools without coupling releases to the source tree.

Development isolation is activated only by ``MEDIADOCK_PROJECT_ROOT``.  Normal
installed builds therefore keep their existing configured-path/PATH behaviour.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import Callable, Mapping


PROJECT_ROOT_ENV = "MEDIADOCK_PROJECT_ROOT"

_LOCAL_TOOL_PATHS = {
    "yt-dlp": Path("tools") / "yt-dlp" / "yt-dlp.exe",
    "ffmpeg": Path("tools") / "ffmpeg" / "ffmpeg.exe",
    "ffprobe": Path("tools") / "ffmpeg" / "ffprobe.exe",
    "deno": Path("tools") / "deno" / "deno.exe",
}

_EXECUTABLE_NAMES = {
    "yt-dlp": "yt-dlp",
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffprobe",
    "deno": "deno",
}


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


def resolve_tool_path(
    tool_key: str,
    configured: str = "",
    *,
    path_resolver: Callable[[str], str | None] | None = None,
) -> str:
    """Resolve absolute configuration, project-local binary, then PATH.

    Only an existing file is returned.  Callers that need a launch-time error
    may retain their configured command name when this function returns empty.
    """

    key = str(tool_key).lower()
    explicit = _absolute_configured_candidate(key, configured)
    if explicit is not None and explicit.is_file():
        return str(_canonical(explicit))

    local = project_local_tool_path(key)
    if local is not None and local.is_file():
        return str(_canonical(local))

    resolver = path_resolver or shutil.which
    raw = str(configured or "").strip().strip('"')
    default_name = _EXECUTABLE_NAMES.get(key, key)
    lookup = raw if raw and not Path(raw).expanduser().is_absolute() else default_name
    resolved = resolver(lookup) or (resolver(default_name) if lookup != default_name else None)
    return str(_canonical(Path(resolved))) if resolved else ""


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
    "development_project_root",
    "is_project_local_tool_path",
    "project_local_tool_path",
    "resolve_tool_path",
]
