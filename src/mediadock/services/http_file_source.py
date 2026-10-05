"""HTTP policy boundary. aria2 alone chooses ranges, schedules and writes files.

The fixed upstream aria2 has no HTTP-only redirect switch. This bounded relay
checks every upstream response (including redirects); it never assembles parts.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import deque
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
import http.client
import re
import secrets
import socket
import ssl
from threading import Lock, Thread
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from mediadock.core.file_transfer import HTTP_RETRY_POLICY, validate_url, validate_http_proxy


class FileTransferError(Exception):
    def __init__(self, category: str, message: str, *, transient=False, code="unknown", retry_after=0):
        super().__init__(message)
        self.category = category
        self.transient = transient
        self.code = code
        self.retry_after = retry_after


def io_failure(exc, *, proxy=False):
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    code = "unknown_io"
    if isinstance(reason, ssl.SSLCertVerificationError):
        return FileTransferError("tls", "TLS 错误：证书验证失败", code="tls_certificate")
    if isinstance(reason, (ssl.SSLEOFError, ssl.SSLZeroReturnError, http.client.IncompleteRead)):
        code = "premature_eof"
    elif isinstance(reason, ssl.SSLError):
        return FileTransferError("tls", "TLS 错误：安全连接失败", code="tls_protocol")
    elif isinstance(reason, TimeoutError):
        code = "read_timeout"
    elif isinstance(reason, (ConnectionError, http.client.RemoteDisconnected)):
        code = "connection_interrupted"
    elif isinstance(reason, socket.gaierror) and reason.errno in {socket.EAI_AGAIN, 11002}:
        code = "temporary_dns"
    elif isinstance(reason, OSError) and (getattr(reason, "winerror", None) or reason.errno) in {10060, 10065, 101, 113}:
        code = "temporary_connect"
    return FileTransferError("proxy" if proxy else "http", "HTTP 错误：传输连接中断；已保留断点",
                             transient=code != "unknown_io", code=code)


def retry_after_seconds(value):
    if not value:
        return None
    try:
        delay = float(value) if value.strip().isdigit() else (parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds()
        if 0 <= delay <= HTTP_RETRY_POLICY["max_retry_after"]:
            return delay
    except (ValueError, TypeError, OverflowError):
        pass
    return None


class HttpOnlyRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            validate_url(newurl)
        except ValueError:
            raise FileTransferError("http", "HTTP 错误：重定向策略拒绝", code="redirect_policy") from None
        if req.full_url.startswith("https:") and not newurl.startswith("https:"):
            raise FileTransferError("tls", "TLS 错误：拒绝 HTTPS 降级重定向")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class ExplicitProxy(urllib.request.ProxyHandler):
    """Apply the chosen snapshot, ignoring ambient NO_PROXY/Windows bypass rules."""
    def proxy_open(self, req, proxy, protocol):
        parsed = urlsplit(validate_http_proxy(proxy))
        host = parsed.netloc
        req.set_proxy(host, "http")
        return None


def open_source(transfer: dict, range_header: str = ""):
    try:
        proxy = validate_http_proxy(transfer["network"].get("proxy", ""))
    except ValueError:
        raise FileTransferError("proxy", "代理设置无效：普通文件仅支持无凭据 HTTP 代理") from None
    opener = urllib.request.build_opener(
        ExplicitProxy({"http": proxy, "https": proxy} if proxy else {}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()), HttpOnlyRedirect(),
    )
    headers = {"Accept-Encoding": "identity", "User-Agent": "MediaDock-HTTP/0.1"}
    if range_header:
        if not re.fullmatch(r"bytes=\d+-\d*", range_header):
            raise FileTransferError("http", "HTTP 错误：无效分段请求")
        headers["Range"] = range_header
    validator = transfer.get("validator", {})
    if validator.get("etag"):
        headers["If-Match"] = validator["etag"]
    elif validator.get("modified"):
        headers["If-Unmodified-Since"] = validator["modified"]
    try:
        response = opener.open(urllib.request.Request(validate_url(transfer["original_url"]), headers=headers),
                               timeout=HTTP_RETRY_POLICY["source_timeout"])
        if response.status not in {200, 206}:
            response.close()
            raise FileTransferError("http", "HTTP 错误：未返回文件内容")
        current = resource_info(response)
        for key in ("etag", "modified", "size"):
            if validator.get(key) is not None and current.get(key) != validator[key]:
                response.close()
                raise FileTransferError("resume", "无法续传：远端资源已变化，部分文件已保留")
        if range_header and response.status == 206:
            requested = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header)
            content = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
            length = response.headers.get("Content-Length", "")
            if (not content or int(content[1]) != int(requested[1]) or int(content[2]) < int(content[1])
                    or int(content[2]) >= int(content[3]) or not length.isdigit()
                    or int(length) != int(content[2])-int(content[1])+1
                    or (requested[2] and int(content[2]) != min(int(requested[2]), int(content[3])-1))):
                response.close()
                raise FileTransferError("resume", "无法续传：Range 响应不一致，已保留断点", code="invalid_range")
        elif range_header and validator.get("ranges"):
            response.close()
            raise FileTransferError("resume", "无法续传：服务器不再支持 Range，已保留断点", code="range_lost")
        return response
    except urllib.error.HTTPError as exc:
        code = exc.code
        header = exc.headers.get("Retry-After")
        delay = retry_after_seconds(header)
        exc.close()
        transient = code in {408, 500, 502, 503, 504} or (code == 429 and delay is not None)
        if header and delay is None:
            transient = False
        raise FileTransferError("resume" if code == 412 else "http", f"HTTP 错误：{code}",
                                transient=transient, code=f"http_{code}", retry_after=delay or 0) from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        raise io_failure(exc, proxy=bool(proxy)) from None


def resource_info(response) -> dict:
    etag = response.headers.get("ETag", "")
    etag = etag if re.fullmatch(r'"[\x21\x23-\x7e]*"', etag) else None
    modified = response.headers.get("Last-Modified")
    if modified and (len(modified) > 80 or any(ord(c) < 32 for c in modified)):
        modified = None
    if modified:
        try:
            changed = parsedate_to_datetime(modified)
            dated = parsedate_to_datetime(response.headers.get("Date", ""))
            if changed.tzinfo is None or dated.tzinfo is None or (dated-changed).total_seconds() < 60:
                modified = None
        except (ValueError, TypeError, OverflowError):
            modified = None
    size = response.headers.get("Content-Length")
    if response.status == 206:
        match = re.fullmatch(r"bytes \d+-\d+/(\d+)", response.headers.get("Content-Range", ""))
        size = match[1] if match else None
    return {"etag": etag, "modified": modified,
            "size": int(size) if size and size.isdigit() else None}


def probe_source(transfer: dict, resuming: bool) -> dict:
    with open_source(transfer, "bytes=0-0") as response:
        info = resource_info(response)
        range_supported = response.status == 206
    if resuming:
        old = transfer.get("validator", {})
        if not range_supported:
            raise FileTransferError("resume", "无法续传：服务器不支持 Range，部分文件已保留；请明确重新下载")
        if not (old.get("etag") or old.get("modified") or transfer.get("expected_sha256")):
            raise FileTransferError("resume", "无法续传：没有可靠资源验证信息，部分文件已保留")
    return {**info, "ranges": range_supported}


class RelayState:
    """One registration's bounded request evidence and sticky safety failure."""
    def __init__(self, report=None):
        self.lock = Lock()
        self.tail = deque(maxlen=32)
        self.fatal = None
        self.last_transient = None
        self.cooldown = 0.0
        self.sequence = 0
        self.report = report

    def request(self):
        with self.lock:
            self.sequence += 1
            return self.sequence

    def record(self, summary, failure=None):
        with self.lock:
            self.tail.append(summary)
            if failure is not None:
                if failure.transient:
                    self.last_transient = failure
                    self.cooldown = max(self.cooldown, time.monotonic()+max(HTTP_RETRY_POLICY["retry_wait"], failure.retry_after))
                else:
                    self.fatal = self.fatal or failure
        if self.report:
            self.report(summary)

    def failure(self):
        with self.lock:
            return self.fatal

    def wait_delay(self):
        with self.lock:
            return max(0, self.cooldown-time.monotonic())

    def snapshot(self):
        with self.lock:
            return self.last_transient, list(self.tail)


