"""Raw-byte compatibility, ignored hints and classified retry failures."""
from types import SimpleNamespace
import pytest

from mediadock.core.bt_errors import BtMetainfoError, BtRemoteError
from mediadock.core.bt_metainfo import runtime_metainfo, validate_nodes
from mediadock.services.bt_process import BtProcess


def encode(value):
    if isinstance(value, bytes): return str(len(value)).encode() + b':' + value
    if isinstance(value, int): return b'i' + str(value).encode() + b'e'
    if isinstance(value, list): return b'l' + b''.join(encode(x) for x in value) + b'e'
    return b'd' + b''.join(encode(k) + encode(value[k]) for k in sorted(value)) + b'e'


@pytest.mark.parametrize('nodes', [[], [[b'198.51.100.7', 6881]],
    [[b'node.example.invalid', 1], [b'2001:db8::7', 65535]],
    [[b'localhost', 6881]], [[b'node.example.invalid.', 6881]]])
def test_standard_nodes_are_valid_but_absent_from_runtime_bytes(nodes):
    info = b'd4:name1:x6:lengthi3e12:piece lengthi16384e6:pieces20:' + b'x' * 20 + b'e'
    # Deliberately noncanonical info order. Re-encoding would change its hash.
    blob = b'd4:info' + info + b'5:nodes' + encode(nodes) + b'7:comment5:nodese'
    value, safe, raw_info = runtime_metainfo(blob)
    validate_nodes(value)
    assert raw_info == info
    assert safe == b'd4:info' + info + b'7:comment5:nodese'
    assert value[b'nodes'] == nodes
    assert runtime_metainfo(safe)[1] == safe


@pytest.mark.parametrize('nodes', [b'bad', 1, {}, [b'bad'], [[b'host']],
    [[b'host', 1, 2]], [[b'host', 0]], [[b'host', 65536]], [[b'host', b'80']],
    [[b'', 1]], [[b'a' * 254, 1]], [[b'host\x00.invalid', 1]],
    [[b'https://host.invalid/a', 1]], [[b'\xff', 1]], [[b'fe80::1%zone', 1]],
    [[b'host', 1]] * 257])
def test_malformed_or_oversize_nodes_have_specific_error(nodes):
    with pytest.raises(BtMetainfoError, match='metainfo nodes') as caught:
        validate_nodes({b'nodes': nodes})
    assert caught.value.code == 'invalid_metainfo'


@pytest.mark.parametrize('blob', [b'', b'l1:xe', b'd4:info', b'd1:xi-0ee',
    b'd1:x3:abe', b'd4:infoi1e4:infoi2ee', b'd5:nodesle5:nodeslee',
    b'd1:xi1eejunk', b'd1:x' + b'l' * 66 + b'e' * 66 + b'e'])
def test_raw_projection_rejects_ambiguous_truncated_or_deep_bencode(blob):
    with pytest.raises(BtMetainfoError): runtime_metainfo(blob)


@pytest.mark.parametrize('code', ['invalid_metainfo', 'unsupported_metainfo', 'invalid_tracker', 'unsupported_tracker', 'profile_tracker_unavailable', 'native_host_failure', 'untrusted'])
def test_host_error_envelope_classification_and_retry(tmp_path, code):
    owner = BtProcess([], tmp_path)
    owner.start = lambda: None
    owner.handshake = {}
    calls = []
    def put(encoded, timeout):
        import json
        payload = json.loads(encoded)
        calls.append(payload['op'])
        future, _, _ = owner.pending[payload['request']]
        future.set_result({'ok': len(calls) > 1, 'error': '固定 metainfo 错误',
                          'error_code': code, 'value': {'files': []}})
    owner.outgoing = SimpleNamespace(put=put)
    with pytest.raises(BtRemoteError) as caught:
        owner.request('preview')
    assert caught.value.code == (code if code != 'untrusted' else 'native_host_failure')
    assert owner.pending == {} and not owner.closed
    assert owner.request('preview') == {'files': []}


