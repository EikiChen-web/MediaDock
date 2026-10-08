"""Unusable originals remain inspectable; only the native view is filtered."""
from copy import deepcopy
from types import SimpleNamespace
import pytest

from mediadock.bt_host import Host
from mediadock.core.bt_errors import BtRemoteError, BtInputError
from mediadock.core.bt_metainfo import original_trackers
from mediadock.core.bt_network import default_profile, new_profile, validate_sources, session_settings
from mediadock.core.bt_trackers import initial, configuration, native_rows, status_rows, edit, normalize_url, preview_diagnostics
from test_bt_metainfo_rc5 import encode


@pytest.mark.parametrize('url,code', [('http://bad:0/a', 'invalid_tracker'),
    ('http://[2001:db8::1]/a', 'unsupported_tracker'), ('wss://x.example/a', 'unsupported_tracker'),
    ('https://u:p@x.example/a', 'unsupported_tracker')])
def test_unusable_originals_preserved_and_classified_without_secret(url, code):
    config = initial([{'url': url, 'tier': 9}, {'url': 'https://x.example/a?passkey=SECRET%2Fb', 'tier': 12}])
    assert config['original'][0]['url'] == url
    assert configuration({'trackers': config}) == config
    profile = new_profile('direct', consent=True)
    assert native_rows(config, profile) == [{'url': 'https://x.example/a?passkey=SECRET%2Fb', 'tier': 12}]
    states = status_rows(config, [], profile)
    assert states[0]['unavailable_code'] == code and 'SECRET' not in str(states)
    with pytest.raises(BtInputError) as caught: normalize_url(url)
    assert caught.value.code == code
    assert BtRemoteError('safe', code).code == code


def test_raw_tiers_duplicates_announce_and_non_utf8_retained():
    blob = encode({b'announce': b'https://ignored.example/a', b'announce-list': [
        [b'HTTPS://X.example:443/Case?token=A%2fb', b'wss://x.example/a'], [],
        [b'HTTPS://X.example:443/Case?token=A%2fb', b'\xffbad']]})
    original = original_trackers(blob)
    config = initial(original)
    assert [(r['url'], r['tier']) for r in config['original']] == [(r['url'], r['tier']) for r in original]
    assert original[-1]['url'].encode('utf-8', 'surrogateescape') == b'\xffbad'
    assert native_rows(config, new_profile('direct', consent=True)) == [
        {'url': 'https://x.example/Case?token=A%2fb', 'tier': 0}]
    assert blob == encode({b'announce': b'https://ignored.example/a', b'announce-list': [
        [b'HTTPS://X.example:443/Case?token=A%2fb', b'wss://x.example/a'], [],
        [b'HTTPS://X.example:443/Case?token=A%2fb', b'\xffbad']]})


@pytest.mark.parametrize('value', [{b'announce-list': b'bad'}, {b'announce-list': [b'bad']},
    {b'announce': 1}, {b'announce-list': [[b'x'*8193]]}, {b'announce-list': [[b'x']*201]},
    {b'announce-list': [[]]*257}])
def test_raw_tracker_structural_limits_remain(value):
    with pytest.raises(BtInputError) as caught: original_trackers(encode(value))
    assert caught.value.code == 'invalid_metainfo'


@pytest.mark.parametrize('mode,udp,count', [('direct', True, 2), ('direct', False, 1), ('socks5', False, 1), ('loopback', False, 0)])
def test_runtime_view_protocol_boundaries(mode, udp, count):
    p = default_profile() if mode == 'loopback' else new_profile(mode, consent=True, udp_tracker=udp,
        **({'proxy_host': '127.0.0.1', 'proxy_port': 7897} if mode == 'socks5' else {}))
    config = initial(['udp://tracker.example:80/a', 'https://tracker.example/a', 'wss://tracker.example/a'])
    assert len(native_rows(config, p)) == count
    settings = session_settings(p)
    assert not settings['enable_incoming_utp'] and not settings['enable_outgoing_utp']
    if mode != 'direct': assert not settings['enable_dht'] and settings['proxy_tracker_connections']
    if mode == 'socks5': assert settings['proxy_type'] == 2 and not settings['enable_incoming_tcp']


@pytest.mark.parametrize('private', [False, True])
def test_no_usable_tracker_still_describes_discovery_limit(private):
    config = initial(['wss://x.example/a', 'http://[::1]/a', 'malformed'])
    result = preview_diagnostics(config, default_profile(), private)
    assert result['tracker_diagnostics']['supported_tracker'] == 0
    assert ('授权 Tracker' if private else '不保证下载可用') in result['tracker_warning']
    assert not native_rows(config, default_profile())
    bt = {'private': private, 'profile': default_profile(), 'trackers': config}
    host = Host.__new__(Host)
    assert host.checked_tracker_config(bt, {'private': private, 'trackers': [
        {'url': r['url'], 'tier': r['tier']} for r in config['original']]}) == config
    if private:
        bt['trackers']['effective'] = []
        with pytest.raises(BtInputError, match='Private'): host.checked_tracker_config(bt, {'private': True,
            'trackers': [{'url': r['url'], 'tier': r['tier']} for r in config['original']]})


