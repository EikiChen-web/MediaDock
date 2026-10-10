"""Actual production Host file maintenance, generated Loopback payload only."""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from mediadock.core.bt_transfer import make_bt_task
from mediadock.services.bt_process import BtProcess
from verify_bt_dependency import Child
from verify_bt_prototype import wait


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', required=True)
    parser.add_argument('--host')
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError('Alphanumeric owned ID required')
    work = Path('D:/Codex/MediaDock/.cache/bt2a') / args.id
    work.mkdir()
    import libtorrent as lt
    assert lt.__version__ == '2.1.1.0'
    native = Path(lt.__file__).resolve(strict=True)
    assert hashlib.sha256(native.read_bytes()).hexdigest() == '8eed45e1e99cac609f84d04539754daef97ea6963e4f8f38aa41b437f379a293'
    env = dict(os.environ)
    for key in ('PYTHONPATH', 'PYTHONHOME', 'PYTHONPYCACHEPREFIX'):
        env.pop(key, None)
    command = [str(Path(args.host).resolve(strict=True))] if args.host else [sys.executable, '-B', '-m', 'mediadock.bt_host']
    owners, children, checks, failures = [], [], [], []

    def owner_at(folder):
        owner = BtProcess(command, folder, source_root=None if args.host else ROOT / 'src',
                          component_directory=Path(args.host).resolve().parent if args.host else None)
        owners.append(owner)
        assert owner.request('hello')['version'] == '2.1.1.0'
        return owner

    def add(owner, task_id, attempt, bt, maintenance=False):
        owner.add_converged('add', task_id, attempt, {'bt': bt, 'network': 'loopback', 'profile': bt['profile'], 'maintenance': maintenance})
        state, _ = wait(owner, task_id, attempt, lambda s: s['file_operation_complete'] if maintenance else s['complete'])
        assert state['file_verified'] and state['file_priorities'] == bt['priorities']
        if maintenance:
            assert state['payload'] == state['payload_upload'] == 0 and state['peers'] == 0
        stop = owner.stop_converged(task_id, attempt)
        assert stop['resume_saved']
        if maintenance:
            assert stop['traffic']['payload_download'] == stop['traffic']['payload_upload'] == 0
        assert not owner.request('inspect', task_id, attempt)['present']
        return state

    try:
        for kind, flag in [('v1', lt.create_torrent.v1_only), ('v2', lt.create_torrent.v2_only), ('hybrid', 0)]:
            folder = work / kind; folder.mkdir()
            seed = folder / 'seed'; seed.mkdir()
            fs = lt.file_storage()
            content = {}
            for i in range(47):
                name = 'Owned/' + f'{i:02d}-' + '中文_日本語_owned.bin'
                data = bytes([i + 1]) * 32768
                target = seed / name; target.parent.mkdir(exist_ok=True); target.write_bytes(data)
                fs.add_file(name, len(data)); content[name] = hashlib.sha256(data).hexdigest()
            creator = lt.create_torrent(fs, 16384, flag)
            lt.set_piece_hashes(creator, str(seed))
            torrent = folder / 'owned.torrent'; torrent.write_bytes(lt.bencode(creator.generate()))
            original_sha = hashlib.sha256(torrent.read_bytes()).hexdigest()
            child = Child([sys.executable, '-B', str(ROOT / 'scripts/bt_dependency_host.py'), '--root', str(seed), '--torrent', str(torrent), '--seed'], folder, env)
            children.append(child); ready = child.until(lambda e: e['event'] == 'ready')
            owner = owner_at(folder)
            owner.request('preview', 'abc', 1, {'network': 'loopback', 'path': str(torrent)})
            preview, _ = wait(owner, 'abc', 1, lambda s: bool(s['metadata']))
            assert preview['payload'] == 0
            owner.stop_converged('abc', 1)
            meta = preview['metadata']; meta['peers'] = [['127.0.0.1', ready['port']]]
            indices = [f['index'] for f in meta['files'] if not f['pad']]
            assert len(indices) == 47
            selected = [4 if f['index'] == indices[0] else 0 for f in meta['files']]
            task = make_bt_task(meta, str(folder), selected, 'loopback')
            bt = task['raw_options']['bt']; original_identity = deepcopy(bt['hashes'])
            first = add(owner, task['id'], 1, bt)
            first_path = Path(bt['root']) / bt['files'][indices[0]]['path']
            first_sha = hashlib.sha256(first_path.read_bytes()).hexdigest()
            assert first_sha == content[bt['files'][indices[0]]['path']]
            changed = deepcopy(bt); changed['priorities'][indices[1]] = 7
            confirmed = add(owner, task['id'], 2, changed, True)
            assert confirmed['file_progress'][indices[0]] == 32768 and confirmed['file_progress'][indices[1]] == 0
            assert first_path.read_bytes() == (seed / bt['files'][indices[0]]['path']).read_bytes()
            owner.close(); owner = owner_at(folder)
            complete = add(owner, task['id'], 3, changed)
            assert complete['file_progress'][indices[1]] == 32768
            second_path = Path(bt['root']) / bt['files'][indices[1]]['path']
            assert hashlib.sha256(second_path.read_bytes()).hexdigest() == content[bt['files'][indices[1]]['path']]
            with first_path.open('r+b') as stream:
                stream.write(b'X' * 16384)
            corrupt_sha = hashlib.sha256(first_path.read_bytes()).hexdigest()
            rechecked = add(owner, task['id'], 4, changed, True)
            assert rechecked['file_progress'][indices[0]] < 32768
            assert rechecked['file_progress'][indices[1]] == 32768
            assert hashlib.sha256(first_path.read_bytes()).hexdigest() == corrupt_sha
            repaired = add(owner, task['id'], 5, changed)
            assert hashlib.sha256(first_path.read_bytes()).hexdigest() == first_sha
            all_files = deepcopy(changed)
            all_files['priorities'] = [0 if f['pad'] else 4 for f in bt['files']]
            full = add(owner, task['id'], 6, all_files)
            assert full['full_seed']
            assert {f['path']: hashlib.sha256((Path(bt['root']) / f['path']).read_bytes()).hexdigest()
                    for f in bt['files'] if not f['pad']} == content
            all_files['priorities'][indices[0]] = 7
            full_check = add(owner, task['id'], 7, all_files, True)
            assert all(full_check['file_progress'][i] == 32768 for i in indices)
            owner.add_converged('add', task['id'], 8, {'bt': all_files, 'network': 'loopback', 'maintenance': True})
            cancelled = owner.stop_converged(task['id'], 8)
            assert cancelled['stopped'] and cancelled['traffic']['payload_download'] == cancelled['traffic']['payload_upload'] == 0
            assert bt['hashes'] == original_identity and task['id'] == changed['task_id']
            assert hashlib.sha256(torrent.read_bytes()).hexdigest() == original_sha
            assert (owner.root / 'metadata' / (bt['metadata_key'] + '.torrent')).read_bytes() == torrent.read_bytes()
            checks.append({'kind': kind, 'files': 47, 'same_task': True, 'native_priorities': 'ACK',
                           'maintenance_payload': 0, 'supplement_after_explicit_resume': True,
                           'manual_hash_check_detected_corruption': True, 'cancel_payload': 0,
                           'completed_torrent_recheck_priority_ack': True, 'all_47_hashes': 'PASS',
                           'original_sha256': original_sha, 'selected_hashes': [first_sha, content[bt['files'][indices[1]]['path']]]})
            owner.close(); child.close()
    except Exception as error:
        failures.append(type(error).__name__ + ': ' + str(error)); raise
    finally:
        for owner in owners:
            try:
                owner.close()
                if owner.diagnostics()['exit_code'] != 0 or owner.exit_reason != 'normal_close':
                    failures.append('abnormal Host exit')
            except Exception as error:
                failures.append('Host cleanup: ' + type(error).__name__)
        for child in children:
            try:
                child.close()
            except Exception as error:
                failures.append('fixture cleanup: ' + type(error).__name__)
        result = {'status': 'FAIL' if failures else 'PASS', 'lane': 'PACKAGED_HOST' if args.host else 'SOURCE_HOST',
                  'checks': checks, 'failures': failures, 'hosts': [o.diagnostics() for o in owners],
                  'fixture_exits': [c.process.returncode for c in children], 'public_network': 'NOT_EXECUTED'}
        (work / 'evidence.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    if failures:
        raise RuntimeError('File management lifecycle failed')
    (work / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({'status': 'PASS', 'cases': len(checks)}))


if __name__ == '__main__':
    main()
