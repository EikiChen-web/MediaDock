from __future__ import annotations

import json
import threading
import time

import pytest
from PySide6.QtCore import QObject, QPointF, Qt, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest

from mediadock.core.command_builder import CommandBuilder, argument_value
from mediadock.core.network_routing import resolve_route
from mediadock.core.tool_resolver import ToolResolver, ToolSource
from mediadock.models.enums import ProxyMode
from mediadock.models.settings import AppSettings
from mediadock.services.settings_service import SettingsService
from test_tool_updater import FakeProvider, _release, _service, _write_manifest, qapp
from test_ui_backend import make_backend, settle_qt_events


def test_late_diagnostics_cannot_rebind_checked_tool(qapp, tmp_path):
    app = tmp_path / "app"
    _write_manifest(app, "yt-dlp", "1.0", {"yt-dlp": b"old"}, "BUNDLED")
    provider = FakeProvider({"yt-dlp": _release("yt-dlp", "2.0", {"yt-dlp": b"new"})}, {})
    service = _service(app, tmp_path / "user", provider)
    service.checkTool("yt-dlp")
    before = dict(service.tools[0])
    service.apply_local_diagnostics({"yt-dlp": {"path": "C:/different/yt-dlp.exe", "source": "user_local", "version": "0.5"}})
    assert service.tools[0] == before
    service.close()


def test_unchecked_diagnostics_replace_complete_local_snapshot(qapp, tmp_path):
    service = _service(tmp_path / "app", tmp_path / "user", FakeProvider({}, {}))
    for folder, version in (("a", "1.0"), ("b", "2.0")):
        probes = {key: {"path": f"C:/{folder}/{key}.exe", "version": version, "source": "user_explicit"}
                  for key in ("yt-dlp", "ffmpeg", "ffprobe", "deno", "aria2")}
        service.apply_local_diagnostics(probes)
        for record in service.tools:
            assert record["path"] == probes[record["key"]]["path"]
            assert record["currentVersion"] == version
            if record["key"] == "ffmpeg":
                assert record["secondaryPath"] == probes["ffprobe"]["path"]
                assert record["secondaryVersion"] == version
    service.apply_local_diagnostics({})
    assert all(item["path"] == "" and item["source"] == "" and item["installSource"] == "unknown"
               and item["currentVersion"] == "未知" for item in service.tools)
    service.close()


@pytest.mark.parametrize("source", [ToolSource.PROJECT_LOCAL, ToolSource.USER_EXPLICIT, ToolSource.SYSTEM_PATH])
def test_recheck_preserves_local_version_until_path_changes(qapp, tmp_path, source):
    from mediadock.core.tool_resolver import ResolvedTool
    tool = tmp_path / "one.exe"
    tool.write_bytes(b"fixture")
    service = _service(tmp_path / "absent", tmp_path / "user", FakeProvider({}, {}))
    selected = {"yt-dlp": ResolvedTool("yt-dlp", str(tool), source)}
    service._tool_resolver.resolve_many = lambda _: selected
    service.apply_local_diagnostics({"yt-dlp": {"path": str(tool), "source": source.value, "version": "2026.08.19"}})
    service.detectAll()
    service.detectTool("yt-dlp")
    assert service.tools[0]["currentVersion"] == "2026.08.19"
    selected["yt-dlp"] = ResolvedTool("yt-dlp", str(tmp_path / "two.exe"), source)
    service.detectTool("yt-dlp")
    assert service.tools[0]["currentVersion"] == "未知"
    service.close()


def test_legacy_invalid_update_preferences_are_normalized_on_read(qapp, tmp_path):
    settings = SettingsService(tmp_path / "settings.json")
    settings.set("tool_updates", {"check_on_startup": False, "auto_install": True}, save=True)
    reopened = SettingsService(settings.path)
    service = _service(tmp_path / "app", tmp_path / "user", FakeProvider({}, {}))
    service._preference_reader = reopened.get
    assert not service.checkOnStartup and not service.autoInstall
    service.close()


def test_remote_proxy_diagnostic_unknown_does_not_block_queue(qapp, tmp_path, monkeypatch):
    from mediadock.services.diagnostics import SystemDiagnostics
    from mediadock.models.task import DownloadTask
    backend = make_backend(tmp_path, monkeypatch)
    backend._settings_model.network.proxy_url = "http://proxy.example:8080"
    started = []
    monkeypatch.setattr(backend._coordinator, "start_task", lambda task: started.append(task["id"]) or True)
    try:
        result = SystemDiagnostics._proxy_available("http://proxy.example:8080")
        assert result is None
        backend._diagnostics_completed({"proxy_available": result, "tools": {}})
        task = backend._queue.enqueue(DownloadTask(url="https://example.org/video", proxy_mode="proxy"), start=True)
        assert started == [task["id"]]
        assert backend._queue.get_task(task["id"])["status"] == "downloading"
    finally:
        backend.prepareExit()


