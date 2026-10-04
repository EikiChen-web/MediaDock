from __future__ import annotations

import io
import json
from pathlib import Path
import threading
import time
from urllib.error import HTTPError, URLError

import pytest
from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import QApplication

from mediadock.core.github_tool_update_provider import GitHubYtDlpUpdateProvider, _GitHubRedirects
from mediadock.core.tool_update_provider import NullToolUpdateProvider, ToolUpdateProviderError
from mediadock.services.tool_update_service import _version_key
from test_tool_updater import FakeProvider, _digest, _release, _service, _write_manifest


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def release_json():
    return {
        "draft": False, "prerelease": False, "tag_name": "2026.08.19",
        "html_url": "https://github.com/yt-dlp/yt-dlp/releases/tag/2026.08.19",
        "assets": [{
            "name": "yt-dlp.exe", "size": 3, "digest": "sha256:" + _digest(b"new"),
            "browser_download_url": "https://github.com/yt-dlp/yt-dlp/releases/download/2026.08.19/yt-dlp.exe",
        }],
    }


class Response(io.BytesIO):
    status = 200

    def geturl(self):
        return GitHubYtDlpUpdateProvider.endpoint


def _wait(app, predicate):
    deadline = time.monotonic() + 5
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.002)
    assert predicate()


def _bundle(tmp_path, provider):
    root = tmp_path / "app"
    _write_manifest(root, "yt-dlp", "2026.07.04", {"yt-dlp": b"old"}, "BUNDLED")
    return _service(root, tmp_path / "user", provider)


def test_stable_official_metadata_maps_to_release(release_json):
    requests = []

    def open_url(request, timeout):
        requests.append((request.full_url, timeout))
        assert "Authorization" not in request.headers
        return Response(json.dumps(release_json).encode())

    provider = GitHubYtDlpUpdateProvider(open_url=open_url)
    release = provider.get_latest_version("yt-dlp", "2026.07.04")
    assert release.tool_key == "yt-dlp"
    assert release.version == "2026.08.19"
    assert release.source == release_json["html_url"]
    assert release.assets[0].name == "yt-dlp.exe"
    assert release.assets[0].sha256 == _digest(b"new")
    assert release.assets[0].size_bytes == 3
    assert requests == [(provider.endpoint, 10)]
    # No persistent response cache: the next check makes a fresh request.
    provider.get_latest_version("yt-dlp", "2026.07.04")
    assert len(requests) == 2


@pytest.mark.parametrize("mutation", [
    {"draft": True}, {"prerelease": True}, {"draft": None}, {"prerelease": "false"},
    {"tag_name": ""}, {"tag_name": "nightly"}, {"tag_name": "2026.99.19"},
    {"assets": []}, {"assets": None}, {"html_url": "http://github.com/yt-dlp/yt-dlp"},
])
def test_invalid_release_fails_closed(release_json, mutation):
    release_json.update(mutation)
    with pytest.raises(ToolUpdateProviderError):
        GitHubYtDlpUpdateProvider.parse_release(release_json)


@pytest.mark.parametrize("mutation", [
    {"name": "yt-dlp_x86.exe"}, {"digest": None}, {"digest": ""},
    {"digest": "sha256:bad"}, {"digest": "md5:" + "a" * 64},
    {"size": 0}, {"size": -1}, {"size": True}, {"size": "3"},
    {"size": 999999999}, {"browser_download_url": "https://evil.test/yt-dlp.exe"},
])
def test_invalid_asset_fails_closed(release_json, mutation):
    release_json["assets"][0].update(mutation)
    with pytest.raises(ToolUpdateProviderError):
        GitHubYtDlpUpdateProvider.parse_release(release_json)


def test_duplicate_asset_and_malformed_json_fail_closed(release_json):
    release_json["assets"] *= 2
    with pytest.raises(ToolUpdateProviderError):
        GitHubYtDlpUpdateProvider.parse_release(release_json)
    for raw in (b"not JSON", b"null", b"[]", b"{}"):
        provider = GitHubYtDlpUpdateProvider(open_url=lambda *a, **kw: Response(raw))
        with pytest.raises(ToolUpdateProviderError):
            provider.get_latest_version("yt-dlp", "2026.07.04")


