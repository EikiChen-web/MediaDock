"""Real local DHT/private and PEX qualification, with no public bootstrap."""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from bt_network_fixture import Tracker
from bt_discovery_fixture import DhtNode
from mediadock.core.bt_network import new_profile
from mediadock.core.bt_transfer import make_bt_task
from mediadock.services.bt_process import BtProcess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--case", choices=["dht", "pex"], required=True)
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("New alphanumeric evidence ID required")
    import libtorrent as lt
    work = ROOT / ".cache/bt2b" / args.id
    work.mkdir(parents=True, exist_ok=False)
    result = {"status": "RUNNING", "case": args.case, "checks": {}, "cleanup": []}
    fixtures, sessions, owners = [], [], []
    active = {}
    completed = False
    seed_events = []
    seed_a = seed_b = seed_private = session = None
    try:
        content = bytes(range(251)) * 8192
        def create_info(directory, *, private=False, tracker=""):
            directory.mkdir()
            (directory / "fixture.bin").write_bytes(content)
            fs = lt.file_storage()
            fs.add_file("fixture.bin", len(content))
            creator = lt.create_torrent(fs, 16384, lt.create_torrent.v1_only)
            creator.set_priv(private)
            if tracker:
                creator.add_tracker(tracker)
            lt.set_piece_hashes(creator, str(directory))
            blob = lt.bencode(creator.generate())
            return lt.torrent_info(blob), blob

        def seed(label, address, info=None):
            directory = work / label
            if info is None:
                info, _ = create_info(directory)
            else:
                directory.mkdir()
                (directory / "fixture.bin").write_bytes(content)
            session = lt.session({"listen_interfaces": address + ":0", "outgoing_interfaces": address,
                "enable_dht": False, "dht_bootstrap_nodes": "", "enable_lsd": False,
                "enable_upnp": False, "enable_natpmp": False, "enable_incoming_utp": False,
                "enable_outgoing_utp": False, "allow_multiple_connections_per_ip": True,
                "close_redundant_connections": False, "alert_mask": int(lt.alert.category_t.all_categories)}, flags=0)
            sessions.append(session)
            session.add_extension("ut_metadata")
            session.add_extension("ut_pex")
            params = lt.add_torrent_params()
            params.ti, params.save_path = info, str(directory)
            params.flags &= ~(lt.torrent_flags.paused | lt.torrent_flags.auto_managed)
            handle = session.add_torrent(params)
            deadline = time.monotonic() + 15
            while not (session.is_listening() and handle.status().is_seeding):
                if time.monotonic() > deadline:
                    raise TimeoutError("Seed not ready")
                time.sleep(.05)
            return session, handle, info, (address, session.listen_port())

        seed_a, handle_a, info, peer_a = seed("seed-a", "127.0.0.2")
        profile = new_profile("direct", consent=True, dht=args.case == "dht", pex=True)
        config = {}
        if args.case == "dht":
            node = DhtNode(peer_a, str(info.info_hashes().v1))
            fixtures.append(node)
            routing_node = DhtNode(peer_a, str(info.info_hashes().v1))
            fixtures.append(routing_node)
            node.neighbor = routing_node
            config["dht_port"] = node.port
        else:
            seed_b, handle_b, _, peer_b = seed("seed-b", "127.0.0.6", info)
            handle_a.connect_peer(peer_b)
            deadline = time.monotonic() + 10
            while not handle_a.status().num_peers:
                if time.monotonic() > deadline:
                    raise TimeoutError("Seed-to-seed PEX control not connected")
                time.sleep(.05)
        config_path = work / "fixture-config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        command = [sys.executable, "-B", str(ROOT / "scripts/bt_network_host_fixture.py"), "--fixture-config", str(config_path)]
        owner = BtProcess(command, work / "client", source_root=ROOT / "src")
        owners.append(owner)

        def request(op, task, attempt=1, **data):
            return owner.request(op, task, attempt, data)

        def status(task, timeout, predicate):
            deadline = time.monotonic() + timeout
            samples = []
            while time.monotonic() < deadline:
                sample = request("status", task)
                samples.append(sample)
                for index, session in enumerate(sessions):
                    for alert in session.pop_alerts():
                        if isinstance(alert, lt.incoming_connection_alert):
                            seed_events.append({"seed": index, "source": alert.ip[0], "at": time.monotonic()})
                if sample["error"]:
                    raise RuntimeError(sample["error"])
                if predicate(sample):
                    return sample, samples
                time.sleep(.1)
            raise TimeoutError("Discovery status timeout: " + json.dumps(samples[-1:]))

        magnet = lt.make_magnet_uri(info)
        if args.case == "pex":
            magnet += "&x.pe=" + peer_a[0] + ":" + str(peer_a[1])
        else:
            assert "tr=" not in magnet and "x.pe=" not in magnet
        request("preview", "abc", network="direct", profile=profile, magnet=magnet)
        active["abc"] = 1
        preview, _ = status("abc", 90, lambda s: bool(s["metadata"]))
        assert preview["payload"] == 0
        owner.stop_converged("abc", active.pop("abc"))
        meta = preview["metadata"]
        assert meta["peers"] == ([] if args.case == "dht" else [list(peer_a)])
        task = make_bt_task(meta, str(work), [4], "direct", 16384 if args.case == "pex" else 0)
        request("add", task["id"], network="direct", profile=profile, bt=task["raw_options"]["bt"])
        active[task["id"]] = 1
        if args.case == "dht":
            assert any(r["method"] == "get_peers" and r["info_hash"] == str(info.info_hashes().v1)
                for f in fixtures if isinstance(f, DhtNode) for r in f.requests)
            assert preview["network_status"]["dht_nodes"] > 0 and preview["peer_sources"]["dht"] > 0
            result["checks"]["dht_only"] = {"status": "PASS", "hashes": meta["hashes"], "metadata_payload": 0,
                "network": preview["network_status"], "peer_sources": preview["peer_sources"], "explicit_peers": 0, "trackers": 0}
            tracker = Tracker([peer_a])
            fixtures.append(tracker)
            private_info, private_blob = create_info(work / "private-source", private=True,
                tracker="http://127.0.0.3:" + str(tracker.port) + "/announce?passkey=fixture-secret")
            private_hash = str(private_info.info_hashes().v1)
            seed_private, handle_private, _, peer_private = seed("seed-private", "127.0.0.7", private_info)
            tracker.peers = [peer_private]
            path = work / "private.torrent"
            path.write_bytes(private_blob)
            request("preview", "def", network="direct", profile=profile, path=str(path))
            active["def"] = 1
            private_preview, _ = status("def", 15, lambda s: bool(s["metadata"]))
            assert private_preview["payload"] == 0 and private_preview["metadata"]["private"]
            assert private_preview["metadata"]["hashes"] == {"v1": private_hash}
            assert not private_preview["metadata"]["peers"]
            owner.stop_converged("def", active.pop("def"))
            private_task = make_bt_task(private_preview["metadata"], str(work), [4], "direct")
            request("add", private_task["id"], network="direct", profile=profile, bt=private_task["raw_options"]["bt"])
            active[private_task["id"]] = 1
            done_private, _ = status(private_task["id"], 40, lambda s: s["complete"])
            assert any(r["info_hash"] == private_hash for r in tracker.requests)
            until = time.monotonic() + 30
            while time.monotonic() < until:
                request("status", task["id"])
                request("status", private_task["id"])
                time.sleep(.1)
            assert not any(r["info_hash"] == private_hash for f in fixtures if isinstance(f, DhtNode) for r in f.requests)
            assert done_private["peer_sources"]["dht"] == done_private["peer_sources"]["pex"] == 0
            assert path.read_bytes() == private_blob
            assert hashlib.sha256((Path(private_task["raw_options"]["bt"]["root"]) / "fixture.bin").read_bytes()).digest() == hashlib.sha256(content).digest()
            result["checks"]["private_mixed_session"] = {"status": "PASS", "private_hash": private_hash,
                "dht_announcements": 0, "tracker_requests": len(tracker.requests), "info_unchanged": True,
                "peer_sources": done_private["peer_sources"]}
            public_done, _ = status(task["id"], 90, lambda s: s["complete"])
            public_sha = hashlib.sha256((Path(task["raw_options"]["bt"]["root"]) / "fixture.bin").read_bytes()).hexdigest()
            assert public_sha == hashlib.sha256(content).hexdigest()
            result["checks"]["dht_only"].update(payload=public_done["payload"], sha256=public_sha)
        else:
            observed, samples = status(task["id"], 150, lambda s: s["complete"])
            assert any(s["peer_sources"]["pex"] > 0 for s in samples)
            assert any(e["seed"] == 1 and e["source"] == "127.0.0.1" for e in seed_events)
            assert handle_b.status().total_payload_upload > 0
            result["checks"]["pex_new_peer_payload"] = {"status": "PASS", "new_peer_payload": handle_b.status().total_payload_upload,
                "max_pex_connected": max(s["peer_sources"]["pex"] for s in samples), "trackers": 0, "dht": False,
                "sha256": hashlib.sha256((Path(task["raw_options"]["bt"]["root"]) / "fixture.bin").read_bytes()).hexdigest()}
            assert result["checks"]["pex_new_peer_payload"]["sha256"] == hashlib.sha256(content).hexdigest()
        completed = True
    except BaseException as error:
        result.update(status="FAIL", error=type(error).__name__ + ": " + str(error))
        raise
    finally:
        for owner in owners:
            for task, attempt in list(active.items()):
                try:
                    receipt = owner.stop_converged(task, attempt)
                    if receipt.get("error") or (task not in {"abc", "def"} and not receipt.get("resume_saved")):
                        raise RuntimeError("Checkpoint/stop was not confirmed")
                    del active[task]
                except Exception as error:
                    result["cleanup"].append({"error": type(error).__name__})
                    result["status"] = "FAIL"
            try:
                owner.close()
                diagnostic = owner.diagnostics()
                result["cleanup"].append(diagnostic)
                if diagnostic["exit_code"] != 0 or diagnostic["exit_reason"] != "normal_close":
                    result["status"] = "FAIL"
            except Exception as error:
                result["cleanup"].append({"owner_error": type(error).__name__})
                result["status"] = "FAIL"
        for fixture in reversed(fixtures):
            try:
                fixture.close()
            except Exception as error:
                result["cleanup"].append({"fixture_error": type(error).__name__})
                result["status"] = "FAIL"
        result["dht_receipts"] = [f.requests for f in fixtures if isinstance(f, DhtNode)]
        result["dht_nodes"] = [{"role": "bootstrap" if i == 0 else "routing", "port": f.port}
            for i, f in enumerate(f for f in fixtures if isinstance(f, DhtNode))]
        if "private_hash" in locals() and any(r["info_hash"] == private_hash for group in result["dht_receipts"] for r in group):
            result["status"] = "FAIL"
        result["seed_receipts"] = seed_events
        for session in sessions:
            session.pause()
        sessions.clear()
        seed_a = seed_b = seed_private = session = None
        gc.collect()
        if completed and result["status"] != "FAIL":
            result["status"] = "PASS"
        (work / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    if result["status"] != "PASS":
        raise RuntimeError("Discovery fixture cleanup failed")
    print(json.dumps({"status": result["status"], "case": args.case, "checks": list(result["checks"])}))


if __name__ == "__main__":
    main()
