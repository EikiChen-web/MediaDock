from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import gzip
import hashlib
import socket
from threading import Event, Thread
import time

import pytest

from mediadock.core.bt_network import default_profile, new_profile
from mediadock.services.bt_import_fetch import fetch, checked_url, connect_socket
from mediadock.services.bt_import_service import extract_inputs
from test_aria2_ui import backend, qapp
from test_aria2_http import until


@contextmanager
def server():
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_GET(self):
            requests.append((self.path, dict(self.headers)))
            if self.path in {"/drip-header", "/drip-chunk"}:
                try:
                    if self.path == "/drip-chunk":
                        self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
                    for _ in range(50):
                        self.wfile.write(b"H"); self.wfile.flush(); time.sleep(.03)
                except OSError:
                    pass
                return
            body = b"http://127.0.0.1:8181/announce\nhttp://127.0.0.1:8181/announce\n"
            if self.path == "/redirect":
                self.send_response(302); self.send_header("Location", "/nosuffix"); self.end_headers(); return
            if self.path == "/bad-redirect":
                self.send_response(302); self.send_header("Location", "file:///private"); self.end_headers(); return
            if self.path == "/304" and self.headers.get("If-None-Match"):
                self.send_response(304); self.end_headers(); return
            if self.path == "/html":
                body = b"<html>login</html>"
            if self.path == "/invalid-line":
                body += b"not-a-tracker\n"
            if self.path == "/gzip":
                body = gzip.compress(b"x" * 100000)
            if self.path == "/big":
                body = b"x" * 10000
            if self.path == "/empty":
                body = b""
            if self.path == "/slow":
                time.sleep(.15)
            self.send_response(200)
            if self.path == "/gzip":
                self.send_header("Content-Encoding", "gzip")
            self.send_header("ETag", '"fixture1"')
            self.send_header("Content-Length", str(len(body) + (20 if self.path == "/truncated" else 0)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % http.server_port, requests
    finally:
        http.shutdown(); http.server_close(); thread.join(timeout=3)


def test_redirect_bounded_read_hash_and_validators():
    with server() as (url, requests):
        result = fetch(url+"/redirect", default_profile(), Event(), limit=1024)
        assert result.digest == hashlib.sha256(result.body).hexdigest()
        assert result.etag == '"fixture1"'
        assert [p for p, _ in requests] == ["/redirect", "/nosuffix"]
        assert fetch(url+"/304", default_profile(), Event(), limit=1024, etag=result.etag).not_modified


@pytest.mark.parametrize("path,limit", [("/bad-redirect", 1024), ("/big", 1024), ("/gzip", 1024), ("/empty", 1024), ("/truncated", 1024)])
def test_fetch_rejects_unsafe_or_incomplete(path, limit):
    with server() as (url, _):
        with pytest.raises(ValueError):
            fetch(url+path, default_profile(), Event(), limit=limit)


def test_cancel_and_total_timeout():
    cancel = Event(); cancel.set()
    with server() as (url, _):
        with pytest.raises(ValueError, match="取消"):
            fetch(url+"/slow", default_profile(), cancel, limit=1024)
        with pytest.raises(ValueError):
            fetch(url+"/slow", default_profile(), Event(), limit=1024, total_timeout=.05)


@pytest.mark.parametrize("url", ["http://127.0.0.1/a", "http://192.168.1.2/a", "http://localhost/a", "http://10.0.0.1/a", "http://u:p@x.org/a", "file:///x"])
def test_public_address_and_auth_policy(url):
    with pytest.raises(ValueError):
        checked_url(url, new_profile("direct", consent=True))


def test_socks_domain_atyp_does_not_resolve_destination_or_fallback(monkeypatch):
    calls = []
    class Sock:
        def __init__(self):
            self.reply = bytearray(b"\x05\x00\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
        def sendall(self, data): calls.append(data)
        def recv(self, count):
            result = bytes(self.reply[:count]); del self.reply[:count]; return result
        def close(self): pass
    sock = Sock()
    def connect(endpoint, **kwargs):
        assert endpoint == ("127.0.0.1", 7897)
        return sock
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_: pytest.fail("destination resolved locally"))
    p = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=7897)
    assert connect_socket("tracker.example.org", 443, p, 1) is sock
    assert calls[1][3] == 3 and b"tracker.example.org" in calls[1]
    def failed(*_, **__): raise OSError("private details")
    monkeypatch.setattr(socket, "create_connection", failed)
    with pytest.raises(OSError): connect_socket("tracker.example.org", 443, p, 1)


def test_batch_extraction_limit_no_implicit_suffixless_or_html_scraping():
    magnet = "magnet:?xt=urn:btih:" + "a"*40
    assert extract_inputs("text " + magnet + "\nhttps://x.org/a.torrent\n" + magnet) == [magnet, "https://x.org/a.torrent"]
    with pytest.raises(ValueError): extract_inputs("https://x.org/asset")
    assert extract_inputs("https://x.org/asset", True) == ["https://x.org/asset"]
    with pytest.raises(ValueError): extract_inputs("\n".join(f"https://x.org/{i}.torrent" for i in range(21)))
    with pytest.raises(ValueError, match="HTML"): extract_inputs('<a href="https://x.org/a.torrent">a</a>')


def test_source_cache_failure_and_304_preserve_last_valid(backend, qapp):
    service = backend.btImports
    with server() as (url, requests):
        assert service.fetchSource(url+"/304")
        until(qapp, lambda: not service.source_cancel)
        assert {key: service.sourcePreview[key] for key in ("valid", "duplicate", "invalid", "unavailable")} == {"valid": 1, "duplicate": 1, "invalid": 0, "unavailable": 0}
        assert service.sourcePreview["labels"] and service.sourcePreview["etag_cached"]
        assert service.saveSource()
        original = service.sources_data[0].copy()
        assert not original["auto"] and not original["template"]
        assert service.refreshSource(original["id"])
        until(qapp, lambda: not service.source_cancel)
        assert service.sources_data[0]["urls"] == original["urls"]
        assert requests[-1][1]["If-None-Match"] == '"fixture1"'
        assert service.fetchSource(url+"/html")
        until(qapp, lambda: not service.source_cancel)
        assert service.sources_data[0]["digest"] == original["digest"]
        assert not service.sourcePreview
        assert service.fetchSource(url+"/slow")
        service.cancelSources()
        until(qapp, lambda: not service.source_cancel)
        assert not service.sourcePreview
        assert service.sources_data[0]["digest"] == original["digest"]


def test_profile_switch_rejects_late_fetch(backend, qapp):
    service = backend.btImports
    with server() as (url, _):
        assert service.fetchSource(url+"/slow")
        backend.btController._profile = new_profile("direct", consent=True)
        backend.btController.stateChanged.emit()
        until(qapp, lambda: not service.source_cancel)
        assert not service.sourcePreview


def test_mixed_source_counts_visible_and_filtered_cache_usable(backend, qapp):
    service = backend.btImports
    with server() as (url, _):
        assert service.fetchSource(url+"/nosuffix")
        until(qapp, lambda: not service.source_cancel)
        assert service.saveSource()
        original = service.sources_data[0].copy()
        assert service.fetchSource(url+"/invalid-line")
        until(qapp, lambda: not service.source_cancel)
        assert {key: service.sourcePreview[key] for key in ("valid", "duplicate", "invalid", "unavailable")} == {"valid": 1, "duplicate": 1, "invalid": 1, "unavailable": 0}
        assert service.sourcePreview["labels"]
        assert service.saveSource() and not service.applySource(["unrelated"])
        assert service.sources_data[0] == original
        assert service.sources_data[1]["urls"] == original["urls"]
        assert service.globalSourceStatus(url+"/invalid-line")["cache_valid"]


@pytest.mark.parametrize("path", ["/drip-header", "/drip-chunk"])
def test_absolute_deadline_interrupts_slow_protocol_read(path):
    with server() as (url, _):
        began = time.monotonic()
        with pytest.raises(ValueError, match="超时"):
            fetch(url+path, default_profile(), Event(), limit=1024, total_timeout=.15)
        assert time.monotonic() - began < .7


def test_cancel_interrupts_socket_and_service_close(backend, qapp):
    service = backend.btImports
    with server() as (url, requests):
        assert service.fetchSource(url+"/drip-header")
        until(qapp, lambda: requests)
        began = time.monotonic()
        service.close()
        assert time.monotonic() - began < .7
        assert not service.sourcePreview
        assert all(f.done() for f in service.pending.values())


def test_html_torrent_batch_keeps_independent_errors_and_cleans_up(backend, qapp):
    service = backend.btImports
    with server() as (url, _):
        assert service.importText(url+"/html\n"+url+"/nosuffix", True)
        until(qapp, lambda: all(item["state"] == "error" for item in service.items))
        assert len(service.items) == 2
        assert all(item["error"] == "不是有效种子文件" for item in service.items)
        assert not backend._queue.tasks
        service.cancelBatch()


def test_cancel_after_worker_emit_before_queued_source_delivery(backend, qapp):
    service = backend.btImports
    with server() as (url, _):
        assert service.fetchSource(url+"/nosuffix")
        # Block only this test's owner-thread event processing until the worker
        # has emitted; closing before Qt delivery must invalidate that packet.
        next(iter(service.pending.values())).result(timeout=3)
        assert service.source_cancel
        service.cancelSources()
        until(qapp, lambda: not service.source_cancel)
        assert not service.sourcePreview
        assert not service.sources_data


def test_failed_auto_refresh_is_throttled_for_twenty_four_hours(backend, qapp, monkeypatch):
    service = backend.btImports
    clock = [200000.0]
    monkeypatch.setattr("mediadock.services.bt_import_service.time.time", lambda: clock[0])
    with server() as (url, requests):
        service.sources_data = [{"id": "a"*32, "url": url+"/html", "auto": True,
                                "fetched_at": 1, "urls": ["http://127.0.0.1/announce"], "digest": "valid-cache"}]
        service._auto_refresh()
        until(qapp, lambda: not service.source_cancel)
        assert len(requests) == 1 and service.sources_data[0]["digest"] == "valid-cache"
        clock[0] += 86399
        service._auto_refresh()
        assert not service.source_cancel and len(requests) == 1
        clock[0] += 1
        service._auto_refresh()
        until(qapp, lambda: not service.source_cancel)
        assert len(requests) == 2 and service.sources_data[0]["digest"] == "valid-cache"


def test_windows_dns_returns_only_ipv4_and_releases_query():
    from mediadock.services.import_dns import resolve_ipv4, _pending
    assert resolve_ipv4("localhost", Event(), time.monotonic()+2) == ["127.0.0.1"]
    assert not _pending


def test_confirmed_magnet_manual_supplement_survives_template_processing(backend):
    from copy import deepcopy
    from mediadock.core.bt_trackers import initial, edit
    meta = {"private": False, "profile": default_profile(), "trackers": []}
    config = edit({**meta, "public_tracker_consent": True, "private": None, "trackers": initial([])},
                  "add", text="http://127.0.0.1/announce?owned=manual")
    meta["tracker_config"] = deepcopy(config)
    service = backend.btImports
    assert service.apply_templates(meta)["tracker_config"] == config
    service.settings.set("bt_global_trackers", {"manual_enabled": True, "manual_text": "http://127.0.0.1/template"})
    result = service.apply_templates(meta)["tracker_config"]
    assert result["effective"][0] == config["effective"][0]
    assert result["original"] == [] and result["revision"] == 2
    assert meta["tracker_config"] == config
    assert service.apply_templates({**meta, "private": None}) == {**meta, "private": None}


def test_slow_socks_negotiation_obeys_absolute_deadline():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0)); listener.listen(1)
    stop = Event()
    def serve():
        connection, _ = listener.accept()
        with connection:
            connection.recv(3); connection.sendall(b"\x05")
            stop.wait(2)
    worker = Thread(target=serve, daemon=True); worker.start()
    p = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=listener.getsockname()[1])
    try:
        began = time.monotonic()
        with pytest.raises(ValueError, match="超时"):
            fetch("https://tracker.example.org/owned", p, Event(), limit=1024, total_timeout=.15)
        assert time.monotonic()-began < .7
    finally:
        stop.set(); listener.close(); worker.join(2)
        assert not worker.is_alive()


def test_dns_cancel_keeps_callback_alive_until_late_windows_completion(monkeypatch):
    import ctypes as C
    from types import SimpleNamespace
    import mediadock.services.import_dns as dns
    saved = {}
    class Function:
        def __init__(self, call): self.call = call
        def __call__(self, *args): return self.call(*args)
    def query(request, result, cancel):
        saved["key"] = request._obj.context
        saved["result"] = result._obj
        saved["callback"] = request._obj.callback
        return 9506
    def cancelled(_):
        saved["cancel_called"] = True
        return 0
    dll = SimpleNamespace(DnsQueryEx=Function(query), DnsCancelQuery=Function(cancelled),
                          DnsRecordListFree=Function(lambda *_: None))
    monkeypatch.setattr(C, "WinDLL", lambda *_a, **_k: dll)
    with pytest.raises(ValueError, match="超时"):
        dns.resolve_ipv4("owned.example.org", Event(), time.monotonic()+.05)
    assert saved["cancel_called"] and saved["key"] in dns._pending
    saved["result"].status = 995
    saved["callback"](saved["key"], C.pointer(saved["result"]))
    assert saved["key"] not in dns._pending
