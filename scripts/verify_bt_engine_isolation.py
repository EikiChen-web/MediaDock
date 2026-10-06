"""Kill only BT while actual aria2 and yt-dlp download generated loopback media."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--host", required=True)
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("Invalid ID")
    work = ROOT / ".cache/bt2a" / args.id
    work.mkdir()
    media = work / "source.mp4"
    subprocess.run([str(ROOT / "tools/ffmpeg/ffmpeg.exe"), "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", "-t", "5", "-c:v", "mpeg4", "-q:v", "1", str(media)],
        check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    content = media.read_bytes()
    expected = hashlib.sha256(content).hexdigest()
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)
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
            self.send_header("Content-Length", str(end-start+1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", '"generated-video"')
            if match:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(content)}")
            self.end_headers()
            if body:
                try:
                    for offset in range(start, end+1, 4096):
                        self.wfile.write(content[offset:min(offset+4096, end+1)])
                        self.wfile.flush()
                        time.sleep(.025)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
                    pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    os.environ.update(MEDIADOCK_DATA_DIR=str(work / "data"), MEDIADOCK_PROJECT_ROOT=str(ROOT),
        MEDIADOCK_BT_HOST=str(Path(args.host).resolve()), QT_QPA_PLATFORM="offscreen",
        QT_QUICK_CONTROLS_STYLE="Basic", TEMP=str(work), TMP=str(work))
    os.environ.pop("MEDIADOCK_BT_PYTHON", None)
    from PySide6.QtWidgets import QApplication
    from mediadock.ui.backend import AppBackend
    app = QApplication.instance() or QApplication([])
    backend = None
    video_manager = None
    checks = {}
    def until(predicate, timeout=45):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            time.sleep(.01)
        raise TimeoutError("Engine isolation deadline")
    try:
        backend = AppBackend()
        backend._tool_updates.savePreferences(False, False, "daily", "stable")
        backend._queue.max_concurrent = 3
        controller = backend.btController
        demo = json.loads((ROOT / ".cache/bt2a/demo/status.json").read_text())
        assert demo["state"] == "running" and time.time() - demo["heartbeat"] < 5
        controller.readSource(demo["torrent"], "loopback")
        until(lambda: not controller.busy)
        assert controller.ready, controller.message
        assert controller.enqueue(str(work), True, 14000, 32000)
        until(lambda: bool(backend._queue.tasks) and backend._bt_engine.has_active_processes)
        bt_id = backend._queue.tasks[0]["id"]
        url = f"http://127.0.0.1:{server.server_port}/fixture.mp4"
        assert backend.addFileDownloads(url, str(work / "http"), "http.mp4", 1, False, True)
        http_id = next(t["id"] for t in backend._queue.tasks if "file_transfer" in t["raw_options"])
        video = backend._queue.enqueue({"url": url, "title": "Generated video", "output_path": str(work / "video"),
            "proxy_mode": "direct", "cookie_mode": "none", "container": "auto", "raw_options": {"archive_enabled": False}}, start=True)
        video_id = video["id"]
        until(lambda: backend._file_engine.is_running(http_id) and backend._coordinator.is_running(video_id)
              and backend._file_engine.owner.process is not None
              and all(backend._queue.get_task(i)["downloaded_bytes"] > 0
                      and backend._queue.get_task(i)["status"] == "downloading" for i in [bt_id, http_id, video_id]))
        aria_pid = backend._file_engine.owner.process.pid
        bt_process = backend._bt_engine.owner.process
        video_manager = backend._coordinator._downloads[video_id]._process
        before = {"bytes": {i: backend._queue.get_task(i)["downloaded_bytes"] for i in [bt_id, http_id, video_id]},
                  "bt_pid": bt_process.pid, "aria2_pid": aria_pid, "yt_dlp_pid": video_manager.process_id}
        assert bt_process.poll() is None
        bt_process.kill()
        bt_process.wait(timeout=10)
        until(lambda: backend._queue.get_task(bt_id)["status"] == "failed")
        assert backend._file_engine.owner.process.pid == aria_pid
        assert backend._file_engine.owner.process.poll() is None
        until(lambda: all(backend._queue.get_task(i)["status"] in {"failed", "completed"} for i in [http_id, video_id]), 75)
        results = [backend._queue.get_task(i) for i in [http_id, video_id]]
        for task in results:
            assert task["status"] == "completed", task["error_message"]
            assert hashlib.sha256(Path(task["final_filepath"]).read_bytes()).hexdigest() == expected
        assert backend._file_engine.owner.process.pid == aria_pid
        assert backend._file_engine.owner.process.poll() is None
        checks = {"actual_aria2_and_ytdlp_survived_bt_exit": True, "aria2_pid_unchanged": aria_pid,
                  "before_forced_exit": before,
                  "generated_video_bytes": len(content), "sha256_both": expected,
                  "bt_failed_recoverable": backend._queue.get_task(bt_id)["error_code"]}
    finally:
        try:
            if backend is not None:
                backend.prepareExit()
                if backend._file_engine.owner.process is not None:
                    backend._file_engine.owner.process.wait(timeout=15)
                assert not backend._coordinator.has_active_processes
                assert video_manager is None or not video_manager.is_running
                assert backend._bt_engine.owner.process is None or backend._bt_engine.owner.process.poll() is not None
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            assert not thread.is_alive() and server.socket.fileno() == -1
            assert not server._threads
            (work / "evidence.json").write_text(json.dumps({"checks": checks,
                "bt": backend._bt_engine.owner.diagnostics() if backend else None}, indent=2), encoding="utf-8")
    (work / "result.json").write_text(json.dumps({"status": "PASS", **checks}, indent=2), encoding="utf-8")
    print(json.dumps({"status": "PASS", **checks}), flush=True)


if __name__ == "__main__":
    main()
