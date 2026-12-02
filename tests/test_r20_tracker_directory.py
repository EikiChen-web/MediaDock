from pathlib import Path
import os
from threading import Event

import pytest

from mediadock.core.bt_network import new_profile
from mediadock.services.bt_import_fetch import fetch
from test_aria2_ui import backend, qapp
from test_aria2_http import until
from test_btux_rc4 import metadata


def test_mixed_manual_save(backend):
    urls = [f"udp://tracker.example.org/{i}" for i in range(60)]
    urls += [f"https://tracker.example.org/{i}?key=A%2Fb" for i in range(28)]
    text = "\n".join(urls + urls + urls[:22] + ["http://user:SECRET@host.example/a", "bad"])
    service = backend.btImports
    backend.btController._profile = new_profile("direct", consent=True)
    draft = {**service.globalSettings, "manual_enabled": True, "manual_text": text}
    assert backend.saveSettings({"globalTrackers": draft, "fileDownloadLimit": 123})
    assert service.globalSettings["manual_text"].splitlines() == urls
    assert backend._settings_service.load_model(reload=True).limit_for("file") == 123
    assert "110" in service.message and "2" in service.message
    stats = service.manualCounts(text)
    assert [stats[k] for k in ("valid", "duplicate", "invalid", "unavailable")] == [88, 110, 2, 60]
    assert "199" in stats["diagnostics"] and "认证" in stats["diagnostics"]
    assert "SECRET" not in stats["diagnostics"]
    assert backend.saveSettings({"globalTrackers": {**draft, "manual_text": "bad"}, "fileDownloadLimit": 234})
    assert not service.globalSettings["manual_enabled"] and not service.globalSettings["manual_text"]
    assert backend._settings_service.load_model(reload=True).limit_for("file") == 234
    assert backend.saveSettings({"globalTrackers": {**draft, "manual_text": "<html>bad</html>"}, "fileDownloadLimit": 345})
    assert not service.globalSettings["manual_enabled"] and not service.globalSettings["manual_text"]
    assert "输入未保存" in service.message and backend._settings_service.load_model(reload=True).limit_for("file") == 345


def test_fake_dns_explained(monkeypatch):
    monkeypatch.setattr("mediadock.services.bt_import_fetch.resolve_ipv4", lambda *_: ["198.18.2.1"])
    with pytest.raises(ValueError, match="Fake-IP"):
        fetch("https://ngosang.github.io/trackerslist/trackers_all.txt", new_profile("direct", consent=True),
              Event(), limit=1024)


@pytest.mark.parametrize("kind", ["video", "file", "bt"])
def test_directory_only_after_acceptance(backend, qapp, tmp_path, kind):
    directory = tmp_path / kind
    directory.mkdir()
    key = f"transfers.{kind}.last_download_directory"
    backend.setCurrentDownloadDirectory(str(directory))
    assert not backend._settings_service.get(key)
    backend._queue.set_scheduling_blocked(True)
    if kind == "video":
        assert backend.addDownload("https://example.org/video", False, "原始最高", "MKV", str(directory), False, "direct", "")
    elif kind == "file":
        backend._file_tool_status["available"] = True
        assert backend.addFileDownloads("https://example.org/a\nhttps://example.org/b", str(directory), "", 1, False, False)
    else:
        engine = backend.btController
        engine.preview = metadata()
        engine.files.reset(engine.preview["files"])
        assert engine.enqueue(str(directory), False, 0, 0)
        until(qapp, lambda: not engine.creating)
    assert backend._queue.tasks
    assert backend._settings_service.get(key) == str(directory)
    assert backend.saveSettings({})
    assert backend._settings_service.load_model(reload=True).transfers[kind]["last_download_directory"] == str(directory)
    assert backend.recallDownloadDirectory(kind) == str(directory)
    for other in {"video", "file", "bt"} - {kind}:
        assert not backend._settings_service.get(f"transfers.{other}.last_download_directory")