def test_delete_unavailable_original_does_not_reappear_on_restore_from_configuration():
    bt = {'private': False, 'profile': default_profile(), 'trackers': initial(['wss://x.example/a', 'http://127.0.0.1/a'])}
    original = deepcopy(bt['trackers']['original'])
    bt['trackers'] = edit(bt, 'delete', identity=original[0]['id'])
    bt['trackers'] = configuration(bt)
    assert len(bt['trackers']['effective']) == 1 and bt['trackers']['original'] == original
    bt['trackers'] = edit(bt, 'edit', identity=original[1]['id'], url='http://127.0.0.1/new?passkey=exact%2f')
    assert native_rows(configuration(bt), bt['profile'])[0]['url'].endswith('new?passkey=exact%2f')


@pytest.mark.parametrize('url,code', [('wss://x.example/a', 'unsupported_tracker'), ('http://x:0/a', 'invalid_tracker'),
    ('http://external.example/a', 'profile_tracker_unavailable')])
def test_strict_magnet_source_errors_are_classified(url, code):
    with pytest.raises(BtInputError) as caught: validate_sources(default_profile(), trackers=[url])
    assert caught.value.code == code


def test_known_metadata_all_unusable_is_allowed_but_native_nodes_still_cleared():
    host = Host.__new__(Host)
    names = ('paused', 'upload_mode', 'default_dont_download', 'apply_ip_filter', 'override_trackers',
             'override_web_seeds', 'duplicate_is_error', 'disable_lsd', 'disable_dht', 'disable_pex')
    host.lt = SimpleNamespace(torrent_flags=SimpleNamespace(**{n: 1 << i for i, n in enumerate(names)}))
    info = SimpleNamespace(trackers=lambda: [SimpleNamespace(url='wss://external.example/a', tier=7)], priv=lambda: True, nodes=lambda: [])
    params = SimpleNamespace(ti=info, dht_nodes=[('198.51.100.1', 1)])
    result = host.restricted(params, default_profile(), info)
    assert result.trackers == [] and result.tracker_tiers == [] and result.dht_nodes == []
    assert result.flags & host.lt.torrent_flags.disable_dht and result.flags & host.lt.torrent_flags.disable_pex


@pytest.mark.parametrize('suffix', [b'/a\xff', b'/a?key=\xff'])
def test_non_utf8_path_query_never_native(suffix):
    url = (b'https://tracker.example' + suffix).decode('utf-8', 'surrogateescape')
    config = initial([url])
    assert config['original'][0]['url'].encode('utf-8', 'surrogateescape') == b'https://tracker.example' + suffix
    assert native_rows(config, new_profile('direct', consent=True)) == []
    assert status_rows(config, [], default_profile())[0]['unavailable_code'] == 'invalid_tracker'


def test_rc5_normalized_original_restores_without_resurrecting_deleted_effective():
    from mediadock.core.bt_trackers import rows
    raw = [{'url': 'HTTPS://X.example:443/Case?key=Exact%2f', 'tier': 3},
           {'url': 'HTTPS://X.example:443/Case?key=Exact%2f', 'tier': 7}, {'url': 'https://x.example/other', 'tier': 9}]
    legacy = rows(raw)
    config = {'schema': 1, 'revision': 2, 'applied_revision': None, 'original': legacy, 'effective': deepcopy(legacy[1:])}
    bt = {'trackers': config}; host = Host.__new__(Host)
    assert host.checked_tracker_config(bt, {'private': False, 'trackers': raw}) == config
    with pytest.raises(BtInputError, match='Private'): host.checked_tracker_config(bt, {'private': True, 'trackers': raw})
    config['original'][0]['url'] += '&tampered=1'
    with pytest.raises(BtInputError, match='原始'): host.checked_tracker_config(bt, {'private': False, 'trackers': raw})


def test_rc5_native_ignored_malformed_original_is_verifiably_compatible():
    from mediadock.core.bt_trackers import rows
    valid = [{'url': 'HTTPS://X.example:443/Case', 'tier': 3}]
    config = {'schema': 1, 'revision': 1, 'applied_revision': None, 'original': rows(valid), 'effective': []}
    native = SimpleNamespace(trackers=lambda: [SimpleNamespace(**valid[0])])
    raw = [*valid, {'url': 'malformed', 'tier': 4}]
    assert Host.__new__(Host).checked_tracker_config({'trackers': config}, {'private': False, 'trackers': raw}, native) == config


def test_retained_duplicates_do_not_overflow_global_template(backend):
    from test_btux_rc4 import save_globals
    save_globals(backend, manual_enabled=True, manual_text='http://127.0.0.1/new')
    trackers = [{'url': 'http://127.0.0.1/a', 'tier': i} for i in range(200)]
    meta = {'private': False, 'profile': default_profile(), 'trackers': trackers}
    result = backend.btImports.apply_templates(meta)
    assert len(result['tracker_config']['original']) == len(result['tracker_config']['effective']) == 200
    assert result['global_trackers_snapshot']['skipped_limit'] == 1


from test_aria2_ui import backend, qapp
