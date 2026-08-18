from __future__ import annotations

from pathlib import Path

from mediadock.core.tool_resolver import (
    PROJECT_ROOT_ENV,
    development_project_root,
    resolve_tool_path,
)


def _tool(root: Path, relative: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path.resolve()


def test_explicit_absolute_tool_path_precedes_project_and_path(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "MediaDock"
    local = _tool(root, "tools/yt-dlp/yt-dlp.exe")
    explicit = _tool(tmp_path, "configured/yt-dlp.exe")
    fallback = _tool(tmp_path, "shared/yt-dlp.exe")
    monkeypatch.setenv(PROJECT_ROOT_ENV, str(root))

    resolved = resolve_tool_path(
        "yt-dlp",
        str(explicit),
        path_resolver=lambda _name: str(fallback),
    )

    assert Path(resolved) == explicit
    assert Path(resolved) != local


def test_project_local_tool_precedes_path_fallback(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "MediaDock"
    local = _tool(root, "tools/deno/deno.exe")
    fallback = _tool(tmp_path, "shared/deno.exe")
    monkeypatch.setenv(PROJECT_ROOT_ENV, str(root))

    resolved = resolve_tool_path(
        "deno",
        "deno",
        path_resolver=lambda _name: str(fallback),
    )

    assert Path(resolved) == local


def test_path_fallback_is_retained_outside_development_mode(
    tmp_path: Path, monkeypatch
) -> None:
    fallback = _tool(tmp_path, "shared/ffmpeg.exe")
    monkeypatch.delenv(PROJECT_ROOT_ENV, raising=False)

    resolved = resolve_tool_path(
        "ffmpeg",
        "",
        path_resolver=lambda name: str(fallback) if name == "ffmpeg" else None,
    )

    assert development_project_root() is None
    assert Path(resolved) == fallback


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