@pytest.mark.parametrize("error", [TimeoutError(), URLError("secret proxy URL"),
                                      HTTPError("secret URL", 403, "rate limit", {}, None)])
def test_network_failures_are_safe_and_not_cached(error):
    def fail(*a, **kw):
        raise error
    provider = GitHubYtDlpUpdateProvider(open_url=fail)
    with pytest.raises(ToolUpdateProviderError) as result:
        provider.get_latest_version("yt-dlp", "2026.07.04")
    assert "secret" not in str(result.value)


def test_unsupported_does_not_request_network():
    def forbidden(*a, **kw):
        pytest.fail("unsupported tools must not request the network")
    provider = GitHubYtDlpUpdateProvider(open_url=forbidden)
    assert provider.get_latest_version("ffmpeg", "9.0.1") is None
    assert provider.get_latest_version("deno", "2.9.5") is None
    provider.cancel()
    with pytest.raises(ToolUpdateProviderError):
        provider.get_latest_version("yt-dlp", "2026.07.04")


def test_unsafe_redirect_rejected():
    for url in ("http://github.com/x", "https://evil.test/x", "https://u:p@github.com/x"):
        with pytest.raises(ToolUpdateProviderError):
            _GitHubRedirects().redirect_request(None, None, 302, "", {}, url)


@pytest.mark.parametrize("mode", ["null", "failure", "invalid"])
def test_no_remote_release_never_means_up_to_date(qapp, tmp_path, mode):
    class Failed:
        def get_latest_version(self, *args):
            raise OSError("private credentials")
    provider = {
        "null": NullToolUpdateProvider(), "failure": Failed(),
        "invalid": FakeProvider({"yt-dlp": "not a release"}, {}),
    }[mode]
    service = _bundle(tmp_path, provider)
    writes, finished = [], []
    service._preference_reader = lambda *a: {"last_checked_at": "old"}
    service._preference_writer = lambda *args: writes.append(args)
    service.operationFinished.connect(lambda *args: finished.append(args))
    service.checkTool("yt-dlp")
    info = service.tools[0]
    assert info["currentVersion"] == "2026.07.04"
    assert info["status"] == "check_unavailable"
    assert info["statusLabel"] != "已是最新"
    assert info["latestVersion"] == "尚未检查"
    assert not info["canUpdate"]
    assert "private" not in info["message"]
    assert not writes
    assert finished == [("check", False)]
    service.close()


@pytest.mark.parametrize("latest,expected", [
    ("2026.07.04", "up_to_date"), ("2026.08.19", "update_available"),
    ("2026.06.01", "up_to_date"),
])
def test_only_validated_remote_release_advances_success_time(qapp, tmp_path, latest, expected):
    service = _bundle(tmp_path, FakeProvider({"yt-dlp": _release("yt-dlp", latest, {"yt-dlp": b"new"})}, {}))
    writes, finished = [], []
    service._preference_writer = lambda *args: writes.append(args)
    service.operationFinished.connect(lambda *args: finished.append(args))
    service.checkTool("yt-dlp")
    assert service.tools[0]["status"] == expected
    assert writes[0][1]["last_checked_at"]
    assert finished == [("check", True)]
    assert _version_key("2026.08.19") > _version_key("2026.07.04")
    service.close()


def test_partial_result_retains_unsupported_and_local_versions(qapp, tmp_path, release_json):
    provider = GitHubYtDlpUpdateProvider(open_url=lambda *a, **kw: Response(json.dumps(release_json).encode()))
    service = _bundle(tmp_path, provider)
    root = tmp_path / "app"
    manifest = root / "tools/manifest.json"
    entries = json.loads(manifest.read_text())["tools"]
    for key, version, files in [("ffmpeg", "9.0.1", {"ffmpeg": b"f", "ffprobe": b"p"}),
                                ("deno", "2.9.5", {"deno": b"d"})]:
        _write_manifest(root, key, version, files, "BUNDLED")
        entries += json.loads(manifest.read_text())["tools"]
    manifest.write_text(json.dumps({"scope": "BUNDLED", "tools": entries}))
    writes, finished = [], []
    service._preference_writer = lambda *a: writes.append(a)
    service.operationFinished.connect(lambda *a: finished.append(a))
    service.detectAll()
    assert service.tools[0]["status"] == "update_available"
    for item, version in zip(service.tools[1:], ("9.0.1", "2.9.5")):
        assert item["currentVersion"] == version
        assert item["status"] == "check_unavailable"
        assert "暂不支持在线检查" in item["message"]
    assert "1/3" in service.checkSummary
    assert finished == [("check", True)]
    assert len(writes) == 1
    service.checkTool("deno")
    assert len(writes) == 1
    assert finished[-1] == ("check", False)
    assert "yt-dlp" in service._releases  # Checking another card doesn't discard it.
    service.close()


