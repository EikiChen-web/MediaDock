from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mediadock.ui.backend import AppBackend, STARTUP_DIAGNOSTICS_DELAY_MS


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def test_ui_ready_defers_tool_probes_until_after_the_window_can_paint(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "data"))

    def fail_probe(*_args, **_kwargs):
        raise AssertionError("startup must not execute a tool probe")

    monkeypatch.setattr("mediadock.services.diagnostics.subprocess.run", fail_probe)
    backend = AppBackend()
    calls: list[dict[str, object]] = []
    backend._diagnostics.run = lambda settings: calls.append(settings)  # type: ignore[method-assign]
    backend._startup_diagnostics_timer.setInterval(20)

    backend.uiReady()
    qapp.processEvents()

    assert calls == []
    assert backend._startup_diagnostics_timer.isActive()

    QTest.qWait(80)
    assert len(calls) == 1
    assert STARTUP_DIAGNOSTICS_DELAY_MS == 2000
    backend.prepareExit()


def test_manual_diagnostics_refresh_runs_immediately_and_cancels_delay(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "data"))
    backend = AppBackend()
    calls: list[dict[str, object]] = []
    backend._diagnostics.run = lambda settings: calls.append(settings)  # type: ignore[method-assign]

    backend.uiReady()
    assert calls == []
    backend.runDiagnostics()

    assert len(calls) == 1
    assert not backend._startup_diagnostics_timer.isActive()
    backend.prepareExit()


def test_diagnostics_result_projection_is_unchanged(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "data"))
    backend = AppBackend()
    result = {
        "ok": True,
        "summary": "本机工具与下载目录检测正常",
        "proxy_available": True,
        "tools": {
            "yt-dlp": {
                "available": True,
                "version": "2026.07.04",
                "path": "yt-dlp.exe",
                "hint": "",
            },
            "ffmpeg": {
                "available": True,
                "version": "ffmpeg version 9.0.1",
                "path": "ffmpeg.exe",
                "hint": "",
            },
            "ffprobe": {
                "available": True,
                "version": "ffprobe version 9.0.1",
                "path": "ffprobe.exe",
                "hint": "",
            },
            "deno": {
                "available": True,
                "version": "deno 2.9.5",
                "path": "deno.exe",
                "hint": "",
            },
        },
    }

    backend._diagnostics_completed(result)

    assert backend.diagnosticsOk is True
    assert backend.diagnosticsSummary == result["summary"]
    assert backend.proxyAvailable is True
    assert "✓ yt-dlp: 2026.07.04" in backend.toolStatusText
    assert "  ffprobe.exe" in backend.toolStatusText
    backend.prepareExit()


def test_main_keeps_manual_refresh_binding() -> None:
    qml = Path(__file__).parents[1] / "src" / "mediadock" / "qml" / "Main.qml"
    source = qml.read_text(encoding="utf-8")

    assert "onClicked: backend.runDiagnostics()" in source


def test_tool_page_keeps_explicit_detection_actions() -> None:
    qml = (
        Path(__file__).parents[1]
        / "src"
        / "mediadock"
        / "qml"
        / "components"
        / "ToolUpdatesPage.qml"
    )
    source = qml.read_text(encoding="utf-8")

    assert "onClicked: root.service.detectAll()" in source
    assert "onClicked: root.service.detectTool(modelData.key)" in source
