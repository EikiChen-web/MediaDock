"""Schema2 paths/metadata come from the pinned real GK Host inventory.

Small inert files exercise rejection paths; the opt-in real-package test hashes
the actual 35 members read-only and never executes the Host.
"""
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from mediadock.core.bt_component import verify_component

INVENTORY = Path(__file__).parent / 'fixtures/bt_schema2_inventory.json'
INVENTORY_SHA = '92189054a7bd1e341898980bc28d72d6df84846ed1bf89475925f5506ab2f740'


def manifest():
    data = INVENTORY.read_bytes()
    assert hashlib.sha256(data).hexdigest() == INVENTORY_SHA
    value = json.loads(data)
    value['protocol'] = 4
    return value


def component(root):
    root.mkdir()
    value = manifest()
    for row in value['files']:
        path = root / row['path']
        path.parent.mkdir(parents=True, exist_ok=True)
        data = ('inert schema2 fixture: ' + row['path']).encode()
        path.write_bytes(data)
        row.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    save(root, value)
    return value


def save(root, value):
    (root / 'inventory.json').write_text(json.dumps(value), encoding='utf-8')


def test_schema2_audited_layout_positive(tmp_path):
    root = tmp_path / 'component'
    value = component(root)
    assert len(value['files']) == 35
    assert verify_component(root) == value


def test_schema2_real_fixed_host_read_only():
    supplied = os.environ.get('MEDIADOCK_TEST_BT_COMPONENT')
    if not supplied:
        pytest.skip('Explicit trusted package path required; no download or execution')
    root = Path(supplied)
    assert (root / 'inventory.json').read_bytes() == INVENTORY.read_bytes()
    assert verify_component(root) == manifest()


@pytest.mark.parametrize('damage', [
    'missing', 'extra', 'hash', 'size', 'size_bool', 'duplicate', 'notice',
    'relative_escape', 'absolute', 'backslash', 'record_type', 'record_extra',
    'protocol', 'r17_protocol3', 'protocol_type', 'version', 'libtorrent', 'python',
    'unknown_schema', 'schema_bool', 'schema_float', 'layout', 'layout_missing',
    'commit', 'snapshot', 'component', 'root_type', 'files_type', 'unknown_field',
    'duplicate_json_key', 'hash_type', 'manifest_oversize',
])
def test_schema2_rejects_untrusted_inventory(tmp_path, damage):
    root = tmp_path / 'component'
    v = component(root)
    if damage == 'missing': (root / v['files'][0]['path']).unlink()
    elif damage == 'extra': (root / 'extra.dll').write_bytes(b'extra')
    elif damage == 'hash': v['files'][0]['sha256'] = '0' * 64
    elif damage == 'size': v['files'][0]['bytes'] += 1
    elif damage == 'size_bool': v['files'][0]['bytes'] = True
    elif damage == 'duplicate': v['files'][-1] = dict(v['files'][0])
    elif damage == 'notice': v['files'] = [r for r in v['files'] if r['path'] != 'licenses/python.txt']
    elif damage == 'relative_escape': v['files'][0]['path'] = '../outside.dll'
    elif damage == 'absolute': v['files'][0]['path'] = 'C:/outside.dll'
    elif damage == 'backslash': v['files'][0]['path'] = 'libtorrent\\__init__.pyd'
    elif damage == 'record_type': v['files'][0] = []
    elif damage == 'record_extra': v['files'][0]['unchecked'] = True
    elif damage == 'protocol': v['protocol'] = 2
    elif damage == 'r17_protocol3': v['protocol'] = 3
    elif damage == 'protocol_type': v['protocol'] = 4.0
    elif damage == 'version': v['host_version'] = '0.3.0-beta3'
    elif damage == 'libtorrent': v['libtorrent'] = '2.0.0'
    elif damage == 'python': v['python'] = '3.11.0'
    elif damage == 'unknown_schema': v['schema'] = 3
    elif damage == 'schema_bool': v['schema'] = True
    elif damage == 'schema_float': v['schema'] = 2.0
    elif damage == 'layout': v['layout_version'] = 'other'
    elif damage == 'layout_missing': del v['layout_version']
    elif damage == 'commit': v['commit'] = 'not-a-commit'
    elif damage == 'snapshot': v['source_snapshot_sha256'] = 1
    elif damage == 'component': v['component'] = 'other'
    elif damage == 'root_type': v = []
    elif damage == 'files_type': v['files'] = {}
    elif damage == 'unknown_field': v['unchecked'] = True
    elif damage == 'hash_type': v['files'][0]['sha256'] = 7
    save(root, v)
    if damage == 'duplicate_json_key':
        raw = (root / 'inventory.json').read_text()
        (root / 'inventory.json').write_text(raw.replace('"schema": 2', '"schema": 1, "schema": 2'))
    elif damage == 'manifest_oversize': (root / 'inventory.json').write_bytes(b' ' * (128 * 1024 + 1))
    with pytest.raises(RuntimeError, match='BT bundled'):
        verify_component(root)


