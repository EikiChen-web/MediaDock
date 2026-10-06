"""Real, loopback-only native probe using separate seed and download processes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mediadock.services.owned_process_job import OwnedProcessJob


class Child:
    def __init__(self, command, cwd, env):
        self.events = queue.Queue(maxsize=2048)
        self.stderr = []
        self.event_history = []
        self.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding="utf-8", errors="replace",
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.job = OwnedProcessJob(self.process)
        except Exception:
            self.process.kill()
            self.process.wait(timeout=10)
            raise
        def consume():
            for line in self.process.stdout:
                event = json.loads(line)
                self.event_history.append(event)
                self.events.put(event, timeout=2)
        def errors():
            for line in self.process.stderr:
                self.stderr.append(line)
                self.stderr[:] = self.stderr[-20:]
        self.readers = [threading.Thread(target=consume, daemon=True), threading.Thread(target=errors, daemon=True)]
        for thread in self.readers:
            thread.start()

    def send(self, **data):
        self.process.stdin.write(json.dumps(data) + "\n")
        self.process.stdin.flush()

    def until(self, predicate, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                event = self.events.get(timeout=0.25)
            except queue.Empty:
                if self.process.poll() is not None:
                    raise RuntimeError("Host exited: " + "".join(self.stderr))
                continue
            if event["event"] == "fatal":
                raise RuntimeError(str(event))
            if predicate(event):
                return event
        raise TimeoutError("Host event deadline")

    def close(self):
        try:
            if self.process.poll() is None:
                self.send(op="stop")
                self.process.stdin.close()
                self.process.wait(timeout=10)
            if self.process.returncode != 0:
                raise RuntimeError("Host nonzero exit: " + "".join(self.stderr))
        finally:
            self.job.close()
            self.process.wait(timeout=10)
            for thread in self.readers:
                thread.join(timeout=2)
            for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
                pipe.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--host")
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("Alphanumeric run id required")
    import libtorrent as lt
    work = ROOT / ".cache/bt2a" / args.id
    work.mkdir()
    seed = work / "seed"
    download = work / "download"
    seed.mkdir()
    download.mkdir()
    content = bytes(range(256)) * 8192
    (seed / "fixture.bin").write_bytes(content)
    fs = lt.file_storage()
    fs.add_file("fixture.bin", len(content))
    torrent = lt.create_torrent(fs, 16384)
    lt.set_piece_hashes(torrent, str(seed))
    encoded = lt.bencode(torrent.generate())
    torrent_path = work / "fixture.torrent"
    torrent_path.write_bytes(encoded)
    info = lt.torrent_info(encoded)
    magnet = lt.make_magnet_uri(info)
    command = [str(Path(args.host).resolve())] if args.host else [sys.executable, "-B", str(ROOT / "scripts/bt_dependency_host.py")]
    env = dict(os.environ)
    for name in ("PYTHONPATH", "PYTHONHOME", "PYTHONPYCACHEPREFIX"):
        env.pop(name, None)
    env["PYTHONNOUSERSITE"] = "1"
    children = []
    try:
        seeder = Child(command + ["--root", str(seed), "--torrent", str(torrent_path), "--seed"], work, env)
        children.append(seeder)
        ready = seeder.until(lambda e: e["event"] == "ready")
        if ready["version"] != "2.1.1.0":
            raise RuntimeError("Seeder native version mismatch")
        leecher = Child(command + ["--root", str(download), "--magnet", magnet, "--peer", str(ready["port"])], work, env)
        children.append(leecher)
        leecher_ready = leecher.until(lambda e: e["event"] == "ready")
        if leecher_ready["version"] != "2.1.1.0":
            raise RuntimeError("Leecher native version mismatch")
        metadata = leecher.until(lambda e: e["event"] == "metadata")
        if metadata["payload"] != 0:
            raise RuntimeError("Payload before authorization")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            status = leecher.until(lambda e: e["event"] == "status", timeout=3)
            if status["payload"] != 0:
                raise RuntimeError("Payload during metadata preview")
        leecher.send(op="download", priorities=[0 if f["pad"] else 4 for f in metadata["files"]])
        leecher.until(lambda e: e["event"] == "payload_authorized")
        complete = leecher.until(lambda e: e["event"] == "status" and e["finished"] and e["payload"] >= len(content))
    finally:
        failures = []
        for child in reversed(children):
            try:
                child.close()
            except Exception as error:
                failures.append(str(error))
        (work / "child-evidence.json").write_text(json.dumps([
            {"pid": c.process.pid, "exit_code": c.process.returncode,
             "events": c.event_history, "stderr": c.stderr} for c in children], indent=2), encoding="utf-8")
        if failures:
            raise RuntimeError("; ".join(failures))
    expected = hashlib.sha256(content).hexdigest()
    actual = hashlib.sha256((download / "fixture.bin").read_bytes()).hexdigest()
    if actual != expected:
        raise RuntimeError("Downloaded digest mismatch")
    result = {"status": "PASS", "supervisor_version": lt.__version__,
              "seeder_version": ready["version"], "leecher_version": leecher_ready["version"],
              "bytes": len(content), "sha256": actual,
              "metadata_payload_bytes": metadata["payload"], "complete": complete,
              "host": command, "child_exit_codes": [c.process.returncode for c in children],
              "public_network": "NOT_VALIDATED; disabled", "host_packaged": bool(args.host)}
    (work / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
