"""Native local BT network controls. No public trackers, DHT or user data."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from bt_network_fixture import Socks, Tracker, UdpTracker
from mediadock.core.bt_network import new_profile
from mediadock.core.bt_transfer import make_bt_task
from mediadock.services.bt_process import BtProcess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--host")
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("Alphanumeric new evidence ID required")
    import libtorrent as lt
    work = ROOT / ".cache/bt2b" / args.id
    work.mkdir(parents=True, exist_ok=False)
    result = {"status": "RUNNING", "checks": {}, "cleanup": [], "public_network": "NOT_EXECUTED"}
    owners, fixtures = [], []
    seeder = None
    active = {}
    seed_connections = []
    seed_peer_events = []
    checks_complete = False
    poisoned = {k: os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")}
    try:
        seed = work / "seed"
        seed.mkdir()
        content = bytes(range(251)) * 8192
        (seed / "fixture.bin").write_bytes(content)
        fs = lt.file_storage()
        fs.add_file("fixture.bin", len(content))
        creator = lt.create_torrent(fs, 16384, lt.create_torrent.v1_only)
        lt.set_piece_hashes(creator, str(seed))
        info = lt.torrent_info(lt.bencode(creator.generate()))
        seeder = lt.session({"listen_interfaces": "127.0.0.2:0", "outgoing_interfaces": "127.0.0.2",
            "enable_dht": False, "dht_bootstrap_nodes": "", "enable_lsd": False,
            "enable_upnp": False, "enable_natpmp": False, "enable_incoming_utp": False,
            "enable_outgoing_utp": False, "allow_multiple_connections_per_ip": True,
            "close_redundant_connections": False,
            "alert_mask": int(lt.alert.category_t.connect_notification | lt.alert.category_t.peer_notification
                              | lt.alert.category_t.error_notification)}, flags=0)
        seeder.add_extension("ut_metadata")
        params = lt.add_torrent_params()
        params.ti, params.save_path = info, str(seed)
        params.flags &= ~(lt.torrent_flags.paused | lt.torrent_flags.auto_managed)
        handle = seeder.add_torrent(params)
        deadline = time.monotonic() + 15
        while not (handle.status().is_seeding and seeder.is_listening()):
            if time.monotonic() > deadline:
                raise TimeoutError("Seeder fixture did not become ready")
            time.sleep(.05)
        peer = ("127.0.0.2", seeder.listen_port())
        # Directed observer control: outgoing connects raise peer_connect_alert
        # too. Only incoming_connection_alert denotes an accept by the receiver.
        with socket.socket() as trap:
            trap.bind(("127.0.0.1", 0))
            trap.listen()
            trap.settimeout(5)
            handle.connect_peer(trap.getsockname())
            accepted, _ = trap.accept()
            try:
                deadline = time.monotonic() + 3
                control = []
                incoming = []
                while time.monotonic() < deadline and not control:
                    for alert in seeder.pop_alerts():
                        if isinstance(alert, lt.peer_connect_alert):
                            control.append(alert.message())
                        elif isinstance(alert, lt.incoming_connection_alert):
                            incoming.append(alert.ip)
                    time.sleep(.05)
                assert control and not incoming
                result["observer_control"] = {"peer_connect_alerts": control, "incoming_accepts": incoming}
            finally:
                accepted.close()
        tracker = Tracker([peer])
        fixtures.append(tracker)
        udp = UdpTracker([peer])
        fixtures.append(udp)
        targets = {peer: peer, ("tracker.fixture.invalid", tracker.port): ("127.0.0.3", tracker.port)}
        proxy = Socks(targets)
        fixtures.append(proxy)
        native = [str(Path(args.host).resolve())] if args.host else [sys.executable, "-B", "-m", "mediadock.bt_host"]
        for key in poisoned:
            os.environ[key] = "http://127.0.0.1:1" if key != "NO_PROXY" else "*"

        def start(label, profile, magnet):
            owner = BtProcess(native, work / label, source_root=None if args.host else ROOT / "src")
            owners.append(owner)
            owner.request("hello")
            owner.request("preview", "abc", 1, {"network": profile["mode"], "profile": profile, "magnet": magnet})
            active[owner] = ("abc", 1)
            return owner

        def stop(owner):
            task, attempt = active.pop(owner)
            receipt = owner.stop_converged(task, attempt)
            owner.close()
            return receipt

        def observe(owner, duration, success):
            deadline = time.monotonic() + duration
            samples = []
            while time.monotonic() < deadline:
                sample = snapshot(owner)
                samples.append(sample)
                if sample["error"]:
                    raise RuntimeError(sample["error"])
                assert sample["payload"] == 0, "Preview payload must stay zero"
                if success and sample["metadata"]:
                    return sample
                time.sleep(.1)
            if success:
                raise TimeoutError("Metadata deadline: " + json.dumps(samples[-1:], ensure_ascii=True))
            assert not any(s["metadata"] or s["peers"] for s in samples), "Unexpected direct fallback"
            return samples[-1]

        def snapshot(owner):
            sample = owner.request("status", *active[owner])
            for alert in seeder.pop_alerts():
                if isinstance(alert, lt.peer_connect_alert):
                    seed_peer_events.append({"endpoint": list(alert.ip), "message": alert.message(), "observed_at": time.monotonic()})
                elif isinstance(alert, lt.incoming_connection_alert):
                    seed_connections.append({"source": alert.ip[0], "port": alert.ip[1], "observed_at": time.monotonic()})
            return sample

        base = lt.make_magnet_uri(info)
        socks = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=proxy.port)
        magnet = base + "&tr=http://tracker.fixture.invalid:" + str(tracker.port) + "/announce"
        magnet += "&tr=udp://127.0.0.4:" + str(udp.port) + "/announce"
        owner = start("socks", socks, magnet)
        metadata = observe(owner, 30, True)
        assert tracker.requests and all(r["source"] == "127.0.0.5" for r in tracker.requests)
        assert any(r["atyp"] == 3 and r["host"] == "tracker.fixture.invalid" for r in proxy.records)
        assert any(r["command"] == 1 and (r["host"], r["port"]) == peer for r in proxy.records)
        assert all(p.ip[0] == "127.0.0.5" for p in handle.get_peer_info())
        assert seed_connections and all(r["source"] == "127.0.0.5" for r in seed_connections)
        owner.stop_converged(*active.pop(owner))
        metadata_proxy_bytes = sum(r["remote_bytes"] for r in proxy.records)
        task = make_bt_task(metadata["metadata"], str(work), [4], "socks5")
        owner.request("add", task["id"], 1, {"network": "socks5", "profile": socks, "bt": task["raw_options"]["bt"]})
        active[owner] = (task["id"], 1)
        deadline = time.monotonic() + 40
        while True:
            status = snapshot(owner)
            assert not status["error"], status["error"]
            if status["complete"]:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("SOCKS payload deadline")
            time.sleep(.1)
        receipt = stop(owner)
        actual = hashlib.sha256((Path(task["raw_options"]["bt"]["root"]) / "fixture.bin").read_bytes()).hexdigest()
        assert actual == hashlib.sha256(content).hexdigest() and receipt["resume_saved"]
        assert all(r["source"] == "127.0.0.5" for r in seed_connections)
        assert sum(r["remote_bytes"] for r in proxy.records) - metadata_proxy_bytes >= len(content)
        assert not proxy.udp_datagrams, "UDP datagram sent with all UDP capabilities disabled"
        assert any(r.get("associate_accepted") for r in proxy.records)
        assert not udp.requests
        result["checks"]["socks_metadata_payload_remote_dns"] = {"status": "PASS", "sha256": actual,
            "bytes": len(content), "metadata_payload": metadata["payload"], "proxy": list(proxy.records),
            "udp_datagrams": len(proxy.udp_datagrams),
            "tracker": list(tracker.requests), "stop": receipt, "network_status": status["network_status"]}

        before_proxy = len(proxy.records)
        before_tracker = len(tracker.requests)
        direct = new_profile("direct", consent=True, udp_tracker=True)
        owner = start("directhttp", direct, base + "&tr=http://127.0.0.3:" + str(tracker.port) + "/announce")
        observed = observe(owner, 30, True)
        stop(owner)
        assert len(proxy.records) == before_proxy
        assert any(r["source"] != "127.0.0.5" for r in tracker.requests[before_tracker:])
        result["checks"]["direct_http_ignores_environment_proxy"] = {"status": "PASS", "discovery": observed["discovery"]}
        owner = start("directudp", direct, base + "&tr=udp://127.0.0.4:" + str(udp.port) + "/announce")
        observed = observe(owner, 30, True)
        stop(owner)
        assert any(r["action"] == 1 for r in udp.requests)
        result["checks"]["direct_udp"] = {"status": "PASS", "requests": list(udp.requests)}

        for failure in ("refuse", "timeout", "unreachable"):
            broken = Socks(targets, failure) if failure != "unreachable" else socket.socket()
            fixtures.append(broken)
            if failure == "unreachable":
                broken.bind(("127.0.0.1", 0))  # Reserve a port without listening.
                port = broken.getsockname()[1]
            else:
                port = broken.port
            profile = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=port)
            before_udp = len(udp.requests)
            before_origin = len(tracker.requests)
            seeder.pop_alerts()
            before_peers = len(seed_connections)
            # A fresh owner/data root cannot reuse metadata. The known hash means
            # a bypassed peer handshake would also be recorded by the seeder.
            source = base + "&x.pe=127.0.0.2:" + str(peer[1])
            source += "&tr=http://127.0.0.3:" + str(tracker.port) + "/announce"
            source += "&tr=udp://127.0.0.4:" + str(udp.port) + "/announce"
            owner = start(failure, profile, source)
            observed = observe(owner, 15, False)
            stop(owner)
            assert len(tracker.requests) == before_origin and len(udp.requests) == before_udp
            assert len(seed_connections) == before_peers, "Unexpected peer connection bypassed failed proxy"
            records = broken.records if failure != "unreachable" else []
            if failure != "unreachable":
                assert not broken.udp_datagrams
            if failure != "unreachable":
                assert records
            result["checks"]["socks_" + failure] = {"status": "PASS", "bounded_seconds": 15,
                "target_requests": 0, "peer_connections": 0, "udp_requests": 0,
                "proxy": list(records), "discovery": observed["discovery"]}

        broken = Socks(targets, rate=32768)
        fixtures.append(broken)
        profile = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=broken.port)
        owner = start("drop", profile, base + "&x.pe=127.0.0.2:" + str(peer[1]))
        metadata = observe(owner, 30, True)
        owner.stop_converged(*active.pop(owner))
        task = make_bt_task(metadata["metadata"], str(work), [4], "socks5")
        owner.request("add", task["id"], 1, {"network": "socks5", "profile": profile, "bt": task["raw_options"]["bt"]})
        active[owner] = (task["id"], 1)
        deadline = time.monotonic() + 30
        while True:
            status = snapshot(owner)
            if status["payload"] >= 32768:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("Drop control did not start payload")
            time.sleep(.1)
        assert not status["complete"]
        before_peers, before_origin, before_udp = len(seed_connections), len(tracker.requests), len(udp.requests)
        broken.mode = "refuse"
        broken.disconnect()
        # Let already received kernel/native buffers settle; the handle stays active.
        settle = time.monotonic() + 2
        while time.monotonic() < settle:
            status = snapshot(owner)
            time.sleep(.1)
        baseline = status["payload"]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status = snapshot(owner)
            assert status["payload"] == baseline and not status["complete"] and not status["error"]
            time.sleep(.1)
        assert len(seed_connections) == before_peers and len(tracker.requests) == before_origin and len(udp.requests) == before_udp
        receipt = stop(owner)
        assert receipt["resume_saved"]
        assert not broken.udp_datagrams
        result["checks"]["socks_active_payload_drop"] = {"status": "PASS", "settle_seconds": 2,
            "observed_seconds": 15, "payload_before_drop": baseline, "payload_after_drop": status["payload"],
            "new_target_connections": 0, "stop": receipt, "proxy": list(broken.records)}
        checks_complete = True
    except BaseException as error:
        result.update(status="FAIL", failure=type(error).__name__ + ": " + str(error))
        raise
    finally:
        for owner in owners:
            try:
                if owner in active:
                    owner.stop_converged(*active.pop(owner))
                owner.close()
                diagnostic = owner.diagnostics()
                result["cleanup"].append(diagnostic)
                if diagnostic["exit_code"] != 0 or diagnostic["exit_reason"] != "normal_close":
                    result["status"] = "FAIL"
            except Exception as error:
                result["cleanup"].append({"error": type(error).__name__})
                result["status"] = "FAIL"
        for fixture in reversed(fixtures):
            try:
                fixture.close()
            except Exception as error:
                result["cleanup"].append({"fixture_error": type(error).__name__})
                result["status"] = "FAIL"
        result["raw_fixture_receipts"] = {
            "socks": [{"records": f.records, "udp_datagrams": f.udp_datagrams} for f in fixtures if isinstance(f, Socks)],
            "http": [f.requests for f in fixtures if isinstance(f, Tracker)],
            "udp": [f.requests for f in fixtures if isinstance(f, UdpTracker)],
            "seed_connections": seed_connections, "seed_peer_events": seed_peer_events}
        if any(f.udp_datagrams for f in fixtures if isinstance(f, Socks)):
            result["status"] = "FAIL"
            result["udp_failure"] = "SOCKS UDP sink received a datagram, including final drain"
        if seeder:
            seeder.pause()
            del seeder
        for key, value in poisoned.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if checks_complete and result["status"] != "FAIL":
            result["status"] = "PASS"
        (work / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=True), encoding="utf-8")
    if result["status"] != "PASS":
        raise RuntimeError("Network qualification cleanup failed")
    print(json.dumps({"status": "PASS", "checks": list(result["checks"]), "evidence": str(work / "result.json")}))


if __name__ == "__main__":
    main()
