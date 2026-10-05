from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from mediadock.core.command_builder import CommandBuilder
from mediadock.core.tool_resolver import ToolResolver, ToolSource
from mediadock.models.task import DownloadTask
from mediadock.release_staging import ARIA2_NOTICES, stage_release
from mediadock.services.diagnostics import SystemDiagnostics
from mediadock.ui.backend import AppBackend


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _write_tool(root: Path, relative: str, content: bytes | None = None) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if content is not None else relative.encode())
    return path.resolve()


def _bundled_tools(root: Path) -> dict[str, Path]:
    return {
        "aria2": _write_tool(root, "tools/aria2/aria2c.exe"),
        "yt-dlp": _write_tool(root, "tools/yt-dlp/yt-dlp.exe"),
        "ffmpeg": _write_tool(root, "tools/ffmpeg/ffmpeg.exe"),
        "ffprobe": _write_tool(root, "tools/ffmpeg/ffprobe.exe"),
        "deno": _write_tool(root, "tools/deno/deno.exe"),
    }


def _no_environment_resolver(root: Path, user_root: Path) -> ToolResolver:
    return ToolResolver(
        application_dir=root,
        user_data_dir=user_root,
        environ={},
        path_resolver=lambda _name: None,
    )


def test_packaged_root_resolves_all_tools_as_bundled_without_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    packaged_root = tmp_path / "MediaDock"
    expected = _bundled_tools(packaged_root)
    _write_tool(packaged_root, "MediaDock.exe", b"fake-exe")
    monkeypatch.delenv("MEDIADOCK_PROJECT_ROOT", raising=False)
    resolver = _no_environment_resolver(packaged_root, tmp_path / "user")

    resolved = resolver.resolve_many(
        {"yt-dlp": "yt-dlp", "ffmpeg": "", "ffprobe": "", "deno": "deno"}
    )
    resolved["aria2"] = resolver.resolve("aria2")

    for key, expected_path in expected.items():
        assert resolved[key] is not None
        assert Path(resolved[key].path) == expected_path
        assert resolved[key].source is ToolSource.BUNDLED
    assert resolver.project_root is None


def test_missing_bundled_yt_dlp_follows_user_project_path_fallbacks(
    tmp_path: Path,
) -> None:
    packaged_root = tmp_path / "MediaDock"
    user_root = tmp_path / "user"
    project_root = tmp_path / "project"
    bundled_tool = _write_tool(packaged_root, "tools/yt-dlp/yt-dlp.exe")
    system_tool = _write_tool(tmp_path, "system/yt-dlp.exe")
    user_tool = _write_tool(user_root, "tools/yt-dlp/yt-dlp.exe")
    project_tool = _write_tool(project_root, "tools/yt-dlp/yt-dlp.exe")
    resolver = ToolResolver(
        application_dir=packaged_root,
        user_data_dir=user_root,
        project_root=project_root,
        environ={},
        path_resolver=lambda name: str(system_tool) if name == "yt-dlp" else None,
    )
    bundled_tool.unlink()

    user_result = resolver.resolve("yt-dlp")
    assert user_result is not None
    assert Path(user_result.path) == user_tool
    assert user_result.source is ToolSource.USER_LOCAL

    user_tool.unlink()
    project_result = resolver.resolve("yt-dlp")
    assert project_result is not None
    assert Path(project_result.path) == project_tool
    assert project_result.source is ToolSource.PROJECT_LOCAL

    project_tool.unlink()
    system_result = resolver.resolve("yt-dlp")
    assert system_result is not None
    assert Path(system_result.path) == system_tool
    assert system_result.source is ToolSource.SYSTEM_PATH


def test_bundled_tool_precedes_old_system_path(tmp_path: Path) -> None:
    packaged_root = tmp_path / "MediaDock"
    bundled = _write_tool(packaged_root, "tools/yt-dlp/yt-dlp.exe", b"new")
    old_system = _write_tool(tmp_path, "system/yt-dlp.exe", b"old")
    resolver = ToolResolver(
        application_dir=packaged_root,
        user_data_dir=tmp_path / "user",
        environ={},
        path_resolver=lambda _name: str(old_system),
    )

    resolved = resolver.resolve("yt-dlp")

    assert resolved is not None
    assert Path(resolved.path) == bundled
    assert resolved.source is ToolSource.BUNDLED


