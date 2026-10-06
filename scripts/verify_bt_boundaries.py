"""Bounded native security controls on generated local fixtures only."""
from __future__ import annotations
import argparse
import gc
import hashlib
import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from bt_network_fixture import Socks, Tracker
from mediadock.core.bt_network import new_profile, session_settings
from mediadock.services.bt_process import BtProcess


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--id", required=True)
    p.add_argument("--host")
    args = p.parse_args()
    if not args.id.isalnum():
        raise ValueError("New alphanumeric ID required")
    import libtorrent as lt
    work = ROOT / ".cache/bt2b" / args.id
    work.mkdir(parents=True, exist_ok=False)
    result = {"status": "RUNNING", "checks": {}, "cleanup": []}
    owners, fixtures, active = [], [], {}
    seeder = handle = control = control_handle = None
    try:
        seed = work / "seed"
        seed.mkdir()
        (seed / "fixture.bin").write_bytes(b"B" * 65536)
        fs = lt.file_storage()
        fs.add_file("fixture.bin", 65536)
        creator = lt.create_torrent(fs, 16384, lt.create_torrent.v1_only)
        lt.set_piece_hashes(creator, str(seed))
        raw = creator.generate()
        info = lt.torrent_info(lt.bencode(raw))
        seeder = lt.session({"listen_interfaces": "127.0.0.2:0", "outgoing_interfaces": "127.0.0.2",
            "enable_dht": False, "dht_bootstrap_nodes": "", "enable_lsd": False,
            "enable_upnp": False, "enable_natpmp": False, "enable_incoming_utp": False,
            "enable_outgoing_utp": False}, flags=0)
        seeder.add_extension("ut_metadata")
        par = lt.add_torrent_params()
        par.ti, par.save_path = info, str(seed)
        par.flags &= ~(lt.torrent_flags.paused | lt.torrent_flags.auto_managed)
        handle = seeder.add_torrent(par)
        deadline = time.monotonic() + 15
        while not (handle.status().is_seeding and seeder.is_listening()):
            if time.monotonic() >= deadline:
                raise TimeoutError("Seed readiness")
            time.sleep(.05)
        peer = ("127.0.0.2", seeder.listen_port())
        forbidden = [("169.254.169.254", 6881), ("224.0.0.1", 6881), ("0.0.0.0", 6881)]
        tracker = Tracker(forbidden)
        fixtures.append(tracker)
        proxy = Socks({peer: peer, ("tracker.fixture.invalid", tracker.port): ("127.0.0.3", tracker.port)})
        fixtures.append(proxy)
        command = [str(Path(args.host).resolve())] if args.host else [sys.executable, "-B", "-m", "mediadock.bt_host"]

        def owner_for(label):
            owner = BtProcess(command, work / label, source_root=None if args.host else ROOT / "src")
            owners.append(owner)
            owner.request("hello")
            return owner

        def preview(label, profile, magnet):
            owner = owner_for(label)
            owner.request("preview", "abc", 1, {"network": profile["mode"], "profile": profile, "magnet": magnet})
            active[owner] = ("abc", 1)
            return owner

        def wait(owner, predicate, seconds=20):
            deadline = time.monotonic() + seconds
            while True:
                s = owner.request("status", *active[owner])
                assert s["payload"] == 0
                if predicate(s):
                    return s
                if time.monotonic() > deadline:
                    raise TimeoutError("Boundary state convergence: " + json.dumps(s, ensure_ascii=True))
                time.sleep(.1)

        def close(owner):
            if owner in active:
                owner.stop_converged(*active.pop(owner))
            owner.close()

        socks = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=proxy.port)
        direct = new_profile("direct", consent=True)
        base = lt.make_magnet_uri(info)
        source = base + f"&tr=http://tracker.fixture.invalid:{tracker.port}/announce"
        owner = preview("forbidden", socks, source)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            s = owner.request("status", *active[owner])
            assert not s["metadata"] and not s["peers"] and not s["payload"] and not s["error"]
            time.sleep(.1)
        close(owner)
        assert tracker.requests
        assert not any((r["host"], r["port"]) in forbidden for r in proxy.records)
        filtered = list(proxy.records)
        # Same native library and SOCKS policy, deliberately omit the product
        # IP filter. The proxy records but NEVER forwards these target addresses.
        control = lt.session(session_settings(socks), flags=0)
        control.add_extension("ut_metadata")
        params = lt.parse_magnet_uri(source)
        params.save_path = str(work / "unfiltered-control")
        params.flags &= ~(lt.torrent_flags.paused | lt.torrent_flags.auto_managed)
        control_handle = control.add_torrent(params)
        deadline = time.monotonic() + 15
        while not any((r["host"], r["port"]) == forbidden[0] for r in proxy.records):
            if time.monotonic() >= deadline:
                raise TimeoutError("Unfiltered negative control did not attempt forbidden peer")
            time.sleep(.1)
        control.pause()
        control_handle = control = None
        gc.collect()
        unfiltered = [dict(r) for r in proxy.records if (r["host"], r["port"]) in forbidden]
        assert unfiltered and not any(r["forwarded"] for r in unfiltered)
        # The separate positive case proves normal metadata remains usable.
        tracker.peers = [peer]
        start_records = len(proxy.records)
        owner = preview("malicious", socks, base + f"&tr=http://tracker.fixture.invalid:{tracker.port}/announce")
        s = wait(owner, lambda s: bool(s["metadata"]))
        close(owner)
        assert tracker.requests and all(r["source"] == "127.0.0.5" for r in tracker.requests)
        assert any(r["forwarded"] and (r["host"], r["port"]) == peer for r in proxy.records)
        assert not any((r["host"], r["port"]) in forbidden for r in proxy.records[start_records:])
        result["checks"]["malicious_tracker_peer_filter"] = {"status": "PASS", "valid_peer_metadata": True,
            "forbidden_attempts": 0, "filtered_seconds": 12, "filtered_proxy": filtered,
            "unfiltered_attempts_safely_refused": unfiltered}

        for mode, profile in (("loopback", new_profile("loopback")), ("direct", direct), ("socks5", socks)):
            owner = owner_for("nodes" + mode)
            for private in (0, 1):
                tree = lt.bdecode(lt.bencode(raw))
                tree[b"nodes"] = [[b"nodes.fixture.invalid", 6881]]
                if private:
                    tree[b"info"][b"private"] = 1
                source = work / (mode + str(private) + ".torrent")
                source.write_bytes(lt.bencode(tree))
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                try:
                    owner.request("preview", "bad" + str(private), 1,
                        {"network": mode, "profile": profile, "path": str(source)})
                except RuntimeError as error:
                    assert "nodes.fixture.invalid" not in str(error) and "DHT" in str(error)
                else:
                    raise AssertionError("Torrent nodes accepted")
                assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
                assert owner.request("hello")["version"] == "2.1.1.0"
            close(owner)
        result["checks"]["torrent_nodes_rejected_before_native_discovery"] = {"status": "PASS", "cases": 6}

        occupied = socket.socket()
        fixtures.append(occupied)
        occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        occupied.bind(("0.0.0.0", 0))
        occupied.listen()
        profile = new_profile("direct", consent=True, listen_port=occupied.getsockname()[1])
        owner = preview("occupied", profile, base)
        s = wait(owner, lambda s: bool(s["network_status"]["listen_error"]))
        assert s["error"] and not s["network_status"]["bound_port"]
        close(owner)
        result["checks"]["occupied_port_no_fallback"] = {"status": "PASS", "network_status": s["network_status"]}

        openssl = Path(r"C:\Program Files\Git\usr\bin\openssl.exe")
        config = Path(r"C:\Program Files\Git\usr\ssl\openssl.cnf")
        assert openssl.is_file() and config.is_file()
        subprocess.run([str(openssl), "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-config", str(config), "-subj", "/CN=tracker.fixture.invalid",
            "-addext", "subjectAltName=DNS:tracker.fixture.invalid,IP:127.0.0.3",
            "-keyout", str(work / "key.pem"), "-out", str(work / "cert.pem")],
            check=True, timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(work / "cert.pem", work / "key.pem")
        secure = Tracker([peer], tls=tls)
        fixtures.append(secure)
        trusted = ssl.create_default_context(cafile=str(work / "cert.pem"))
        with socket.create_connection(("127.0.0.3", secure.port), timeout=3) as raw_socket:
            with trusted.wrap_socket(raw_socket, server_hostname="127.0.0.3") as stream:
                stream.sendall(b"GET /announce HTTP/1.0\r\nHost: tracker.fixture.invalid\r\n\r\n")
                response = bytearray()
                while chunk := stream.recv(65536):
                    response.extend(chunk)
                assert b"200 OK" in response
        assert secure.tls_receipts[-1]["verified_handshake"] and len(secure.requests) == 1
        result["checks"]["isolated_tls_trust_positive_control"] = {"status": "PASS", "client": "Python SSLContext only; no OS trust changes"}
        proxy.targets[("tracker.fixture.invalid", secure.port)] = ("127.0.0.3", secure.port)
        for mode, profile, host in (("direct", direct, "127.0.0.3"), ("socks5", socks, "tracker.fixture.invalid")):
            before = len(secure.tls_receipts)
            owner = preview("https" + mode, profile, base + f"&tr=https://{host}:{secure.port}/announce")
            s = wait(owner, lambda s: bool(s["tracker_error"]), 30)
            close(owner)
            receipts = secure.tls_receipts[before:]
            assert receipts and not any(r["verified_handshake"] for r in receipts)
            assert all(r["reason"] in {"TLSV1_ALERT_UNKNOWN_CA", "SSLV3_ALERT_BAD_CERTIFICATE", "SSLV3_ALERT_CERTIFICATE_UNKNOWN"} for r in receipts), receipts
            assert len(secure.requests) == 1 and not s["metadata"]
            if mode == "socks5":
                records = [r for r in proxy.records if r["port"] == secure.port]
                assert records and all(r["atyp"] == 3 and r["forwarded"] and r["client_bytes"] > 0 and r["remote_bytes"] > 0 for r in records)
                assert all(r["source"] == "127.0.0.5" for r in receipts)
            result["checks"]["https_untrusted_" + mode] = {"status": "PASS", "tracker_error": s["tracker_error"], "tls": receipts}
        assert not proxy.udp_datagrams
        result["status"] = "PASS"
    except BaseException as error:
        result.update(status="FAIL", failure=type(error).__name__ + ": " + str(error))
        raise
    finally:
        for owner in owners:
            try:
                if owner in active:
                    owner.stop_converged(*active.pop(owner))
                owner.close()
                diag = owner.diagnostics()
                result["cleanup"].append(diag)
                if diag["exit_code"] != 0 or diag["exit_reason"] != "normal_close":
                    result["status"] = "FAIL"
            except Exception as error:
                result["status"] = "FAIL"
                result["cleanup"].append({"error": type(error).__name__})
        for fixture in reversed(fixtures):
            try:
                fixture.close()
                if isinstance(fixture, Socks) and fixture.udp_datagrams:
                    raise AssertionError("Unexpected UDP")
            except Exception as error:
                result["status"] = "FAIL"
                result["cleanup"].append({"fixture_error": type(error).__name__})
        if seeder is not None:
            seeder.pause()
        if control is not None:
            control.pause()
        handle = seeder = control_handle = control = None
        gc.collect()
        (work / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=True), encoding="utf-8")
    assert result["status"] == "PASS", result
    print(json.dumps({"status": "PASS", "checks": list(result["checks"]), "evidence": str(work)}))


if __name__ == "__main__":
    main()
