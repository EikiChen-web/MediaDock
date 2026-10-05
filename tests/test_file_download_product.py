from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import socket
import ssl
import threading

import pytest

from mediadock.core.file_transfer import make_file_task, validate_http_proxy, NAMESPACE
from mediadock.core.tool_resolver import ToolResolver, ToolSource
from mediadock.models.settings import AppSettings
from mediadock.services.file_commit import commit_download
from mediadock.services.diagnostics import SystemDiagnostics
from mediadock.services.settings_service import SettingsService
from mediadock.release_staging import stage_release, ReleaseStagingError
from http_file_fixture import FileFixture, CONTENT_SHA256
from http_proxy_fixture import ProxyFixture
from test_aria2_http import qapp, harness, completed, until, ROOT
from test_aria2_ui import backend
from test_release_staging import _make_release_inputs
from mediadock.core.tool_update_provider import ToolUpdateRelease


@pytest.mark.parametrize("proxy", ["https://host:1", "http://u:p@host:1", "http://host:0", "http://host:65536", "http://host/path", "http://host/", "http://host?q=x", "http://host#x", "http://", "http://host\\evil"])
def test_invalid_proxy_rejected(proxy, tmp_path):
    with pytest.raises(ValueError):
        make_file_task("https://example.test/a", str(tmp_path), "a", proxy=proxy)


def test_file_settings_roundtrip_and_task_snapshot(backend, tmp_path):
    assert backend.fileDownloadSettings == {"default_connections": 4, "proxy_mode": "configured", "http_proxy": "http://127.0.0.1:7897"}
    assert backend.saveFileDownloadSettings(8, True, "http://127.0.0.1:23456")
    assert backend.addFileDownloads("https://example.test/a", str(tmp_path / "files"), "a", 8, True, False)
    task = deepcopy(backend._queue.tasks[0])
    assert backend.saveFileDownloadSettings(1, False, "")
    assert backend._queue.tasks[0]["raw_options"] == task["raw_options"]
    assert task["raw_options"][NAMESPACE]["network"]["proxy"] == "http://127.0.0.1:23456"
    restored = SettingsService(backend._settings_service.path).load_model()
    assert restored.file_downloads.default_connections == 1
    assert restored.file_downloads.proxy_mode == "direct"
    assert restored.network.proxy_url == ""
    assert restored.network.default_route.value == "direct"
    assert not backend.saveFileDownloadSettings(4, True, "http://u:PRIVATE@host:123")
    assert "PRIVATE" not in backend._settings_service.path.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "nt", reason="real Windows rename contract")
@pytest.mark.parametrize("conflict", ["none", "existing", "race"])
def test_windows_final_commit_no_overwrite(tmp_path, conflict):
    work = tmp_path / ".mediadock-parts" / "task" / "payload.part"
    work.parent.mkdir(parents=True)
    content = bytes(range(256)) * 1024
    work.write_bytes(content)
    target = tmp_path / "final.bin"
    if conflict == "existing":
        target.write_bytes(b"existing owner")
    if conflict == "race":
        assert not target.exists()
        # A competing writer wins after the caller's preflight check.
        target.write_bytes(b"race winner")
    if conflict != "none":
        winner = target.read_bytes()
        with pytest.raises(FileExistsError):
            commit_download(work, target)
        assert target.read_bytes() == winner
        assert work.read_bytes() == content
    else:
        commit_download(work, target)
        assert not work.exists()
        assert hashlib.sha256(target.read_bytes()).digest() == hashlib.sha256(content).digest()


def test_aria2_owned_sources_only(tmp_path):
    roots = [tmp_path / name for name in ("bundle", "user", "project")]
    for root in roots:
        tool = root / "tools/aria2/aria2c.exe"
        tool.parent.mkdir(parents=True)
        tool.write_bytes(b"fixture")
    system = tmp_path / "unknown-aria2.exe"
    system.write_bytes(b"system")
    resolver = ToolResolver(application_dir=roots[0], user_data_dir=roots[1], project_root=roots[2],
                            environ={}, path_resolver=lambda _: pytest.fail("aria2 must not probe PATH"))
    for root, source in zip(roots, (ToolSource.BUNDLED, ToolSource.USER_LOCAL, ToolSource.PROJECT_LOCAL)):
        assert resolver.resolve("aria2", str(system)).source is source
        (root / "tools/aria2/aria2c.exe").unlink()
    assert resolver.resolve("aria2", str(system)) is None


