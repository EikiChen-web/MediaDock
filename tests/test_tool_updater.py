from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from mediadock.core.tool_resolver import ToolResolver, ToolSource
from mediadock.core.tool_update_provider import ToolUpdateAsset, ToolUpdateRelease
from mediadock.models.settings import AppSettings
from mediadock.models.tool_update import ToolUpdateStatus
from mediadock.services.tool_update_service import ToolUpdateService


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FakeProvider:
    def __init__(self, releases: dict[str, ToolUpdateRelease], data: dict[str, bytes]) -> None:
        self.releases = releases
        self.data = data
        self.calls: list[tuple[str, str]] = []
        self.fail_assets: set[str] = set()

    def get_latest_version(self, tool_key: str, _current_version: str) -> ToolUpdateRelease | None:
        self.calls.append(("check", tool_key))
        return self.releases.get(tool_key)

    def download_asset(self, tool_key, _release, asset, destination: Path) -> None:
        self.calls.append(("download", f"{tool_key}:{asset.name}"))
        if asset.name in self.fail_assets:
            raise OSError("simulated interrupted download")
        destination.write_bytes(self.data[asset.name])


def _write_manifest(root: Path, key: str, version: str, files: dict[str, bytes], scope: str) -> None:
    entries = []
    for name, data in files.items():
        relative = f"tools/{'ffmpeg' if key == 'ffmpeg' else name}/{name}.exe"
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        entries.append(
            {
                "name": name,
                "version": version,
                "scope": scope,
                "relative_path": relative,
                "sha256": _digest(data),
                "license": "MIT",
                "source": "https://example.test/mediadock",
            }
        )
    manifest = root / "tools" / "manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"schema_version": 1, "scope": scope, "tools": entries}), encoding="utf-8")


def _release(key: str, version: str, data: dict[str, bytes]) -> ToolUpdateRelease:
    return ToolUpdateRelease(
        key,
        version,
        tuple(ToolUpdateAsset(f"{name}.exe", _digest(content), len(content)) for name, content in data.items()),
        "https://example.test/release",
    )


def _service(app_root: Path, user_root: Path, provider: FakeProvider, *, project_root: Path | None = None, path_resolver=None, busy=False) -> ToolUpdateService:
    resolver = ToolResolver(
        application_dir=app_root,
        user_data_dir=user_root,
        project_root=project_root,
        environ={},
        path_resolver=path_resolver or (lambda _name: None),
    )
    return ToolUpdateService(
        lambda: AppSettings(),
        provider=provider,
        background=False,
        tool_resolver=resolver,
        busy_provider=lambda: busy,
    )


@pytest.fixture
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_version_and_bundled_source_are_updateable(qapp: QApplication, tmp_path: Path) -> None:
    app = tmp_path / "MediaDock"
    old = {"yt-dlp": b"old"}
    new = {"yt-dlp": b"new"}
    _write_manifest(app, "yt-dlp", "1.0.0", old, "BUNDLED")
    provider = FakeProvider({"yt-dlp": _release("yt-dlp", "1.1.0", new)}, {"yt-dlp.exe": b"new"})
    service = _service(app, tmp_path / "user", provider)
    service.checkTool("yt-dlp")
    info = next(item for item in service.tools if item["key"] == "yt-dlp")
    assert info["source"] == ToolSource.BUNDLED.value
    assert info["currentVersion"] == "1.0.0"
    assert info["availableVersion"] == "1.1.0"
    assert info["canUpdate"] is True
    assert info["updateButtonLabel"] == "更新内置工具"


def test_equal_version_is_not_updateable(qapp: QApplication, tmp_path: Path) -> None:
    app = tmp_path / "MediaDock"
    _write_manifest(app, "yt-dlp", "1.0.0", {"yt-dlp": b"old"}, "BUNDLED")
    provider = FakeProvider({"yt-dlp": _release("yt-dlp", "1.0.0", {"yt-dlp": b"old"})}, {"yt-dlp.exe": b"old"})
    service = _service(app, tmp_path / "user", provider)
    service.checkTool("yt-dlp")
    info = next(item for item in service.tools if item["key"] == "yt-dlp")
    assert info["canUpdate"] is False
    assert info["status"] == ToolUpdateStatus.UP_TO_DATE.value