def test_proxy_connect_tls_cache_and_route_snapshot(backend, qapp, monkeypatch):
    from socketserver import StreamRequestHandler, ThreadingTCPServer
    import ssl
    from threading import Thread

    seen, names = [], []
    fixture = Path(__file__).parent / "fixtures" / "aria2-http"
    cert = fixture / "tracker-source-cert.txt"
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(cert, fixture / "test-only-key.txt")
    server_tls.set_servername_callback(lambda _sock, host, _ctx: names.append(host))
    trusted_context = ssl.create_default_context(cafile=str(cert))
    body = [b"https://tracker.example.org/announce\nhttps://tracker.example.org/announce\nbad\n"]
    response = [b"200 OK", b""]

    class Tunnel(StreamRequestHandler):
        def handle(self):
            seen.append(self.rfile.readline().strip())
            while self.rfile.readline() not in {b"\r\n", b""}:
                pass
            self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            try:
                with server_tls.wrap_socket(self.connection, server_side=True) as tls:
                    with tls.makefile("rb") as request:
                        seen.append(request.readline().strip())
                        while request.readline() not in {b"\r\n", b""}:
                            pass
                    tls.sendall(b"HTTP/1.1 " + response[0] + b"\r\n" + response[1] +
                                f"Content-Length: {len(body[0])}\r\n\r\n".encode() + body[0])
            except ssl.SSLError:
                pass

    service = backend.btImports
    url = "https://source.example.org/list"
    profile = new_profile("direct", consent=True)
    backend.btController._profile = profile
    backend.btController.stateChanged.emit()
    monkeypatch.setattr("mediadock.services.bt_import_fetch.resolve_ipv4", lambda *_: pytest.fail("unexpected destination DNS"))
    with ThreadingTCPServer(("127.0.0.1", 0), Tunnel) as proxy:
        thread = Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        endpoint = f"http://127.0.0.1:{proxy.server_address[1]}"
        try:
            assert backend.saveSettings({"proxyUrl": endpoint})
            assert service.fetchGlobalSource(url, "http_proxy")
            until(qapp, lambda: not service.source_cancel)
            assert "TLS" in service.message and not service.globalSourceStatus(url)["cache_valid"]
            monkeypatch.setattr(ssl, "create_default_context", lambda: trusted_context)
            assert service.fetchGlobalSource(url, "http_proxy")
            until(qapp, lambda: not service.source_cancel)
            assert seen[-2:] == [b"CONNECT source.example.org:443 HTTP/1.1", b"GET /list HTTP/1.1"]
            assert names[-1] == "source.example.org"
            original = service.sources_data[0].copy()
            assert original["urls"] == ["https://tracker.example.org/announce"]
            assert original["invalid"] == original["duplicate"] == 1
            draft = {**service.globalSettings, "url_enabled": True, "source_url": url, "fetch_route": "http_proxy"}
            assert backend.saveSettings({"globalTrackers": draft})
            assert service.globalSettings["fetch_route"] == "http_proxy"
            meta = metadata()
            meta.update(private=False, profile=profile)
            assert service.apply_templates(meta)["tracker_config"]["effective"][-1]["url"] == original["urls"][0]
            assert backend.btController.networkProfile == profile
            body[0] = b"bad"
            assert service.fetchGlobalSource(url)
            until(qapp, lambda: not service.source_cancel)
            assert "没有有效" in service.message and service.sources_data[0]["digest"] == original["digest"]
            for location in (b"https://127.0.0.1/private", b"https://host.localhost./", b"http://source.example.org/"):
                response[:] = [b"302 Found", b"Location: " + location + b"\r\n"]
                before = len(names)
                assert service.fetchGlobalSource(url)
                until(qapp, lambda: not service.source_cancel)
                assert len(names) == before + 1 and service.sources_data[0]["digest"] == original["digest"]
            response[:] = [b"200 OK", b""]
            body[0] = b"https://tracker.example.org/new"
            assert service.fetchGlobalSource(url)
            next(iter(service.pending.values())).result(timeout=5)
            assert backend.saveSettings({"globalTrackers": {**draft, "fetch_route": "bt"}})
            until(qapp, lambda: not service.source_cancel)
            assert service.sources_data[0]["digest"] == original["digest"]
        finally:
            proxy.shutdown()
            thread.join()
    with pytest.raises(ValueError, match="代理不可用"):
        fetch(url, profile, Event(), tracker_proxy=endpoint, limit=1024)


@pytest.mark.parametrize("url", ["https://localhost./", "https://host.internal./", "https://0x7f.1/",
                                 "https://[::1]/", "https://198.18.2.1/", "https://9.9.9.9:0/",
                                 "https://u:p@source.example.org/", "http://source.example.org/"])
def test_proxy_target_policy(url):
    from mediadock.services.bt_import_fetch import checked_url
    with pytest.raises(ValueError):
        checked_url(url, new_profile("direct", consent=True), tracker_proxy=True)


