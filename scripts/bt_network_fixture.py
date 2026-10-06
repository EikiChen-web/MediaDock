"""Controlled local endpoints for native BT qualification; never imported by the app."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import select
import socket
import struct
from threading import Event, Lock, Thread
from urllib.parse import parse_qs, urlsplit


def receive(stream, count):
    data = bytearray()
    while len(data) < count:
        chunk = stream.recv(count - len(data))
        if not chunk:
            raise EOFError()
        data.extend(chunk)
    return bytes(data)


class Socks:
    """No-auth proxy with distinct outgoing source address and domain receipts."""
    def __init__(self, targets, mode="forward", rate=0, *, source="127.0.0.5"):
        self.targets = targets
        self.mode = mode
        self.rate = rate
        self.source = source
        self.records = []
        self.udp_datagrams = []
        self.errors = []
        self.stop = Event()
        self.lock = Lock()
        self.clients = []
        self.threads = []
        self.udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp_socket.bind(("127.0.0.1", 0))
        self.udp_socket.settimeout(.1)
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.server.listen()
        self.server.settimeout(.1)
        self.thread = Thread(target=self.accept, name="fixture-socks")
        self.thread.start()
        self.udp_thread = Thread(target=self.capture_udp, name="fixture-socks-udp-sink")
        self.udp_thread.start()

    def capture_udp(self):
        while not self.stop.is_set():
            try:
                data, _ = self.udp_socket.recvfrom(65536)
                self.udp_datagrams.append({"bytes": len(data)})
            except socket.timeout:
                continue
            except OSError:
                if not self.stop.is_set():
                    self.errors.append("udp_capture_error")
                return

    def accept(self):
        while not self.stop.is_set():
            try:
                client, _ = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                if self.stop.is_set():
                    return
                raise
            with self.lock:
                self.clients.append(client)
                thread = Thread(target=self.handle, args=(client,), name="fixture-socks-client")
                self.threads.append(thread)
            thread.start()

    def handle(self, client):
        remote = None
        record = None
        try:
            client.settimeout(3)
            version, count = receive(client, 2)
            methods = receive(client, count)
            if version != 5 or 0 not in methods:
                raise ValueError("Unexpected SOCKS greeting")
            client.sendall(b"\x05\x00")
            version, command, _, atyp = receive(client, 4)
            if atyp == 1:
                host = socket.inet_ntoa(receive(client, 4))
            elif atyp == 3:
                host = receive(client, receive(client, 1)[0]).decode("ascii")
            elif atyp == 4:
                host = socket.inet_ntop(socket.AF_INET6, receive(client, 16))
            else:
                raise ValueError("Unknown SOCKS address type")
            port = struct.unpack("!H", receive(client, 2))[0]
            record = {"command": command, "atyp": atyp, "host": host, "port": port,
                      "forwarded": False, "client_bytes": 0, "remote_bytes": 0}
            self.records.append(record)
            if self.mode == "timeout":
                self.stop.wait(20)
                return
            address = self.targets.get((host, port))
            if command == 3 and self.mode == "forward":
                # libtorrent creates this control connection even with all UDP
                # features disabled. Accept it into a non-forwarding UDP sink:
                # any datagram, of any protocol, is then a real gate failure.
                client.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01" + struct.pack("!H", self.udp_socket.getsockname()[1]))
                record["associate_accepted"] = True
                client.settimeout(.1)
                while not self.stop.is_set():
                    try:
                        if not client.recv(1):
                            break
                    except socket.timeout:
                        pass
                return
            if command != 1 or address is None or self.mode == "refuse":
                client.sendall(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            remote = socket.socket()
            remote.settimeout(3)
            if self.source is not None:
                remote.bind((self.source, 0))
            with self.lock:
                self.clients.append(remote)
            remote.connect(address)
            record["forwarded"] = True
            client.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x05\x00\x00")
            while not self.stop.is_set():
                ready, _, _ = select.select([client, remote], [], [], .1)
                for source in ready:
                    data = source.recv(4096 if self.rate else 65536)
                    if not data:
                        return
                    target = remote if source is client else client
                    if source is remote and self.rate and self.stop.wait(len(data) / self.rate):
                        return
                    record["client_bytes" if source is client else "remote_bytes"] += len(data)
                    target.sendall(data)
        except (OSError, EOFError):
            pass  # Expected when a bounded case closes a connection.
        except Exception as error:
            self.errors.append(type(error).__name__)
        finally:
            client.close()
            if remote:
                remote.close()
            if record is not None:
                record["closed"] = True

    def disconnect(self):
        with self.lock:
            for client in self.clients:
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                client.close()

    def close(self):
        self.stop.set()
        self.server.close()
        self.thread.join(3)
        self.udp_thread.join(3)
        if not self.udp_thread.is_alive():
            self.udp_socket.setblocking(False)
            for _ in range(1024):
                try:
                    data, _ = self.udp_socket.recvfrom(65536)
                except BlockingIOError:
                    break
                self.udp_datagrams.append({"bytes": len(data)})
            else:
                self.errors.append("udp_sink_flood")
        self.udp_socket.close()
        self.disconnect()
        for thread in self.threads:
            thread.join(3)
        if self.thread.is_alive() or self.udp_thread.is_alive() or any(t.is_alive() for t in self.threads):
            raise RuntimeError("Proxy fixture did not terminate")
        if self.errors:
            raise RuntimeError("Proxy fixture errors: " + str(self.errors))


class Tracker:
    def __init__(self, peers, *, tls=None):
        self.requests = []
        self.tls_receipts = []
        self.peers = peers
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                import libtorrent as lt
                fields = parse_qs(urlsplit(self.path).query, encoding="latin1")
                owner.requests.append({"source": self.client_address[0],
                    "info_hash": fields.get("info_hash", [""])[0].encode("latin1").hex(),
                    "event": fields.get("event", [""])[0]})
                compact = b"".join(socket.inet_aton(h) + struct.pack("!H", p) for h, p in owner.peers)
                data = lt.bencode({b"interval": 30, b"peers": compact})
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            def log_message(self, *args):
                pass
        class Server(ThreadingHTTPServer):
            daemon_threads = False
            def get_request(self):
                client, address = super().get_request()
                client.settimeout(2)
                if tls:
                    receipt = {"source": address[0], "verified_handshake": False}
                    owner.tls_receipts.append(receipt)
                    try:
                        client = tls.wrap_socket(client, server_side=True)
                        receipt["verified_handshake"] = True
                    except Exception as error:
                        receipt["error"] = type(error).__name__
                        receipt["reason"] = getattr(error, "reason", "")
                        client.close()
                        raise
                return client, address
        self.server = Server(("127.0.0.3", 0), Handler)
        self.port = self.server.server_port
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .1}, name="fixture-tracker")
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        if self.thread.is_alive():
            raise RuntimeError("HTTP tracker fixture did not terminate")


class UdpTracker:
    def __init__(self, peers):
        self.peers = peers
        self.requests = []
        self.errors = []
        self.stop = Event()
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.4", 0))
        self.socket.settimeout(.1)
        self.port = self.socket.getsockname()[1]
        self.thread = Thread(target=self.run, name="fixture-udp")
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            try:
                data, address = self.socket.recvfrom(65536)
                if len(data) < 16:
                    continue
                _, action, transaction = struct.unpack("!QII", data[:16])
                self.requests.append({"action": action, "source": address[0],
                    "info_hash": data[16:36].hex() if action == 1 else ""})
                if action == 0:
                    response = struct.pack("!IIQ", 0, transaction, 123456789)
                elif action == 1:
                    peers = b"".join(socket.inet_aton(h) + struct.pack("!H", p) for h, p in self.peers)
                    response = struct.pack("!IIIII", 1, transaction, 30, 0, len(self.peers)) + peers
                else:
                    continue
                self.socket.sendto(response, address)
            except socket.timeout:
                continue
            except OSError:
                if self.stop.is_set():
                    return
                self.errors.append("udp_socket_error")
                return

    def close(self):
        self.stop.set()
        self.socket.close()
        self.thread.join(3)
        if self.thread.is_alive() or self.errors:
            raise RuntimeError("UDP tracker fixture did not terminate cleanly")
