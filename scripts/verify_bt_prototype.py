"""Production-host transfer qualification with self-generated loopback fixtures."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from mediadock.core.bt_transfer import make_bt_task
from mediadock.services.bt_process import BtProcess
from verify_bt_dependency import Child


def wait(owner, task, attempt, predicate, timeout=40):
    deadline = time.monotonic() + timeout
    snapshots = []
    while time.monotonic() < deadline:
        status = owner.request("status", task, attempt)
        status["observed_at"] = time.monotonic()
        snapshots.append(status)
        if status["error"]:
            raise RuntimeError(status["error"])
        if predicate(status):
            return status, snapshots
        time.sleep(.1)
    raise TimeoutError("Production host status deadline: " + json.dumps(snapshots[-1:]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--host")
    parser.add_argument("--case", choices=["v1", "v2", "hybrid"], default="hybrid")
    parser.add_argument("--long", action="store_true")
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("Invalid run id")
    import libtorrent as lt
    import os
    work = ROOT / ".cache/bt2a" / args.id
    work.mkdir()
    seed = work / "seed"
    seed.mkdir()
    (seed / "payload").mkdir()
    data = {"payload/a.bin": bytes(range(251)) * 8192,
            "payload/b.bin": bytes(range(255, -1, -1)) * 4096}
    fs = lt.file_storage()
    for name, content in data.items():
        (seed / name).write_bytes(content)
        fs.add_file(name, len(content))
    flags = {"v1": lt.create_torrent.v1_only, "v2": lt.create_torrent.v2_only, "hybrid": 0}[args.case]
    creator = lt.create_torrent(fs, 16384, flags)
    lt.set_piece_hashes(creator, str(seed))
    encoded = lt.bencode(creator.generate())
    torrent = work / "fixture.torrent"
    torrent.write_bytes(encoded)
    info = lt.torrent_info(encoded)
    env = dict(os.environ)
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONPYCACHEPREFIX"):
        env.pop(key, None)
    command = [sys.executable, "-B", str(ROOT / "scripts/bt_dependency_host.py")]
    seeder = Child(command + ["--root", str(seed), "--torrent", str(torrent), "--seed"], work, env)
    native = [str(Path(args.host).resolve())] if args.host else [sys.executable, "-B", "-m", "mediadock.bt_host"]
    owner = BtProcess(native, work, source_root=None if args.host else ROOT / "src")
    owners = [owner]
    receipts = []
    task = None
    try:
        seed_ready = seeder.until(lambda event: event["event"] == "ready")
        if seed_ready["version"] != "2.1.1.0" or owner.request("hello")["version"] != "2.1.1.0":
            raise RuntimeError("Native version mismatch")
        magnet = lt.make_magnet_uri(info) + "&x.pe=127.0.0.1:" + str(seed_ready["port"])
        preview_id = "abc"
        owner.request("preview", preview_id, 1, {"network": "loopback", "magnet": magnet, "path": ""})
        preview, _ = wait(owner, preview_id, 1, lambda status: bool(status["metadata"]))
        if preview["payload"]:
            raise RuntimeError("Metadata requested payload")
        time.sleep(1)
        if owner.request("status", preview_id, 1)["payload"]:
            raise RuntimeError("Preview received payload")
        owner.request("stop", preview_id, 1)
        meta = preview["metadata"]
        selection = [4 if f["path"] == "payload/a.bin" else 0 for f in meta["files"]]
        task = make_bt_task(meta, str(work), selection, "loopback", 24000 if args.long else 0, 0)
        bt = task["raw_options"]["bt"]
        owner.request("add", task["id"], 1, {"network": "loopback", "bt": bt})
        began = time.monotonic()
        complete, snapshots = wait(owner, task["id"], 1, lambda status: status["complete"], timeout=105 if args.long else 40)
        elapsed = time.monotonic() - began
        stop = owner.request("stop", task["id"], 1)
        if not stop["resume_saved"] or complete["full_seed"]:
            raise RuntimeError("Partial completion / resume contract failed")
        actual = hashlib.sha256((Path(bt["root"]) / "payload/a.bin").read_bytes()).hexdigest()
        expected = hashlib.sha256(data["payload/a.bin"]).hexdigest()
        if actual != expected:
            raise RuntimeError("SHA mismatch")
        unselected = Path(bt["root"]) / "payload/b.bin"
        if unselected.exists() and unselected.stat().st_size == len(data["payload/b.bin"]):
            raise RuntimeError("Unselected content delivered")
        growth = []
        last = 0
        for sample in snapshots:
            if sample["payload"] > last:
                growth.append(sample["observed_at"])
                last = sample["payload"]
        active_seconds = growth[-1] - growth[0] if len(growth) > 1 else 0
        if args.long and active_seconds < 60:
            raise RuntimeError("Long transfer was shorter than 60 seconds")
        receipts.append({"case": args.case, "hashes": meta["hashes"], "selected_sha256": actual,
                         "selected_bytes": len(data["payload/a.bin"]), "elapsed": elapsed, "payload_growth_seconds": active_seconds,
                         "metadata_payload": preview["payload"], "full_seed": complete["full_seed"], "stop": stop})
        # A restart must reload the managed checkpoint, recheck, and retain data.
        owner.close()
        owner = BtProcess(native, work, source_root=None if args.host else ROOT / "src")
        owners.append(owner)
        owner.request("add", task["id"], 2, {"network": "loopback", "bt": bt})
        restored, _ = wait(owner, task["id"], 2, lambda status: status["complete"])
        if restored["resume_state"] != "loaded_rechecking":
            raise RuntimeError("Resume not loaded")
        owner.request("stop", task["id"], 2)
        receipts.append({"restart": "PASS", "resume": restored["resume_state"]})
    finally:
        cleanup_errors = []
        for child in owners:
            try:
                child.close()
                if child.diagnostics()["exit_code"] != 0 or child.exit_reason != "normal_close":
                    cleanup_errors.append("Production host did not exit normally")
            except Exception as error:
                cleanup_errors.append(type(error).__name__)
        try:
            seeder.close()
        except Exception as error:
            cleanup_errors.append(type(error).__name__)
        (work / "evidence.json").write_text(json.dumps({"hosts": [child.diagnostics() for child in owners],
            "seeder_exit": seeder.process.returncode, "seeder_events": seeder.event_history,
            "checks": receipts, "cleanup_errors": cleanup_errors}, indent=2), encoding="utf-8")
        if cleanup_errors:
            raise RuntimeError("; ".join(cleanup_errors))
    (work / "result.json").write_text(json.dumps({"status": "PASS", "checks": receipts,
        "packaged": bool(args.host), "public_network": "NOT_VALIDATED"}, indent=2), encoding="utf-8")
    print(json.dumps({"status": "PASS", "case": args.case, "checks": receipts}), flush=True)


if __name__ == "__main__":
    main()
