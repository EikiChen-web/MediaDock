"""Loopback-only forward/CONNECT proxy restricted to a test origin."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import select
import socket
from threading import Lock, Thread
import time
from urllib.parse import urlsplit


class ProxyFixture:
    def __init__(self, origin, *, error=0):
        self.origin = urlsplit(origin)
        self.error = error
        self.requests = []
        self.connections = []
        self.lock = Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                parsed = urlsplit(self.path)
                with owner.lock:
                    owner.requests.append((self.path, self.headers.get("Range", "")))
                if owner.error:
                    self.send_error(owner.error)
                    return
                if parsed.scheme != "http" or (parsed.hostname, parsed.port) != (owner.origin.hostname, owner.origin.port):
                    self.send_error(403)
                    return
                connection = http.client.HTTPConnection("127.0.0.1", owner.origin.port, timeout=5)
                try:
                    headers = {name: self.headers[name] for name in ("Range", "If-Match", "If-Unmodified-Since") if self.headers.get(name)}
                    connection.request("GET", parsed.path + ("?" + parsed.query if parsed.query else ""), headers=headers)
                    response = connection.getresponse()
                    self.send_response(response.status)
                    for name, value in response.getheaders():
                        if name.lower() not in {"connection", "server", "date", "transfer-encoding"}:
                            self.send_header(name, value)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    while block := response.read(65536):
                        self.wfile.write(block)
                except OSError:
                    pass
                finally:
                    connection.close()
                    self.close_connection = True

            def do_CONNECT(self):
                with owner.lock:
                    owner.connections.append(self.path)
                if self.path != f"{owner.origin.hostname}:{owner.origin.port}" or owner.error:
                    self.send_error(owner.error or 403)
                    return
                try:
                    with socket.create_connection(("127.0.0.1", owner.origin.port), timeout=5) as upstream:
                        self.send_response(200)
                        self.end_headers()
                        self.wfile.flush()
                        deadline = time.monotonic() + 20
                        while time.monotonic() < deadline:
                            readable, _, _ = select.select([self.connection, upstream], [], [], .1)
                            for source in readable:
                                block = source.recv(65536)
                                if not block:
                                    return
                                (upstream if source is self.connection else self.connection).sendall(block)
                except OSError:
                    pass
                finally:
                    self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
