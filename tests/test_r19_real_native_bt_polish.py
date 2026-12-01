"""REAL native libtorrent 2.1.1 + bt_host subprocess R19 verification: D1 256 KiB upload/ratio/multi-attempt, D2 event split, slot yield & tracker error/recovery."""
from __future__ import annotations

from copy import deepcopy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import sys
import threading
import time

import libtorrent as lt
from PySide6.QtCore import QCoreApplication

from mediadock.core.bt_network import default_profile
from mediadock.core.bt_seeding import new_seeding_policy
from mediadock.core.bt_transfer import make_bt_task
from mediadock.services.bt_engine import BtEngine
from mediadock.services.database import Database
from mediadock.services.task_queue import TaskQueue
from mediadock.ui.task_model import TaskListModel
from test_aria2_ui import qapp  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_PYTHON = ROOT / ".runtime/python/python.exe"
SOURCE_PYTHONPATH = os.pathsep.join([str(ROOT / "src"), str(ROOT / ".cache/bt2a/venv/Lib/site-packages")])


def _host_command() -> list[str]:
    if RUNTIME_PYTHON.is_file():
        return [str(RUNTIME_PYTHON), "-B", "-m", "mediadock.bt_host"]
    return [sys.executable, "-B", "-m", "mediadock.bt_host"]


def _pump_until(app: QCoreApplication, predicate, timeout: float = 25.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        val = predicate()
        if val:
            return val
        time.sleep(interval)
    raise AssertionError("timed out waiting for native R19 condition")


def _make_torrent(source_dir: Path, files: dict[str, bytes], meta_dir: Path, *, trackers: list[tuple[str, int]] | None = None):
    fs = lt.file_storage()
    for rel, content in sorted(files.items()):
        p = source_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        fs.add_file(rel, len(content))
    creator = lt.create_torrent(fs, piece_size=16384)
    for url, tier in (trackers or []):
        creator.add_tracker(url, tier)
    lt.set_piece_hashes(creator, str(source_dir))
    raw = lt.bencode(creator.generate())
    info = lt.torrent_info(raw)
    key = hashlib.sha256(raw).hexdigest()
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / f"{key}.torrent").write_bytes(raw)
    fm = info.files()
    file_entries = [
        {
            "index": i,
            "path": fm.file_path(i).replace("\\", "/"),
            "size": int(fm.file_size(i)),
            "pad": bool(fm.file_flags(i) & lt.file_storage.flag_pad_file),
            "symlink": bool(fm.file_flags(i) & lt.file_storage.flag_symlink),
        }
        for i in range(info.num_files())
    ]
    hashes = {}
    if info.info_hashes().has_v1():
        hashes["v1"] = str(info.info_hashes().v1)
    if info.info_hashes().has_v2():
        hashes["v2"] = str(info.info_hashes().v2)
    meta = {
        "name": info.name(),
        "hashes": hashes,
        "private": bool(info.priv()),
        "metadata_key": key,
        "trackers": [{"url": url, "tier": tier} for url, tier in (trackers or [])],
        "files": file_entries,
        "total_size": sum(f["size"] for f in file_entries if not f["pad"]),
    }
    return raw, info, meta


def _start_seeder(source_dir: Path, info):
    ses = lt.session({
        "listen_interfaces": "127.0.0.1:0",
        "enable_dht": False,
        "enable_lsd": False,
        "enable_upnp": False,
        "enable_natpmp": False,
        "allow_multiple_connections_per_ip": True,
    })
    p = lt.add_torrent_params()
    p.ti = info
    p.save_path = str(source_dir)
    p.flags = lt.torrent_flags.seed_mode
    h = ses.add_torrent(p)
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline and not h.status().is_seeding:
        time.sleep(0.05)
    assert h.status().is_seeding
    return ses, h, int(ses.listen_port())


