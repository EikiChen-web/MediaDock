"""REAL native bt_host subprocess + libtorrent 2.1.1 loopback transfer & seeding tests."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import os
from pathlib import Path
import sys
import time

import libtorrent as lt
import pytest

from mediadock.core.bt_errors import BtRemoteError
from mediadock.core.bt_network import PROTOCOL, default_profile
from mediadock.core.bt_transfer import CONTROL_CONTAINER, make_bt_task
from mediadock.services.bt_process import BtProcess

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_PYTHON = ROOT / ".runtime/python/python.exe"
SOURCE_PYTHONPATH = os.pathsep.join([str(ROOT / "src"), str(ROOT / ".cache/bt2a/venv/Lib/site-packages")])


def _host_command() -> list[str]:
    if RUNTIME_PYTHON.is_file():
        return [str(RUNTIME_PYTHON), "-B", "-m", "mediadock.bt_host"]
    return [sys.executable, "-B", "-m", "mediadock.bt_host"]


def _wait_until(predicate, timeout: float = 25.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("timed out waiting for native BT condition")


def _make_torrent(source_dir: Path, files: dict[str, bytes], torrent_dir: Path, *, private: bool = False):
    fs = lt.file_storage()
    ordered = sorted(files.items())
    for rel_path, content in ordered:
        full = source_dir / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(content)
        fs.add_file(rel_path, len(content))
    creator = lt.create_torrent(fs, piece_size=16384)
    creator.set_creator("MediaDock-R18-Test")
    if private:
        creator.set_priv(True)
    lt.set_piece_hashes(creator, str(source_dir))
    blob = lt.bencode(creator.generate())
    info = lt.torrent_info(blob)
    key = hashlib.sha256(blob).hexdigest()
    torrent_dir.mkdir(parents=True, exist_ok=True)
    (torrent_dir / f"{key}.torrent").write_bytes(blob)
    fs_meta = info.files()
    file_entries = [
        {
            "index": i,
            "path": fs_meta.file_path(i).replace("\\", "/"),
            "size": fs_meta.file_size(i),
            "pad": bool(fs_meta.file_flags(i) & lt.file_storage.flag_pad_file),
            "symlink": bool(fs_meta.file_flags(i) & lt.file_storage.flag_symlink),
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
        "files": file_entries,
        "metadata_key": key,
        "trackers": [],
        "peers": [],
        "private": private,
        "profile": default_profile(),
    }
    return blob, info, meta


def _start_loopback_seeder(source_dir: Path, info: lt.torrent_info):
    session = lt.session({
        "listen_interfaces": "127.0.0.1:0",
        "enable_dht": False,
        "enable_lsd": False,
        "enable_upnp": False,
        "enable_natpmp": False,
        "allow_multiple_connections_per_ip": True,
    })
    params = lt.add_torrent_params()
    params.ti = info
    params.save_path = str(source_dir)
    params.flags = lt.torrent_flags.seed_mode
    handle = session.add_torrent(params)
    handle.force_recheck()
    _wait_until(lambda: handle.status().is_seeding, timeout=15.0)
    return session, handle, int(session.listen_port())


def test_real_native_multifile_natural_partial_resume_seed_and_stop(tmp_path):
    """REAL native libtorrent test: multi-file natural layout, partial selection, .parts isolation, resume, seeding upload, and zero post-stop traffic."""
    source_dir = tmp_path / "seeder"
    dl = tmp_path / "Video"
    dl.mkdir()
    sibling = dl / "keep_existing.txt"
    sibling.write_text("user-owned", encoding="utf-8")

    alpha_bytes = (b"ALPHA-PAYLOAD-" * 14000)[: 190 * 1024]
    beta_bytes = (b"BETA-UNSELECTED-" * 8500)[: 128 * 1024]

    host_root = tmp_path / "appdata" / "bt-session"
    blob, info, meta = _make_torrent(
        source_dir,
        {"NaturalPack/alpha.bin": alpha_bytes, "NaturalPack/sub/beta.bin": beta_bytes},
        host_root / "metadata",
    )
    seeder, _seeder_handle, seeder_port = _start_loopback_seeder(source_dir, info)
    leecher = None
    profile = default_profile()
    # Pick fixed non-conflicting localhost port range or ephemeral; loopback profile allows 127.0.0.1 peers.
    process = BtProcess(_host_command(), tmp_path / "appdata", source_root=SOURCE_PYTHONPATH)
    try:
        hello = process.request("hello")
        assert hello["protocol"] == PROTOCOL

        meta_with_peer = {**meta, "peers": [["127.0.0.1", seeder_port]]}
        selected_priorities = [4 if entry["path"].endswith("alpha.bin") else 0 for entry in meta["files"]]
        task = make_bt_task(meta_with_peer, str(dl), selected_priorities, "loopback", layout_mode="natural")
        bt = deepcopy(task["raw_options"]["bt"])
        bt["profile"] = profile

        # Add task attempt 1: download selected alpha.bin cleanly.
        process.add_converged("add", task["id"], 1, {"bt": bt, "network": "loopback", "profile": profile, "maintenance": False})
        status1 = _wait_until(lambda: (lambda s: s if s["complete"] else None)(process.request("status", task["id"], 1)), timeout=20.0)
        assert status1["full_seed"] is False
        assert status1["downloaded"] == len(alpha_bytes)

        # Verify no MediaDock-BT-UUID and .parts stays isolated inside .mediadock-bt/<task_id>.
        assert not any(p.name.startswith("MediaDock-BT-") for p in dl.iterdir())
        assert not any(p.suffix == ".parts" for p in dl.iterdir())
        if (dl / "NaturalPack").exists():
            assert not any(p.suffix == ".parts" for p in (dl / "NaturalPack").iterdir())
        assert (dl / CONTROL_CONTAINER / task["id"]).is_dir()

        stop1 = process.stop_converged(task["id"], 1)
        assert stop1["stopped"] is True and stop1["resume_saved"] is True
        assert hashlib.sha256((dl / "NaturalPack" / "alpha.bin").read_bytes()).hexdigest() == hashlib.sha256(alpha_bytes).hexdigest()
        assert sibling.read_text(encoding="utf-8") == "user-owned"

        # Stop seeder before seeding upload test so leecher downloads specifically from BtEngineHost!
        seeder.pause()

        # Re-add attempt 2 with share=True -> resume and seed verified alpha.bin to a real loopback leecher!
        bt_seed = deepcopy(bt)
        bt_seed.update(share=True, peers=[])
        process.add_converged("add", task["id"], 2, {"bt": bt_seed, "network": "loopback", "profile": profile, "maintenance": False})
        seed_status = _wait_until(
            lambda: (lambda s: s if s["phase"] == "sharing" and s["complete"] and s["network_status"].get("bound_port", 0) > 0 else None)(
                process.request("status", task["id"], 2)
            ),
            timeout=20.0,
        )
        host_port = int(seed_status["network_status"]["bound_port"])

        leecher = lt.session({
            "listen_interfaces": "127.0.0.1:0",
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
            "allow_multiple_connections_per_ip": True,
        })
        l_dir = tmp_path / "leecher"
        l_dir.mkdir()
        lp = lt.add_torrent_params()
        lp.ti = info
        lp.save_path = str(l_dir)
        lp.file_priorities = bt["priorities"]
        l_handle = leecher.add_torrent(lp)
        l_handle.connect_peer(("127.0.0.1", host_port))
        _wait_until(lambda: l_handle.status().is_finished, timeout=20.0)

        uploaded_status = _wait_until(
            lambda: (lambda s: s if s["payload_upload"] > 0 else None)(process.request("status", task["id"], 2)),
            timeout=10.0,
        )
        assert uploaded_status["payload_upload"] > 0
        l_handle.pause()
        l_handle.flush_cache()
        _wait_until(
            lambda: hashlib.sha256((l_dir / "NaturalPack" / "alpha.bin").read_bytes()).hexdigest()
            == hashlib.sha256(alpha_bytes).hexdigest(),
            timeout=10.0,
        )

        # Confirm real Host stop flushes checkpoint and cuts post-stop traffic cleanly.
        stop2 = process.stop_converged(task["id"], 2)
        assert stop2["stopped"] is True and stop2["resume_saved"] is True
        assert stop2["traffic"]["payload_upload"] >= uploaded_status["payload_upload"]
        post_check = process.request("inspect", task["id"], 2)
        assert post_check["present"] is False
        assert post_check["stopping"] is False
        assert post_check["stop"]["stopped"] is True
        leecher_dl_after_stop = l_handle.status().total_payload_download
        l_handle.connect_peer(("127.0.0.1", host_port))
        time.sleep(0.3)
        assert l_handle.status().total_payload_download == leecher_dl_after_stop
        with pytest.raises(BtRemoteError):
            process.request("status", task["id"], 2)
    finally:
        if leecher is not None:
            leecher.pause()
        seeder.pause()
        process.close()
        if process.process is not None:
            assert process.process.wait(timeout=5) == 0


def test_real_native_single_file_natural_layout_download(tmp_path):
    """REAL native libtorrent test: single-file natural layout writes directly into selected folder without UUID or subfolder."""
    source_dir = tmp_path / "seeder_single"
    dl = tmp_path / "Downloads"
    dl.mkdir()
    clip_bytes = b"SINGLE-FILE-CLIP-" * 4096

    host_root = tmp_path / "appdata" / "bt-session"
    _, info, meta = _make_torrent(source_dir, {"clip.bin": clip_bytes}, host_root / "metadata")
    seeder, _sh, seeder_port = _start_loopback_seeder(source_dir, info)
    process = BtProcess(_host_command(), tmp_path / "appdata", source_root=SOURCE_PYTHONPATH)
    try:
        process.request("hello")
        task = make_bt_task({**meta, "peers": [["127.0.0.1", seeder_port]]}, str(dl), [4], "loopback", layout_mode="natural")
        bt = deepcopy(task["raw_options"]["bt"])
        process.add_converged("add", task["id"], 1, {"bt": bt, "network": "loopback", "profile": default_profile(), "maintenance": False})
        status = _wait_until(lambda: (lambda s: s if s["complete"] else None)(process.request("status", task["id"], 1)), timeout=20.0)
        assert status["downloaded"] == len(clip_bytes)
        stop = process.stop_converged(task["id"], 1)
        assert stop["stopped"] is True
        assert (dl / "clip.bin").is_file()
        assert (dl / "clip.bin").read_bytes() == clip_bytes
        assert not any(p.name.startswith("MediaDock-BT-") for p in dl.iterdir())
    finally:
        seeder.pause()
        process.close()


def test_real_native_legacy_schema1_and_seed_verification_failures(tmp_path):
    """REAL native libtorrent test: schema-1 legacy compatibility, missing-file seeding failure, and unknown schema rejection."""
    source_dir = tmp_path / "src_l"
    dl = tmp_path / "d"
    dl.mkdir()
    payload = b"LEGACY-DATA-" * 4096

    host_root = tmp_path / "app" / "bt-session"
    _, _, meta = _make_torrent(source_dir, {"LegacyPack/data.bin": payload}, host_root / "metadata")
    process = BtProcess(_host_command(), tmp_path / "app", source_root=SOURCE_PYTHONPATH)
    try:
        process.request("hello")

        # 1. Schema-1 exclusive layout still loads, verifies on-disk content, and enters sharing cleanly.
        legacy_task = make_bt_task(meta, str(dl), [4], "loopback", layout_mode="exclusive")
        bt_leg = deepcopy(legacy_task["raw_options"]["bt"])
        assert bt_leg["layout_schema"] == 1
        target = Path(bt_leg["root"]) / "LegacyPack" / "data.bin"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        bt_leg["share"] = True
        process.add_converged("add", legacy_task["id"], 1, {"bt": bt_leg, "network": "loopback", "profile": default_profile(), "maintenance": False})
        status = _wait_until(
            lambda: (lambda s: s if s["phase"] == "sharing" and s["complete"] else None)(
                process.request("status", legacy_task["id"], 1)
            ),
            timeout=15.0,
        )
        assert status["complete"] is True
        process.stop_converged(legacy_task["id"], 1)

        # 2. Natural layout missing payload with share=True refuses to seed with bt_seed_verification_failed.
        missing_task = make_bt_task(meta, str(dl), [4], "loopback", layout_mode="natural")
        bt_miss = deepcopy(missing_task["raw_options"]["bt"])
        bt_miss["share"] = True
        process.add_converged("add", missing_task["id"], 1, {"bt": bt_miss, "network": "loopback", "profile": default_profile(), "maintenance": False})
        err_status = _wait_until(
            lambda: (lambda s: s if s["error"] else None)(process.request("status", missing_task["id"], 1)),
            timeout=15.0,
        )
        assert err_status["error_code"] == "bt_seed_verification_failed"
        assert err_status["complete"] is False
        process.stop_converged(missing_task["id"], 1)

        # 3. Unknown layout_schema is rejected fail-closed by Host before add_torrent.
        bad_bt = deepcopy(bt_miss)
        bad_bt["layout_schema"] = 99
        with pytest.raises(BtRemoteError):
            process.request("add", missing_task["id"], 2, {"bt": bad_bt, "network": "loopback", "profile": default_profile(), "maintenance": False})
    finally:
        process.close()
