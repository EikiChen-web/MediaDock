"""Shell-free command policy and parsers for external media tools."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from mediadock.core.process_manager import ProcessSpec
from mediadock.core.tool_resolver import is_project_local_tool_path
from mediadock.models.tool_update import ToolInstallSource


_WINGET_UPDATE_FLAGS = (
    "--accept-package-agreements",
    "--accept-source-agreements",
    "--disable-interactivity",
)
_NO_UPDATE_MARKERS = (
    "找不到可用的升级",
    "没有可用的升级",
    "no available upgrade found",
    "no applicable upgrade found",
    "no newer package versions are available",
)
_VERSION_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+){1,3}(?:[-+][0-9A-Za-z.-]+)?)")
_WINGET_VERSION_FIELD_RE = re.compile(
    r"(?im)^\s*(?:版本|version)\s*:\s*([^\s]+)\s*$"
)


@dataclass(frozen=True)
class ToolUpdateAdapter:
    key: str
    name: str
    package_id: str
    executable_name: str
    version_arguments: tuple[str, ...]

    def version_spec(self, executable: str) -> ProcessSpec:
        return ProcessSpec.create(
            executable, self.version_arguments, timeout_ms=15_000
        )

    def winget_list_spec(self, winget: str) -> ProcessSpec:
        return ProcessSpec.create(
            winget,
            ("list", "-e", "--id", self.package_id),
            timeout_ms=30_000,
        )

    def winget_check_spec(self, winget: str) -> ProcessSpec:
        return ProcessSpec.create(
            winget,
            ("show", "-e", "--id", self.package_id, "--disable-interactivity"),
            timeout_ms=45_000,
        )

    def winget_update_spec(self, winget: str) -> ProcessSpec:
        return ProcessSpec.create(
            winget,
            (
                "upgrade",
                "-e",
                "--id",
                self.package_id,
                *_WINGET_UPDATE_FLAGS,
            ),
            timeout_ms=15 * 60_000,
        )

    def parse_version(self, output: str) -> str:
        match = _VERSION_RE.search(output)
        return match.group(1) if match else ""

    def verification_specs(
        self, executable: str, secondary: str = ""
    ) -> tuple[tuple[str, ProcessSpec], ...]:
        return (("version", self.version_spec(executable)),)


class YtDlpUpdateAdapter(ToolUpdateAdapter):
    def __init__(self) -> None:
        super().__init__(
            "yt-dlp", "yt-dlp", "yt-dlp.yt-dlp", "yt-dlp", ("--version",)
        )

    def verification_specs(
        self, executable: str, secondary: str = ""
    ) -> tuple[tuple[str, ProcessSpec], ...]:
        return (
            ("version", self.version_spec(executable)),
            (
                "verbose",
                ProcessSpec.create(executable, ("-v",), timeout_ms=20_000),
            ),
        )


class FFmpegUpdateAdapter(ToolUpdateAdapter):
    def __init__(self) -> None:
        super().__init__(
            "ffmpeg", "FFmpeg / ffprobe", "Gyan.FFmpeg", "ffmpeg", ("-version",)
        )

    def verification_specs(
        self, executable: str, secondary: str = ""
    ) -> tuple[tuple[str, ProcessSpec], ...]:
        specs: list[tuple[str, ProcessSpec]] = [
            ("version", self.version_spec(executable))
        ]
        if secondary:
            specs.append(
                (
                    "secondary_version",
                    ProcessSpec.create(secondary, ("-version",), timeout_ms=15_000),
                )
            )
        return tuple(specs)

    def parse_version(self, output: str) -> str:
        match = re.search(
            r"(?i)ff(?:mpeg|probe)\s+version\s+(\d+(?:\.\d+){1,3})",
            output,
        )
        return match.group(1) if match else ""


class DenoUpdateAdapter(ToolUpdateAdapter):
    def __init__(self) -> None:
        super().__init__(
            "deno", "Deno", "DenoLand.Deno", "deno", ("--version",)
        )


def default_tool_adapters() -> tuple[ToolUpdateAdapter, ...]:
    return (YtDlpUpdateAdapter(), FFmpegUpdateAdapter(), DenoUpdateAdapter())


def winget_package_is_listed(output: str, package_id: str) -> bool:
    text = output.lower()
    if "no installed package found" in text or "找不到与输入条件匹配的已安装程序包" in text:
        return False
    return package_id.lower() in text


def winget_reports_no_update(output: str) -> bool:
    text = output.lower()
    return any(marker in text for marker in _NO_UPDATE_MARKERS)


def parse_winget_latest_version(output: str, current_version: str = "") -> str:
    match = _WINGET_VERSION_FIELD_RE.search(output)
    if match:
        return match.group(1).strip()
    # Compact table output used by some WinGet versions and test doubles.
    versions = _VERSION_RE.findall(output)
    candidates = [value for value in versions if value != current_version]
    return candidates[-1] if candidates else (versions[-1] if versions else "")


def classify_install_source(
    *,
    tool_key: str,
    executable_path: str,
    configured_path: str,
    winget_listed: bool,
    package_id: str,
) -> ToolInstallSource:
    """Classify the executable actually in use, not merely an installed package."""

    path = Path(executable_path)
    if is_project_local_tool_path(tool_key, executable_path):
        return ToolInstallSource.PROJECT_LOCAL
    try:
        canonical = str(path.resolve(strict=False)).lower()
    except OSError:
        canonical = str(path.absolute()).lower()
    package_token = package_id.lower()
    if (
        winget_listed
        and "\\microsoft\\winget\\packages\\" in canonical
        and package_token in canonical
    ):
        return ToolInstallSource.WINGET

    configured = configured_path.strip().strip('"')
    default_names = {"", tool_key, f"{tool_key}.exe"}
    if configured.lower() not in default_names:
        return ToolInstallSource.CUSTOM_PATH

    if tool_key == "yt-dlp" and path.parent.name.lower() == "scripts":
        python = path.parent.parent / "python.exe"
        if python.is_file():
            return ToolInstallSource.PIP
    if tool_key in {"yt-dlp", "deno", "ffmpeg"}:
        return ToolInstallSource.STANDALONE_BINARY
    return ToolInstallSource.UNKNOWN


def same_install_directory(first: str, second: str) -> bool:
    if not first or not second:
        return False
    try:
        left = str(Path(first).resolve(strict=False).parent).casefold()
        right = str(Path(second).resolve(strict=False).parent).casefold()
    except OSError:
        return False
    return left == right


__all__ = [
    "DenoUpdateAdapter",
    "FFmpegUpdateAdapter",
    "ToolUpdateAdapter",
    "YtDlpUpdateAdapter",
    "classify_install_source",
    "default_tool_adapters",
    "parse_winget_latest_version",
    "same_install_directory",
    "winget_package_is_listed",
    "winget_reports_no_update",
]
