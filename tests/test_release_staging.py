from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from mediadock.release_staging import ARIA2_NOTICES, ReleaseStagingError, stage_release


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_release_inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    executable = tmp_path / "artifact" / "MediaDock.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"fake-mediadock-exe")

    tool_root = tmp_path / "project" / "tools"
    tool_files = {
        "aria2": tool_root / "aria2" / "aria2c.exe",
        "yt-dlp": tool_root / "yt-dlp" / "yt-dlp.exe",
        "ffmpeg": tool_root / "ffmpeg" / "ffmpeg.exe",
        "ffprobe": tool_root / "ffmpeg" / "ffprobe.exe",
        "deno": tool_root / "deno" / "deno.exe",
    }
    for name, path in tool_files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"fake-{name}".encode())
    for name in ARIA2_NOTICES:
        (tool_root / "aria2" / name).write_text("fixture notice " + name)

    runtime_python = tmp_path / "project" / ".runtime" / "python" / "python.exe"
    runtime_python.parent.mkdir(parents=True)
    runtime_python.write_bytes(b"must-not-ship")
    manifest_path = tool_root / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "python_runtime": {
                    "version": "3.12-fixture",
                    "path": str(runtime_python),
                    "sha256": _sha256(runtime_python),
                },
                "tools": [
                    {"key": "aria2", "version": "1.37.0",
                     "binary_sha256": _sha256(tool_files["aria2"]),
                     "license": "GPL-2.0-or-later", "source": "https://example.test/aria2.zip"},
                    {
                        "key": "yt-dlp",
                        "version": "2026.01.01",
                        "path": str(tool_files["yt-dlp"]),
                        "binary_sha256": _sha256(tool_files["yt-dlp"]),
                        "license": "Unlicense",
                        "source_url": "https://example.test/yt-dlp.exe",
                    },
                    {
                        "key": "ffmpeg",
                        "version": "9.0-fixture",
                        "paths": {
                            "ffmpeg": str(tool_files["ffmpeg"]),
                            "ffprobe": str(tool_files["ffprobe"]),
                        },
                        "binary_sha256": {
                            "ffmpeg": _sha256(tool_files["ffmpeg"]),
                            "ffprobe": _sha256(tool_files["ffprobe"]),
                        },
                        "license": "GPL-3.0",
                        "source_url": "https://example.test/ffmpeg.zip",
                    },
                    {
                        "key": "deno",
                        "version": "2.0-fixture",
                        "path": str(tool_files["deno"]),
                        "binary_sha256": _sha256(tool_files["deno"]),
                        "license": "MIT",
                        "source_url": "https://example.test/deno.zip",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return executable, tool_root, manifest_path


def test_release_staging_creates_sidecar_tools_and_sanitized_bundled_manifest(
    tmp_path: Path,
) -> None:
    executable, tool_root, source_manifest = _make_release_inputs(tmp_path)
    release_dir = tmp_path / "release" / "MediaDock"

    staged = stage_release(
        executable=executable,
        tool_root=tool_root,
        source_manifest=source_manifest,
        release_dir=release_dir,
    )

    expected_files = {
        "aria2": release_dir / "tools" / "aria2" / "aria2c.exe",
        "yt-dlp": release_dir / "tools" / "yt-dlp" / "yt-dlp.exe",
        "ffmpeg": release_dir / "tools" / "ffmpeg" / "ffmpeg.exe",
        "ffprobe": release_dir / "tools" / "ffmpeg" / "ffprobe.exe",
        "deno": release_dir / "tools" / "deno" / "deno.exe",
    }
    assert staged == release_dir.resolve()
    assert (release_dir / "MediaDock.exe").read_bytes() == executable.read_bytes()
    assert all(path.is_file() for path in expected_files.values())
    assert (release_dir / "licenses").is_dir()

    bundled_manifest_path = release_dir / "tools" / "manifest.json"
    bundled_manifest = json.loads(bundled_manifest_path.read_text(encoding="utf-8"))
    assert bundled_manifest["scope"] == "BUNDLED"
    assert "python_runtime" not in bundled_manifest
    assert [item["name"] for item in bundled_manifest["tools"]] == [
        "aria2",
        "yt-dlp",
        "ffmpeg",
        "ffprobe",
        "deno",
    ]
    for item in bundled_manifest["tools"]:
        assert set(item) == {
            "name",
            "version",
            "scope",
            "relative_path",
            "sha256",
            "license",
            "source",
        }
        assert item["scope"] == "BUNDLED"
        assert not Path(item["relative_path"]).is_absolute()
        assert item["sha256"] == _sha256(release_dir / item["relative_path"])

    serialized = bundled_manifest_path.read_text(encoding="utf-8")
    assert str(tmp_path) not in serialized
    assert ".runtime" not in serialized
    assert "cookie" not in serialized.casefold()
    assert "token" not in serialized.casefold()
    assert not (release_dir / ".runtime").exists()
    assert not list(release_dir.rglob("python.exe"))
    for name in ARIA2_NOTICES:
        assert (release_dir / "tools" / "aria2" / name).read_bytes() == (tool_root / "aria2" / name).read_bytes()


def test_release_staging_fails_before_publish_when_required_tool_is_missing(
    tmp_path: Path,
) -> None:
    executable, tool_root, source_manifest = _make_release_inputs(tmp_path)
    (tool_root / "deno" / "deno.exe").unlink()
    release_dir = tmp_path / "release" / "MediaDock"

    with pytest.raises(ReleaseStagingError, match="deno"):
        stage_release(
            executable=executable,
            tool_root=tool_root,
            source_manifest=source_manifest,
            release_dir=release_dir,
        )

    assert not release_dir.exists()


def test_release_staging_rejects_tool_that_no_longer_matches_source_manifest(
    tmp_path: Path,
) -> None:
    executable, tool_root, source_manifest = _make_release_inputs(tmp_path)
    (tool_root / "yt-dlp" / "yt-dlp.exe").write_bytes(b"tampered-after-manifest")
    release_dir = tmp_path / "release" / "MediaDock"

    with pytest.raises(ReleaseStagingError, match="hash mismatch.*yt-dlp"):
        stage_release(
            executable=executable,
            tool_root=tool_root,
            source_manifest=source_manifest,
            release_dir=release_dir,
        )

    assert not release_dir.exists()


def test_powershell_entrypoint_only_invokes_release_staging_module() -> None:
    root = Path(__file__).parents[1]
    script = (root / "scripts" / "stage_release.ps1").read_text(encoding="utf-8")
    lowered = script.casefold()

    assert "mediadock.release_staging" in script
    assert ".venv\\Scripts\\python.exe" in script
    for forbidden in ("build.ps1", "nuitka", "winget", "$env:path", "setx"):
        assert forbidden not in lowered