class HttpFileSource:
    """Ephemeral token-addressed GET relay, never an open HTTP proxy."""
    def __init__(self):
        self.entries = {}
        self.lock = Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                self.connection.settimeout(4)
                with owner.lock:
                    entry = owner.entries.get(self.path)
                if entry is None:
                    self.send_error(404)
                    return
                transfer, stopped, state = entry
                if stopped.is_set():
                    return
                if state.failure() or stopped.wait(state.wait_delay()) or state.failure():
                    self.close_connection = True
                    return
                sent = False
                written = 0
                failure = None
                code = "ok"
                requested = self.headers.get("Range", "")
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", requested)
                summary = {"request": state.request(), "range_requested": bool(match), "range_start": int(match[1]) if match else 0,
                           "range_end": int(match[2]) if match and match[2] else None}
                try:
                    with open_source(transfer, requested) as response:
                        expected = response.headers.get("Content-Length", "")
                        expected = int(expected) if expected.isdigit() else None
                        self.send_response(response.status)
                        for header in ("Content-Length", "Content-Range", "Content-Type", "ETag", "Last-Modified", "Accept-Ranges"):
                            if response.headers.get(header):
                                self.send_header(header, response.headers[header])
                        self.send_header("Connection", "close")
                        self.end_headers()
                        sent = True
                        while not stopped.is_set():
                            block = response.read(65536)
                            if not block:
                                if expected is not None and written != expected:
                                    raise http.client.IncompleteRead(b"", expected-written)
                                break
                            try:
                                self.wfile.write(block)
                                written += len(block)
                            except OSError:
                                code = "downstream_closed"
                                break
                except FileTransferError as exc:
                    failure = exc
                except (OSError, http.client.HTTPException) as exc:
                    if not stopped.is_set():
                        failure = io_failure(exc)
                except ValueError:
                    failure = FileTransferError("http", "HTTP 错误：无效响应", code="invalid_response")
                finally:
                    if stopped.is_set():
                        failure, code = None, "cancelled"
                    validator = transfer.get("validator", {})
                    if failure and failure.transient and not (validator.get("etag") or validator.get("modified") or transfer.get("expected_sha256")):
                        failure = FileTransferError("resume", "无法安全自动续传：没有可靠资源验证信息；已保留断点", code="unsafe_resume")
                    if failure:
                        code = failure.code
                    state.record({**summary, "bytes": written, "code": code,
                                  "transient": bool(failure and failure.transient)}, failure)
                    if failure and not sent:
                        try:
                            self.send_error(503 if failure.transient else 400)
                        except OSError:
                            pass
                    self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .1}, daemon=True, name="file-http-policy")
        self.thread.start()

    def register(self, transfer, stopped, state):
        path = "/" + secrets.token_urlsafe(32)
        with self.lock:
            self.entries[path] = (transfer, stopped, state)
        return f"http://127.0.0.1:{self.server.server_port}{path}"

    def unregister(self, url):
        with self.lock:
            self.entries.pop("/" + url.rsplit("/", 1)[-1], None)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)
