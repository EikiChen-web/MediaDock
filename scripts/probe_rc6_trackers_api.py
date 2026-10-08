"""Fixed 2.1.1 API proof; original-file reads and paused Loopback views only."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from mediadock.bt_host import Host
from mediadock.core.bt_metainfo import runtime_metainfo, original_trackers
from mediadock.core.bt_trackers import initial, native_rows, preview_diagnostics, edit
from mediadock.core.bt_network import default_profile, new_profile, session_settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True)
    args = parser.parse_args()
    import libtorrent as lt
    native = ROOT / '.cache/bt2a/venv/Lib/site-packages/libtorrent/__init__.cp312-win_amd64.pyd'
    assert Path(lt.__file__).resolve() == native.resolve()
    assert hashlib.sha256(native.read_bytes()).hexdigest() == '8eed45e1e99cac609f84d04539754daef97ea6963e4f8f38aa41b437f379a293'
    assert lt.__version__ == '2.1.1.0'
    source = json.loads(Path(args.input).read_text(encoding='utf-8'))
    original = Path(source['torrent'])
    blob = original.read_bytes()
    assert hashlib.sha256(blob).hexdigest() == source['sha256']
    host = Host.__new__(Host); host.lt = lt
    info = host.load_info(blob)
    metadata = host.describe(info)
    config = initial(original_trackers(blob))
    direct = new_profile('direct', consent=True, dht=True, pex=True, udp_tracker=True)
    assert len(metadata['files']) == 47 and metadata['hashes'] == {'v1': '9afb63ff7b49ec4090da0bfb9f1b34af8250994a'}
    assert len(config['original']) == 163 and len(native_rows(config, direct)) == 149
    params = lt.add_torrent_params(); params.ti = info
    params.dht_nodes = [('198.51.100.7', 6881)]
    host.restricted(params, default_profile(), info)
    assert params.trackers == [] and params.dht_nodes == [] and params.ti.nodes() == []
    assert params.flags & lt.torrent_flags.paused and params.flags & lt.torrent_flags.override_trackers
    # Only this paused, no-source, DHT-disabled session receives the real info.
    # All additional network tests use owned fixtures, never real endpoints.
    session = lt.session(session_settings(default_profile()), flags=0)
    records = []
    work = ROOT / '.cache/rc6-paused-api1008a'
    work.mkdir()
    try:
        params.save_path = str(work)
        params.file_priorities = [0] * info.num_files()
        handle = session.add_torrent(params)
        assert handle.trackers() == [] and handle.status().paused
        assert handle.status().total_payload_download == 0 and handle.status().total_payload_upload == 0
        session.remove_torrent(handle)
        first, last, second = b'a'*16384, b'b'*16384, b'c'*16384
        layer = hashlib.sha256(first).digest() + hashlib.sha256(last).digest()
        root = hashlib.sha256(layer).digest()
        for kind in ('v1', 'v2', 'hybrid'):
            raw_info = {b'name': ('RC6-'+kind).encode(), b'piece length': 16384}
            if kind != 'v2':
                raw_info.update({b'files': [{b'length': 32768, b'path': [b'a.bin']}, {b'length': 16384, b'path': [b'b.bin']}],
                    b'pieces': hashlib.sha1(first).digest()+hashlib.sha1(last).digest()+hashlib.sha1(second).digest()})
            if kind != 'v1':
                raw_info.update({b'meta version': 2, b'file tree': {b'a.bin': {b'': {b'length': 32768, b'pieces root': root}},
                    b'b.bin': {b'': {b'length': 16384, b'pieces root': hashlib.sha256(second).digest()}}}})
            original_value = {b'info': raw_info, b'nodes': [[b'198.51.100.7', 6881]],
                b'announce-list': [[b'http://127.0.0.1:8181/Case?passkey=Exact%2F'], [b'wss://unsupported.example/a'],
                    [b'http://[2001:db8::1]/a'], [b'udp://external.example:80/a'], [b'malformed']]}
            if kind != 'v1': original_value[b'piece layers'] = {root: layer}
            fixture = lt.bencode(original_value)
            loaded = host.load_info(fixture); old = lt.torrent_info(fixture)
            assert host.identity(loaded) == host.identity(old)
            assert loaded.info_section() == old.info_section() == runtime_metainfo(fixture)[2]
            assert not loaded.nodes()
            if kind != 'v2': assert [loaded.hash_for_piece(i) for i in range(loaded.num_pieces())] == [old.hash_for_piece(i) for i in range(old.num_pieces())]
            assert lt.bdecode(runtime_metainfo(fixture)[1]).get(b'piece layers') == original_value.get(b'piece layers')
            cfg = initial(original_trackers(fixture))
            for profile in (default_profile(), new_profile('direct', consent=True, udp_tracker=True),
                            new_profile('socks5', consent=True, proxy_host='127.0.0.1', proxy_port=1080)):
                p = lt.add_torrent_params(); p.ti = loaded; p.dht_nodes = [('198.51.100.8', 6881)]
                host.restricted(p, profile, loaded)
                assert p.dht_nodes == [] and not p.ti.nodes()
                assert list(p.trackers) == [r['url'] for r in native_rows(cfg, profile)]
            p = lt.add_torrent_params(); p.ti = loaded
            host.restricted(p, default_profile(), loaded); p.save_path = str(work / kind)
            p.file_priorities = [0]*loaded.num_files()
            h = session.add_torrent(p)
            assert [{'url': r['url'], 'tier': r['tier']} for r in h.trackers()] == native_rows(cfg, default_profile())
            assert h.status().paused and h.status().total_payload_download == 0
            deleted = edit({'private': False, 'profile': default_profile(), 'trackers': cfg}, 'delete', identity=cfg['original'][0]['id'])
            h.replace_trackers(native_rows(deleted, default_profile()))
            assert h.trackers() == []
            session.remove_torrent(h)
            # Even an empty ATP view must suppress every ti original on re-add.
            p.trackers = []; p.tracker_tiers = []
            h = session.add_torrent(p); assert h.trackers() == []
            session.remove_torrent(h)
            records.append({'kind': kind, 'identity': host.identity(loaded), 'info_piece_layers_unchanged': True,
                            'override_and_delete_empty_view': 'PASS'})
        for suffix in (b'/a\xff', b'/a?key=\xff'):
            malformed = lt.bencode({b'info': raw_info, b'piece layers': {root: layer},
                b'announce-list': [[b'https://tracker.example' + suffix]]})
            loaded = host.load_info(malformed)
            raw = original_trackers(malformed)
            description = host.describe(loaded, raw)
            assert len(description['files']) == 2
            cfg = initial(raw)
            assert native_rows(cfg, direct) == []
            p = lt.add_torrent_params(); p.ti = loaded
            host.restricted(p, direct, loaded, tracker_view=raw)
            assert p.trackers == []
        records.append({'non_utf8_native_load_and_filtered_view': 'PASS'})
        assert not list(work.rglob('*.bin')) and original.read_bytes() == blob
        print(json.dumps({'status': 'PASS', 'native_version': lt.__version__, 'original_sha256': source['sha256'],
            'original_files': 47, 'original_tiers_rows': 163, 'direct_effective': 149,
            'original_identity': metadata['hashes'], 'original_file_tree_sha256': hashlib.sha256(json.dumps(metadata['files'], sort_keys=True).encode()).hexdigest(),
            'original_diagnostics': preview_diagnostics(config, direct, False), 'payload': 0,
            'network_lane': 'PAUSED_LOOPBACK_NO_DISCOVERY', 'records': records}, ensure_ascii=True))
    finally:
        session.pause()
        for h in session.get_torrents(): session.remove_torrent(h)
        del session


if __name__ == '__main__': main()