def test_incomplete_bundled_ffmpeg_pair_falls_back_as_one_unit(tmp_path: Path) -> None:
    packaged_root = tmp_path / "MediaDock"
    bundled_ffmpeg = _write_tool(packaged_root, "tools/ffmpeg/ffmpeg.exe")
    user_root = tmp_path / "user"
    user_ffmpeg = _write_tool(user_root, "tools/ffmpeg/ffmpeg.exe")
    user_ffprobe = _write_tool(user_root, "tools/ffmpeg/ffprobe.exe")
    resolver = _no_environment_resolver(packaged_root, user_root)

    resolved = resolver.resolve_many({"ffmpeg": "", "ffprobe": ""})

    assert resolved["ffmpeg"] is not None
    assert resolved["ffprobe"] is not None
    assert Path(resolved["ffmpeg"].path) == user_ffmpeg
    assert Path(resolved["ffprobe"].path) == user_ffprobe
    assert resolved["ffmpeg"].source is ToolSource.USER_LOCAL
    assert resolved["ffprobe"].source is ToolSource.USER_LOCAL
    assert Path(resolved["ffmpeg"].path) != bundled_ffmpeg


def test_application_dir_path_drives_all_packaged_consumers(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    packaged_root = tmp_path / "MediaDock"
    expected = _bundled_tools(packaged_root)
    _write_tool(packaged_root, "MediaDock.exe", b"fake-exe")
    data_root = tmp_path / "user-data"
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(data_root))
    monkeypatch.delenv("MEDIADOCK_PROJECT_ROOT", raising=False)
    monkeypatch.setattr(QCoreApplication, "applicationDirPath", lambda: str(packaged_root))
    monkeypatch.setattr("mediadock.core.tool_resolver.shutil.which", lambda _name: None)
    backend = AppBackend()
    backend._diagnostics.run = lambda _settings: None  # type: ignore[method-assign]
    backend._tool_updates._preference_reader = lambda _key, default: default

    download_settings = backend._coordinator._settings_provider()
    download_command = CommandBuilder(download_settings).build_process_command(
        DownloadTask(
            id="packaged-download",
            url="https://example.com/watch/packaged",
            output_path=str(tmp_path / "downloads"),
        )
    )
    analysis_commands: list[Any] = []
    monkeypatch.setattr(
        backend._analyzer,
        "analyze",
        lambda _url, *, command, timeout_ms: analysis_commands.append((command, timeout_ms)),
    )
    backend.analyze("https://example.com/watch/packaged", "")

    monkeypatch.setattr(SystemDiagnostics, "_proxy_available", staticmethod(lambda *_args: True))
    monkeypatch.setattr(
        SystemDiagnostics,
        "_directory_status",
        staticmethod(lambda _path: (True, "1.0 GB")),
    )
    monkeypatch.setattr(
        SystemDiagnostics,
        "_probe",
        staticmethod(
            lambda tool, _arguments: {
                "available": tool is not None,
                "path": tool.path if tool else "",
                "version": "fixture",
                "hint": "",
                "source": tool.source.value if tool else "",
            }
        ),
    )
    diagnostics = SystemDiagnostics.collect(
        backend._qml_settings(), tool_resolver=backend._tool_resolver
    )

    assert backend._tool_resolver.application_dir == packaged_root.resolve()
    assert backend._tool_resolver.project_root is None
    assert Path(download_command.program) == expected["yt-dlp"]
    assert Path(download_settings.advanced.ffmpeg_path) == expected["ffmpeg"]
    assert Path(download_settings.advanced.deno_path) == expected["deno"]
    ffmpeg_argument = download_command.arguments.index("--ffmpeg-location")
    deno_argument = download_command.arguments.index("--js-runtimes")
    assert download_command.arguments[ffmpeg_argument + 1] == str(expected["ffmpeg"])
    assert download_command.arguments[deno_argument + 1] == f"deno:{expected['deno']}"
    assert len(analysis_commands) == 1
    analysis_command, _timeout = analysis_commands[0]
    assert analysis_command.program == download_command.program
    analysis_deno_argument = analysis_command.arguments.index("--js-runtimes")
    assert analysis_command.arguments[analysis_deno_argument + 1] == f"deno:{expected['deno']}"
    assert diagnostics["tools"]["yt-dlp"]["path"] == download_command.program
    assert diagnostics["tools"]["ffmpeg"]["path"] == download_settings.advanced.ffmpeg_path
    assert diagnostics["tools"]["ffprobe"]["path"] == str(expected["ffprobe"])
    assert diagnostics["tools"]["deno"]["path"] == download_settings.advanced.deno_path
    assert all(tool["source"] == ToolSource.BUNDLED.value for tool in diagnostics["tools"].values())
    backend.prepareExit()


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_staged_release_is_directly_recognized_as_bundled(tmp_path: Path) -> None:
    executable = _write_tool(tmp_path, "artifact/MediaDock.exe", b"fake-exe")
    project_tools = tmp_path / "project" / "tools"
    source_files = {
        "aria2": _write_tool(project_tools, "aria2/aria2c.exe"),
        "yt-dlp": _write_tool(project_tools, "yt-dlp/yt-dlp.exe"),
        "ffmpeg": _write_tool(project_tools, "ffmpeg/ffmpeg.exe"),
        "ffprobe": _write_tool(project_tools, "ffmpeg/ffprobe.exe"),
        "deno": _write_tool(project_tools, "deno/deno.exe"),
    }
    source_manifest = project_tools / "manifest.json"
    for name in ARIA2_NOTICES:
        _write_tool(project_tools, "aria2/" + name)
    source_manifest.write_text(
        json.dumps(
            {
                "tools": [
                    {"key": "aria2", "version": "1.37.0", "binary_sha256": _hash(source_files["aria2"]),
                     "license": "GPL-2.0-or-later", "source": "https://example.test/aria2.zip"},
                    {
                        "key": "yt-dlp",
                        "version": "fixture",
                        "binary_sha256": _hash(source_files["yt-dlp"]),
                        "license": "Unlicense",
                        "source_url": "https://example.test/yt-dlp.exe",
                    },
                    {
                        "key": "ffmpeg",
                        "version": "fixture",
                        "binary_sha256": {
                            "ffmpeg": _hash(source_files["ffmpeg"]),
                            "ffprobe": _hash(source_files["ffprobe"]),
                        },
                        "license": "GPL-3.0",
                        "source_url": "https://example.test/ffmpeg.zip",
                    },
                    {
                        "key": "deno",
                        "version": "fixture",
                        "binary_sha256": _hash(source_files["deno"]),
                        "license": "MIT",
                        "source_url": "https://example.test/deno.zip",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    release_root = stage_release(
        executable=executable,
        tool_root=project_tools,
        source_manifest=source_manifest,
        release_dir=tmp_path / "release" / "MediaDock",
    )
    resolver = _no_environment_resolver(release_root, tmp_path / "empty-user")

    resolved = resolver.resolve_many(
        {"yt-dlp": "yt-dlp", "ffmpeg": "", "ffprobe": "", "deno": "deno"}
    )

    assert all(item is not None for item in resolved.values())
    assert all(item.source is ToolSource.BUNDLED for item in resolved.values())
    assert Path(resolved["yt-dlp"].path) == release_root / "tools" / "yt-dlp" / "yt-dlp.exe"
    assert Path(resolved["ffmpeg"].path) == release_root / "tools" / "ffmpeg" / "ffmpeg.exe"
    assert Path(resolved["ffprobe"].path) == release_root / "tools" / "ffmpeg" / "ffprobe.exe"
    assert Path(resolved["deno"].path) == release_root / "tools" / "deno" / "deno.exe"
    assert resolver.project_root is None
    assert resolver.resolve("aria2").source is ToolSource.BUNDLED
