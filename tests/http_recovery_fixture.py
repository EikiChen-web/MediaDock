"""Deterministic, offset-distinct 128 MiB origin with bounded fault plans."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import socket
import struct
from threading import Lock, Thread
import time


class RecoveryFixture:
    def __init__(self, scenario="once", *, size=128*1024*1024, delay=.001):
        self.content = hashlib.shake_256(b"MediaDock HTTP recovery fixture v1").digest(size)
        self.sha256 = hashlib.sha256(self.content).hexdigest()
        self.scenario, self.delay = scenario, delay
        self.lock = Lock()
        self.records, self.resets = [], {}
        self.probes = 0
        self.changed = False
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *args):
                pass

            def do_GET(self):
                requested = self.headers.get("Range", "")
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", requested)
                start = int(match[1]) if match else 0
                probe = requested == "bytes=0-0"
                with fixture.lock:
                    good = self.path == "/good.bin"
                    scenario = "good" if good else fixture.scenario
                    if probe and not good:
                        fixture.probes += 1
                    length = len(fixture.content) - (1024*1024 if fixture.changed and scenario == "size" else 0)
                    end = min(int(match[2]), length-1) if match and match[2] else length-1
                    record = {"number": len(fixture.records)+1, "connection": self.client_address[1],
                              "start": start, "end": end, "range": requested, "probe": probe, "good": good,
                              "bytes": 0, "reset": False, "started": time.monotonic()}
                    fixture.records.append(record)
                    status = int(scenario) if scenario in {"403", "404"} else 206 if match else 200
                    if scenario in {"503", "429"} and not probe and not fixture.resets:
                        fixture.resets[0] = 1
                        status = int(scenario)
                    etag = '"recovery-v2"' if fixture.changed and scenario == "etag" else '"recovery-v1"'
                    if self.headers.get("If-Match") not in {None, etag}:
                        status = 412
                    budget = 3 if scenario == "multiple" else 1
                    bucket = start//(len(fixture.content)//4) if scenario == "multiple" else 0
                    fault = not probe and scenario in {"once", "multiple", "etag", "size", "unvalidated", "weak"} and fixture.resets.get(bucket, 0) < budget
                    if fault:
                        fixture.resets[bucket] = fixture.resets.get(bucket, 0)+1
                    persistent = scenario == "forever" or (scenario == "app" and fixture.probes < 2)
                    if persistent and not probe and start < len(fixture.content)//4:
                        fault = True
                    reset_at = max(0, 2*1024*1024-start) if persistent else 2*1024*1024
                try:
                    record["status"] = status
                    self.send_response(status)
                    if status not in {200, 206}:
                        self.send_header("Content-Length", "0")
                        if status == 429:
                            self.send_header("Retry-After", "1")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        return
                    self.send_header("Content-Length", str(end-start+1))
                    if scenario != "unvalidated":
                        self.send_header("ETag", "W/"+etag if scenario == "weak" else etag)
                    if match:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{length}")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    for offset in range(start, end+1, 65536):
                        if fault and record["bytes"] >= reset_at:
                            record["reset"] = True
                            with fixture.lock:
                                if scenario in {"etag", "size"}:
                                    fixture.changed = True
                            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))
                            self.connection.close()
                            break
                        chunk = fixture.content[offset:min(offset+65536, end+1)]
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        record["bytes"] += len(chunk)
                        time.sleep(fixture.delay)
                except OSError:
                    pass
                finally:
                    record["finished"] = time.monotonic()
                    self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}/file.bin"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
