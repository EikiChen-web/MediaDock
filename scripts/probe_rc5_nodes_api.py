"""Offline API probe: no session, DNS, sockets, task or user file writes."""
import hashlib
import json
from pathlib import Path
import sys
import libtorrent as lt
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mediadock.core.bt_metainfo import runtime_metainfo, validate_nodes
from mediadock.bt_host import Host
from mediadock.core.bt_network import default_profile, new_profile, session_settings, BOOTSTRAP

assert lt.__version__ == '2.1.1.0'
def identity(info):
    value = info.info_hashes()
    return {**({'v1': str(value.v1)} if value.has_v1() else {}),
            **({'v2': str(value.v2)} if value.has_v2() else {})}

records = []
host = Host.__new__(Host)
host.lt = lt
first, last, second = b'a' * 16384, b'b' * 16384, b'c' * 16384
layer = hashlib.sha256(first).digest() + hashlib.sha256(last).digest()
root = hashlib.sha256(layer).digest()
for kind in ('v1', 'v2', 'hybrid'):
    info = {b'name': b'RC5-Owned', b'piece length': 16384}
    if kind != 'v2':
        info.update({b'files': [{b'length': len(first) + len(last), b'path': [b'a.bin']},
                              {b'length': len(second), b'path': [b'b.bin']}],
                     b'pieces': hashlib.sha1(first).digest() + hashlib.sha1(last).digest() + hashlib.sha1(second).digest()})
    if kind != 'v1':
        info.update({b'meta version': 2, b'file tree': {b'a.bin': {b'': {
            b'length': len(first) + len(last), b'pieces root': root}},
            b'b.bin': {b'': {b'length': len(second), b'pieces root': hashlib.sha256(second).digest()}}}})
    original = {b'info': info, b'nodes': [[b'198.51.100.7', 6881],
        [b'node.example.invalid', 6882]], b'announce-list': [[b'https://tracker.example.invalid/a?passkey=Exact%2F']]}
    if kind != 'v1':
        original[b'piece layers'] = {root: layer}
    blob = lt.bencode(original)
    old = lt.torrent_info(blob)
    params = lt.load_torrent_buffer(blob)
    assert len(old.nodes()) == 2 and len(params.dht_nodes) == 2
    assert params.ti.nodes() == []
    original_info = params.ti.info_section()
    original_hashes = identity(old)
    params.dht_nodes = []
    decoded, safe, raw_info = runtime_metainfo(blob)
    validate_nodes(decoded)
    projected = lt.torrent_info(safe)
    accepted = host.load_info(blob)
    strict = lt.load_torrent_buffer(safe)
    assert projected.nodes() == []
    assert projected.info_section() == raw_info == original_info == old.info_section()
    assert strict.dht_nodes == [] and strict.ti.nodes() == []
    assert identity(projected) == original_hashes
    assert identity(accepted) == original_hashes and accepted.nodes() == []
    assert identity(strict.ti) == original_hashes
    assert lt.bdecode(safe).get(b'piece layers', {}) == original.get(b'piece layers', {})
    if kind != 'v2':
        assert [projected.hash_for_piece(i) for i in range(projected.num_pieces())] == [
            old.hash_for_piece(i) for i in range(old.num_pieces())]
    assert [(t.url, t.tier) for t in projected.trackers()] == [(t.url, t.tier) for t in old.trackers()]
    trackerless = dict(original)
    trackerless.pop(b'announce-list')
    trackerless_info = host.load_info(lt.bencode(trackerless))
    assert identity(trackerless_info) == original_hashes and not list(trackerless_info.trackers())
    records.append({'kind': kind, 'legacy_nodes': old.nodes(), 'loaded_nodes': 2,
        'safe_nodes': projected.nodes(), 'info_bytes_unchanged': True,
        'identity_unchanged': True, 'trackers_unchanged': True,
        'piece_layers_unchanged': True, 'strict_reload': True,
        'original_sha256': hashlib.sha256(blob).hexdigest()})
for private in (False, True):
    private_blob = lt.bencode({b'info': {**info, b'private': int(private)},
        b'nodes': [[b'198.51.100.7', 6881]], b'piece layers': {root: layer}})
    accepted = host.load_info(private_blob)
    for profile in (default_profile(), new_profile('direct', consent=True),
        new_profile('direct', consent=True, dht=True, pex=True),
        new_profile('socks5', consent=True, proxy_host='127.0.0.1', proxy_port=1080)):
        params = lt.add_torrent_params()
        params.ti = accepted
        params.dht_nodes = [('198.51.100.7', 6881)]
        host.restricted(params, profile, accepted)
        assert params.dht_nodes == [] and params.ti.nodes() == []
        assert bool(params.flags & lt.torrent_flags.disable_dht) == (private or not profile['dht'])
        assert bool(params.flags & lt.torrent_flags.disable_pex) == (private or not profile['pex'])
        assert params.flags & lt.torrent_flags.disable_lsd
        settings = session_settings(profile)
        assert settings['dht_bootstrap_nodes'] == (BOOTSTRAP if profile['dht'] else '')
        assert not settings['enable_outgoing_utp'] and not settings['enable_lsd']
        if profile['mode'] == 'socks5':
            assert not settings['enable_dht'] and settings['proxy_peer_connections']
            assert settings['proxy_tracker_connections'] and settings['proxy_type'] == 2
print(json.dumps({'restricted_profiles': 'PASS', 'private_boundaries': 'PASS',
    'trackerless_preview': 'PASS', 'session_created': False}))
print(json.dumps({'version': lt.__version__, 'status': 'PASS',
    'lane': 'OFFLINE_NATIVE_API_NO_SESSION', 'records': records}))
