"""Actual window actions; source and complete packaged GUI lanes are explicit."""
import argparse
from copy import deepcopy
import ctypes
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'src')]
from probe_rc4_accessibility import windows, ui, owned_window
from verify_btux_rc3_package import start_owned
from verify_bt_public import finish_job
from mediadock.services.settings_service import SettingsService


def encode(value):
    if isinstance(value, bytes): return str(len(value)).encode() + b':' + value
    if isinstance(value, int): return b'i' + str(value).encode() + b'e'
    if isinstance(value, list): return b'l' + b''.join(encode(item) for item in value) + b'e'
    return b'd' + b''.join(encode(key) + encode(value[key]) for key in sorted(value)) + b'e'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', required=True)
    parser.add_argument('--rc', choices=['RC4', 'RC5', 'RC6'], default='RC4')
    parser.add_argument('--original-input', help='SHA-bound original torrent; preview only under default Loopback')
    parser.add_argument('--entry')
    parser.add_argument('--entry-sha256')
    parser.add_argument('--source-host')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9]{4,20}', args.id): raise ValueError('Fresh GUI gate ID required')
    if bool(args.entry) == bool(args.source_host): raise ValueError('Select exactly one explicit GUI lane')
    work = ROOT / '.cache/btux' / args.id; work.mkdir()
    if args.entry:
        entry = Path(args.entry).resolve(strict=True)
        if hashlib.sha256(entry.read_bytes()).hexdigest() != args.entry_sha256: raise ValueError('Entry hash mismatch')
        config = json.loads(entry.read_text(encoding='utf-8'))
        data = Path(config['data_root'])
        if config.get('rc', 'RC4') != args.rc: raise ValueError('Entry RC identity mismatch')
        launcher = entry.parent / ('START-' + args.rc + '.cmd')
        command = ['cmd.exe', '/d', '/c', str(launcher)]
        lane = 'COMPLETE_PACKAGED_MEDIADOCK_EXE'
    else:
        data = work / 'data'
        command = [str(ROOT / '.venv/Scripts/python.exe'), '-B', '-m', 'mediadock.main']
        lane = 'SOURCE_GUI_WITH_PACKAGED_HOST'
    if data.exists(): raise FileExistsError('Gate data root must start fresh; reopen reuses it within this run')
    settings = SettingsService(data / 'settings.json', defaults={'download_directory': str(data / 'downloads')})
    settings.update({'workspace': 'bt', 'tool_updates': {'check_on_startup': False, 'auto_update': False}}, save=True)
    checks, receipts, cleanups, identities = [], [], [], []
    result = {'status': 'RUNNING', 'lane': lane, 'NETWORK_FIELD_VALIDATION': 'PARTIAL', 'data_root': str(data)}
    counter = 0
    snapshot_retries = []
    result['ui_snapshot_retries'] = snapshot_retries
    process = job = output = None
    server = None; thread = None
    def save():
        (work / 'result.json').write_text(json.dumps({**result, 'checks': checks, 'requests': receipts,
            'cleanups': cleanups, 'gui_processes': identities}, indent=2), encoding='utf-8')
    def until(reader, predicate, timeout=25):
        deadline = time.monotonic() + timeout
        value = None
        while time.monotonic() < deadline:
            value = reader()
            if predicate(value): return value
            time.sleep(.1)
        raise TimeoutError('GUI state did not converge: ' + repr(value))
    def state():
        return json.loads((data / 'settings.json').read_text(encoding='utf-8'))
    def tasks():
        database = data / 'mediadock.db'
        if not database.exists(): return []
        connection = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=2)
        try:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute('SELECT *, raw_options_json AS raw_options FROM tasks ORDER BY created_at, id')]
        finally: connection.close()
    def main_window():
        _, found = windows(job)
        return next((row for row in found if '全局设置' not in row[2]), None)
    def settings_window():
        _, found = windows(job)
        return next((row for row in found if '全局设置' in row[2]), None)
    def action(request, *, settings=False):
        nonlocal counter
        row = until(settings_window if settings else main_window, lambda value: value is not None)
        counter += 1
        return ui(job, row[0], row[1], work, request, 'action%03d' % counter)
    def snapshot():
        for retry in range(3):
            try:
                return action({'action': 'snapshot'})
            except subprocess.CalledProcessError as error:
                stderr = (work / ('action%03d.stderr' % counter)).read_text(encoding='utf-8')
                if retry == 2 or error.returncode != 1 or 'ElementNotAvailableException' not in stderr:
                    raise
                snapshot_retries.append({'action': counter, 'reason': 'ElementNotAvailableException', 'read_only': True})
                time.sleep(.15)
    def enabled(snapshot, name): return any(node['id'].endswith('.' + name) and node['enabled'] for node in snapshot['nodes'])
    def launch():
        nonlocal process, job, output
        env = dict(os.environ)
        for key in ('QT_QPA_PLATFORM', 'PYTHONHOME', 'PYTHONPATH', 'MEDIADOCK_DATA_DIR', 'MEDIADOCK_BT_HOST', 'MEDIADOCK_BT_PYTHON', 'MEDIADOCK_PROJECT_ROOT'):
            env.pop(key, None)
        if args.source_host:
            env.update(PYTHONPATH=str(ROOT / 'src'), MEDIADOCK_PROJECT_ROOT=str(ROOT),
                       MEDIADOCK_BT_HOST=str(Path(args.source_host).resolve(strict=True)), MEDIADOCK_DATA_DIR=str(data))
        process, job, output = start_owned(command, ROOT, env, work / ('gui%d.log' % len(identities)))
        row = until(main_window, lambda value: value is not None, timeout=90)
        with owned_window(job, row[0], row[1]) as identity:
            identities.append({**identity, 'image_sha256': hashlib.sha256(Path(identity['image']).read_bytes()).hexdigest()})
        until(snapshot, lambda value: any(node['id'].endswith('.btSource') for node in value['nodes']))
    def close_gui():
        nonlocal process, job, output
        if job is None: return
        errors = []; cleanup = {}; exit_code = None
        try:
            user, found = windows(job)
            for hwnd, pid, _ in sorted(found, key=lambda row: '全局设置' not in row[2]):
                with owned_window(job, hwnd, pid):
                    if not user.PostMessageW(hwnd, 0x10, 0, 0): raise ctypes.WinError(ctypes.get_last_error())
            exit_code = process.wait(timeout=30)
            if exit_code != 0:
                errors.append('GUI launcher exited with code ' + str(exit_code))
        except Exception as error: errors.append(type(error).__name__ + ': ' + str(error))
        try: cleanup = finish_job(job, process, process.poll() is None)
        except Exception as error: errors.append(type(error).__name__ + ': ' + str(error))
        finally:
            try: job.close(); process.wait(timeout=10)
            finally:
                output.close(); process = job = output = None
                cleanups.append({**cleanup, 'launcher_exit_code': exit_code, 'errors': errors})
        if errors or cleanup.get('terminated') or cleanup.get('active_after_cleanup') != 0:
            raise RuntimeError('GUI did not close normally: ' + repr(cleanups[-1]))
    save()
    try:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                path = self.path.split('?', 1)[0]
                receipts.append({'path': path, 'at': time.time()})
                if path == '/owned.torrent': body = blob
                elif path == '/trackers.txt': body = (manual_url + '\n' + manual_url + '\n' + extra_url + '\nhttps://tracker.example.org/public\n').encode()
                elif path in ('/original', '/manual', '/extra'): body = encode({b'interval': 120, b'peers': b''})
                else: self.send_error(404); return
                self.send_response(200); self.send_header('Content-Length', str(len(body))); self.send_header('ETag', '"rc4-owned"'); self.end_headers(); self.wfile.write(body)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler); server.daemon_threads = True
        base = 'http://127.0.0.1:%d' % server.server_port
        manual_url = base + '/manual?passkey=Exact%2F'; extra_url = base + '/extra'
        original_url = base + '/original?passkey=Original%2F'
        info = {b'name': b'RC4-Owned', b'files': [{b'length': 3, b'path': [b'a.bin']}, {b'length': 3, b'path': [b'b.bin']}],
                b'piece length': 16384, b'pieces': hashlib.sha1(b'abcdef').digest()}
        metainfo = {b'announce': original_url.encode(), b'announce-list': [[original_url.encode()]], b'info': info}
        if args.rc in ('RC5', 'RC6'):
            metainfo[b'nodes'] = [[b'198.51.100.7', 6881], [b'node.example.invalid', 6882]]
        blob = encode(metainfo)
        torrent = work / 'owned.torrent'; torrent.write_bytes(blob)
        thread = Thread(target=server.serve_forever, daemon=True); thread.start()
        launch()
        action({'action': 'value', 'id_suffix': 'btSource', 'value': str(torrent)})
        tree = until(snapshot, lambda value: enabled(value, 'btEnqueue'))
        assert not tasks() and any('a.bin' in node['name'] for node in tree['nodes'])
        checks.append({'local_auto_read': 'PASS', 'tasks_before_confirm': 0})
        action({'action': 'capture', 'path': str(work / 'local-preview.png')})
        if args.rc in ('RC5', 'RC6'):
            variants = [('trackerless', {b'info': info, b'nodes': metainfo[b'nodes']}, '')]
            first, last, second = b'a' * 16384, b'b' * 16384, b'c' * 16384
            layer = hashlib.sha256(first).digest() + hashlib.sha256(last).digest()
            piece_root = hashlib.sha256(layer).digest()
            for kind in ('v2', 'hybrid'):
                variant_info = {b'name': b'RC5-Nodes', b'piece length': 16384, b'meta version': 2,
                    b'file tree': {b'a.bin': {b'': {b'length': 32768, b'pieces root': piece_root}},
                        b'b.bin': {b'': {b'length': 16384, b'pieces root': hashlib.sha256(second).digest()}}}}
                if kind == 'hybrid':
                    variant_info.update({b'files': [{b'length': 32768, b'path': [b'a.bin']}, {b'length': 16384, b'path': [b'b.bin']}],
                        b'pieces': hashlib.sha1(first).digest() + hashlib.sha1(last).digest() + hashlib.sha1(second).digest()})
                variants.append((kind, {b'info': variant_info, b'nodes': metainfo[b'nodes'],
                    b'piece layers': {piece_root: layer}}, ''))
            variants.extend([
                ('malformed', {**metainfo, b'nodes': [[b'node.example.invalid', 0]]}, 'invalid_metainfo'),
                ('webseed', {**metainfo, b'url-list': (base + '/forbidden-content').encode()}, 'unsupported_metainfo')])
            if args.rc == 'RC6':
                variants.extend([
                    ('mixed-trackers', {**metainfo, b'announce-list': [[original_url.encode()], [b'wss://unsupported.example/a'], [b'http://[2001:db8::1]/a'], [b'malformed']]}, ''),
                    ('all-unusable', {**metainfo, b'announce-list': [[b'wss://unsupported.example/a'], [b'udp://external.example:80/a']]}, ''),
                    ('private-unusable', {**metainfo, b'info': {**info, b'private': 1}, b'announce-list': [[b'wss://unsupported.example/a']]}, '')])
            for kind, variant, error_code in variants:
                variant_blob = encode(variant)
                variant_file = work / (kind + '.torrent'); variant_file.write_bytes(variant_blob)
                action({'action': 'value', 'id_suffix': 'btSource', 'value': str(variant_file)})
                if error_code:
                    until(snapshot, lambda value: any(node['id'].endswith('.btPreviewStatus') and not node['offscreen'] and node['name'] == {'invalid_metainfo': 'metainfo nodes 端口必须是 1–65535 的整数', 'unsupported_metainfo': '本版禁用 web seeds'}[error_code] for node in value['nodes']))
                    assert not enabled(snapshot(), 'btEnqueue')
                    if kind == 'malformed':
                        action({'action': 'invoke', 'id_suffix': 'btReadMetadata'})
                        until(snapshot, lambda value: any(node['id'].endswith('.btPreviewStatus') and not node['offscreen'] and node['name'] == {'invalid_metainfo': 'metainfo nodes 端口必须是 1–65535 的整数', 'unsupported_metainfo': '本版禁用 web seeds'}[error_code] for node in value['nodes']))
                else:
                    until(snapshot, lambda value: enabled(value, 'btEnqueue'))
                assert variant_file.read_bytes() == variant_blob and not tasks()
                assert not list((data / 'downloads').rglob('*.bin'))
                action({'action': 'capture', 'path': str(work / (kind + '-preview.png'))})
                checks.append({'metainfo_variant': kind, 'status': 'PASS', 'expected_error_code': error_code,
                    'observed_error_message': {'invalid_metainfo': 'metainfo nodes 端口必须是 1–65535 的整数', 'unsupported_metainfo': '本版禁用 web seeds'}.get(error_code, ''),
                    'original_sha256': hashlib.sha256(variant_blob).hexdigest(), 'tasks': 0})
            assert not any(row['path'] == '/forbidden-content' for row in receipts)
        def original_preview(phase):
            if not args.original_input: return
            from mediadock.core.bt_metainfo import runtime_metainfo, original_trackers
            original_spec = json.loads(Path(args.original_input).read_text(encoding='utf-8'))
            original_path = Path(original_spec['torrent'])
            original_blob = original_path.read_bytes()
            assert hashlib.sha256(original_blob).hexdigest() == original_spec['sha256']
            assert state()['bt_profile']['mode'] == 'loopback' and not state()['bt_profile']['dht']
            before = [(row['id'], row['raw_options']) for row in tasks()]
            before_files = {str(p.relative_to(data / 'downloads')): p.stat().st_size for p in (data / 'downloads').rglob('*') if p.is_file()}
            action({'action': 'value', 'id_suffix': 'btSource', 'value': str(original_path)})
            visible = until(snapshot, lambda value: enabled(value, 'btEnqueue'), timeout=45)
            assert any('Tracker 可用 0' in node['name'] for node in visible['nodes'])
            assert any('已选 47 个文件 · 10,435,296,330 字节' == node['name'] for node in visible['nodes'])
            cache = data / 'bt-session/metadata' / (original_spec['sha256'] + '.torrent')
            until(lambda: cache.exists(), lambda value: value)
            assert cache.read_bytes() == original_blob and original_path.read_bytes() == original_blob
            raw, _, info_bytes = runtime_metainfo(cache.read_bytes())
            assert len(raw[b'info'][b'files']) == 47 and len(original_trackers(cache.read_bytes())) == 163
            assert hashlib.sha1(info_bytes).hexdigest() == '9afb63ff7b49ec4090da0bfb9f1b34af8250994a'
            assert [(row['id'], row['raw_options']) for row in tasks()] == before
            assert {str(p.relative_to(data / 'downloads')): p.stat().st_size for p in (data / 'downloads').rglob('*') if p.is_file()} == before_files
            assert not list((data / 'downloads').rglob('*.bin'))
            action({'action': 'capture', 'path': str(work / ('original-' + phase + '.png'))})
            action({'action': 'invoke', 'id_suffix': 'btCancelPreview'})
            until(snapshot, lambda value: enabled(value, 'btReadMetadata'))
            checks.append({'original_preview': phase, 'status': 'PASS', 'files': 47, 'source_sha256': original_spec['sha256'],
                'hashes': {'v1': hashlib.sha1(info_bytes).hexdigest()}, 'profile': 'loopback', 'runtime_trackers': 0, 'tasks_created': 0})
        original_preview('first')
        action({'action': 'value', 'id_suffix': 'btSource', 'value': base + '/owned.torrent'})
        until(snapshot, lambda value: enabled(value, 'btEnqueue'))
        assert sum(row['path'] == '/owned.torrent' for row in receipts) == 1 and not tasks()
        checks.append({'url_auto_read_single_request': 'PASS'})
        action({'action': 'value', 'id_suffix': 'btSource', 'value': 'magnet:?xt=urn:btih:' + 'f'*40})
        until(snapshot, lambda value: any(node['name'] == '正在获取磁力元数据' for node in value['nodes']))
        time.sleep(.8)
        assert not enabled(snapshot(), 'btReadMetadata') and not tasks()
        action({'action': 'invoke', 'id_suffix': 'btCancelPreview'})
        until(snapshot, lambda value: enabled(value, 'btReadMetadata'))
        checks.append({'magnet_auto_read_cancel': 'PASS', 'content_payload_files_before_confirm': len(list((data / 'downloads').rglob('*.bin')))})
        assert not list((data / 'downloads').rglob('*.bin'))
        action({'action': 'invoke', 'id_suffix': 'btGlobalSettingsLink'})
        action({'action': 'invoke', 'name': 'BT / Magnet'}, settings=True)
        def draft():
            action({'action': 'value', 'id_suffix': 'globalManualTrackers', 'value': original_url + '\n' + manual_url + '\n' + manual_url}, settings=True)
            action({'action': 'value', 'id_suffix': 'trackerSourceUrl', 'value': base + '/trackers.txt'}, settings=True)
            action({'action': 'toggle', 'id_suffix': 'globalManualTrackersEnabled'}, settings=True)
            action({'action': 'toggle', 'id_suffix': 'globalUrlTrackersEnabled'}, settings=True)
        draft()
        assert not any(row['path'] == '/trackers.txt' for row in receipts)
        action({'action': 'invoke', 'id_suffix': 'fetchGlobalTrackerSource'}, settings=True)
        until(state, lambda value: bool(value.get('tracker_sources', [{}])[0].get('urls')))
        assert not state().get('bt_global_trackers', {}).get('url_enabled', False)
        action({'action': 'invoke', 'name': '取消'}, settings=True)
        assert not state().get('bt_global_trackers', {}).get('manual_enabled', False)
        action({'action': 'invoke', 'id_suffix': 'btGlobalSettingsLink'})
        draft()
        action({'action': 'scroll_bottom', 'id_suffix': 'btSettingsScroll'}, settings=True)
        until(lambda: action({'action': 'snapshot'}, settings=True),
              lambda value: any(node['id'].endswith('.btLastSetting') and not node['offscreen'] for node in value['nodes']))
        action({'action': 'capture', 'path': str(work / 'global-settings-bottom.png')}, settings=True)
        action({'action': 'invoke', 'id_suffix': 'settingsSave'}, settings=True)
        saved = until(state, lambda value: value.get('bt_global_trackers', {}).get('url_enabled', False))['bt_global_trackers']
        assert saved['manual_enabled'] and saved['version'] == 1
        action({'action': 'value', 'id_suffix': 'btSource', 'value': str(torrent)})
        until(snapshot, lambda value: enabled(value, 'btEnqueue'))
        action({'action': 'invoke', 'id_suffix': 'btEnqueue'})
        created = until(tasks, lambda rows: len(rows) == 1)[0]
        bt = json.loads(created['raw_options'])['bt']; config = bt['trackers']
        assert config['original'][0]['url'] == original_url and config['original'][0]['tier'] == 0
        assert [row['url'] for row in config['effective']] == [original_url, manual_url, extra_url]
        assert [row['tier'] for row in config['effective']] == [0, 1, 2]
        assert bt['hashes']['v1'] == hashlib.sha1(encode(info)).hexdigest()
        assert bt['global_trackers_snapshot']['version'] == saved['version']
        if args.rc in ('RC5', 'RC6'):
            assert torrent.read_bytes() == blob
            cached = data / 'bt-session/metadata' / (hashlib.sha256(blob).hexdigest() + '.torrent')
            assert cached.read_bytes() == blob
            checks.append({'nodes_original_and_cache_bytes': 'PASS', 'original_identity': bt['hashes']})
        checks.append({'global_save_and_append_actual_product_gui': 'PASS', 'effective_count': 3, 'original_blob_sha256': hashlib.sha256(blob).hexdigest()})
        action({'action': 'capture', 'path': str(work / 'queued-task.png')})
        expected = deepcopy(bt['trackers']); task_id = created['id']
        list_fetches = sum(row['path'] == '/trackers.txt' for row in receipts)
        close_gui(); save()
        launch()
        restored = tasks(); assert len(restored) == 1 and restored[0]['id'] == task_id
        assert json.loads(restored[0]['raw_options'])['bt']['trackers'] == expected
        assert state()['bt_global_trackers'] == saved
        assert sum(row['path'] == '/trackers.txt' for row in receipts) == list_fetches == 1
        action({'action': 'capture', 'path': str(work / 'same-db-reopen.png')})
        checks.append({'same_database_reopen': 'PASS', 'task_id': task_id, 'settings_and_tracker_snapshot_retained': True})
        original_preview('reopened')
        close_gui()
        for log in work.glob('gui*.log'):
            text = log.read_text(encoding='utf-8', errors='replace')
            assert 'file:///D:/Codex/MediaDock/src/mediadock/qml' not in text and 'ReferenceError' not in text
        result['status'] = 'PASS'
    except BaseException as error:
        result.update(status='FAIL', error=type(error).__name__ + ': ' + str(error))
        raise
    finally:
        try: close_gui()
        finally:
            if server: server.shutdown(); server.server_close()
            if thread: thread.join(timeout=3)
            save()
    print(json.dumps({**result, 'checks': checks, 'cleanups': cleanups}, ensure_ascii=True), flush=True)


if __name__ == '__main__': main()