def test_aria2_absence_does_not_fail_video_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setattr(SystemDiagnostics, "_probe", staticmethod(lambda tool, _: {
        "available": bool(tool), "path": tool.path if tool else "", "version": "fixture", "hint": "", "source": tool.source.value if tool else ""}))
    monkeypatch.setattr(SystemDiagnostics, "_directory_status", staticmethod(lambda _: (True, "1 GB")))
    monkeypatch.setattr(SystemDiagnostics, "_proxy_available", staticmethod(lambda _: True))
    from test_packaged_tool_resolution import _bundled_tools
    tools = _bundled_tools(tmp_path)
    tools["aria2"].unlink()
    resolver = ToolResolver(application_dir=tmp_path, environ={}, path_resolver=lambda _: None)
    result = SystemDiagnostics.collect({}, tool_resolver=resolver)
    assert result["ok"] and not result["tools"]["aria2"]["available"]
    assert all(result["tools"][name]["available"] for name in ("yt-dlp", "ffmpeg", "ffprobe", "deno"))


def test_onefile_root_uses_original_exe_not_payload_or_dev(tmp_path, monkeypatch):
    import mediadock.core.tool_resolver as module
    original = tmp_path / "release/MediaDock.exe"
    monkeypatch.setattr(module, "__compiled__", object(), raising=False)
    monkeypatch.setattr(module.sys, "argv", [str(original)])
    assert module.application_tool_root(str(tmp_path / "temp/payload")) == original.parent
    resolver = ToolResolver(application_dir=original.parent, user_data_dir=tmp_path / "data",
                            environ={"MEDIADOCK_PROJECT_ROOT": str(ROOT)}, path_resolver=lambda _: None)
    assert resolver.project_root is None and resolver.resolve("aria2") is None


def test_staging_requires_aria2_notice(tmp_path):
    exe, tools, manifest = _make_release_inputs(tmp_path)
    (tools / "aria2/COPYING").unlink()
    with pytest.raises(ReleaseStagingError, match="notice"):
        stage_release(executable=exe, tool_root=tools, source_manifest=manifest, release_dir=tmp_path / "release")
    assert not (tmp_path / "release").exists()


def test_file_unavailable_ui_and_diagnostics_privacy(backend, tmp_path):
    backend._file_tool_status = {"available": False}
    assert not backend.addFileDownloads("https://example.test/a", str(tmp_path), "a", 4, False, False)
    assert not backend._queue.tasks
    backend._file_tool_status = {"available": True}
    assert backend.addFileDownloads("https://example.test/a?token=PRIVATE", str(tmp_path), "a", 4, False, False)
    task = backend._queue.tasks[0]
    backend.openTaskDetails(task["id"])
    copied = backend._task_details.diagnostic_markdown()
    assert str(tmp_path) not in copied and "PRIVATE" not in copied
    assert backend.taskDetails["selected"] == [] and backend.taskDetails["measured"] == []


