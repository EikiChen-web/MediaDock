"""HTTP policy boundary. aria2 alone chooses ranges, schedules and writes files.

The fixed upstream aria2 has no HTTP-only redirect switch. This bounded relay
checks every upstream response (including redirects); it never assembles parts.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import re
import secrets
import ssl
from threading import Lock, Thread
import urllib.error
import urllib.request
from urllib.parse import unquote, urlsplit

from mediadock.core.file_transfer import validate_url


class FileTransferError(Exception):
    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category


class HttpOnlyRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        if req.full_url.startswith("https:") and not newurl.startswith("https:"):
            raise FileTransferError("tls", "TLS 错误：拒绝 HTTPS 降级重定向")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class ExplicitProxy(urllib.request.ProxyHandler):
    """Apply the chosen snapshot, ignoring ambient NO_PROXY/Windows bypass rules."""
    def proxy_open(self, req, proxy, protocol):
        parsed = urlsplit(proxy)
        host = parsed.netloc.rsplit("@", 1)[-1]
        if parsed.username is not None:
            credentials = unquote(parsed.username) + ":" + unquote(parsed.password or "")
            value = base64.b64encode(credentials.encode()).decode("ascii")
            req.add_header("Proxy-Authorization", "Basic " + value)
        req.set_proxy(host, "http")
        return None


def open_source(transfer: dict, range_header: str = ""):
    proxy = transfer["network"].get("proxy", "")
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
        response = opener.open(urllib.request.Request(validate_url(transfer["original_url"]), headers=headers), timeout=4)
        if response.status not in {200, 206}:
            response.close()
            raise FileTransferError("http", "HTTP 错误：未返回文件内容")
        current = resource_info(response)
        for key in ("etag", "modified", "size"):
            if validator.get(key) is not None and current.get(key) != validator[key]:
                response.close()
                raise FileTransferError("resume", "无法续传：远端资源已变化，部分文件已保留")
        return response
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise FileTransferError("resume" if code == 412 else "http", f"HTTP 错误：{code}") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ssl.SSLError):
            raise FileTransferError("tls", "TLS 错误：证书验证失败") from None
        raise FileTransferError("http", "HTTP 错误：连接失败或超时") from None
    except (TimeoutError, ConnectionError):
        raise FileTransferError("http", "HTTP 错误：连接失败或超时") from None


def resource_info(response) -> dict:
    etag = response.headers.get("ETag", "")
    etag = etag if re.fullmatch(r'"[\x21\x23-\x7e]*"', etag) else None
    modified = response.headers.get("Last-Modified")
    if modified and (len(modified) > 80 or any(ord(c) < 32 for c in modified)):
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
                transfer, stopped, errors = entry
                if stopped.is_set():
                    self.send_error(410)
                    return
                sent = False
                try:
                    with open_source(transfer, self.headers.get("Range", "")) as response:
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
                                break
                            self.wfile.write(block)
                except FileTransferError as exc:
                    errors.append((exc.category, str(exc)))
                    if not sent:
                        self.send_error(502)
                except (OSError, ValueError):
                    if not stopped.is_set():
                        errors.append(("http", "HTTP 错误：传输连接中断"))
                finally:
                    self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .1}, daemon=True, name="file-http-policy")
        self.thread.start()

    def register(self, transfer, stopped, errors):
        path = "/" + secrets.token_urlsafe(32)
        with self.lock:
            self.entries[path] = (transfer, stopped, errors)
        return f"http://127.0.0.1:{self.server.server_port}{path}"

    def unregister(self, url):
        with self.lock:
            self.entries.pop("/" + url.rsplit("/", 1)[-1], None)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)