def test_user_local_update_does_not_touch_bundled_manifest(qapp: QApplication, tmp_path: Path) -> None:
    app = tmp_path / "MediaDock"
    user = tmp_path / "user-data"
    _write_manifest(app, "yt-dlp", "1.0.0", {"yt-dlp": b"bundled"}, "BUNDLED")
    _write_manifest(user, "yt-dlp", "1.0.0", {"yt-dlp": b"user-old"}, "USER_LOCAL")
    provider = FakeProvider({"yt-dlp": _release("yt-dlp", "2.0.0", {"yt-dlp": b"user-new"})}, {"yt-dlp.exe": b"user-new"})
    service = _service(app, user, provider)
    service.checkTool("yt-dlp")
    info = next(item for item in service.tools if item["key"] == "yt-dlp")
    assert info["source"] == ToolSource.BUNDLED.value
    assert info["updateButtonLabel"] == "更新内置工具"

    app.rename(tmp_path / "MediaDock-hidden")
    service = _service(tmp_path / "MediaDock-missing", user, provider)
    service.checkTool("yt-dlp")
    info = next(item for item in service.tools if item["key"] == "yt-dlp")
    assert info["source"] == ToolSource.USER_LOCAL.value
    assert info["updateButtonLabel"] == "更新用户工具"
    service.updateTool("yt-dlp")
    assert (user / "tools/yt-dlp/yt-dlp.exe").read_bytes() == b"user-new"
    assert (tmp_path / "MediaDock-hidden/tools/yt-dlp/yt-dlp.exe").read_bytes() == b"bundled"


def test_project_local_and_system_are_detection_only(qapp: QApplication, tmp_path: Path) -> None:
    project = tmp_path / "project"
    _write_manifest(project, "yt-dlp", "1.0.0", {"yt-dlp": b"project"}, "BUNDLED")
    provider = FakeProvider({"yt-dlp": _release("yt-dlp", "2.0.0", {"yt-dlp": b"new"})}, {"yt-dlp.exe": b"new"})
    service = _service(tmp_path / "missing", tmp_path / "user", provider, project_root=project)
    service.checkTool("yt-dlp")
    info = next(item for item in service.tools if item["key"] == "yt-dlp")
    assert info["source"] == ToolSource.PROJECT_LOCAL.value
    assert info["canUpdate"] is False
    assert not provider.calls

    system = tmp_path / "system-yt-dlp.exe"
    system.write_bytes(b"system")
    provider.calls.clear()
    service = _service(tmp_path / "missing", tmp_path / "user", provider, path_resolver=lambda name: str(system) if name == "yt-dlp" else None)
    service.checkTool("yt-dlp")
    info = next(item for item in service.tools if item["key"] == "yt-dlp")
    assert info["source"] == ToolSource.SYSTEM_PATH.value
    assert info["canUpdate"] is False
    assert not provider.calls
    assert system.read_bytes() == b"system"


def test_successful_update_replaces_file_and_manifest(qapp: QApplication, tmp_path: Path) -> None:
    app = tmp_path / "MediaDock"
    _write_manifest(app, "yt-dlp", "1.0.0", {"yt-dlp": b"old"}, "BUNDLED")
    new = b"new verified binary"
    provider = FakeProvider({"yt-dlp": _release("yt-dlp", "1.1.0", {"yt-dlp": new})}, {"yt-dlp.exe": new})
    service = _service(app, tmp_path / "user", provider)
    service.checkTool("yt-dlp")
    service.updateTool("yt-dlp")
    target = app / "tools/yt-dlp/yt-dlp.exe"
    assert target.read_bytes() == new
    manifest = json.loads((app / "tools/manifest.json").read_text(encoding="utf-8"))
    entry = next(item for item in manifest["tools"] if item["name"] == "yt-dlp")
    assert entry["version"] == "1.1.0"
    assert entry["sha256"] == _digest(new)
    assert not list((app / "tools").glob(".mediadock-*"))