def test_real_native_d1_upload_256kib_multi_attempt_and_d2_event_separation(qapp, tmp_path):
    """REAL native libtorrent 2.1.1: 256 KiB upload accounting across auto-seed, disconnect, stop, DB restart, and manual short-burst re-seed + D2 event split."""
    payload = b"R19-REAL-256KIB-" * 16384  # exact 262,144 bytes
    appdata = tmp_path / "appdata"
    dl = tmp_path / "dl"
    dl.mkdir()
    _, info, meta = _make_torrent(tmp_path / "seeder", {"RealPack/data.bin": payload}, appdata / "bt-session/metadata")
    seeder, _, seeder_port = _start_seeder(tmp_path / "seeder", info)

    db = Database(tmp_path / "mediadock.db")
    engine = BtEngine(_host_command(), appdata, source_root=SOURCE_PYTHONPATH, profile=default_profile())
    queue = TaskQueue(db, process_manager=engine)
    engine.set_queue(queue)
    model = TaskListModel()
    events: list[tuple[str, str]] = []

    def on_event(ev, t):
        events.append((ev, t["status"]))
        model.apply_event(ev, t)

    queue.subscribe(on_event)
    leecher1 = None
    leecher2 = None
    engine2 = None
    try:
        task = make_bt_task(
            {**meta, "peers": [["127.0.0.1", seeder_port]]},
            str(dl),
            [4],
            "loopback",
            layout_mode="natural",
            seeding_policy=new_seeding_policy("timed", 60),
        )
        queue.enqueue(task, start=True)

        # Wait until download completes and enters timed auto-seeding:
        _pump_until(qapp, lambda: queue.get_task(task["id"])["status"] == "sharing")
        seeder.pause()
        # D2: download_completed fired ONCE immediately when entering auto-seeding!
        assert sum(1 for ev, _ in events if ev == "download_completed") == 1
        assert sum(1 for ev, _ in events if ev == "completed") == 0
        assert model.data(model.index(0), TaskListModel.SpeedRole) == "0 B/s"

        host_port = int(queue.get_task(task["id"])["raw_options"]["bt"]["network_status"]["bound_port"])
        assert host_port > 0

        # Leecher 1 downloads all 262,144 bytes (with slight download throttle so live state is observable):
        leecher1 = lt.session({
            "listen_interfaces": "127.0.0.1:0",
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
            "allow_multiple_connections_per_ip": True,
            "download_rate_limit": 200 * 1024,
        })
        l1_dir = tmp_path / "l1"
        l1_dir.mkdir()
        lp1 = lt.add_torrent_params()
        lp1.ti = info
        lp1.save_path = str(l1_dir)
        lh1 = leecher1.add_torrent(lp1)
        lh1.connect_peer(("127.0.0.1", host_port))
        _pump_until(qapp, lambda: lh1.status().is_finished)
        lh1.pause()
        lh1.flush_cache()
        l1_file = l1_dir / "RealPack" / "data.bin"
        _pump_until(qapp, lambda: l1_file.is_file() and hashlib.sha256(l1_file.read_bytes()).hexdigest() == hashlib.sha256(payload).hexdigest())

        # D1: Host cumulative payload upload MUST reach exact 262144 and stay retained after leecher disconnects!
        _pump_until(qapp, lambda: queue.get_task(task["id"])["raw_options"]["bt"].get("uploaded", 0) >= len(payload))
        leecher1.pause()
        time.sleep(0.4)
        qapp.processEvents()
        t_after_disc = queue.get_task(task["id"])
        assert t_after_disc["raw_options"]["bt"]["uploaded"] == len(payload)
        summary_live = model.data(model.index(0), TaskListModel.TypeSummaryRole)
        assert "已上传 256.0 KiB" in summary_live and "分享率 1.00" in summary_live

        # Stop seeding -> D2 emits seeding_ended (NOT completed/download_completed!), live fields zeroed, cumulative kept!
        queue.stop_seeding(task["id"])
        _pump_until(qapp, lambda: queue.get_task(task["id"])["status"] == "completed")
        t_stopped = queue.get_task(task["id"])
        assert t_stopped["raw_options"]["bt"]["uploaded"] == len(payload)
        assert t_stopped["raw_options"]["bt"]["upload_rate"] == 0
        assert t_stopped["raw_options"]["bt"]["connected_peers"] == 0
        assert sum(1 for ev, _ in events if ev == "seeding_ended") == 1
        assert sum(1 for ev, _ in events if ev in {"completed", "download_completed"}) == 1

        engine.close()

        # Simulate app restart from DB -> uploaded 262144 persists, no auto-seeding, then manual share + short burst stop!
        engine2 = BtEngine(_host_command(), appdata, source_root=SOURCE_PYTHONPATH, profile=default_profile())
        queue2 = TaskQueue(db, process_manager=engine2, restore=True, auto_resume=False)
        engine2.set_queue(queue2)
        events2: list[str] = []
        queue2.subscribe(lambda ev, t: events2.append(ev))

        restored = queue2.get_task(task["id"])
        assert restored["status"] == "completed"
        assert restored["raw_options"]["bt"]["uploaded"] == len(payload)
        assert not queue2.running_ids

        queue2.share_bt(task["id"])
        _pump_until(qapp, lambda: queue2.get_task(task["id"])["status"] == "sharing" and queue2.get_task(task["id"])["raw_options"]["bt"].get("network_status", {}).get("bound_port", 0) > 0)
        host_port2 = int(queue2.get_task(task["id"])["raw_options"]["bt"]["network_status"]["bound_port"])

        leecher2 = lt.session({
            "listen_interfaces": "127.0.0.1:0",
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
            "allow_multiple_connections_per_ip": True,
        })
        l2_dir = tmp_path / "l2"
        l2_dir.mkdir()
        lp2 = lt.add_torrent_params()
        lp2.ti = info
        lp2.save_path = str(l2_dir)
        lh2 = leecher2.add_torrent(lp2)
        lh2.connect_peer(("127.0.0.1", host_port2))
        _pump_until(qapp, lambda: lh2.status().is_finished)
        # Immediately stop seeding BEFORE 1s all_time_upload tick (verifies short-burst settlement via stop.traffic.payload_upload!):
        queue2.stop_seeding(task["id"])
        _pump_until(qapp, lambda: queue2.get_task(task["id"])["status"] == "completed")

        t_final = queue2.get_task(task["id"])
        assert t_final["raw_options"]["bt"]["uploaded"] == len(payload) * 2
        assert "download_completed" not in events2
        assert "completed" not in events2
        assert "seeding_ended" in events2
    finally:
        if leecher1 is not None:
            leecher1.pause()
        if leecher2 is not None:
            leecher2.pause()
        seeder.pause()
        if engine2 is not None:
            engine2.close()
        engine.close()


