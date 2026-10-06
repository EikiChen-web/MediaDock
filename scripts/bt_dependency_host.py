"""Phase 2A native dependency probe, not a MediaDock task engine.

Only accepts generated fixtures beneath .cache/bt2a. The future production host
must not expose this test command line or reuse its trusted-fixture assumptions.
"""
import argparse
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time


def emit(event, **values):
    print(json.dumps({"event": event, **values}), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--torrent")
    parser.add_argument("--magnet")
    parser.add_argument("--peer", type=int)
    parser.add_argument("--seed", action="store_true")
    args = parser.parse_args()
    import libtorrent as lt

    root = Path(args.root).resolve()
    allowed = Path(r"D:\Codex\MediaDock\.cache\bt2a").resolve()
    if not root.is_relative_to(allowed) or root == allowed or not root.is_dir():
        raise ValueError("Probe requires a pre-created isolated fixture directory")
    settings = {
        "listen_interfaces": "127.0.0.1:0", "outgoing_interfaces": "127.0.0.1",
        "enable_dht": False, "enable_lsd": False, "enable_upnp": False,
        "enable_natpmp": False, "dht_bootstrap_nodes": "",
        "enable_incoming_utp": False, "enable_outgoing_utp": False,
        "allow_multiple_connections_per_ip": True,
        "close_redundant_connections": False,
        "alert_mask": int(lt.alert.category_t.all_categories),
    }
    session = lt.session(settings, flags=0)
    session.add_extension("ut_metadata")
    ip_filter = lt.ip_filter()
    ip_filter.add_rule("0.0.0.0", "255.255.255.255", 1)
    ip_filter.add_rule("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", 1)
    ip_filter.add_rule("127.0.0.1", "127.0.0.1", 0)
    session.set_ip_filter(ip_filter)
    commands = queue.Queue(maxsize=8)

    def reader():
        buffer = bytearray()
        while True:
            block = os.read(0, 1024)
            if not block:
                commands.put({"op": "stop"}, timeout=1)
                return
            buffer.extend(block)
            if len(buffer) > 4096:
                commands.put({"op": "stop"}, timeout=1)
                return
            while b"\n" in buffer:
                line, _, remainder = buffer.partition(b"\n")
                buffer[:] = remainder
                try:
                    command = json.loads(line)
                    commands.put(command, timeout=1)
                    if command.get("op") == "stop":
                        return
                except (ValueError, queue.Full):
                    return

    threading.Thread(target=reader, daemon=True).start()
    params = lt.parse_magnet_uri(args.magnet) if args.magnet else lt.add_torrent_params()
    if args.torrent:
        torrent = Path(args.torrent).resolve()
        if not torrent.is_relative_to(allowed):
            raise ValueError("Fixture torrent outside workspace")
        params.ti = lt.torrent_info(str(torrent))
    params.save_path = str(root)
    params.trackers = []
    params.url_seeds = []
    params.http_seeds = []
    params.flags &= ~lt.torrent_flags.auto_managed
    params.flags &= ~lt.torrent_flags.paused
    if not args.seed:
        params.flags |= lt.torrent_flags.upload_mode | lt.torrent_flags.default_dont_download
        if params.ti:
            params.file_priorities = [0] * params.ti.num_files()
    handle = session.add_torrent(params)
    deadline = time.monotonic() + 120
    last = 0
    metadata_seen = False
    requested = None
    downloaded = False
    ready = False
    try:
        while time.monotonic() < deadline:
            alerts = session.pop_alerts()
            for alert in alerts:
                if isinstance(alert, (lt.peer_disconnected_alert, lt.peer_error_alert, lt.torrent_error_alert)):
                    emit("native_alert", kind=type(alert).__name__, code=alert.error.value())
                if isinstance(alert, lt.file_error_alert):
                    raise RuntimeError("Native file error: " + str(alert.error.value()))
                if isinstance(alert, lt.file_prio_alert) and requested is not None:
                    if list(handle.get_file_priorities()) != requested:
                        raise RuntimeError("Priority confirmation mismatch")
                    handle.unset_flags(lt.torrent_flags.upload_mode)
                    handle.resume()
                    downloaded = True
                    requested = None
                    emit("payload_authorized")
            status = handle.status()
            if not ready and session.is_listening() and (not args.seed or status.is_seeding):
                emit("ready", port=session.listen_port(), version=lt.__version__, seed=bool(status.is_seeding))
                ready = True
                if args.peer:
                    handle.connect_peer(("127.0.0.1", args.peer))
            if status.has_metadata and not metadata_seen and not args.seed:
                info = handle.torrent_file()
                files = info.files()
                emit("metadata", files=[{"index": i, "path": files.file_path(i), "size": files.file_size(i), "pad": bool(files.file_flags(i) & lt.file_storage.flag_pad_file)} for i in range(files.num_files())], payload=status.total_payload_download)
                metadata_seen = True
            try:
                command = commands.get_nowait()
            except queue.Empty:
                command = {}
            if command.get("op") == "stop":
                break
            if command.get("op") == "download":
                if not metadata_seen or downloaded or requested is not None:
                    raise ValueError("Invalid confirmation state")
                requested = command["priorities"]
                handle.prioritize_files(requested)
            if time.monotonic() - last > 0.25:
                emit("status", payload=status.total_payload_download, upload=status.total_payload_upload,
                     finished=bool(status.is_finished), seeding=bool(status.is_seeding),
                     peers=status.num_peers, state=int(status.state), paused=bool(status.paused),
                     upload_mode=bool(status.upload_mode), priorities=list(handle.get_file_priorities()))
                last = time.monotonic()
            time.sleep(0.02)
        else:
            raise TimeoutError("Probe deadline")
    finally:
        handle.pause()
        session.pause()
        del handle
        del session
    emit("closed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        emit("fatal", kind=type(error).__name__, detail=str(error))
        raise