def test_hash_mismatch_and_interruption_keep_old_file(qapp: QApplication, tmp_path: Path) -> None:
    app = tmp_path / "MediaDock"
    _write_manifest(app, "yt-dlp", "1.0.0", {"yt-dlp": b"old"}, "BUNDLED")
    bad = ToolUpdateRelease("yt-dlp", "1.1.0", (ToolUpdateAsset("yt-dlp.exe", "0" * 64),))
    provider = FakeProvider({"yt-dlp": bad}, {"yt-dlp.exe": b"new"})
    service = _service(app, tmp_path / "user", provider)
    service.checkTool("yt-dlp")
    service.updateTool("yt-dlp")
    target = app / "tools/yt-dlp/yt-dlp.exe"
    assert target.read_bytes() == b"old"

    provider = FakeProvider({"yt-dlp": _release("yt-dlp", "1.1.0", {"yt-dlp": b"new"})}, {"yt-dlp.exe": b"new"})
    provider.fail_assets.add("yt-dlp.exe")
    service = _service(app, tmp_path / "user", provider)
    service.checkTool("yt-dlp")
    service.updateTool("yt-dlp")
    assert target.read_bytes() == b"old"


def test_replace_failure_rolls_back_ffmpeg_pair(qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = tmp_path / "MediaDock"
    old = {"ffmpeg": b"old ffmpeg", "ffprobe": b"old ffprobe"}
    new = {"ffmpeg": b"new ffmpeg", "ffprobe": b"new ffprobe"}
    _write_manifest(app, "ffmpeg", "1.0.0", old, "BUNDLED")
    provider = FakeProvider({"ffmpeg": _release("ffmpeg", "1.1.0", new)}, {"ffmpeg.exe": new["ffmpeg"], "ffprobe.exe": new["ffprobe"]})
    service = _service(app, tmp_path / "user", provider)
    service.checkTool("ffmpeg")
    import mediadock.services.tool_update_service as module

    real_replace = module.os.replace

    def fail_second(source, destination):
        if Path(destination).name == "ffprobe.exe" and ".mediadock-update-" in str(source):
            raise OSError("simulated replace failure")
        return real_replace(source, destination)

    monkeypatch.setattr(module.os, "replace", fail_second)
    service.updateTool("ffmpeg")
    assert (app / "tools/ffmpeg/ffmpeg.exe").read_bytes() == old["ffmpeg"]
    assert (app / "tools/ffmpeg/ffprobe.exe").read_bytes() == old["ffprobe"]


def test_ffmpeg_requires_pair_and_updates_both(qapp: QApplication, tmp_path: Path) -> None:
    app = tmp_path / "MediaDock"
    ffmpeg = app / "tools/ffmpeg/ffmpeg.exe"
    ffmpeg.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.write_bytes(b"only ffmpeg")
    provider = FakeProvider({}, {})
    service = _service(app, tmp_path / "user", provider)
    service.checkTool("ffmpeg")
    info = next(item for item in service.tools if item["key"] == "ffmpeg")
    assert info["status"] == ToolUpdateStatus.NOT_INSTALLED.value
    assert not provider.calls

    app = tmp_path / "MediaDock-complete"
    old = {"ffmpeg": b"old f", "ffprobe": b"old p"}
    new = {"ffmpeg": b"new f", "ffprobe": b"new p"}
    _write_manifest(app, "ffmpeg", "1.0.0", old, "BUNDLED")
    provider = FakeProvider({"ffmpeg": _release("ffmpeg", "1.1.0", new)}, {"ffmpeg.exe": new["ffmpeg"], "ffprobe.exe": new["ffprobe"]})
    service = _service(app, tmp_path / "user", provider)
    service.checkTool("ffmpeg")
    service.updateTool("ffmpeg")
    assert (app / "tools/ffmpeg/ffmpeg.exe").read_bytes() == new["ffmpeg"]
    assert (app / "tools/ffmpeg/ffprobe.exe").read_bytes() == new["ffprobe"]


def test_no_path_or_package_manager_access_for_bundled_tools(qapp: QApplication, tmp_path: Path) -> None:
    app = tmp_path / "MediaDock"
    _write_manifest(app, "yt-dlp", "1.0.0", {"yt-dlp": b"old"}, "BUNDLED")
    for relative in ("tools/ffmpeg/ffmpeg.exe", "tools/ffmpeg/ffprobe.exe", "tools/deno/deno.exe"):
        path = app / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    provider = FakeProvider({}, {})
    calls: list[str] = []

    def forbidden_path(name: str) -> str | None:
        calls.append(name)
        raise AssertionError(f"PATH lookup was not expected: {name}")

    service = _service(app, tmp_path / "user", provider, path_resolver=forbidden_path)
    service.checkTool("yt-dlp")
    assert calls == []
    assert not any("winget" in value.casefold() for _, value in provider.calls)
