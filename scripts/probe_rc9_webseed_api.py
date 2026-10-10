"""Pinned, offline native Web seed isolation probe: never creates a session."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import libtorrent as lt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mediadock.bt_host import Host
from mediadock.core.bt_metainfo import runtime_metainfo, validate_web_seeds
from mediadock.core.bt_network import default_profile, new_profile


def identity(info):
    value = info.info_hashes()
    return {**({"v1": bytes(value.v1.to_bytes()).hex()} if value.has_v1() else {}),
            **({"v2": bytes(value.v2.to_bytes()).hex()} if value.has_v2() else {})}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--debian", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    native = Path(lt.__file__).resolve(strict=True)
    assert native == (ROOT / ".cache/bt2a/venv/Lib/site-packages/libtorrent/__init__.cp312-win_amd64.pyd").resolve(strict=True)
    assert hashlib.sha256(native.read_bytes()).hexdigest() == "8eed45e1e99cac609f84d04539754daef97ea6963e4f8f38aa41b437f379a293"
    assert lt.__version__ == "2.1.1.0"
    output = Path(args.output).resolve()
    assert output.parent == (ROOT / ".cache/rc9").resolve() and not output.exists()
    host = Host.__new__(Host)
    host.lt = lt
    first, last, second = b"a" * 16384, b"b" * 16384, b"c" * 16384
    layer = hashlib.sha256(first).digest() + hashlib.sha256(last).digest()
    root = hashlib.sha256(layer).digest()
    records = []
    for kind in ("v1", "v2", "hybrid"):
        info = {b"name": b"RC9-Owned", b"piece length": 16384}
        if kind != "v2":
            info.update({b"files": [{b"length": 32768, b"path": [b"a.bin"]}, {b"length": 16384, b"path": [b"b.bin"]}],
                         b"pieces": hashlib.sha1(first).digest() + hashlib.sha1(last).digest() + hashlib.sha1(second).digest()})
        if kind != "v1":
            info.update({b"meta version": 2, b"file tree": {b"a.bin": {b"": {b"length": 32768, b"pieces root": root}},
                         b"b.bin": {b"": {b"length": 16384, b"pieces root": hashlib.sha256(second).digest()}}}})
        for private in (False, True):
            source = {b"info": {**info, b"private": int(private)}, b"nodes": [[b"198.51.100.7", 6881]],
                      b"announce-list": [[b"http://127.0.0.1:1/owned?passkey=Exact%2F"], [b"https://tracker.example.invalid/a"]],
                      b"url-list": [b"https://seed.example.invalid/a", b"ftp://seed.example.invalid/b"],
                      b"httpseeds": [b"http://127.0.0.1:1/owned"]}
            if kind != "v1":
                source[b"piece layers"] = {root: layer}
            blob = lt.bencode(source)
            original = lt.torrent_info(blob)
            accepted = host.load_info(blob)
            decoded, safe, raw_info = runtime_metainfo(blob)
            assert validate_web_seeds(decoded) == {"url-list": 2, "httpseeds": 1}
            assert original.info_section() == accepted.info_section() == raw_info
            assert identity(original) == identity(accepted)
            assert [(t.url, t.tier) for t in original.trackers()] == [(t.url, t.tier) for t in accepted.trackers()]
            assert original.priv() == accepted.priv() and not accepted.nodes() and not accepted.web_seeds()
            assert lt.bdecode(safe).get(b"piece layers", {}) == source.get(b"piece layers", {})
            if kind != "v2":
                assert [original.hash_for_piece(i) for i in range(original.num_pieces())] == [accepted.hash_for_piece(i) for i in range(accepted.num_pieces())]
            for profile in (default_profile(), new_profile("direct", consent=True, dht=True, pex=True),
                            new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=1080)):
                params = lt.load_torrent_buffer(blob)
                params.save_path = str(ROOT)
                params.url_seeds = ["http://127.0.0.1:1/owned"]
                params.http_seeds = ["http://127.0.0.1:1/owned"]
                assert len(params.url_seeds) == len(params.http_seeds) == 1
                params = lt.read_resume_data(lt.write_resume_data_buf(params))
                assert list(params.url_seeds) == ["http://127.0.0.1:1/owned"]
                # 2.1.1 does not serialize the deprecated BEP 17 list.
                assert list(params.http_seeds) == []
                params.http_seeds = ["http://127.0.0.1:1/owned"]
                assert len(params.http_seeds) == 1
                params.ti = accepted
                host.restricted(params, profile, accepted)
                assert not params.url_seeds and not params.http_seeds and not params.dht_nodes
                assert not params.ti.web_seeds() and not params.ti.nodes()
                assert params.flags & lt.torrent_flags.override_web_seeds
                assert bool(params.flags & lt.torrent_flags.disable_dht) == (private or not profile["dht"])
                assert bool(params.flags & lt.torrent_flags.disable_pex) == (private or not profile["pex"])
            records.append({"kind": kind, "private": private, "sha256": hashlib.sha256(blob).hexdigest(),
                            "identities": identity(accepted), "raw_info_equal": True, "runtime_and_resume_isolated": True})
    debian = Path(args.debian).resolve(strict=True)
    assert debian.parent == output.parent
    blob = debian.read_bytes()
    assert hashlib.sha256(blob).hexdigest() == "690700ed8de8d0987fcf8c136507471b1588b996696ca34f9cf972ee09b849e0"
    original, accepted = lt.torrent_info(blob), host.load_info(blob)
    assert identity(original) == identity(accepted) and original.info_section() == accepted.info_section()
    assert not accepted.web_seeds()
    result = {"status": "PASS", "lane": "OFFLINE_NATIVE_NO_SESSION", "network_requests": 0,
              "native_version": lt.__version__, "records": records,
              "resume_source_contract": {"url_seeds_roundtrip": 1, "http_seeds_roundtrip": 0,
                                         "http_seeds_memory_injection": 1, "bep17_serialization": "NOT_SUPPORTED_BY_PINNED_API"},
              "debian": {"sha256": hashlib.sha256(blob).hexdigest(), "files": accepted.num_files(),
                         "identities": identity(accepted), "web_seed_counts": validate_web_seeds(runtime_metainfo(blob)[0])}}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({"status": result["status"], "cases": len(records), "debian_files": accepted.num_files()}))


if __name__ == "__main__":
    main()
