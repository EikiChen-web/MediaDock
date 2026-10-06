"""Isolated local KRPC node for exercising the actual native DHT client."""
import hashlib
import socket
import struct
from threading import Event, Thread


class DhtNode:
    def __init__(self, peer, public_hash):
        self.peer = peer
        self.public_hash = public_hash
        self.requests = []
        self.errors = []
        self.stop = Event()
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.4", 0))
        self.socket.settimeout(.1)
        self.port = self.socket.getsockname()[1]
        self.node_id = hashlib.sha1(("fixture-node-" + str(self.port)).encode()).digest()
        self.neighbor = None
        self.thread = Thread(target=self.run, name="fixture-dht-node")
        self.thread.start()

    def run(self):
        import libtorrent as lt
        while not self.stop.is_set():
            try:
                data, address = self.socket.recvfrom(65536)
                request = lt.bdecode(data)
                if request.get(b"y") != b"q":
                    continue
                method = request[b"q"]
                args = request[b"a"]
                info_hash = args.get(b"info_hash", b"").hex()
                self.requests.append({"method": method.decode("ascii"), "info_hash": info_hash})
                reply = {b"id": self.node_id}
                if method in {b"find_node", b"get_peers"}:
                    node = self.neighbor or self
                    reply[b"nodes"] = node.node_id + socket.inet_aton("127.0.0.4") + struct.pack("!H", node.port)
                if method == b"get_peers":
                    reply[b"token"] = b"controlled-fixture-token"
                    if info_hash == self.public_hash:
                        reply[b"values"] = [socket.inet_aton(self.peer[0]) + struct.pack("!H", self.peer[1])]
                self.socket.sendto(lt.bencode({b"t": request[b"t"], b"y": b"r", b"r": reply}), address)
            except socket.timeout:
                continue
            except OSError:
                if not self.stop.is_set():
                    self.errors.append("socket_error")
                return
            except Exception as error:
                self.errors.append(type(error).__name__)

    def close(self):
        self.stop.set()
        self.thread.join(2)
        # Hosts have stopped: include already queued final announcements.
        self.socket.setblocking(False)
        import libtorrent as lt
        for _ in range(1024):
            try:
                data, _ = self.socket.recvfrom(65536)
            except BlockingIOError:
                break
            request = lt.bdecode(data)
            if request.get(b"y") == b"q":
                self.requests.append({"method": request[b"q"].decode("ascii"),
                    "info_hash": request[b"a"].get(b"info_hash", b"").hex()})
        else:
            self.errors.append("drain_limit")
        self.socket.close()
        if self.thread.is_alive() or self.errors:
            raise RuntimeError("DHT fixture did not terminate cleanly")