def test_real_native_auto_seeding_yields_slot_before_timer_expiry(qapp, tmp_path):
    """Supplemental #1: real native 1-slot BT queue yields 60m timed auto-seeding early when a new downloadable BT task arrives."""
    appdata = tmp_path / "appdata"
    dl = tmp_path / "dl"
    dl.mkdir()
    bytes_a = b"SLOT-TASK-A-----" * 4096
    bytes_b = b"SLOT-TASK-B-----" * 4096
    _, info_a, meta_a = _make_torrent(tmp_path / "seed_a", {"PackA/a.bin": bytes_a}, appdata / "bt-session/metadata")
    _, info_b, meta_b = _make_torrent(tmp_path / "seed_b", {"PackB/b.bin": bytes_b}, appdata / "bt-session/metadata")
    seeder_a, _, port_a = _start_seeder(tmp_path / "seed_a", info_a)
    seeder_b, _, port_b = _start_seeder(tmp_path / "seed_b", info_b)

    db = Database(tmp_path / "mediadock.db")
    engine = BtEngine(_host_command(), appdata, source_root=SOURCE_PYTHONPATH, profile=default_profile())
    queue = TaskQueue(db, process_manager=engine)
    queue.configure_policy({"schema": 1, "mode": "independent", "bt": 1, "file": 1, "video": 1, "rotation": False, "rotation_seconds": 120, "independent_confirmed": True}, schedule=False)
    engine.set_queue(queue)
    try:
        task_a = make_bt_task({**meta_a, "peers": [["127.0.0.1", port_a]]}, str(dl), [4], "loopback",
                              layout_mode="natural", seeding_policy=new_seeding_policy("timed", 60))
        queue.enqueue(task_a, start=True)
        _pump_until(qapp, lambda: queue.get_task(task_a["id"])["status"] == "sharing" and queue.get_task(task_a["id"])["raw_options"]["bt"].get("seeding_remaining", 0) > 3500)
        remaining_before_yield = queue.get_task(task_a["id"])["raw_options"]["bt"]["seeding_remaining"]
        assert remaining_before_yield > 3500
        assert len(queue.running_ids) == 1

        # Enqueue and start Task B while Task A still has >58 minutes remaining!
        task_b = make_bt_task({**meta_b, "peers": [["127.0.0.1", port_b]]}, str(dl), [4], "loopback",
                              layout_mode="natural", seeding_policy=new_seeding_policy("off", 0))
        queue.enqueue(task_b, start=True)

        # Task A yields early (well before 60m expiry!) and Task B enters downloading and completes with verified payload!
        _pump_until(qapp, lambda: queue.get_task(task_a["id"])["status"] == "completed" and queue.get_task(task_b["id"])["status"] == "completed", timeout=25.0)
        assert queue.get_task(task_a["id"])["raw_options"]["bt"].get("last_seeding_end_reason") == "yielded"
        assert hashlib.sha256((dl / "PackB" / "b.bin").read_bytes()).hexdigest() == hashlib.sha256(bytes_b).hexdigest()
    finally:
        seeder_a.pause()
        seeder_b.pause()
        engine.close()