@pytest.mark.parametrize("nested", [False, True])
def test_legacy_migration_is_idempotent_and_retires_site_rules(tmp_path, nested):
    path = tmp_path / "settings.json"
    old = {"youtube_proxy": "http://127.0.0.1:45678", "bilibili_force_direct": True,
           "youtube_require_proxy": True, "domain_routes": {"bilibili.com": "direct"}}
    path.write_text(json.dumps({"network": old} if nested else old), encoding="utf-8")
    service = SettingsService(path)
    assert service.load_model().network.proxy_url == old["youtube_proxy"]
    assert service.load_model().network.default_route is ProxyMode.PROXY
    service.save_model(service.load_model())
    first = path.read_bytes()
    reopened = SettingsService(path)
    reopened.save_model(reopened.load_model())
    assert path.read_bytes() == first
    assert "youtube_proxy" not in first.decode()
    assert "bilibili" not in first.decode()
    reopened.set("network.proxy_url", "http://127.0.0.1:1234", save=True)
    assert SettingsService(path).load_model().network.proxy_url.endswith(":1234")


@pytest.mark.parametrize("url", ["https://youtube.com/watch?v=x", "https://bilibili.com/video/x", "https://github.com/x"])
@pytest.mark.parametrize("route", ["proxy", "direct"])
def test_all_sites_share_analysis_download_route(url, route):
    settings = AppSettings()
    settings.network.default_route = ProxyMode(route)
    expected = settings.network.proxy_url if route == "proxy" else ""
    builder = CommandBuilder(settings)
    for args in (builder.build(url), builder.build_analysis_command(url)):
        assert argument_value(args, "--proxy") == expected


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST.", "127.0.0.1", "127.9.8.7", "::1", "http://[::1]:6800/jsonrpc", "http://localhost:6800/jsonrpc"])
def test_loopback_is_always_direct(host):
    assert resolve_route(host, "proxy", "http://127.0.0.1:7897") == ""


@pytest.mark.parametrize("url,expected", [("https://github.com/file.zip", "http://127.0.0.1:23456"), ("http://localhost/file.zip", ""), ("http://[::1]/file.zip", "")])
def test_file_route_snapshot_is_generic_and_loopback_safe(qapp, tmp_path, monkeypatch, url, expected):
    from mediadock.core.file_transfer import NAMESPACE
    backend = make_backend(tmp_path, monkeypatch)
    backend._file_tool_status["available"] = True
    backend._settings_model.network.proxy_url = "http://127.0.0.1:23456"
    backend._settings_model.network.default_route = ProxyMode.PROXY
    try:
        assert backend.addFileDownloads(url, str(tmp_path / "files"), "file.zip", 4, True, False)
        backend._settings_model.network.proxy_url = "http://127.0.0.1:34567"
        assert backend._queue.tasks[0]["raw_options"][NAMESPACE]["network"]["proxy"] == expected
    finally:
        backend.prepareExit()


@pytest.mark.parametrize("proxied", [False, True])
def test_https_health_check_sets_explicit_proxy_and_cancels(qapp, monkeypatch, proxied):
    from PySide6.QtCore import Signal
    from PySide6.QtNetwork import QNetworkProxy, QNetworkReply
    from mediadock.services.network_test import NetworkTest
    class Reply(QObject):
        finished = Signal()
        def abort(self):
            self.finished.emit()
        def error(self):
            return QNetworkReply.NetworkError.OperationCanceledError
    probe = NetworkTest()
    reply = Reply()
    requests, results = [], []
    monkeypatch.setattr(probe._manager, "get", lambda request: requests.append(request) or reply)
    probe.completed.connect(lambda *args: results.append(args))
    probe.start("http://127.0.0.1:23456" if proxied else "")
    assert requests[0].url().scheme() == "https"
    assert requests[0].transferTimeout() == 15000
    assert probe._manager.proxy().type() == (QNetworkProxy.ProxyType.HttpProxy if proxied else QNetworkProxy.ProxyType.NoProxy)
    probe.close()
    assert probe._reply is None and not probe._deadline.isActive()
    assert not results


@pytest.mark.parametrize("startup", [False, True])
def test_backend_ui_ready_dispatches_startup_once(qapp, tmp_path, monkeypatch, startup):
    backend = make_backend(tmp_path, monkeypatch)
    root = tmp_path / "bundle"
    _write_manifest(root, "yt-dlp", "1.0", {"yt-dlp": b"old"}, "BUNDLED")
    provider = FakeProvider({"yt-dlp": _release("yt-dlp", "1.0", {"yt-dlp": b"old"})}, {})
    provider.supported_tools = ("yt-dlp",)
    backend._tool_updates._provider = provider
    backend._tool_updates._tool_resolver = ToolResolver(application_dir=root, user_data_dir=tmp_path / "user", environ={}, path_resolver=lambda _: None)
    backend._tool_updates._preference_reader = lambda key, default: {"check_on_startup": startup}
    backend._startup_update_timer.setInterval(1)
    try:
        backend.uiReady()
        assert not provider.calls
        deadline = time.monotonic() + 3
        while (not backend._tool_updates._startup_done or backend._tool_updates.busy) and time.monotonic() < deadline:
            qapp.processEvents()
            QTest.qWait(5)
        backend.uiReady()
        settle_qt_events(qapp)
        assert provider.calls == ([("check", "yt-dlp")] if startup else [])
        assert not backend._tool_updates.busy
        assert all(item["status"] != "checking" for item in backend._tool_updates.tools)
    finally:
        backend.prepareExit()


