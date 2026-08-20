from __future__ import annotations

from pathlib import Path

from mediadock.core.tool_resolver import (
    PROJECT_ROOT_ENV,
    ToolResolver,
    ToolSource,
    development_project_root,
    resolve_tool_path,
)
from mediadock.services.diagnostics import SystemDiagnostics


def _tool(root: Path, relative: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path.resolve()


def test_user_explicit_tool_precedes_bundled_user_project_and_path(
    tmp_path: Path, monkeypatch
) -> None:
    bundled_root = tmp_path / "bundle"
    user_root = tmp_path / "user"
    project_root = tmp_path / "project"
    _tool(bundled_root, "tools/yt-dlp/yt-dlp.exe")
    _tool(user_root, "tools/yt-dlp/yt-dlp.exe")
    _tool(project_root, "tools/yt-dlp/yt-dlp.exe")
    explicit = _tool(tmp_path, "configured/yt-dlp.exe")
    fallback = _tool(tmp_path, "shared/yt-dlp.exe")
    monkeypatch.setenv(PROJECT_ROOT_ENV, str(project_root))
    resolver = ToolResolver(
        application_dir=bundled_root,
        user_data_dir=user_root,
        path_resolver=lambda _name: str(fallback),
    )

    resolved = resolver.resolve("yt-dlp", str(explicit))

    assert resolved is not None
    assert Path(resolved.path) == explicit
    assert resolved.source is ToolSource.USER_EXPLICIT


def test_bundled_tool_precedes_user_project_and_path(tmp_path: Path) -> None:
    bundled_root = tmp_path / "bundle"
    user_root = tmp_path / "user"
    project_root = tmp_path / "project"
    bundled = _tool(bundled_root, "tools/yt-dlp/yt-dlp.exe")
    _tool(user_root, "tools/yt-dlp/yt-dlp.exe")
    _tool(project_root, "tools/yt-dlp/yt-dlp.exe")
    old_path_tool = _tool(tmp_path, "old-path/yt-dlp.exe")
    resolver = ToolResolver(
        application_dir=bundled_root,
        user_data_dir=user_root,
        project_root=project_root,
        path_resolver=lambda _name: str(old_path_tool),
    )

    resolved = resolver.resolve("yt-dlp")

    assert resolved is not None
    assert Path(resolved.path) == bundled
    assert resolved.source is ToolSource.BUNDLED


def test_missing_bundled_tool_falls_back_to_user_local(tmp_path: Path) -> None:
    bundled_root = tmp_path / "bundle"
    user_root = tmp_path / "user"
    project_root = tmp_path / "project"
    user_local = _tool(user_root, "tools/deno/deno.exe")
    _tool(project_root, "tools/deno/deno.exe")
    fallback = _tool(tmp_path, "shared/deno.exe")
    resolver = ToolResolver(
        application_dir=bundled_root,
        user_data_dir=user_root,
        project_root=project_root,
        path_resolver=lambda _name: str(fallback),
    )

    resolved = resolver.resolve("deno")

    assert resolved is not None
    assert Path(resolved.path) == user_local
    assert resolved.source is ToolSource.USER_LOCAL


def test_missing_user_local_tool_falls_back_to_project_local(tmp_path: Path) -> None:
    bundled_root = tmp_path / "bundle"
    user_root = tmp_path / "user"
    project_root = tmp_path / "project"
    project_local = _tool(project_root, "tools/ffmpeg/ffmpeg.exe")
    _tool(project_root, "tools/ffmpeg/ffprobe.exe")
    fallback = _tool(tmp_path, "shared/ffmpeg.exe")
    fallback_probe = _tool(tmp_path, "shared/ffprobe.exe")
    resolver = ToolResolver(
        application_dir=bundled_root,
        user_data_dir=user_root,
        project_root=project_root,
        path_resolver=lambda name: str(fallback_probe) if name == "ffprobe" else str(fallback),
    )

    resolved = resolver.resolve("ffmpeg")

    assert resolved is not None
    assert Path(resolved.path) == project_local
    assert resolved.source is ToolSource.PROJECT_LOCAL


def test_missing_local_tools_fall_back_to_system_path(tmp_path: Path) -> None:
    fallback = _tool(tmp_path, "shared/ffmpeg.exe")
    fallback_probe = _tool(tmp_path, "shared/ffprobe.exe")
    resolver = ToolResolver(
        application_dir=tmp_path / "bundle",
        user_data_dir=tmp_path / "user",
        project_root=tmp_path / "project",
        path_resolver=lambda name: {
            "ffmpeg": str(fallback),
            "ffprobe": str(fallback_probe),
        }.get(name),
    )

    resolved = resolver.resolve("ffmpeg")

    assert resolved is not None
    assert Path(resolved.path) == fallback
    assert resolved.source is ToolSource.SYSTEM_PATH


def test_path_compatibility_wrapper_returns_only_the_resolved_path(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "MediaDock"
    local = _tool(root, "tools/deno/deno.exe")
    monkeypatch.setenv(PROJECT_ROOT_ENV, str(root))

    resolved = resolve_tool_path("deno", "deno", path_resolver=lambda _name: None)

    assert Path(resolved) == local


def test_diagnostics_probe_resolved_tools_with_source_scope(
    tmp_path: Path, monkeypatch
) -> None:
    bundle = tmp_path / "MediaDock"
    paths = {
        "yt-dlp": _tool(bundle, "tools/yt-dlp/yt-dlp.exe"),
        "ffmpeg": _tool(bundle, "tools/ffmpeg/ffmpeg.exe"),
        "ffprobe": _tool(bundle, "tools/ffmpeg/ffprobe.exe"),
        "deno": _tool(bundle, "tools/deno/deno.exe"),
    }
    resolver = ToolResolver(
        application_dir=bundle,
        user_data_dir=tmp_path / "user",
        project_root=tmp_path / "project",
        path_resolver=lambda _name: None,
    )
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

    result = SystemDiagnostics.collect(
        {
            "ytDlpPath": "yt-dlp",
            "ffmpegPath": "",
            "denoPath": "deno",
            "downloadDirectory": str(tmp_path),
        },
        tool_resolver=resolver,
    )

    for key, path in paths.items():
        assert Path(result["tools"][key]["path"]) == path
        assert result["tools"][key]["source"] == ToolSource.BUNDLED.value


def test_relative_development_root_is_rejected(monkeypatch) -> None:
    monkeypatch.setenv(PROJECT_ROOT_ENV, "relative/project")

    assert development_project_root() is None


def test_build_script_keeps_build_state_local_and_lets_nuitka_own_runtime_dlls() -> None:
    root = Path(__file__).parents[1]
    script = (root / "scripts" / "build.ps1").read_text(encoding="utf-8")

    assert '"--mingw64"' in script
    assert '.cache\\nuitka' in script
    assert '$DistRoot = Join-Path $ProjectRoot "dist"' in script
    assert 'Join-Path $DistRoot "isolated"' in script
    assert 'Join-Path $NuitkaCache "work"' in script
    assert '[Guid]::NewGuid()' in script
    assert '"--output-dir=$BuildOutput"' in script
    assert "Copy-Item -LiteralPath $Built" in script
    assert '".isolated-publish-"' in script
    assert '"isolated.pre-publish-"' in script
    assert "Move-Item -LiteralPath $PublishStage -Destination $Output" in script
    assert script.index("& $Python @Arguments") < script.index(
        "Copy-Item -LiteralPath $Built"
    )
    assert "generate_icon.py" not in script
    assert "--include-data-files" not in script
    assert "python3.dll" not in script