@pytest.mark.parametrize('code', ['invalid_metainfo', 'unsupported_metainfo', 'invalid_tracker', 'unsupported_tracker', 'profile_tracker_unavailable', 'native_host_failure'])
def test_preview_failure_reaches_ui_and_retry_never_creates_task(tmp_path, monkeypatch, backend, qapp, code):
    from test_aria2_http import until
    engine, calls = backend.btController, []
    def request(op, *args, **kwargs):
        if op == 'hello': return {}
        if op == 'inspect': return {'present': False}
        if op == 'limits':
            calls.append(op)
            return {**kwargs['data'], 'applied': False}
        calls.append(op)
        raise BtRemoteError('metainfo 具体错误', code)
    monkeypatch.setattr(engine.owner, 'request', request)
    for attempt in range(2):
        assert engine._read_source(str(tmp_path / 'owned.torrent'), 'loopback', {})
        until(qapp, lambda: not engine.preview_active)
        assert engine.previewDiagnostics['error_code'] == code
        assert 'metainfo 具体错误' in engine.message
        assert engine.preview is None and not engine.ready
        assert not backend._queue.tasks
    assert calls == ['limits', 'preview', 'limits', 'preview']


# Fixture imports are test-only; native libtorrent remains outside the GUI.
from test_aria2_ui import backend, qapp


def test_actual_preview_dispatch_oversize_is_metainfo_not_host_failure(tmp_path):
    from mediadock.bt_host import Host
    from mediadock.core.bt_transfer import MAX_METADATA
    from mediadock.core.bt_network import default_profile
    path = tmp_path / 'large.torrent'
    path.write_bytes(b'x' * (MAX_METADATA + 1))
    host = Host.__new__(Host)
    host.generation = 'generation'
    host.entries = {}
    host.lt = SimpleNamespace()
    host.ensure_session = lambda profile: None
    with pytest.raises(BtMetainfoError) as caught:
        host.dispatch({'request': 'request', 'task': 'abc', 'attempt': 1, 'generation': host.generation,
            'op': 'preview', 'data': {'network': 'loopback', 'profile': default_profile(), 'path': str(path)}})
    assert caught.value.code == 'invalid_metainfo' and not host.entries


def test_magnet_native_file_tree_validation_is_metainfo_error():
    from mediadock.bt_host import Host
    host = Host.__new__(Host)
    host.lt = SimpleNamespace(file_storage=SimpleNamespace(flag_pad_file=1, flag_symlink=2))
    fs = SimpleNamespace(num_files=lambda: 1, file_path=lambda index: '../escape.bin',
                         file_size=lambda index: 1, file_flags=lambda index: 0)
    with pytest.raises(BtMetainfoError) as caught:
        host.describe(SimpleNamespace(files=lambda: fs))
    assert caught.value.code == 'invalid_metainfo'


def test_restricted_rejects_torrent_info_with_embedded_nodes():
    from mediadock.bt_host import Host
    from mediadock.core.bt_network import default_profile
    names = ('paused', 'upload_mode', 'default_dont_download', 'apply_ip_filter',
             'override_trackers', 'override_web_seeds', 'duplicate_is_error',
             'disable_lsd', 'disable_dht', 'disable_pex')
    host = Host.__new__(Host)
    host.lt = SimpleNamespace(torrent_flags=SimpleNamespace(**{name: 1 << i for i, name in enumerate(names)}))
    info = SimpleNamespace(nodes=lambda: [('198.51.100.7', 6881)])
    params = SimpleNamespace(ti=info, trackers=[], tracker_tiers=[], flags=0,
                             dht_nodes=[('198.51.100.8', 6881)])
    with pytest.raises(BtRemoteError) as caught:
        host.restricted(params, default_profile())
    assert caught.value.code == 'native_host_failure'
    assert params.dht_nodes == []