@pytest.mark.parametrize("operation", ["check", "update"])
def test_real_service_worker_gate_controls_file_engine(backend, qapp, tmp_path, monkeypatch, operation):
    service = backend._tool_updates
    entered, release = threading.Event(), threading.Event()
    def work(*args):
        entered.set()
        assert release.wait(10)
        return ToolUpdateRelease("yt-dlp", "2099.01.01", ())
    with FileFixture() as origin:
        assert backend.addFileDownloads(origin.url + "/range.bin", str(tmp_path / "files"), "a.bin", 4, False, False)
        task_id = backend._queue.tasks[0]["id"]
        if operation == "update":
            service._records["yt-dlp"].can_update = True
            service._releases["yt-dlp"] = ToolUpdateRelease("yt-dlp", "fixture", ())
            monkeypatch.setattr(service, "_transactional_update", work)
        else:
            monkeypatch.setattr(service, "_prepare_record", lambda key: True)
            monkeypatch.setattr(service._provider, "get_latest_version", work)
        try:
            (service.updateTool if operation == "update" else service.checkTool)("yt-dlp")
            until(qapp, entered.is_set)
            assert service.busy
            backend._queue.pump()
            if operation == "update":
                assert backend._queue.scheduling_blocked
                assert not backend._file_engine.has_active_processes
                assert not origin.requests
            else:
                assert not backend._queue.scheduling_blocked
                until(qapp, lambda: bool(origin.requests))
        finally:
            release.set()
            until(qapp, lambda: not service.busy)
        assert not backend._queue.scheduling_blocked
        until(qapp, lambda: backend._queue.get_task(task_id)["status"] in {"completed", "failed"})
        result = backend._queue.get_task(task_id)
        assert result["status"] == "completed", result["error_message"]
        assert hashlib.sha256(Path(result["final_filepath"]).read_bytes()).hexdigest() == CONTENT_SHA256


def start_proxy_task(harness, tmp_path, url, proxy=""):
    task = make_file_task(url, str(tmp_path / "files"), "result.bin", proxy=proxy, expected_sha256=CONTENT_SHA256)
    return harness.queue.enqueue(task, start=True)["id"]


@pytest.mark.parametrize("configured", [False, True])
def test_real_proxy_range_direct_env_and_rpc(harness, qapp, tmp_path, monkeypatch, configured):
    with FileFixture() as origin, ProxyFixture(origin.url) as proxy, ProxyFixture(origin.url, error=502) as ambient:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
            monkeypatch.setenv(key, ambient.url)
        monkeypatch.setenv("NO_PROXY", "*")
        task_id = start_proxy_task(harness, tmp_path, origin.url + "/range.bin", proxy.url if configured else "")
        completed(qapp, harness, task_id)
        assert not ambient.requests and not ambient.connections
        assert bool(proxy.requests) is configured
        if configured:
            assert any(value and value != "bytes=0-0" for _, value in proxy.requests)
            assert all(url.startswith(origin.url + "/range.bin") for url, _ in proxy.requests)
        assert origin.peak >= 2
        assert any(start >= 1024*1024 for _, _, start, _ in origin.requests)
        assert harness.engine.owner.rpc("getVersion")["version"] == "1.37.0"


@pytest.mark.parametrize("failure", ["unreachable", "error"])
def test_proxy_failure_never_falls_back(harness, qapp, tmp_path, failure):
    with FileFixture() as origin, ProxyFixture(origin.url, error=502) as proxy, socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{unavailable.getsockname()[1]}" if failure == "unreachable" else proxy.url
        task_id = start_proxy_task(harness, tmp_path, origin.url + "/range.bin", address)
        until(qapp, lambda: harness.state(task_id)["status"] == "failed")
        assert not origin.requests
        assert not (tmp_path / "files/result.bin").exists()


def test_https_connect_with_verified_test_certificate(harness, qapp, tmp_path, monkeypatch):
    certificate = ROOT / "tests/fixtures/aria2-http/untrusted-cert.txt"
    key = ROOT / "tests/fixtures/aria2-http/test-only-key.txt"
    origin = FileFixture()
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(certificate, key)
    origin.server.socket = server_context.wrap_socket(origin.server.socket, server_side=True)
    url = f"https://localhost:{origin.server.server_port}"
    original_context = ssl.create_default_context
    def trusted_test_context():
        context = original_context()
        context.load_verify_locations(cafile=str(certificate))
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        return context
    monkeypatch.setattr("mediadock.services.http_file_source.ssl.create_default_context", trusted_test_context)
    with origin, ProxyFixture(url) as proxy:
        task_id = start_proxy_task(harness, tmp_path, url + "/range.bin", proxy.url)
        completed(qapp, harness, task_id)
        assert len(proxy.connections) >= 2
        assert not proxy.requests
        assert origin.peak >= 2
        assert any(start >= 1024*1024 for _, _, start, _ in origin.requests)
