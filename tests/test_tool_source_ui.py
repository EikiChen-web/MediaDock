from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtWidgets import QApplication

from mediadock.core.process_manager import ProcessSpec
from mediadock.core.github_tool_update_provider import GitHubYtDlpUpdateProvider
from mediadock.core.tool_resolver import ToolResolver, ToolSource
from mediadock.models.settings import AppSettings
from mediadock.models.tool_update import ToolInfo
from mediadock.services.tool_update_service import ToolUpdateService
from mediadock.ui.backend import AppBackend


class _FakeProcessManager(QObject):
    rawStdoutLine = Signal(str)
    rawStderrLine = Signal(str)
    stdoutLine = Signal(str)
    stderrLine = Signal(str)
    finished = Signal(int, int)
    failedToStart = Signal(str)
    timedOut = Signal()

    def __init__(self, responder: Callable[[ProcessSpec], tuple[int, str]]) -> None:
        super().__init__()
        self._responder = responder
        self.specs: list[ProcessSpec] = []

    def start_spec(self, spec: ProcessSpec) -> None:
        self.specs.append(spec)
        exit_code, output = self._responder(spec)
        for line in output.splitlines():
            self.rawStdoutLine.emit(line)
            self.stdoutLine.emit(line)
        self.finished.emit(exit_code, 0)

    def close(self) -> None:
        return


def _replace_manager(service: ToolUpdateService, manager: _FakeProcessManager) -> None:
    service._manager = manager
    manager.rawStdoutLine.connect(service._capture_raw)
    manager.rawStderrLine.connect(service._capture_raw)
    manager.stdoutLine.connect(service._process_log_line)
    manager.stderrLine.connect(service._process_log_line)
    manager.finished.connect(service._process_finished)
    manager.failedToStart.connect(service._failed_to_start)
    manager.timedOut.connect(lambda: service._append_log("操作超时，正在停止进程"))


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.mark.parametrize(
    ("source", "label"),
    [
        (ToolSource.BUNDLED, "内置工具"),
        (ToolSource.USER_LOCAL, "用户工具"),
        (ToolSource.PROJECT_LOCAL, "开发工具"),
        (ToolSource.SYSTEM_PATH, "系统工具"),
        (ToolSource.USER_EXPLICIT, "自定义路径"),
    ],
)
def test_tool_source_labels_are_stable_for_qml(source: ToolSource, label: str) -> None:
    item = ToolInfo("yt-dlp", "yt-dlp", "yt-dlp.yt-dlp", resolved_source=source).to_qml()

    assert item["source"] == source.value
    assert item["sourceLabel"] == label


def test_missing_resolver_result_has_stable_fallback_label() -> None:
    item = ToolInfo("yt-dlp", "yt-dlp", "yt-dlp.yt-dlp").to_qml()

    assert item["source"] == ""
    assert item["sourceLabel"] == "来源未知"


