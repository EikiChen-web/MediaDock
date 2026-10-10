"""RC8 owned 47-file / 167-tracker stress fixture. Loopback traffic only."""
from __future__ import annotations

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import re
import socket
import struct
import subprocess
import sys
from threading import Event, Thread
import time
from urllib.parse import parse_qs, urlsplit

from btux_support import atomic_json

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--healthy", type=int, choices=[3, 4], default=3)
    parser.add_argument("--payload-scale", type=int, choices=[1, 2, 4], default=1)
    args = parser.parse_args()
    work = Path(args.root).resolve()
    allowed = (ROOT / ".cache/btux").resolve()
    if not work.is_relative_to(allowed) or work == allowed or work.exists():
        raise ValueError("Fresh controlled fixture root required")
    if sys.stdin.buffer.readline(4) != b"GO\n":
        raise RuntimeError("Parent must assign its process Job before GO")
    work.mkdir(parents=True)
    import libtorrent as lt
    if lt.__version__ != "2.1.1.0":
        raise RuntimeError("Fixed native extension required")
    stop = Event()
    receipts = []
    ready = {}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/announce" or path.startswith("/announce/"):
                fields = parse_qs(urlsplit(self.path).query, encoding="latin1")
                receipts.append({"at": time.monotonic(), "hash": fields.get("info_hash", [""])[0].encode("latin1").hex(),
                                 "event": fields.get("event", [""])[0]})
                del receipts[:-500]
                healthy = fields.get("info_hash", [""])[0].encode("latin1").hex() in {v["info_hash"] for v in ready["seasons"]}
                body = lt.bencode({b"interval": 120, b"min interval": 60,
                    b"peers": socket.inet_aton("127.0.0.1") + struct.pack("!H", ready["seed_port"]) if healthy else b""})
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body); return
            if path == "/redirect":
                self.send_response(302); self.send_header("Location", "/asset"); self.end_headers(); return
            if path == "/trackers.txt":
                body = (ready["tracker"] + "\n" + ready["tracker"] + "\n# self-owned demo\n").encode()
            elif path == "/video":
                body = b'<html><head><title>Owned MediaDock video</title></head><body><video controls src="/media.mp4"></video></body></html>'
            elif path == "/asset":
                body = (work / "Season-1.torrent").read_bytes()
            elif path == "/ordinary.bin":
                body = (work / "ordinary.bin").read_bytes()
            elif path == "/media.mp4":
                body = (work / "media.mp4").read_bytes()
            elif re.fullmatch(r"/Season-[01234]\.torrent", path):
                body = (work / path[1:]).read_bytes()
            else:
                self.send_error(404); return
            length = len(body)
            start, end = 0, length-1
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            if match:
                start = int(match[1]); end = min(end, int(match[2])) if match[2] else end
                if start > end:
                    self.send_error(416); return
            self.send_response(206 if match else 200)
            self.send_header("Content-Length", str(end-start+1)); self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", '"'+hashlib.sha256(body).hexdigest()+'"')
            self.send_header("Content-Type", "video/mp4" if path == "/media.mp4" else "text/html" if path == "/video" else "application/octet-stream")
            if match: self.send_header("Content-Range", f"bytes {start}-{end}/{length}")
            self.end_headers()
            try:
                for offset in range(start, end+1, 16384):
                    if stop.is_set(): return
                    chunk = body[offset:min(offset+16384, end+1)]
                    self.wfile.write(chunk); self.wfile.flush()
                    if path in {"/ordinary.bin", "/media.mp4"} and stop.wait(len(chunk)/65536): return
            except (OSError, ConnectionError): pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    ready["base"] = f"http://127.0.0.1:{http.server_port}"
    ready["tracker"] = ready["base"] + "/announce"
    http_thread = Thread(target=http.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
    session = None
    handles = []
    try:
        session = lt.session({"listen_interfaces": "127.0.0.1:0", "outgoing_interfaces": "127.0.0.1",
            "enable_dht": False, "dht_bootstrap_nodes": "", "enable_lsd": False, "enable_upnp": False,
            "enable_natpmp": False, "enable_incoming_utp": False, "enable_outgoing_utp": False,
            "allow_multiple_connections_per_ip": True, "close_redundant_connections": False}, flags=0)
        session.add_extension("ut_metadata")
        f = lt.ip_filter(); f.add_rule("0.0.0.0", "255.255.255.255", 1); f.add_rule("127.0.0.1", "127.0.0.1", 0)
        f.add_rule("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", 1); session.set_ip_filter(f)
        ready["seasons"] = []
        for season in range(args.healthy + 1):
            folder = work / f"seed-{season}"; folder.mkdir(); (folder / f"Season-{season}").mkdir()
            fs = lt.file_storage(); expected = {}
            for episode in range(1, 48 if season == 1 else 3):
                name = (f"Season-{season}/第{episode:02d}話_稳定性测试_この素晴らしい自有テストデータ_長い名前.bin"
                        if season == 1 else f"Season-{season}/episode-{episode}.bin")
                body = hashlib.sha256(f"owned-season-{season}-episode-{episode}".encode()).digest() * ((32768 if season == 1 else 192*1024) * args.payload_scale)
                (folder/name).write_bytes(body); fs.add_file(name, len(body)); expected[name] = hashlib.sha256(body).hexdigest()
            creator = lt.create_torrent(fs, 16384, lt.create_torrent.v1_only)
            if season == 1:
                for index in range(164):
                    creator.add_tracker(ready["tracker"] + f"/{index:03d}", index // 24)
                creator.add_tracker("wss://unsupported.invalid/announce", 7)
                creator.add_tracker("http://", 7)
                creator.add_tracker("udp://127.0.0.1:9/announce", 7)
            else:
                creator.add_tracker(ready["tracker"], 3)
            lt.set_piece_hashes(creator, str(folder))
            metainfo = creator.generate()
            metainfo[b"nodes"] = [[b"198.51.100.7", 6881]]
            raw = lt.bencode(metainfo); torrent = work / f"Season-{season}.torrent"; torrent.write_bytes(raw)
            info = lt.torrent_info(raw)
            params = lt.add_torrent_params(); params.ti = info; params.save_path = str(folder); params.trackers = []
            params.dht_nodes = []
            params.flags &= ~(lt.torrent_flags.auto_managed | lt.torrent_flags.paused)
            params.flags |= lt.torrent_flags.override_trackers
            if season:
                handle = session.add_torrent(params); handles.append(handle)
            record = {"path": str(torrent), "url": ready["base"]+f"/Season-{season}.torrent",
                "magnet": lt.make_magnet_uri(info), "info_hash": str(info.info_hashes().v1),
                "metainfo_sha256": hashlib.sha256(raw).hexdigest(), "sha256": expected}
            if season: ready["seasons"].append(record)
            else: ready["peerless"] = record
        (work / "ordinary.bin").write_bytes(bytes(range(256)) * (65536 * args.payload_scale))
        # Keep every engine transferring throughout the 900-second GUI lane.
        # The longer video remains bounded enough to finish after the restart.
        video_seconds = 60 if args.payload_scale in {1, 2} else 150
        subprocess.run([str(ROOT / "tools/ffmpeg/ffmpeg.exe"), "-nostdin", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24", "-t", str(video_seconds), "-c:v", "mpeg4", "-q:v", "2", "-an", str(work / "media.mp4")],
            check=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        ready["ordinary_sha256"] = hashlib.sha256((work/"ordinary.bin").read_bytes()).hexdigest()
        ready["media_sha256"] = hashlib.sha256((work/"media.mp4").read_bytes()).hexdigest()
        ready["media_bytes"] = (work/"media.mp4").stat().st_size
        ready["stress"] = {"files": 47, "original_trackers": 167, "external_nodes_used": False,
                          "payload_bytes": 47 * 1024 * 1024 * args.payload_scale,
                          "payload_scale": args.payload_scale,
                          "ordinary_bytes": (work / "ordinary.bin").stat().st_size,
                          "media_bytes": ready["media_bytes"], "video_seconds": video_seconds}
        deadline = time.monotonic()+30
        while not all(handle.status().is_seeding for handle in handles) or not session.is_listening():
            session.pop_alerts()
            if time.monotonic() >= deadline: raise TimeoutError("Fixture seed check deadline")
            time.sleep(.05)
        ready["seed_port"] = session.listen_port(); ready["event"] = "ready"
        http_thread.start()
        (work / "ready.json").write_text(json.dumps(ready, indent=2), encoding="utf-8")
        print(json.dumps(ready), flush=True)
        commands = queue.Queue(maxsize=8)
        def reader():
            while True:
                line = sys.stdin.buffer.readline(4097)
                if not line or len(line) > 4096:
                    stop.set(); return
                try: commands.put(json.loads(line), timeout=1)
                except (ValueError, queue.Full): stop.set(); return
        Thread(target=reader, daemon=True).start()
        deadline = time.monotonic()+1800
        last_traffic = 0
        while not stop.is_set() and time.monotonic() < deadline:
            session.pop_alerts()
            now = time.monotonic()
            if now-last_traffic >= .5:
                values = {}
                for record, handle in zip(ready["seasons"], handles):
                    current = handle.status()
                    values[record["info_hash"]] = {"payload_upload": current.total_payload_upload,
                        "total_upload": current.total_upload, "peers": current.num_peers}
                atomic_json(work / "traffic.json", {"at": now, "by_hash": values})
                last_traffic = now
            try: command = commands.get(timeout=.1)
            except queue.Empty: continue
            if command.get("op") == "stop": stop.set()
            elif command.get("op") == "status": print(json.dumps({"event": "status", "trackers": receipts[:]}), flush=True)
    finally:
        stop.set()
        if http_thread.is_alive(): http.shutdown(); http_thread.join(3)
        http.server_close()
        if session is not None: session.pause()
        handles.clear(); session = None
        (work / "exit.json").write_text(json.dumps({"tracker_receipts": receipts, "closed": True}), encoding="utf-8")
    print(json.dumps({"event": "closed"}), flush=True)


if __name__ == "__main__":
    main()
