"""Real native IPC, disk and tracker failure isolation on generated local inputs."""
import argparse
import json
import os
from pathlib import Path
import socket
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mediadock.core.bt_transfer import make_bt_task
from mediadock.services.bt_process import BtProcess
from verify_bt_prototype import wait
from verify_bt_dependency import Child


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("Invalid ID")
    import libtorrent as lt
    work = ROOT / ".cache/bt2a" / args.id
    work.mkdir()
    seed = work / "seed"
    seed.mkdir()
    (seed / "fixture.bin").write_bytes(b"F" * 32768)
    fs = lt.file_storage()
    fs.add_file("fixture.bin", 32768)
    creator = lt.create_torrent(fs, 16384)
    lt.set_piece_hashes(creator, str(seed))
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        unused_port = reserve.getsockname()[1]
    creator.add_tracker(f"http://127.0.0.1:{unused_port}/announce?passkey=TEST_SECRET")
    torrent = work / "fixture.torrent"
    torrent.write_bytes(lt.bencode(creator.generate()))
    owner = BtProcess([sys.executable, "-B", "-m", "mediadock.bt_host"], work, source_root=ROOT / "src")
    checks, errors = [], []
    seeder = None
    try:
        owner.request("preview", "abc", 1, {"network": "loopback", "path": str(torrent)})
        preview, _ = wait(owner, "abc", 1, lambda s: bool(s["metadata"]))
        owner.stop_converged("abc", 1)
        task = make_bt_task(preview["metadata"], str(work), [4], "loopback")
        bt = task["raw_options"]["bt"]
        # Confirm the tracker survives .torrent -> cache -> task.
        cache = owner.root / "metadata" / (bt["metadata_key"] + ".torrent")
        assert "TEST_SECRET" in next(iter(lt.torrent_info(cache.read_bytes()).trackers())).url
        original = owner.request
        calls = []
        def lost_reply(op, *args, **kwargs):
            calls.append(op)
            value = original(op, *args, **kwargs)
            if op in {"add", "stop"}:
                raise TimeoutError("simulated lost reply after native acceptance")
            return value
        owner.request = lost_reply
        owner.add_converged("add", task["id"], 1, {"network": "loopback", "bt": bt})
        assert calls.count("add") == 1 and "inspect" in calls
        owner.stop_converged(task["id"], 1)
        assert not owner.closed
        owner.request = original
        checks.append({"native_accepted_lost_add_stop_converged": True})

        owner.add_converged("add", task["id"], 2, {"network": "loopback", "bt": bt})
        tracker, _ = wait(owner, task["id"], 2, lambda s: bool(s["tracker_error"]), timeout=25)
        assert not tracker["error"] and not tracker["complete"]
        assert "TEST_SECRET" not in json.dumps(tracker)
        assert owner.stop_converged(task["id"], 2)["resume_saved"]
        checks.append({"tracker_failure_isolated": tracker["tracker_error"], "sensitive_error_redacted": True})

        # A directory at an expected file is a deterministic task-local disk error.
        env = dict(os.environ)
        for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONPYCACHEPREFIX"):
            env.pop(key, None)
        seeder = Child([sys.executable, "-B", str(ROOT / "scripts/bt_dependency_host.py"),
            "--root", str(seed), "--torrent", str(torrent), "--seed"], work, env)
        ready = seeder.until(lambda e: e["event"] == "ready")
        bt["peers"] = [["127.0.0.1", ready["port"]]]
        target = Path(bt["root"]) / "fixture.bin"
        if target.is_file():
            target.unlink()
        target.mkdir()
        owner.request("preview", "def", 3, {"network": "loopback", "magnet": "magnet:?xt=urn:btih:" + "1" * 40})
        owner.add_converged("add", task["id"], 3, {"network": "loopback", "bt": bt})
        deadline = time.monotonic() + 15
        while True:
            broken = owner.request("status", task["id"], 3)
            if broken["error"]:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("Disk error deadline")
            time.sleep(.1)
        assert not broken["complete"]
        assert not owner.request("status", "def", 3)["error"]
        assert owner.process.poll() is None
        owner.stop_converged(task["id"], 3)
        owner.stop_converged("def", 3)
        checks.append({"disk_failure_isolated": True, "other_task_healthy": True})

        oversized = work / "oversized.torrent"
        oversized.write_bytes(b"x" * (2 * 1024 * 1024 + 1))
        malformed = lt.bdecode(torrent.read_bytes())
        malformed[b"info"][b"name"] = b"../escape"
        unsafe = work / "unsafe.torrent"
        unsafe.write_bytes(lt.bencode(malformed))
        for i, path in enumerate([oversized, unsafe]):
            try:
                owner.request("preview", "bad" + str(i), 4, {"network": "loopback", "path": str(path)})
            except RuntimeError:
                pass
            else:
                raise AssertionError("Unsafe input accepted")
        assert owner.request("hello")["version"] == "2.1.1.0"
        checks.append({"malicious_path_and_oversize_rejected": True})
    except Exception as error:
        errors.append(type(error).__name__)
        raise
    finally:
        try:
            owner.close()
        finally:
            if seeder is not None:
                seeder.close()
        (work / "evidence.json").write_text(json.dumps({"checks": checks, "errors": errors,
            "host": owner.diagnostics()}, indent=2), encoding="utf-8")
    assert owner.diagnostics()["exit_code"] == 0 and owner.exit_reason == "normal_close"
    (work / "result.json").write_text(json.dumps({"status": "PASS", "checks": checks}, indent=2), encoding="utf-8")
    print(json.dumps({"status": "PASS", "checks": checks}), flush=True)


if __name__ == "__main__":
    main()
