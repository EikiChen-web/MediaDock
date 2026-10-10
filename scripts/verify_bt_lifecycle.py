"""Native production-host lifecycle gates using only generated loopback data."""
from copy import deepcopy
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.bt_trackers import edit as edit_trackers
from mediadock.services.bt_process import BtProcess
from verify_bt_dependency import Child
from verify_bt_prototype import wait


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--host")
    parser.add_argument("--nodes", action="store_true")
    parser.add_argument("--trackers", action="store_true", help="Owned mixed Tracker fixture and deletion/recovery ACK")
    parser.add_argument("--web-seeds", action="store_true", help="Owned forbidden Web seed endpoints and injected resume sources")
    parser.add_argument("--work-root", help="Fresh owned directory under D:/Codex/MediaDock/.cache/bt2a")
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("Alphanumeric ID required")
    import libtorrent as lt
    work = Path(args.work_root).resolve() if args.work_root else ROOT / ".cache/bt2a" / args.id
    if args.work_root and (work.parent != Path("D:/Codex/MediaDock/.cache/bt2a").resolve() or work.name != args.id):
        raise ValueError("Owned short fixture root required")
    work.mkdir()
    owners, children, checks = [], [], []
    failures = []
    forced = set()
    env = dict(os.environ)
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONPYCACHEPREFIX"):
        env.pop(key, None)
    command = [str(Path(args.host).resolve(strict=True))] if args.host else [sys.executable, "-B", "-m", "mediadock.bt_host"]
    fixture_command = [sys.executable, "-B", str(ROOT / "scripts/bt_dependency_host.py")]
    requests = []
    class ForbiddenSeed(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append("GET")
            self.send_error(503)
        def do_HEAD(self):
            requests.append("HEAD")
            self.send_error(503)
        def log_message(self, *_):
            pass
    seed_http, seed_thread, seed_url = None, None, b""

    def owner_at(root):
        owner = BtProcess(command, root, source_root=None if args.host else ROOT / "src",
                          component_directory=Path(args.host).parent if args.host else None)
        owners.append(owner)
        assert owner.request("hello")["version"] == "2.1.1.0"
        return owner

    def fixture(case, single):
        folder = work / (case + ("single" if single else "multi"))
        folder.mkdir()
        seed = folder / "seed"
        seed.mkdir()
        content = {"one.bin" if single else "tree/a.bin": bytes(range(251)) * 4096}
        if not single:
            content["tree/b.bin"] = bytes(range(256)) * 2048
        fs = lt.file_storage()
        for name, data in content.items():
            path = seed / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
            fs.add_file(name, len(data))
        creator = lt.create_torrent(fs, 16384, {"v1": lt.create_torrent.v1_only,
                    "v2": lt.create_torrent.v2_only, "hybrid": 0}[case])
        lt.set_piece_hashes(creator, str(seed))
        metainfo = creator.generate()
        fixture_torrent = folder / "seed.torrent"
        fixture_torrent.write_bytes(lt.bencode(metainfo))
        if args.nodes:
            metainfo[b'nodes'] = [[b'198.51.100.7', 6881], [b'node.example.invalid', 6882]]
        if args.trackers:
            metainfo[b'announce-list'] = [[b'http://127.0.0.1:1/owned?passkey=Exact%2F'],
                [b'wss://unsupported.example/a'], [b'udp://external.example:80/a'], [b'malformed']]
        if args.web_seeds:
            metainfo[b'url-list'] = [seed_url, b'ftp://seed.example.invalid/forbidden']
            metainfo[b'httpseeds'] = [seed_url]
        torrent = folder / "fixture.torrent"
        torrent.write_bytes(lt.bencode(metainfo))
        child = Child(fixture_command + ["--root", str(seed), "--torrent", str(fixture_torrent), "--seed"], folder, env)
        children.append(child)
        ready = child.until(lambda e: e["event"] == "ready")
        owner = owner_at(folder)
        owner.request("preview", "abc", 1, {"network": "loopback", "path": str(torrent)})
        status, _ = wait(owner, "abc", 1, lambda s: bool(s["metadata"]))
        assert status["payload"] == 0
        assert status['network_status']['dht_nodes'] == 0
        assert not list((owner.root / 'preview').rglob('*.bin'))
        owner.stop_converged("abc", 1)
        meta = status["metadata"]
        assert (owner.root / 'metadata' / (meta['metadata_key'] + '.torrent')).read_bytes() == torrent.read_bytes()
        meta["peers"] = [["127.0.0.1", ready["port"]]]
        task = make_bt_task(meta, str(folder), [0 if f["pad"] else 4 for f in meta["files"]], "loopback")
        bt = task["raw_options"]["bt"]
        return folder, seed, torrent, child, owner, task, bt, content

    try:
        if args.web_seeds:
            seed_http = ThreadingHTTPServer(("127.0.0.1", 0), ForbiddenSeed)
            seed_thread = Thread(target=seed_http.serve_forever, daemon=True)
            seed_thread.start()
            seed_url = ("http://127.0.0.1:" + str(seed_http.server_port) + "/forbidden").encode()
        for case, single in [("v1", True), ("v2", False), ("hybrid", False)]:
            folder, seed, torrent, seeder, owner, task, bt, content = fixture(case, single)
            owner.add_converged("add", task["id"], 1, {"network": "loopback", "bt": bt})
            complete, _ = wait(owner, task["id"], 1, lambda s: s["complete"])
            assert complete["full_seed"]
            info = lt.torrent_info(str(folder / 'seed.torrent'))
            # Every known alias must reject without taking the active handle.
            magnets = [lt.make_magnet_uri(info)]
            if info.info_hashes().has_v1():
                magnets.append("magnet:?xt=urn:btih:" + str(info.info_hashes().v1))
            if info.info_hashes().has_v2():
                magnets.append("magnet:?xt=urn:btmh:1220" + str(info.info_hashes().v2))
            for i, magnet in enumerate(magnets):
                try:
                    owner.request("preview", "def" + str(i), 1, {"network": "loopback", "magnet": magnet})
                except RuntimeError as error:
                    assert "内容已存在" in str(error), "Alias rejected before duplicate identity check"
                else:
                    raise AssertionError("Duplicate accepted")
                assert owner.request("status", task["id"], 1)["complete"]
            if args.trackers:
                original = deepcopy(bt['trackers']['original'])
                bt['trackers'] = edit_trackers(bt, 'delete', identity=original[0]['id'])
                ack = owner.request('trackers', task['id'], 1, {'config': bt['trackers']})
                assert ack['applied'] and ack['revision'] == 1
                state = owner.request('status', task['id'], 1)
                assert state['tracker_config']['original'] == original
                assert state['tracker_revision'] == 1
                assert not any(row['state'] in ('通告中', '已收到响应') for row in state['trackers'])
                checks.append({'tracker_delete_ack': case, 'revision': 1, 'original_count': len(original)})
            receipt = owner.stop_converged(task["id"], 1)
            assert receipt["resume_saved"]
            sums = {name: digest(Path(bt["root"]) / name) for name in content}
            assert sums == {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
            checks.append({"full": case, "single": single, "sha256": sums, "duplicate_aliases": len(magnets)})
            if case != "hybrid":
                owner.close()
                seeder.close()
                continue

            # Corrupt only generated data; engine must recheck and obtain valid pieces.
            target = Path(bt["root"]) / "tree/a.bin"
            with target.open("r+b") as stream:
                stream.write(b"X" * 16384)
            profile = bt["profile"]
            resume = owner.root / "resume" / profile["id"] / profile["generation"] / (task["id"] + ".resume")
            params = lt.read_resume_data(resume.read_bytes())
            params.save_path = str(folder / "escape")
            params.part_file_dir = "../escape"
            params.renamed_files = {0: "../escape/stolen.bin"}
            params.peers = [("192.0.2.1", 1)]
            if args.web_seeds:
                params.url_seeds = [seed_url.decode()]
                params.http_seeds = [seed_url.decode()]
            resume.write_bytes(lt.write_resume_data_buf(params))
            reloaded = lt.read_resume_data(resume.read_bytes())
            assert reloaded.dht_nodes == []
            if args.web_seeds:
                assert list(reloaded.url_seeds) == [seed_url.decode()]
                assert list(reloaded.http_seeds) == []
                checks.append({"resume_sources_injected": {"url_seeds": 1, "http_seeds": 0},
                               "bep17_serialization": "NOT_SUPPORTED_BY_PINNED_API"})
            owner.add_converged("add", task["id"], 2, {"network": "loopback", "bt": bt})
            repaired, samples = wait(owner, task["id"], 2, lambda s: s["complete"])
            if args.trackers:
                assert repaired['tracker_config']['effective'] == bt['trackers']['effective']
                assert repaired['tracker_revision'] == 1
            assert repaired["payload"] >= 16384
            assert digest(target) == sums["tree/a.bin"]
            assert not (folder / "escape").exists()
            assert repaired['network_status']['dht_nodes'] == 0
            assert (owner.root / 'metadata' / (bt['metadata_key'] + '.torrent')).read_bytes() == torrent.read_bytes()
            assert owner.stop_converged(task["id"], 2)["resume_saved"]
            checks.append({"corrupt_content_rechecked": True, "repair_payload": repaired["payload"],
                           "resume_path_override_rejected": True, "resume_serialized_nodes": [],
                           "session_dht_nodes": repaired['network_status']['dht_nodes'],
                           "original_nodes_metainfo_retained": bool(args.nodes)})

            resume.write_bytes(b"corrupt-resume")
            before = target.read_bytes()
            owner.add_converged("add", task["id"], 3, {"network": "loopback", "bt": bt})
            repaired, _ = wait(owner, task["id"], 3, lambda s: s["complete"])
            assert repaired["resume_state"] == "corrupt_rechecking"
            assert target.read_bytes() == before
            assert owner.stop_converged(task["id"], 3)["resume_saved"]
            checks.append({"corrupt_resume_preserved_content": True})

            # Force death while sharing; new owner must reacquire the data-root lock.
            sharing = deepcopy(bt)
            sharing["share"] = True
            owner.add_converged("add", task["id"], 4, {"network": "loopback", "bt": sharing})
            wait(owner, task["id"], 4, lambda s: s["complete"] and s["phase"] == "sharing")
            owner.process.kill()
            owner.process.wait(timeout=10)
            forced.add(id(owner))
            owner.close()
            owner = owner_at(folder)
            owner.add_converged("add", task["id"], 5, {"network": "loopback", "bt": bt})
            restarted, _ = wait(owner, task["id"], 5, lambda s: s["complete"])
            if args.trackers:
                assert restarted['tracker_config']['effective'] == bt['trackers']['effective']
                checks.append({'tracker_delete_survives_host_restart': True, 'revision': restarted['tracker_revision']})
            assert owner.stop_converged(task["id"], 5)["resume_saved"]
            checks.append({"forced_host_recovery": True, "sha256": digest(target)})

            # The original seeder is now gone. Only the production task can upload.
            seeder.close()
            destination = folder / "second-leecher"
            destination.mkdir()
            leecher = Child(fixture_command + ["--root", str(destination), "--torrent", str(folder / 'seed.torrent')], folder, env)
            children.append(leecher)
            ready = leecher.until(lambda e: e["event"] == "ready")
            meta_event = leecher.until(lambda e: e["event"] == "metadata")
            leecher.send(op="download", priorities=[0 if f["pad"] else 4 for f in meta_event["files"]])
            sharing["peers"] = [["127.0.0.1", ready["port"]]]
            owner.add_converged("add", task["id"], 6, {"network": "loopback", "bt": sharing})
            leecher.until(lambda e: e["event"] == "status" and e["seeding"], timeout=35)
            upload, _ = wait(owner, task["id"], 6, lambda s: s["uploaded"] > 0)
            assert {name: digest(destination / name) for name in content} == sums
            assert owner.stop_converged(task["id"], 6)["resume_saved"]
            assert not owner.request("inspect", task["id"], 6)["present"]
            time.sleep(.5)
            assert not owner.request("inspect", task["id"], 6)["present"]
            checks.append({"actual_sharing_bytes": upload["uploaded"], "second_leecher_sha256": sums,
                           "stopped_handle_removed": True})
            leecher.close()

            # No peer is an idle preview, not a corrupt task or a crashed host.
            owner.request("preview", "bad", 7, {"network": "loopback", "magnet": "magnet:?xt=urn:btih:" + "1" * 40})
            time.sleep(.5)
            empty = owner.request("status", "bad", 7)
            assert not empty["metadata"] and empty["payload"] == 0 and not empty["error"]
            owner.stop_converged("bad", 7)
            checks.append({"no_peers_cancellable": True})
            owner.close()
        if args.web_seeds:
            assert not requests, "Web seed was requested"
            checks.append({"web_seed_requests": 0, "native_preview_download_resume": "PASS"})
    except Exception as error:
        failures.append(type(error).__name__ + ": " + str(error))
        raise
    finally:
        for owner in owners:
            try:
                owner.close()
                if id(owner) not in forced and (owner.diagnostics()["exit_code"] != 0 or owner.exit_reason != "normal_close"):
                    failures.append("abnormal production host exit")
            except Exception as error:
                failures.append("owner cleanup: " + type(error).__name__)
        for child in children:
            try:
                child.close()
            except Exception as error:
                failures.append("fixture cleanup: " + type(error).__name__)
        if seed_http:
            if seed_thread and seed_thread.is_alive():
                try:
                    seed_http.shutdown()
                except Exception as error:
                    failures.append("Web seed observer shutdown: " + type(error).__name__)
            try:
                seed_http.server_close()
            except Exception as error:
                failures.append("Web seed observer close: " + type(error).__name__)
            if seed_thread and seed_thread.ident:
                try:
                    seed_thread.join(timeout=5)
                except Exception as error:
                    failures.append("Web seed observer join: " + type(error).__name__)
            if (seed_thread and seed_thread.is_alive()) or requests:
                failures.append("Web seed fixture cleanup or isolation failed")
        evidence = {"checks": checks, "failures": failures, "hosts": [o.diagnostics() for o in owners],
                    "fixture_exits": [c.process.returncode for c in children], "public_network": "NOT_VALIDATED"}
        (work / "evidence.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    if failures:
        raise RuntimeError("Lifecycle gates failed")
    (work / "result.json").write_text(json.dumps({"status": "PASS", **evidence}, indent=2), encoding="utf-8")
    print(json.dumps({"status": "PASS", "checks": checks}), flush=True)


if __name__ == "__main__":
    main()