@pytest.mark.parametrize("startup,auto_install,failure", [(False, False, False), (True, False, False), (True, False, True), (True, True, False)])
def test_startup_worker_once_and_transaction(qapp, tmp_path, startup, auto_install, failure):
    app = tmp_path / "app"
    _write_manifest(app, "yt-dlp", "1.0", {"yt-dlp": b"old"}, "BUNDLED")
    owner = threading.get_ident()
    worker_threads = []

    class Provider(FakeProvider):
        supported_tools = ("yt-dlp",)

        def get_latest_version(self, key, current):
            worker_threads.append(threading.get_ident())
            if failure:
                self.calls.append(("check", key))
                raise OSError("network unavailable")
            return super().get_latest_version(key, current)

    provider = Provider({"yt-dlp": _release("yt-dlp", "2.0", {"yt-dlp": b"new"})}, {"yt-dlp.exe": b"new"})
    service = _service(app, tmp_path / "user", provider)
    service._background = True
    settings = SettingsService(tmp_path / "settings.json")
    service._preference_reader = settings.get
    service._preference_writer = lambda key, value: settings.set(key, value, save=True)
    service.savePreferences(startup, auto_install, "daily", "stable")
    finished = []
    service.operationFinished.connect(lambda name, ok: finished.append((name, ok, threading.get_ident())))
    try:
        assert all(tool["status"] != "checking" for tool in service.tools)
        service.startupCheck()
        service.startupCheck()
        deadline = time.monotonic() + 5
        while service.busy and time.monotonic() < deadline:
            qapp.processEvents()
            QTest.qWait(5)
        assert not service.busy
        assert len(worker_threads) == int(startup)
        assert all(thread != owner for thread in worker_threads)
        assert all(thread == owner for _, _, thread in finished)
        assert not any(tool["status"] == "checking" for tool in service.tools)
        if startup:
            assert service.tools[0]["status"] == ("check_unavailable" if failure else "update_success" if auto_install else "update_available")
            assert bool(settings.get("tool_updates.last_checked_at")) is not failure
        assert (app / "tools/yt-dlp/yt-dlp.exe").read_bytes() == (b"new" if startup and auto_install else b"old")
        assert SettingsService(settings.path).get("tool_updates.auto_install") is auto_install
        service.savePreferences(False, True, "daily", "stable")
        assert not settings.get("tool_updates.auto_install")
    finally:
        service.close()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_update_checkboxes_click_and_persist(qapp, tmp_path, monkeypatch, theme):
    from pathlib import Path
    from mediadock.models.enums import Theme
    from mediadock.app import dispose_qml_engine

    backend = make_backend(tmp_path, monkeypatch)
    backend._settings_model.general.theme = Theme(theme)
    backend._settings_service.set("tool_updates", {"check_on_startup": False, "auto_install": False}, save=True)
    backend._tool_updates._preference_reader = backend._settings_service.get
    engine = QQmlApplicationEngine()
    engine.setInitialProperties({"backend": backend})
    try:
        engine.load(QUrl.fromLocalFile(str(Path(__file__).parents[1] / "src/mediadock/qml/Main.qml")))
        window = engine.rootObjects()[0]
        window.findChild(QObject, "settingsDialog").open()
        window.findChild(QObject, "settingsNavigation").setProperty("currentIndex", 5)
        settle_qt_events(qapp)
        startup = window.findChild(QObject, "toolStartupCheck")
        auto = window.findChild(QObject, "toolAutoInstallCheck")
        for control in (startup, auto):
            assert control.property("enabled")
            assert not control.property("checked")
        def click(control):
            point = control.mapToScene(QPointF(12, control.height() / 2)).toPoint()
            QTest.mouseClick(window.findChild(QObject, "settingsDialog"), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
            settle_qt_events(qapp)
        click(auto)
        assert auto.property("checked") and startup.property("checked")
        assert SettingsService(backend._settings_service.path).get("tool_updates.auto_install") is False
        click(window.findChild(QObject, "toolPreferencesSave"))
        restored = SettingsService(backend._settings_service.path)
        assert restored.get("tool_updates.auto_install") is True
        assert restored.get("tool_updates.check_on_startup") is True
        click(startup)
        assert not startup.property("checked") and not auto.property("checked")
        click(window.findChild(QObject, "toolPreferencesSave"))
        assert SettingsService(backend._settings_service.path).get("tool_updates.auto_install") is False
    finally:
        backend.prepareExit()
        dispose_qml_engine(engine)
