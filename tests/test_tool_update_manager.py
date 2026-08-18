from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from mediadock.core.process_manager import ProcessSpec
from mediadock.core.tool_update_adapter import (
    DenoUpdateAdapter,
    FFmpegUpdateAdapter,
    YtDlpUpdateAdapter,
    classify_install_source,
    parse_winget_latest_version,
    same_install_directory,
    winget_reports_no_update,
)
from mediadock.models.settings import AppSettings
from mediadock.models.tool_update import ToolInstallSource, ToolUpdateStatus
from mediadock.services.tool_update_service import ToolUpdateService


class FakeProcessManager(QObject):
    rawStdoutLine = Signal(str)
    rawStderrLine = Signal(str)
    stdoutLine = Signal(str)
    stderrLine = Signal(str)
    finished = Signal(int, int)
    failedToStart = Signal(str)
    timedOut = Signal()

    def __init__(self, responder: Callable[[ProcessSpec], tuple[int, str]]) -> None:
        super().__init__()
        self.responder = responder
        self.specs: list[ProcessSpec] = []

    def start_spec(self, spec: ProcessSpec) -> None:
        self.specs.append(spec)
        exit_code, output = self.responder(spec)
        for line in output.splitlines():
            self.rawStdoutLine.emit(line)
            self.stdoutLine.emit(line)
        self.finished.emit(exit_code, 0)

    def close(self) -> None:
        return


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def wait_until(qapp: QApplication, predicate: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 3
    while not predicate() and time.monotonic() < deadline:
        qapp.processEvents()
    assert predicate()


@pytest.mark.parametrize(
    ("adapter", "package_id"),
    [
        (YtDlpUpdateAdapter(), "yt-dlp.yt-dlp"),
        (FFmpegUpdateAdapter(), "Gyan.FFmpeg"),
        (DenoUpdateAdapter(), "DenoLand.Deno"),
    ],
)
def test_winget_update_commands_are_exact_and_never_upgrade_all(
    adapter: object, package_id: str
) -> None:
    spec = adapter.winget_update_spec("winget.exe")  # type: ignore[attr-defined]

    assert spec.program == "winget.exe"
    assert spec.arguments[:4] == ("upgrade", "-e", "--id", package_id)
    assert "--accept-package-agreements" in spec.arguments
    assert "--accept-source-agreements" in spec.arguments
    assert "--disable-interactivity" in spec.arguments
    assert "--all" not in spec.arguments


def test_deno_no_available_upgrade_is_a_normal_result() -> None:
    output = "找不到可用的升级。\n在配置的源中没有较新的程序包版本。"

    assert winget_reports_no_update(output)


def test_winget_available_version_is_parsed() -> None:
    output = "Deno  DenoLand.Deno  2.9.2  2.9.3  winget"
    assert parse_winget_latest_version(output, "2.9.2") == "2.9.3"


def test_winget_show_uses_top_level_version_not_release_note_numbers() -> None:
    output = "已找到 Deno [DenoLand.Deno]\n版本: 2.9.3\n发行说明:\n  bundled minimatch 10.2.5"

    assert parse_winget_latest_version(output, "2.9.3") == "2.9.3"


def test_ffmpeg_build_suffix_is_normalized_for_winget_comparison() -> None:
    adapter = FFmpegUpdateAdapter()
    assert adapter.parse_version("ffmpeg version 8.1.2-full_build-www.gyan.dev") == "8.1.2"


def test_actual_executable_path_must_belong_to_winget_package(
    tmp_path: Path,
) -> None:
    executable = (
        tmp_path
        / "Microsoft"
        / "WinGet"
        / "Packages"
        / "DenoLand.Deno_Microsoft.Winget.Source_8wekyb3d8bbwe"
        / "deno.exe"
    )
    executable.parent.mkdir(parents=True)
    executable.touch()

    source = classify_install_source(
        tool_key="deno",
        executable_path=str(executable),
        configured_path="deno",
        winget_listed=True,
        package_id="DenoLand.Deno",
    )
    unrelated = classify_install_source(
        tool_key="deno",
        executable_path=str(tmp_path / "manual" / "deno.exe"),
        configured_path="deno",
        winget_listed=True,
        package_id="DenoLand.Deno",
    )

    assert source is ToolInstallSource.WINGET
    assert unrelated is ToolInstallSource.STANDALONE_BINARY


def test_custom_ffmpeg_path_is_detected_but_not_reclassified_as_winget(
    tmp_path: Path,
) -> None:
    executable = tmp_path / "manual ffmpeg" / "ffmpeg.exe"
    executable.parent.mkdir()
    executable.touch()

    source = classify_install_source(
        tool_key="ffmpeg",
        executable_path=str(executable),
        configured_path=str(executable),
        winget_listed=True,
        package_id="Gyan.FFmpeg",
    )

    assert source is ToolInstallSource.CUSTOM_PATH


def test_pip_yt_dlp_launcher_uses_its_own_python_environment(tmp_path: Path) -> None:
    scripts = tmp_path / "Python311" / "Scripts"
    scripts.mkdir(parents=True)
    launcher = scripts / "yt-dlp.exe"
    launcher.touch()
    (scripts.parent / "python.exe").touch()

    source = classify_install_source(
        tool_key="yt-dlp",
        executable_path=str(launcher),
        configured_path="yt-dlp",
        winget_listed=False,
        package_id="yt-dlp.yt-dlp",
    )

    assert source is ToolInstallSource.PIP


def test_ffmpeg_and_ffprobe_must_share_install_directory(tmp_path: Path) -> None:
    directory = tmp_path / "ffmpeg" / "bin"
    directory.mkdir(parents=True)
    ffmpeg = directory / "ffmpeg.exe"
    ffprobe = directory / "ffprobe.exe"
    ffmpeg.touch()
    ffprobe.touch()

    assert same_install_directory(str(ffmpeg), str(ffprobe))
    assert not same_install_directory(str(ffmpeg), str(tmp_path / "other" / "ffprobe.exe"))


def test_service_detects_current_deno_as_winget_and_up_to_date(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MEDIADOCK_PROJECT_ROOT", raising=False)
    package_root = (
        tmp_path
        / "Microsoft"
        / "WinGet"
        / "Packages"
        / "DenoLand.Deno_Microsoft.Winget.Source_8wekyb3d8bbwe"
    )
    package_root.mkdir(parents=True)
    deno = package_root / "deno.exe"
    deno.touch()
    yt_dlp = tmp_path / "yt-dlp.exe"
    yt_dlp.touch()
    ffmpeg = tmp_path / "ffmpeg.exe"
    ffprobe = tmp_path / "ffprobe.exe"
    ffmpeg.touch()
    ffprobe.touch()
    winget = tmp_path / "winget.exe"
    winget.touch()
    paths = {
        "winget": str(winget),
        "yt-dlp": str(yt_dlp),
        "ffmpeg": str(ffmpeg),
        "ffprobe": str(ffprobe),
        "deno": str(deno),
    }

    def respond(spec: ProcessSpec) -> tuple[int, str]:
        if spec.program == str(deno) and spec.arguments == ("--version",):
            return 0, "deno 2.9.3 (stable, release, x86_64-pc-windows-msvc)"
        if spec.arguments[:4] == ("list", "-e", "--id", "DenoLand.Deno"):
            return 0, "Deno  DenoLand.Deno  2.9.3  winget"
        if spec.arguments[:4] == ("show", "-e", "--id", "DenoLand.Deno"):
            return 0, "版本: 2.9.3"
        if spec.arguments == ("--version",):
            return 0, "2026.07.18"
        if spec.arguments == ("-version",):
            return 0, "ffmpeg version 7.1.1"
        if spec.arguments and spec.arguments[0] == "list":
            return 1, "No installed package found matching input criteria."
        raise AssertionError(spec)

    manager = FakeProcessManager(respond)
    service = ToolUpdateService(
        lambda: AppSettings(),
        process_manager=manager,
        path_resolver=lambda name: paths.get(name),
    )
    service.detectAll()
    wait_until(qapp, lambda: not service.busy)

    deno_info = next(item for item in service.tools if item["key"] == "deno")
    assert deno_info["installSource"] == "winget"
    assert deno_info["version"] == "2.9.3"
    assert deno_info["latestVersion"] == "2.9.3"
    assert deno_info["status"] == "up_to_date"


def test_project_local_tools_never_enqueue_winget(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "MediaDock"
    paths = {
        "yt-dlp": root / "tools" / "yt-dlp" / "yt-dlp.exe",
        "ffmpeg": root / "tools" / "ffmpeg" / "ffmpeg.exe",
        "ffprobe": root / "tools" / "ffmpeg" / "ffprobe.exe",
        "deno": root / "tools" / "deno" / "deno.exe",
        "winget": tmp_path / "system" / "winget.exe",
    }
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setenv("MEDIADOCK_PROJECT_ROOT", str(root))

    def respond(spec: ProcessSpec) -> tuple[int, str]:
        assert spec.program != str(paths["winget"])
        if spec.arguments == ("--version",):
            return 0, "2026.07.04" if "yt-dlp" in spec.program else "deno 2.9.5 (stable)"
        if spec.arguments == ("-version",):
            return 0, "ffmpeg version 9.0.1"
        raise AssertionError(spec)

    manager = FakeProcessManager(respond)
    service = ToolUpdateService(
        lambda: AppSettings(),
        process_manager=manager,
        path_resolver=lambda name: str(paths[name]) if name in paths else None,
    )
    service.detectAll()
    wait_until(qapp, lambda: not service.busy)

    assert all(
        item["installSource"] == "project_local"
        and item["installSourceLabel"] == "项目本地工具"
        and item["canUpdate"] is False
        for item in service.tools
    )
    assert not [spec for spec in manager.specs if "winget" in spec.program.lower()]


def test_running_media_task_blocks_component_update(qapp: QApplication) -> None:
    manager = FakeProcessManager(lambda _spec: (0, ""))
    service = ToolUpdateService(
        lambda: AppSettings(),
        busy_provider=lambda: True,
        process_manager=manager,
        path_resolver=lambda _name: "winget.exe",
    )
    record = service._records["deno"]
    record.source = ToolInstallSource.WINGET
    record.status = ToolUpdateStatus.UPDATE_AVAILABLE

    service.updateTool("deno")
    qapp.processEvents()

    assert record.status is ToolUpdateStatus.IN_USE
    assert not manager.specs


def test_winget_one_click_update_revalidates_deno_version(
    qapp: QApplication, tmp_path: Path
) -> None:
    winget = tmp_path / "winget.exe"
    deno = tmp_path / "deno.exe"
    winget.touch()
    deno.touch()

    def respond(spec: ProcessSpec) -> tuple[int, str]:
        if spec.program == str(winget):
            assert spec.arguments[:4] == (
                "upgrade",
                "-e",
                "--id",
                "DenoLand.Deno",
            )
            return 0, "Successfully installed"
        if spec.program == str(deno):
            return 0, "deno 2.9.4 (stable, release, x86_64-pc-windows-msvc)"
        raise AssertionError(spec)

    manager = FakeProcessManager(respond)
    service = ToolUpdateService(
        lambda: AppSettings(),
        process_manager=manager,
        path_resolver=lambda name: str(winget) if name == "winget" else None,
    )
    record = service._records["deno"]
    record.path = str(deno)
    record.version = "2.9.3"
    record.latest_version = "2.9.4"
    record.source = ToolInstallSource.WINGET
    record.status = ToolUpdateStatus.UPDATE_AVAILABLE

    service.updateTool("deno")
    wait_until(qapp, lambda: not service.busy)

    assert record.version == "2.9.4"
    assert record.status is ToolUpdateStatus.UPDATE_SUCCESS
    assert len(manager.specs) == 2


def test_invalid_custom_path_falls_back_to_normal_path_lookup(tmp_path: Path) -> None:
    fallback = tmp_path / "yt-dlp.exe"
    fallback.touch()
    manager = FakeProcessManager(lambda _spec: (0, ""))
    service = ToolUpdateService(
        lambda: AppSettings(),
        process_manager=manager,
        path_resolver=lambda name: str(fallback) if name == "yt-dlp" else None,
    )

    path, secondary, used_custom = service._resolve_tool_paths(
        YtDlpUpdateAdapter(), str(tmp_path / "missing" / "custom.exe")
    )

    assert path == str(fallback)
    assert secondary == ""
    assert used_custom is False


def test_update_log_redacts_environment_secrets(qapp: QApplication) -> None:
    manager = FakeProcessManager(lambda _spec: (0, ""))
    service = ToolUpdateService(
        lambda: AppSettings(), process_manager=manager
    )

    service._append_log(
        "API_KEY=super-secret GITHUB_TOKEN=abc --cookies C:\\private\\cookies.txt "
        "http://user:password@127.0.0.1:7897"
    )
    qapp.processEvents()

    assert "super-secret" not in service.logText
    assert "GITHUB_TOKEN=abc" not in service.logText
    assert "cookies.txt" not in service.logText
    assert "user:password" not in service.logText
    assert "[REDACTED]" in service.logText