@pytest.mark.skipif(not os.environ.get("MEDIADOCK_R20_PUBLIC_PROXY"), reason="requires explicit proxy and public fetch")
def test_public_list_through_configured_proxy(backend, qapp):
    url = "https://ngosang.github.io/trackerslist/trackers_all.txt"
    service = backend.btImports
    profile = new_profile("direct", consent=True)
    backend.btController._profile = profile
    backend._settings_service.set("bt_profile", profile, save=True)
    backend.btController.stateChanged.emit()
    draft = {**service.globalSettings, "source_url": url, "fetch_route": "http_proxy"}
    assert backend.saveSettings({"proxyUrl": os.environ["MEDIADOCK_R20_PUBLIC_PROXY"], "globalTrackers": draft})
    assert service.fetchGlobalSource(url)
    until(qapp, lambda: not service.source_cancel)
    status = service.globalSourceStatus(url)
    assert status["cache_valid"], service.message
    record = backend._settings_service.load()["tracker_sources"][0]
    assert status["valid"] == len(record["urls"]) > 0
    assert backend.btController.networkProfile == profile and not backend._queue.tasks
    assert backend._settings_service.get("bt_profile") == profile
    print({key: status[key] for key in ("valid", "duplicate", "invalid", "unavailable", "digest")})


def test_three_menus_and_drafts(backend, qapp, tmp_path):
    from PySide6.QtCore import QObject, QPointF
    from mediadock.app import dispose_qml_engine
    from test_workspace_ui import scene
    from test_bt_tracker_selection_qml import settle

    engine, window, warnings = scene(backend)
    try:
        window.resize(800, 600)
        for kind, field in (("video", "mainDownloadDirectoryField"), ("file", "fileDownloadDirectory"), ("bt", "btDirectory")):
            destination = tmp_path / kind
            destination.mkdir()
            backend._remember_download_directory(kind, str(destination))
            backend.setWorkspace("http" if kind == "file" else kind)
            settle(qapp)
            window.findChild(QObject, {"file": "fileOptions", "video": "videoOptions", "bt": "btAddTask"}[kind]).clicked.emit()
            surface = window.findChild(QObject, "btImportWindow") if kind == "bt" else window
            if kind == "bt":
                surface.resize(680, 530)
            settle(qapp)
            widget = window.findChild(QObject, field)
            recall = window.findChild(QObject, kind + "RecallDirectory")
            default = window.findChild(QObject, kind + "DefaultDirectory")
            button = window.findChild(QObject, kind + "DirectoryMenu")
            for control in (button, widget):
                point = control.mapToScene(QPointF(0, 0))
                assert control.isVisible() and control.width() > 0 and control.height() > 0
                assert 0 <= point.x() <= surface.width() - control.width() + 1
                assert 0 <= point.y() <= surface.height() - control.height() + 1
            recall.triggered.emit()
            settle(qapp)
            assert widget.property("text") == str(destination)
            widget.setProperty("text", str(tmp_path / "edited"))
            backend.stateChanged.emit()
            assert widget.property("text") == str(tmp_path / "edited")
            default.triggered.emit()
            assert widget.property("text") == backend._settings_model.directory_for(kind)
            destination.rmdir()
            recall.triggered.emit()
            assert widget.property("text") == backend._settings_model.directory_for(kind)
            assert backend.lastDownloadDirectories[kind] == str(destination)
            window.findChild(QObject, {"file": "fileOptionsDialog", "video": "videoOptionsDialog", "bt": "btImportWindow"}[kind]).close()
            settle(qapp)
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


@pytest.mark.parametrize("exclusive", [True, False])
def test_bt_accepted_parent_survives_start_failure(backend, qapp, tmp_path, monkeypatch, exclusive):
    engine = backend.btController
    parent = tmp_path / "C"
    parent.mkdir()
    engine.preview = metadata()
    engine.files.reset(engine.preview["files"])
    assert engine.enqueue(str(tmp_path / "missing"), False, 0, 0, exclusive)
    until(qapp, lambda: not engine.creating)
    assert not backend.lastDownloadDirectories["bt"]
    def rejected_start(_task_id):
        raise RuntimeError("synthetic start failure")
    monkeypatch.setattr(backend._queue, "start", rejected_start)
    assert engine.enqueue(str(parent), True, 0, 0, exclusive)
    until(qapp, lambda: not engine.creating)
    assert len(backend._queue.tasks) == 1 and backend.lastDownloadDirectories["bt"] == str(parent)
    assert not backend._settings_service.get("bt_import_directory")


def test_file_conflict_and_memory_write_failure(backend, tmp_path, monkeypatch):
    target = tmp_path / "B"
    target.mkdir()
    (target / "conflict").touch()
    backend._file_tool_status["available"] = True
    assert not backend.addFileDownloads("https://example.org/a", str(target), "conflict", 1, False, False)
    assert not backend.lastDownloadDirectories["file"]
    def fail_write(*args, **kwargs):
        raise OSError("fixture")
    monkeypatch.setattr(backend._settings_service, "save_model", fail_write)
    assert backend.addFileDownloads("https://example.org/a", str(target), "safe", 1, False, False)
    assert len(backend._queue.tasks) == 1 and not backend.lastDownloadDirectories["file"]


