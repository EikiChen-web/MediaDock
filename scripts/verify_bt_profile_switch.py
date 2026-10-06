"""Real source Qt/Queue profile switching with three independent engines."""
from __future__ import annotations

import argparse
import gc
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT / ".cache/bt2a/venv/Lib/site-packages")]
from bt_network_fixture import Socks, Tracker


class MediaOrigin:
    def __init__(self, content):
        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(3)
            def log_message(self, *args):
                pass
            def do_HEAD(self):
                self.reply(False)
            def do_GET(self):
                self.reply(True)
            def reply(self, body):
                start, end = 0, len(content) - 1
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
                if match:
                    start = int(match[1])
                    end = min(end, int(match[2])) if match[2] else end
                self.send_response(206 if match else 200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", '"generated-p2b"')
                if match:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(content)}")
                self.end_headers()
                if body:
                    try:
                        for offset in range(start, end + 1, 4096):
                            self.wfile.write(content[offset:min(offset + 4096, end + 1)])
                            self.wfile.flush()
                            time.sleep(.05)
                    except (OSError, TimeoutError):
                        pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = False
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .1})
        self.thread.start()
    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        assert not self.thread.is_alive() and not self.server._threads


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("New alphanumeric ID required")
    work = ROOT / ".cache/bt2b" / args.id
    work.mkdir(parents=True, exist_ok=False)
    os.environ.update(MEDIADOCK_DATA_DIR=str(work / "data"), MEDIADOCK_PROJECT_ROOT=str(ROOT),
        MEDIADOCK_BT_PYTHON=str(ROOT / ".cache/bt2a/venv/Scripts/python.exe"),
        QT_QPA_PLATFORM="offscreen", QT_QUICK_CONTROLS_STYLE="Basic", TEMP=str(work), TMP=str(work))
    os.environ.pop("MEDIADOCK_BT_HOST", None)
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from mediadock.ui.backend import AppBackend
    import libtorrent as lt
    app = QApplication.instance() or QApplication([])
    fixtures, backends, samples, ticks, seed_incoming = [], [], [], [], []
    seeder = None
    result = {"status": "RUNNING", "checks": {}, "cleanup": []}
    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start()
    def drain_seed():
        if seeder:
            for alert in seeder.pop_alerts():
                if isinstance(alert, lt.incoming_connection_alert):
                    seed_incoming.append({"source": alert.ip[0], "at": time.monotonic()})
    def until(predicate, timeout=40):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            drain_seed()
            if predicate():
                return
            time.sleep(.01)
        raise TimeoutError("Qt profile convergence deadline")
    def backend_at():
        backend = AppBackend()
        backends.append(backend)
        backend._tool_updates.savePreferences(False, False, "daily", "stable")
        for name in ("_startup_diagnostics_timer", "_startup_update_timer", "_proxy_timer"):
            getattr(backend, name).stop()
        backend._queue.max_concurrent = 3
        return backend
    complete = False
    try:
        content = bytes(range(256)) * 12288
        seed = work / "seed"
        (seed / "tree").mkdir(parents=True)
        (seed / "tree/chosen.bin").write_bytes(content)
        (seed / "tree/unselected.bin").write_bytes(b"x" * 1048576)
        fs = lt.file_storage()
        fs.add_file("tree/chosen.bin", len(content))
        fs.add_file("tree/unselected.bin", 1048576)
        creator = lt.create_torrent(fs, 16384, lt.create_torrent.v1_only)
        lt.set_piece_hashes(creator, str(seed))
        seeder = lt.session({"listen_interfaces": "127.0.0.2:0", "outgoing_interfaces": "127.0.0.2",
            "enable_dht": False, "dht_bootstrap_nodes": "", "enable_lsd": False,
            "enable_upnp": False, "enable_natpmp": False, "enable_incoming_utp": False,
            "enable_outgoing_utp": False, "allow_multiple_connections_per_ip": True,
            "alert_mask": int(lt.alert.category_t.peer_notification)}, flags=0)
        seeder.add_extension("ut_metadata")
        tracker = Tracker([])
        fixtures.append(tracker)
        creator.add_tracker(f"http://127.0.0.3:{tracker.port}/announce")
        blob = lt.bencode(creator.generate())
        torrent = work / "fixture.torrent"
        torrent.write_bytes(blob)
        params = lt.add_torrent_params()
        params.ti, params.save_path = lt.torrent_info(blob), str(seed)
        params.flags &= ~(lt.torrent_flags.paused | lt.torrent_flags.auto_managed)
        params.flags |= lt.torrent_flags.override_trackers
        params.trackers = []
        handle = seeder.add_torrent(params)
        until(lambda: seeder.is_listening() and handle.status().is_seeding, 15)
        peer = ("127.0.0.2", seeder.listen_port())
        tracker.peers = [peer]
        proxy = Socks({peer: peer, ("127.0.0.3", tracker.port): ("127.0.0.3", tracker.port)})
        fixtures.append(proxy)
        backend = backend_at()
        controller = backend.btController
        assert controller.owner.process is None
        assert controller.applyNetwork("socks5", "127.0.0.1", proxy.port, 0, False, False, False, True)
        until(lambda: not controller.switching)
        socks_profile = controller.networkProfile
        assert socks_profile["mode"] == "socks5"
        controller.readSource(str(torrent), "socks5")
        until(lambda: not controller.busy)
        assert controller.ready, controller.message
        controller.files.selectAll(False)
        row = next(i for i, v in enumerate(controller.files.rows) if v["path"] == "tree/chosen.bin")
        controller.files.selectRow(row, True)
        assert controller.enqueue(str(work), True, 32768, 16384)
        until(lambda: bool(backend._queue.tasks))
        task_id = backend._queue.tasks[0]["id"]
        def state():
            return backend._queue.get_task(task_id)
        last = 0
        deadline = time.monotonic() + 95
        while not samples or samples[-1][0] - samples[0][0] < 60:
            app.processEvents()
            drain_seed()
            task = state()
            assert task["status"] not in {"failed", "completed"}, task.get("error_message")
            if task["downloaded_bytes"] > last:
                last = task["downloaded_bytes"]
                samples.append([time.monotonic(), last])
            if time.monotonic() > deadline:
                raise TimeoutError("60-second payload growth deadline")
            time.sleep(.01)
        growth_ticks = [v for v in ticks if samples[0][0] <= v <= samples[-1][0]]
        assert max(b-a for a,b in zip(growth_ticks, growth_ticks[1:])) < 1
        assert proxy.records and tracker.requests
        assert all(r["source"] == "127.0.0.5" for r in tracker.requests if r["info_hash"] == str(params.ti.info_hashes().v1))
        assert seed_incoming and all(r["source"] == "127.0.0.5" for r in seed_incoming)
        peer_proxy_bytes = sum(r["remote_bytes"] for r in proxy.records
            if r["command"] == 1 and (r["host"], r["port"]) == peer)
        assert peer_proxy_bytes >= last
        result["checks"]["sustained_proxy_payload"] = {"growth_seconds": samples[-1][0]-samples[0][0], "samples": samples}
        result["checks"]["sustained_proxy_payload"]["peer_proxy_bytes"] = peer_proxy_bytes

        media = work / "source.mp4"
        subprocess.run([str(ROOT / "tools/ffmpeg/ffmpeg.exe"), "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", "-t", "5", "-c:v", "mpeg4", "-q:v", "1", str(media)],
            check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        video_content = media.read_bytes()
        origin = MediaOrigin(video_content)
        fixtures.append(origin)
        url = f"http://127.0.0.1:{origin.server.server_port}/fixture.mp4"
        assert backend.addFileDownloads(url, str(work / "http"), "http.mp4", 1, False, True)
        http_id = next(t["id"] for t in backend._queue.tasks if "file_transfer" in t["raw_options"])
        video = backend._queue.enqueue({"url": url, "title": "Generated isolation video", "output_path": str(work / "video"),
            "proxy_mode": "direct", "cookie_mode": "none", "container": "auto", "raw_options": {"archive_enabled": False}}, start=True)
        video_id = video["id"]
        until(lambda: backend._file_engine.is_running(http_id) and backend._coordinator.is_running(video_id)
            and all(backend._queue.get_task(i)["downloaded_bytes"] > 0 for i in (http_id, video_id)))
        aria_process = backend._file_engine.owner.process
        video_manager = backend._coordinator._downloads[video_id]._process
        old = controller.owner
        history = state()["raw_options"]["bt"]["network_history"]
        assert history[-1]["bound"]
        assert controller.applyNetwork("direct", "", 0, 0, False, False, False, True)
        until(lambda: not controller.switching)
        assert old.process.poll() == 0 and old.exit_reason == "normal_close"
        assert state()["status"] == "paused" and task_id not in backend._queue.running_ids
        assert state()["raw_options"]["bt"]["resume_generation"] > 0
        assert state()["raw_options"]["bt"]["profile"] == socks_profile
        assert backend._file_engine.owner.process is aria_process and aria_process.poll() is None
        assert video_manager.is_running
        until(lambda: all(r.get("closed") for r in proxy.records), 5)
        proxy_count = len(proxy.records)
        peer_before_direct = len(seed_incoming)
        backend._queue.resume(task_id)
        until(lambda: state()["status"] == "failed")
        assert "profile" in state()["error_message"] and task_id not in backend._queue.running_ids
        assert controller.owner.process is None
        assert controller.adoptCurrentProfile(task_id)
        assert state()["raw_options"]["bt"]["network_history"] == history
        assert state()["raw_options"]["bt"]["peers"] == []
        backend._queue.retry(task_id)
        until(lambda: state()["status"] in {"failed", "completed"}, 90)
        assert state()["status"] == "completed", state().get("error_message")
        bt = state()["raw_options"]["bt"]
        assert bt["selected_complete"] and not bt["full_seed"]
        actual = hashlib.sha256((Path(bt["root"]) / "tree/chosen.bin").read_bytes()).hexdigest()
        assert actual == hashlib.sha256(content).hexdigest()
        assert len(proxy.records) == proxy_count
        assert seed_incoming[peer_before_direct:]
        assert all(r["source"] == "127.0.0.1" for r in seed_incoming[peer_before_direct:])
        assert bt["network_history"][-1]["profile"] == controller.networkProfile and bt["network_history"][-1]["bound"]
        until(lambda: all(backend._queue.get_task(i)["status"] in {"failed", "completed"} for i in (http_id, video_id)), 75)
        for task in (backend._queue.get_task(http_id), backend._queue.get_task(video_id)):
            assert task["status"] == "completed", task.get("error_message")
            assert hashlib.sha256(Path(task["final_filepath"]).read_bytes()).digest() == hashlib.sha256(video_content).digest()
        result["checks"]["switch_isolation_and_explicit_adoption"] = {"old_host_exit": old.diagnostics(),
            "sha256": actual, "http_video_hash": hashlib.sha256(video_content).hexdigest(), "history": bt["network_history"]}
        backend._queue.share_bt(task_id)
        until(lambda: state()["raw_options"]["bt"].get("phase") == "sharing")
        assert task_id in backend._queue.running_ids
        profile = controller.networkProfile
        backend.prepareExit()
        backend = backend_at()
        controller = backend.btController
        assert state()["status"] == "paused" and not state()["raw_options"]["bt"]["share"]
        assert controller.owner.process is None and controller.networkProfile == profile
        result["checks"]["restart_sharing_task_paused"] = True
        complete = True
    except BaseException as error:
        result.update(status="FAIL", error=type(error).__name__ + ": " + str(error))
        raise
    finally:
        timer.stop()
        for backend in backends:
            try:
                backend.prepareExit()
                assert not backend._coordinator.has_active_processes
                for owner in backend._bt_engine._owners:
                    if owner.process:
                        diagnostic = owner.diagnostics()
                        result["cleanup"].append(diagnostic)
                        assert diagnostic["exit_code"] == 0 and diagnostic["exit_reason"] == "normal_close"
                if backend._file_engine.owner.process:
                    backend._file_engine.owner.process.wait(timeout=15)
                    assert backend._file_engine.owner.process.poll() is not None
            except Exception as error:
                result.update(status="FAIL", cleanup_error=type(error).__name__)
        for fixture in reversed(fixtures):
            try:
                fixture.close()
            except Exception as error:
                result.update(status="FAIL", fixture_error=type(error).__name__)
        if seeder:
            seeder.pause()
        seeder = None
        gc.collect()
        result["proxy_records"] = [f.records for f in fixtures if isinstance(f, Socks)]
        result["seed_incoming"] = seed_incoming
        result["udp_datagrams"] = [f.udp_datagrams for f in fixtures if isinstance(f, Socks)]
        if any(result["udp_datagrams"]):
            result["status"] = "FAIL"
        if complete and result["status"] != "FAIL":
            result["status"] = "PASS"
        (work / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    if result["status"] != "PASS":
        raise RuntimeError("Profile qualification cleanup failed")
    print(json.dumps({"status": "PASS", "checks": list(result["checks"])}))


if __name__ == "__main__":
    main()