def test_schema2_rejects_real_hardlink(tmp_path):
    root = tmp_path / 'component'
    v = component(root)
    os.link(root / v['files'][0]['path'], tmp_path / 'owned-link')
    with pytest.raises(RuntimeError, match='BT bundled'):
        verify_component(root)


@pytest.mark.parametrize('target', ['inventory.json', 'python312.dll', 'licenses'])
def test_schema2_rejects_reparse_attributes(tmp_path, monkeypatch, target):
    root = tmp_path / 'component'
    component(root)
    original = Path.lstat
    def lstat(path, *a, **kw):
        info = original(path, *a, **kw)
        if str(path).removeprefix('\\\\?\\') == str(root / target):
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
        return info
    monkeypatch.setattr(Path, 'lstat', lstat)
    with pytest.raises(RuntimeError, match='BT bundled'):
        verify_component(root)


def test_engine_initialization_uses_shared_validator_without_host(tmp_path, monkeypatch):
    from PySide6.QtCore import QCoreApplication
    from mediadock.services import bt_engine as module
    app = QCoreApplication.instance() or QCoreApplication([])
    root = tmp_path / 'component'; component(root)
    observed = []
    monkeypatch.setattr(module.BtEngine, 'emit_event', lambda self, *a: observed.append(a))
    engine = module.BtEngine([str(root / 'BtEngineHost.exe')], tmp_path / 'data', component_directory=root)
    engine._component_thread.join(timeout=3)
    assert not engine._component_thread.is_alive()
    assert observed == [(None, 'component', 'available')]
    assert engine.owner.process is None
    engine.closed.set()
    engine.owner.close()
    assert app is not None


@pytest.mark.parametrize('mode', ['valid', 'invalid_manifest', 'wrong_executable'])
def test_process_validates_before_spawn_and_binds_paths(tmp_path, monkeypatch, mode):
    from mediadock.services import bt_process as module
    root = tmp_path / 'component'; v = component(root)
    command = root / 'BtEngineHost.exe'
    if mode == 'invalid_manifest': v['schema'] = 9; save(root, v)
    if mode == 'wrong_executable': command = tmp_path / 'other.exe'; command.write_bytes(b'inert')
    calls = []
    class SpawnBoundary(Exception): pass
    def no_spawn(argv, **kw):
        calls.append((argv, kw)); raise SpawnBoundary()
    monkeypatch.setattr(module.subprocess, 'Popen', no_spawn)
    owner = module.BtProcess([str(command)], tmp_path / 'data', component_directory=root)
    if mode == 'valid':
        with pytest.raises(SpawnBoundary): owner.start()
        assert len(calls) == 1
        argv, kw = calls[0]
        assert argv[0] == str(root / 'BtEngineHost.exe')
        assert Path(kw['cwd']) == tmp_path / 'data/bt-session'
        assert kw['env']['TEMP'] == str(kw['cwd']) == kw['env']['TMP']
        assert owner._component_host_version == v['host_version']
    else:
        with pytest.raises(RuntimeError, match='BT'): owner.start()
        assert not calls
    assert owner.process is None