def test_tool_update_service_passes_bundled_source_to_qml(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MEDIADOCK_PROJECT_ROOT", raising=False)
    packaged_root = tmp_path / "MediaDock"
    for relative in (
        "tools/aria2/aria2c.exe",
        "tools/yt-dlp/yt-dlp.exe",
        "tools/ffmpeg/ffmpeg.exe",
        "tools/ffmpeg/ffprobe.exe",
        "tools/deno/deno.exe",
    ):
        path = packaged_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    resolver = ToolResolver(
        application_dir=packaged_root,
        user_data_dir=tmp_path / "user",
        environ={},
        path_resolver=lambda _name: None,
    )
    def respond(spec: ProcessSpec) -> tuple[int, str]:
        if spec.arguments == ("--version",):
            return 0, "deno 2.9.5 (stable)" if "deno" in spec.program else "2026.07.04"
        if spec.arguments == ("-version",):
            return 0, "ffmpeg version 9.0.1"
        raise AssertionError(spec)

    manager = _FakeProcessManager(respond)
    service = ToolUpdateService(
        lambda: AppSettings(),
        process_manager=manager,
        path_resolver=lambda name: str(tmp_path / "winget.exe") if name == "winget" else None,
        tool_resolver=resolver,
    )
    service.detectAll()
    while service.busy:
        qapp.processEvents()

    assert all(item["source"] == ToolSource.BUNDLED.value for item in service.tools)
    assert all(item["sourceLabel"] == "内置工具" for item in service.tools)
    assert all(item["canUpdate"] is False for item in service.tools)
    assert not [spec for spec in manager.specs if spec.arguments[:1] == ("list",)]


def test_packaged_backend_passes_bundled_source_to_tool_updates_page(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    packaged_root = tmp_path / "E" / "App" / "MediaDock"
    for relative in (
        "tools/aria2/aria2c.exe",
        "tools/yt-dlp/yt-dlp.exe",
        "tools/ffmpeg/ffmpeg.exe",
        "tools/ffmpeg/ffprobe.exe",
        "tools/deno/deno.exe",
    ):
        path = packaged_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.delenv("MEDIADOCK_PROJECT_ROOT", raising=False)
    monkeypatch.setattr(QCoreApplication, "applicationDirPath", lambda: str(packaged_root))
    monkeypatch.setattr("mediadock.core.tool_resolver.shutil.which", lambda _name: None)

    backend = AppBackend()
    service = backend._tool_updates
    assert isinstance(service._provider, GitHubYtDlpUpdateProvider)
    assert service._background is True

    def respond(spec: ProcessSpec) -> tuple[int, str]:
        if spec.arguments == ("--version",):
            return 0, "deno 2.9.5 (stable)" if "deno" in spec.program else "2026.07.04"
        if spec.arguments == ("-version",):
            return 0, "ffmpeg version 9.0.1"
        raise AssertionError(spec)

    manager = _FakeProcessManager(respond)
    _replace_manager(service, manager)
    service.detectAll()
    while service.busy:
        qapp.processEvents()

    assert service._tool_resolver is backend._tool_resolver
    assert all(
        record.resolved_source is ToolSource.BUNDLED
        for record in service._records.values()
    )
    assert all(item["source"] == ToolSource.BUNDLED.value for item in service.tools)
    assert all(item["sourceLabel"] == "内置工具" for item in service.tools)
    assert all(item["canUpdate"] is False for item in service.tools)
    assert not [spec for spec in manager.specs if spec.arguments[:1] == ("list",)]
    backend.prepareExit()


def test_development_backend_source_remains_project_local(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_root = tmp_path / "D" / "Codex" / "MediaDock"
    for relative in (
        "tools/aria2/aria2c.exe",
        "tools/yt-dlp/yt-dlp.exe",
        "tools/ffmpeg/ffmpeg.exe",
        "tools/ffmpeg/ffprobe.exe",
        "tools/deno/deno.exe",
    ):
        path = project_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    monkeypatch.setenv("MEDIADOCK_PROJECT_ROOT", str(project_root))
    resolver = ToolResolver(
        application_dir=None,
        user_data_dir=tmp_path / "user",
        environ={"MEDIADOCK_PROJECT_ROOT": str(project_root)},
        path_resolver=lambda _name: None,
    )
    service = ToolUpdateService(
        lambda: AppSettings(),
        process_manager=_FakeProcessManager(
            lambda spec: (0, "deno 2.9.5 (stable)" if "deno" in spec.program else "2026.07.04")
            if spec.arguments == ("--version",)
            else (0, "ffmpeg version 9.0.1")
        ),
        path_resolver=lambda _name: None,
        tool_resolver=resolver,
    )
    service.detectAll()
    while service.busy:
        qapp.processEvents()

    assert all(item["source"] == ToolSource.PROJECT_LOCAL.value for item in service.tools)
    assert all(item["sourceLabel"] == "开发工具" for item in service.tools)


def test_tool_updates_page_renders_resolved_source_label() -> None:
    qml_path = Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "components" / "ToolUpdatesPage.qml"
    source = qml_path.read_text(encoding="utf-8")

    assert 'text: "工具来源"' in source
    assert "modelData.sourceLabel" in source
    assert "modelData.installSourceLabel" not in source
    assert "contains(" not in source


def test_tool_updates_page_uses_source_specific_update_button() -> None:
    qml_path = Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "components" / "ToolUpdatesPage.qml"
    source = qml_path.read_text(encoding="utf-8")

    assert "modelData.updateButtonLabel" in source
    assert "WinGet" not in source