@pytest.mark.parametrize("first", ["manual", "auto"])
def test_scheduled_refresh_keeps_manual_preview(backend, qapp, monkeypatch, first):
    import hashlib
    from mediadock.services.bt_import_fetch import FetchResult
    service = backend.btImports
    gates = {kind: Event() for kind in ("manual", "auto")}
    def read(source, *_args, **_kwargs):
        label = source.rsplit("/", 1)[1]
        assert gates[label].wait(5)
        body = ("http://127.0.0.1/" + label).encode()
        return FetchResult(body, "", "", hashlib.sha256(body).hexdigest())
    monkeypatch.setattr("mediadock.services.bt_import_service.fetch", read)
    service.sources_data.append({"id": "a" * 32, "url": "http://127.0.0.1/auto", "auto": True, "urls": []})
    assert service.fetchGlobalSource("http://127.0.0.1/manual")
    service._auto_refresh()
    assert len(service.pending) == 2
    gates[first].set()
    until(qapp, lambda: len(service.pending) == 1)
    gates["auto" if first == "manual" else "manual"].set()
    until(qapp, lambda: not service.pending)
    assert service.sourcePreview["source_url"].endswith("/manual")
    assert all(service.globalSourceStatus("http://127.0.0.1/" + kind)["cache_valid"] for kind in gates)


def test_all_three_restart_in_one_data_root(qapp, tmp_path, monkeypatch):
    from mediadock.ui.backend import AppBackend
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "data"))
    paths = {kind: str(tmp_path / name) for kind, name in zip(("video", "file", "bt"), "ABC")}
    for path in paths.values():
        Path(path).mkdir()
    owner = AppBackend()
    try:
        assert not any(owner.lastDownloadDirectories.values())
        owner._queue.set_scheduling_blocked(True)
        owner._file_tool_status["available"] = True
        assert owner.addDownload("https://example.org/video", True, "原始最高", "MKV", paths["video"], False, "direct", "")
        assert owner.addFileDownloads("https://example.org/1\nhttps://example.org/2", paths["file"], "", 1, False, True)
        owner.btController.preview = metadata()
        owner.btController.files.reset(owner.btController.preview["files"])
        assert owner.btController.enqueue(paths["bt"], False, 0, 0)
        until(qapp, lambda: not owner.btController.creating)
        assert owner.lastDownloadDirectories == paths
    finally:
        owner.prepareExit()
    restored = AppBackend()
    try:
        assert {kind: restored.recallDownloadDirectory(kind) for kind in paths} == paths
        assert len(restored._queue.tasks) == 4
    finally:
        restored.prepareExit()


def test_fake_ip_shortcut_changes_only_list_draft(backend, qapp, monkeypatch):
    from PySide6.QtCore import QObject
    from mediadock.app import dispose_qml_engine
    from mediadock.services.bt_import_fetch import ImportFailure, FetchResult
    from test_workspace_ui import scene
    from test_bt_tracker_selection_qml import settle
    import hashlib
    route_calls = []
    def read(_url, _profile, _cancel, **options):
        route_calls.append(options.get("tracker_proxy"))
        if not route_calls[-1]:
            raise ImportFailure("Direct DNS 返回 Fake-IP 保留地址，无法直连")
        body = b"https://tracker.example.org/a"
        return FetchResult(body, "", "", hashlib.sha256(body).hexdigest())
    monkeypatch.setattr("mediadock.services.bt_import_service.fetch", read)
    endpoint = "http://127.0.0.1:32101"
    assert backend.saveSettings({"proxyUrl": endpoint})
    profile = new_profile("direct", consent=True)
    backend.btController._profile = profile
    backend.btController.stateChanged.emit()
    scene_engine, window, warnings = scene(backend)
    try:
        backend.openSettings("bt")
        settle(qapp)
        window.findChild(QObject, "trackerSourceUrl").setProperty("text", "https://source.example.org/list")
        assert not route_calls
        window.findChild(QObject, "fetchGlobalTrackerSource").clicked.emit()
        until(qapp, lambda: not backend.btImports.busy)
        retry = window.findChild(QObject, "retryTrackerWithProxy")
        assert retry.property("visible")
        retry.clicked.emit()
        until(qapp, lambda: not backend.btImports.busy)
        assert route_calls == [None, endpoint]
        assert backend.btImports.globalSettings["fetch_route"] == "bt"
        window.findChild(QObject, "settingsSave").clicked.emit()
        assert backend.btImports.globalSettings["fetch_route"] == "http_proxy"
        assert backend.btController.networkProfile == profile and not warnings
    finally:
        dispose_qml_engine(scene_engine)