def test_production_download_uses_transaction_hash_and_rollback(qapp, tmp_path, release_json):
    requests = []
    def open_url(request, **kwargs):
        requests.append(request.full_url)
        return Response(json.dumps(release_json).encode() if request.full_url.endswith("latest") else b"bad")
    service = _bundle(tmp_path, GitHubYtDlpUpdateProvider(open_url=open_url))
    manifest = tmp_path / "app/tools/manifest.json"
    before = manifest.read_bytes()
    service.checkTool("yt-dlp")
    service.updateTool("yt-dlp")
    assert service.tools[0]["status"] == "update_failed"
    assert (tmp_path / "app/tools/yt-dlp/yt-dlp.exe").read_bytes() == b"old"
    assert manifest.read_bytes() == before
    assert requests[-1].endswith("/2026.08.19/yt-dlp.exe")
    assert not list(manifest.parent.glob(".mediadock-*"))
    service.close()


def test_async_check_and_download_do_not_block_or_update_models_off_thread(qapp, tmp_path):
    entered, release_gate = threading.Event(), threading.Event()
    workers, finished_threads, ticks = [], [], []
    class SlowProvider(FakeProvider):
        def gate(self):
            workers.append(threading.get_ident())
            entered.set()
            assert release_gate.wait(5)
        def get_latest_version(self, *a):
            self.gate()
            return super().get_latest_version(*a)
        def download_asset(self, *a):
            self.gate()
            return super().download_asset(*a)
    provider = SlowProvider({"yt-dlp": _release("yt-dlp", "2026.08.19", {"yt-dlp": b"new"})}, {"yt-dlp.exe": b"new"})
    service = _bundle(tmp_path, provider)
    service._background = True
    service.operationFinished.connect(lambda *a: finished_threads.append(QThread.currentThread()))
    try:
        for operation in (lambda: service.checkTool("yt-dlp"), lambda: service.updateTool("yt-dlp")):
            entered.clear()
            release_gate.clear()
            operation()
            _wait(qapp, entered.is_set)
            assert service.busy
            QTimer.singleShot(0, lambda: ticks.append(True))
            _wait(qapp, lambda: len(ticks) > len(finished_threads))
            # The worker is still blocked but UI timers execute.
            assert service.busy
            release_gate.set()
            _wait(qapp, lambda: not service.busy)
        assert all(t == service.thread() for t in finished_threads)
        assert all(t != threading.get_ident() for t in workers)
        assert service.tools[0]["status"] == "update_success"
    finally:
        release_gate.set()
        service.close()
        service._executor.shutdown(wait=True)


def test_close_ignores_late_check_result(qapp, tmp_path):
    entered, release_gate = threading.Event(), threading.Event()
    class Slow(FakeProvider):
        def get_latest_version(self, *a):
            entered.set()
            assert release_gate.wait(5)
            return super().get_latest_version(*a)
    service = _bundle(tmp_path, Slow({"yt-dlp": _release("yt-dlp", "2026.08.19", {"yt-dlp": b"new"})}, {}))
    service._background = True
    finished = []
    service.operationFinished.connect(lambda *a: finished.append(a))
    try:
        service.checkTool("yt-dlp")
        _wait(qapp, entered.is_set)
        service.close()
        release_gate.set()
        service._executor.shutdown(wait=True)
        qapp.processEvents()
        assert not finished
        assert service.tools[0]["latestVersion"] == "尚未检查"
    finally:
        release_gate.set()
        service.close()
        service._executor.shutdown(wait=True)