def test_real_native_loopback_tracker_error_partial_and_recovery(qapp, tmp_path):
    """Supplemental #4: real loopback HTTP trackers returning 503 -> partial recovery -> full recovery without fatal task failure."""
    state = {"t1_ok": False, "t2_ok": False}

    def _make_handler(key: str):
        class _TrackerHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                if state[key]:
                    body = b"d8:intervali60e5:peers0:e"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    body = b"tracker temporarily unavailable"
                    self.send_response(503)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def log_message(self, format, *args):
                return None

        return _TrackerHandler

    srv1 = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler("t1_ok"))
    srv2 = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler("t2_ok"))
    t1_url = f"http://127.0.0.1:{srv1.server_address[1]}/announce"
    t2_url = f"http://127.0.0.1:{srv2.server_address[1]}/announce"
    threading.Thread(target=srv1.serve_forever, daemon=True).start()
    threading.Thread(target=srv2.serve_forever, daemon=True).start()

    appdata = tmp_path / "appdata"
    dl = tmp_path / "dl"
    dl.mkdir()
    _, _, meta = _make_torrent(
        tmp_path / "seed_tr",
        {"TrPack/file.bin": b"TRACKER-TEST----" * 1024},
        appdata / "bt-session/metadata",
        trackers=[(t1_url, 0), (t2_url, 1)],
    )
    engine = BtEngine(_host_command(), appdata, source_root=SOURCE_PYTHONPATH, profile=default_profile())
    queue = TaskQueue(process_manager=engine)
    engine.set_queue(queue)
    model = TaskListModel()
    queue.subscribe(lambda ev, t: model.apply_event(ev, t))
    try:
        task = make_bt_task(meta, str(dl), [4], "loopback", layout_mode="natural")
        queue.enqueue(task, start=True)

        # Phase 1: Both trackers return 503 -> waiting_peers (NOT failed!) with non-partial tracker error text:
        _pump_until(
            qapp,
            lambda: (
                queue.get_task(task["id"])["status"] == "downloading"
                and queue.get_task(task["id"])["raw_options"]["bt"].get("phase") == "waiting_peers"
                and bool(queue.get_task(task["id"])["raw_options"]["bt"].get("tracker_error"))
            ),
            timeout=20.0,
        )
        assert model.data(model.index(0), TaskListModel.RecoveryTextRole) == "Tracker 返回错误，仍在尝试寻找节点；可在任务设置 → Tracker 查看详情。"

        # Phase 2: Tracker 1 recovers (200 OK), Tracker 2 stays 503 -> pause/resume forces fresh announce -> partial error!
        state["t1_ok"] = True
        queue.pause(task["id"])
        _pump_until(qapp, lambda: queue.get_task(task["id"])["status"] == "paused" and task["id"] not in engine.attempts)
        # Swap tiers so Tracker 2 (still failing) is tried first and fails over to Tracker 1 (OK), contacting BOTH!
        bt_cur = deepcopy(queue.get_task(task["id"])["raw_options"]["bt"])
        bt_cur["trackers"]["effective"][0]["tier"] = 1
        bt_cur["trackers"]["effective"][1]["tier"] = 0
        bt_cur["trackers"]["revision"] += 1
        queue.update_bt(task["id"], bt_cur)
        queue.resume(task["id"])
        _pump_until(
            qapp,
            lambda: model.data(model.index(0), TaskListModel.RecoveryTextRole)
            == "部分 Tracker 返回错误，仍在尝试寻找节点；可在任务设置 → Tracker 查看详情。",
            timeout=20.0,
        )

        # Phase 3: Tracker 2 also recovers -> pause/resume fresh announce -> tracker_error clears to 0, waiting text restored!
        state["t2_ok"] = True
        queue.pause(task["id"])
        _pump_until(qapp, lambda: queue.get_task(task["id"])["status"] == "paused" and task["id"] not in engine.attempts)
        queue.resume(task["id"])
        _pump_until(
            qapp,
            lambda: (
                queue.get_task(task["id"])["raw_options"]["bt"].get("tracker_state") == "ok"
                and queue.get_task(task["id"])["raw_options"]["bt"].get("tracker_error") == 0
                and "不能据此判断无人分享" in model.data(model.index(0), TaskListModel.RecoveryTextRole)
            ),
            timeout=20.0,
        )
        assert queue.get_task(task["id"])["status"] == "downloading"
    finally:
        engine.close()
        srv1.shutdown()
        srv2.shutdown()
        srv1.server_close()
        srv2.server_close()
