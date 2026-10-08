"""Actual window actions; source and complete packaged GUI lanes are explicit."""
import argparse
from copy import deepcopy
import ctypes
from ctypes import wintypes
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
from verify_btux_rc3_package import start_owned, job_pids
from bt_demo import process_handle
from verify_bt_public import finish_job
from mediadock.services.settings_service import SettingsService
from mediadock.core.bt_network import default_profile, validate_profile


def encode(value):
    if isinstance(value, bytes): return str(len(value)).encode() + b':' + value
    if isinstance(value, int): return b'i' + str(value).encode() + b'e'
    if isinstance(value, list): return b'l' + b''.join(encode(item) for item in value) + b'e'
    return b'd' + b''.join(encode(key) + encode(value[key]) for key in sorted(value)) + b'e'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', required=True)
    parser.add_argument('--rc', choices=['RC7'], default='RC7')
    parser.add_argument('--original-input', required=True, help='SHA-bound original; enqueue only, never Start')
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
    settings.update({'workspace': 'bt', 'default_container': 'mp4',
                     'network': {'default_route': 'direct', 'sleep_requests': 0, 'sleep_interval_min': 0, 'sleep_interval_max': 0},
                     'tool_updates': {'check_on_startup': False, 'auto_update': False}}, save=True)
    checks, receipts, cleanups, identities = [], [], [], []
    result = {'status': 'RUNNING', 'lane': lane, 'NETWORK_FIELD_VALIDATION': 'PARTIAL', 'data_root': str(data)}
    counter = 0
    snapshot_retries = []
    result['ui_snapshot_retries'] = snapshot_retries
    process = job = output = None
    server = None; thread = None; fixture = None
    original_task_id = None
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
        raise TimeoutError('GUI state did not converge within bounded deadline (' + type(value).__name__ + ')')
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
    def engine_identities():
        result = {'bt': [], 'http': [], 'video': []}
        names = {'btenginehost.exe': 'bt', 'aria2c.exe': 'http', 'yt-dlp.exe': 'video'}
        for pid in sorted(job_pids(job)):
            kernel, handle, creation = process_handle(pid)
            try:
                kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
                kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
                path = ctypes.create_unicode_buffer(32768); length = wintypes.DWORD(len(path))
                if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)):
                    raise ctypes.WinError(ctypes.get_last_error())
                kind = names.get(Path(path.value).name.lower())
                if kind:
                    result[kind].append({'pid': pid, 'creation': creation,
                                         'image_sha256': hashlib.sha256(Path(path.value).read_bytes()).hexdigest()})
            finally: kernel.CloseHandle(handle)
        return result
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
        if args.rc == 'RC7':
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
        if args.rc == 'RC7':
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
            if args.rc == 'RC7':
                variants.extend([
                    ('mixed-trackers', {**metainfo, b'announce-list': [[original_url.encode()], [b'wss://unsupported.example/a'], [b'http://[2001:db8::1]/a'], [b'malformed']]}, ''),
                    ('all-unusable', {**metainfo, b'announce': b'wss://unsupported.example/a', b'announce-list': [[b'wss://unsupported.example/a'], [b'udp://external.example:80/a']]}, ''),
                    ('private-unusable', {**metainfo, b'announce': b'wss://unsupported.example/a', b'info': {**info, b'private': 1}, b'announce-list': [[b'wss://unsupported.example/a']]}, '')])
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
                    visible = until(snapshot, lambda value: enabled(value, 'btEnqueue'))
                    if kind in ('all-unusable', 'private-unusable'):
                        assert any('Tracker 可用 0' in node['name'] for node in visible['nodes'])
                assert variant_file.read_bytes() == variant_blob and not tasks()
                assert not list((data / 'downloads').rglob('*.bin'))
                action({'action': 'capture', 'path': str(work / (kind + '-preview.png'))})
                checks.append({'metainfo_variant': kind, 'status': 'PASS', 'expected_error_code': error_code,
                    'observed_error_message': {'invalid_metainfo': 'metainfo nodes 端口必须是 1–65535 的整数', 'unsupported_metainfo': '本版禁用 web seeds'}.get(error_code, ''),
                    'original_sha256': hashlib.sha256(variant_blob).hexdigest(), 'tasks': 0})
            assert not any(row['path'] == '/forbidden-content' for row in receipts)
        def original_preview(phase):
            nonlocal original_task_id
            from mediadock.core.bt_metainfo import runtime_metainfo, original_trackers
            original_spec = json.loads(Path(args.original_input).read_text(encoding='utf-8'))
            assert hashlib.sha256(Path(args.original_input).read_bytes()).hexdigest() == '2b67a39284ce5cbf044e90fb3917e16bdeae0d7871b6c6c3ac0a6563a0a9f843'
            original_path = Path(original_spec['torrent'])
            original_blob = original_path.read_bytes()
            assert hashlib.sha256(original_blob).hexdigest() == original_spec['sha256']
            profile = validate_profile(state().get('bt_profile', default_profile()))
            assert profile['mode'] == 'loopback' and not any(profile[key] for key in ('dht', 'pex', 'udp_tracker'))
            before = [(row['id'], row['raw_options']) for row in tasks()]
            before_files = {str(p.relative_to(data / 'downloads')): p.stat().st_size for p in (data / 'downloads').rglob('*') if p.is_file()}
            action({'action': 'value', 'id_suffix': 'btSource', 'value': str(original_path)})
            visible = until(snapshot, lambda value: enabled(value, 'btEnqueue'), timeout=45)
            assert any('Tracker 可用 0' in node['name'] for node in visible['nodes'])
            assert any('多文件种子：47 个文件' in node['name'] and '已选 47 个文件 · 10,435,296,330 字节' in node['name'] for node in visible['nodes'])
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
            if phase == 'first':
                action({'action': 'invoke', 'name': '全不选'})
                action({'action': 'invoke', 'id_suffix': 'btEnqueue'})
                until(snapshot, lambda value: any(node['id'].endswith('.btPreviewStatus') and '至少一个' in node['name'] for node in value['nodes']))
                assert not tasks()
                action({'action': 'invoke', 'name': '全选'})
                action({'action': 'value', 'id_suffix': 'btDirectory', 'value': r'\\rc7-invalid.example\blocked'})
                action({'action': 'invoke', 'id_suffix': 'btEnqueue'})
                until(snapshot, lambda value: any(node['id'].endswith('.btPreviewStatus') and '本机已有目录' in node['name'] for node in value['nodes']))
                assert not tasks()
                action({'action': 'value', 'id_suffix': 'btDirectory', 'value': str(data / 'downloads')})
                invoke = action({'action': 'double_invoke', 'id_suffix': 'btEnqueue'})
                row = until(tasks, lambda rows: len(rows) == 1)[0]
                original_task_id = row['id']
                saved_bt = json.loads(row['raw_options'])['bt']
                assert saved_bt['priorities'] == [4] * 47 and saved_bt.get('attempt', 0) == 0
                assert saved_bt['profile']['mode'] == 'loopback' and not saved_bt['trackers']['effective']
                assert len(saved_bt['trackers']['original']) == 163
                assert saved_bt['hashes']['v1'] == '9afb63ff7b49ec4090da0bfb9f1b34af8250994a'
                until(snapshot, lambda value: any(node['id'] == 'task_id=' + original_task_id + ';queue=bt;registered=true' and not node['offscreen'] for node in value['nodes']))
                assert {p.name for p in Path(row['output_path']).iterdir()} == {'.mediadock-owner.json'}
                action({'action': 'capture', 'path': str(work / 'original-persisted-task.png')})
                checks.append({'original_actual_enqueue': 'PASS', 'task_id': original_task_id, 'same_db_queue_workspace_id': True,
                    'files': 47, 'attempt': 0, 'original_payload_files': 0, 'zero_selection_directory_and_duplicate_guard': 'PASS',
                    'enqueue_ui_invocations': invoke['invoke_calls']})
            else:
                action({'action': 'invoke', 'id_suffix': 'btEnqueue'})
                until(snapshot, lambda value: any('已存在' in node['name'] or '重复' in node['name'] for node in value['nodes']))
                assert [(row['id'], row['raw_options']) for row in tasks()] == before
                action({'action': 'invoke', 'id_suffix': 'btCancelPreview'})
                until(snapshot, lambda value: enabled(value, 'btReadMetadata'))
            checks.append({'original_preview': phase, 'status': 'PASS', 'files': 47, 'source_sha256': original_spec['sha256'],
                'hashes': {'v1': hashlib.sha1(info_bytes).hexdigest()}, 'profile': 'loopback', 'runtime_trackers': 0, 'tasks_created': int(phase == 'first')})
        def own_transmission():
            nonlocal fixture
            from verify_bt_dependency import Child
            native = ROOT / '.cache/bt2a/venv/Scripts/python.exe'
            environment = dict(os.environ)
            for key in ('PYTHONPATH', 'PYTHONHOME', 'PYTHONPYCACHEPREFIX'):
                environment.pop(key, None)
            environment['PYTHONNOUSERSITE'] = '1'
            fixture_root = work / 'fixture'
            fixture = Child([str(native), '-B', str(ROOT / 'scripts/btux_fixture.py'),
                             '--root', str(fixture_root), '--healthy', '4'], ROOT, environment)
            fixture.process.stdin.reconfigure(newline='\n')
            fixture.process.stdin.write('GO\n'); fixture.process.stdin.flush()
            demo = fixture.until(lambda event: event.get('event') == 'ready', timeout=90)
            def save_rate(section, kind, down, up=None):
                action({'action': 'invoke', 'id_suffix': 'settingsEntry'})
                action({'action': 'invoke', 'name': section}, settings=True)
                action({'action': 'number', 'id_suffix': 'settings' + kind + 'DownloadLimit', 'value': down}, settings=True)
                if up is not None:
                    action({'action': 'number', 'id_suffix': 'settingsbtUploadLimit', 'value': up}, settings=True)
                action({'action': 'invoke', 'id_suffix': 'settingsSave'}, settings=True)
                until(state, lambda value: value['transfers'][kind]['download_limit'] == down * 1024)
                if up is not None: assert state()['transfers'][kind]['upload_limit'] == up * 1024
            def confirm_rate_ack(section, kind, down, up=None):
                action({'action': 'invoke', 'id_suffix': 'settingsEntry'})
                action({'action': 'invoke', 'name': section}, settings=True)
                until(lambda: action({'action': 'snapshot'}, settings=True),
                      lambda value: any(node['id'].endswith('settings' + kind + 'RateStatus') and node['name'] == '引擎状态：已确认生效' and not node['offscreen'] for node in value['nodes']))
                assert state()['transfers'][kind]['download_limit'] == down * 1024
                if up is not None: assert state()['transfers'][kind]['upload_limit'] == up * 1024
                action({'action': 'invoke', 'name': '取消'}, settings=True)
            def measure_window(label, seconds=12, initial=None):
                started, first_rows = initial or (time.monotonic(), {row['id']: row for row in tasks()})
                samples = []
                while time.monotonic() - started < seconds:
                    rows = {row['id']: row for row in tasks()}
                    samples.append({'at': time.monotonic(), 'bytes': {identity: rows[identity]['downloaded_bytes'] for identity in transfer_ids},
                                    'status': {identity: rows[identity]['status'] for identity in transfer_ids}})
                    time.sleep(.25)
                last_rows = {row['id']: row for row in tasks()}; elapsed = time.monotonic() - started
                rates = {'bt': (last_rows[bt_id]['downloaded_bytes'] - first_rows[bt_id]['downloaded_bytes']) / elapsed,
                         'http': sum(last_rows[identity]['downloaded_bytes'] - first_rows[identity]['downloaded_bytes'] for identity in http_ids) / elapsed,
                         'video': (last_rows[video_id]['downloaded_bytes'] - first_rows[video_id]['downloaded_bytes']) / elapsed}
                (work / (label + '-rate-samples.json')).write_text(json.dumps({'start': started, 'end': time.monotonic(),
                    'elapsed': elapsed, 'first_bytes': {identity: first_rows[identity]['downloaded_bytes'] for identity in transfer_ids},
                    'last_bytes': {identity: last_rows[identity]['downloaded_bytes'] for identity in transfer_ids},
                    'rates': rates, 'samples': samples}, indent=2), encoding='utf-8')
                return rates, samples
            save_rate('BT / Magnet', 'bt', 32, 32)
            save_rate('普通下载', 'file', 64)
            save_rate('视频下载', 'video', 32)
            # Cancel an edited default through the normal Settings footer.
            action({'action': 'invoke', 'id_suffix': 'settingsEntry'})
            action({'action': 'invoke', 'name': '视频下载'}, settings=True)
            action({'action': 'number', 'id_suffix': 'settingsvideoDownloadLimit', 'value': 99}, settings=True)
            action({'action': 'invoke', 'name': '取消'}, settings=True)
            assert state()['transfers']['video']['download_limit'] == 32768
            old_ids = {row['id'] for row in tasks()}
            owned = demo['seasons'][0]
            action({'action': 'value', 'id_suffix': 'btSource', 'value': owned['path']})
            until(snapshot, lambda value: enabled(value, 'btStart'))
            assert {row['id'] for row in tasks()} == old_ids
            traffic = json.loads((fixture_root / 'traffic.json').read_text(encoding='utf-8'))
            assert traffic['by_hash'][owned['info_hash']]['payload_upload'] == 0
            invoke = action({'action': 'double_invoke', 'id_suffix': 'btStart'})
            created = next(row for row in until(tasks, lambda rows: len(rows) == len(old_ids) + 1) if row['id'] not in old_ids)
            bt_id = created['id']
            until(tasks, lambda rows: next(row for row in rows if row['id'] == bt_id)['downloaded_bytes'] >= 32768, timeout=60)
            # Real HTTP tasks use distinct target names and the same owned body.
            action({'action': 'invoke', 'id_suffix': 'httpWorkspaceEntry'})
            http_ids = []
            for number in (1, 2):
                known = {row['id'] for row in tasks()}
                action({'action': 'value', 'id_suffix': 'fileDownloadUrls', 'value': demo['base'] + '/ordinary.bin'})
                action({'action': 'value', 'id_suffix': 'fileDownloadName', 'value': 'owned-' + str(number) + '.bin'})
                action({'action': 'invoke', 'id_suffix': 'fileStart'})
                row = next(row for row in until(tasks, lambda rows: len(rows) == len(known) + 1) if row['id'] not in known)
                http_ids.append(row['id'])
            action({'action': 'invoke', 'id_suffix': 'videoWorkspaceEntry'})
            known = {row['id'] for row in tasks()}
            action({'action': 'value', 'id_suffix': 'videoSource', 'value': demo['base'] + '/video'})
            action({'action': 'invoke', 'id_suffix': 'videoStart'})
            video_id = next(row for row in until(tasks, lambda rows: len(rows) == len(known) + 1) if row['id'] not in known)['id']
            transfer_ids = [bt_id, *http_ids, video_id]
            until(tasks, lambda rows: all(next(row for row in rows if row['id'] == identity)['downloaded_bytes'] > 32768 for identity in transfer_ids), timeout=90)
            confirm_rate_ack('BT / Magnet', 'bt', 32, 32)
            confirm_rate_ack('普通下载', 'file', 64)
            before_engines = engine_identities()
            assert all(before_engines[kind] for kind in ('bt', 'http', 'video'))
            attempts = {bt_id: json.loads(next(row for row in tasks() if row['id'] == bt_id)['raw_options'])['bt']['attempt'],
                        **{identity: json.loads(next(row for row in tasks() if row['id'] == identity)['raw_options'])['file_transfer']['attempt'] for identity in http_ids}}
            rates, samples = measure_window('limited')
            assert 8192 < rates['bt'] < 49152 and 16384 < rates['http'] < 98304 and 8192 < rates['video'] < 49152
            overlap = [after['at'] for before, after in zip(samples, samples[1:])
                       if all(after['bytes'][identity] > before['bytes'][identity] for identity in (bt_id, video_id))
                       and sum(after['bytes'][identity] - before['bytes'][identity] for identity in http_ids) > 0]
            assert overlap, 'No measured complete-product three-engine overlap'
            checks.append({'complete_product_live_rate_and_three_engines': 'PASS', 'bt_download_bps': rates['bt'],
                           'http_aggregate_download_bps': rates['http'], 'video_download_bps': rates['video'], 'bt_scope': 'session including local peers',
                           'http_scope': 'owned aria2 max-overall-download-limit', 'video_scope': 'per-task default',
                           'overlap_windows': overlap})
            # Video changes apply only after the user pauses/resumes its Task.
            action({'action': 'invoke', 'id_suffix': 'taskPrimaryAction', 'task_id': video_id})
            until(tasks, lambda rows: next(row for row in rows if row['id'] == video_id)['status'] == 'paused')
            save_rate('视频下载', 'video', 0)
            paused_bytes = next(row for row in tasks() if row['id'] == video_id)['downloaded_bytes']
            action({'action': 'invoke', 'id_suffix': 'taskPrimaryAction', 'task_id': video_id})
            until(tasks, lambda rows: next(row for row in rows if row['id'] == video_id)['downloaded_bytes'] > paused_bytes + 32768, timeout=90)
            resumed_engines = engine_identities()
            assert resumed_engines['video'] and resumed_engines['video'] != before_engines['video']
            unlimited_video, _ = measure_window('video-unlimited-after-resume')
            assert unlimited_video['video'] > 49152, 'Video zero did not exceed the previous per-task limit'
            http_initial = (time.monotonic(), {row['id']: row for row in tasks()})
            save_rate('普通下载', 'file', 0)
            confirm_rate_ack('普通下载', 'file', 0)
            unlimited_http, _ = measure_window('http-unlimited', initial=http_initial)
            assert unlimited_http['http'] > 131072, 'HTTP zero did not exceed the previous aggregate limit'
            bt_initial = (time.monotonic(), {row['id']: row for row in tasks()})
            save_rate('BT / Magnet', 'bt', 0, 0)
            confirm_rate_ack('BT / Magnet', 'bt', 0, 0)
            unlimited_bt, _ = measure_window('bt-unlimited', initial=bt_initial)
            assert unlimited_bt['bt'] > 98304, 'BT zero did not exceed the previous session limit'
            after_engines = engine_identities()
            assert all(after_engines[kind] == before_engines[kind] for kind in ('bt', 'http'))
            current_rows = {row['id']: row for row in tasks()}
            assert json.loads(current_rows[bt_id]['raw_options'])['bt']['attempt'] == attempts[bt_id]
            assert all(json.loads(current_rows[identity]['raw_options'])['file_transfer']['attempt'] == attempts[identity] for identity in http_ids)
            checks.append({'zero_unlimited_effective': 'PASS', 'video_after_explicit_resume_bps': unlimited_video['video'],
                           'http_live_bps': unlimited_http['http'], 'bt_live_bps': unlimited_bt['bt'],
                           'bt_http_attempts_unchanged': attempts, 'before_engines': before_engines,
                           'after_engines': after_engines, 'resumed_video_engines': resumed_engines['video'],
                           'BT_HTTP_current_zero_UI_engine_ACK': True})
            until(tasks, lambda rows: all(next(row for row in rows if row['id'] == identity)['status'] == 'completed' for identity in transfer_ids), timeout=900)
            finished = {row['id']: row for row in tasks()}
            bt = json.loads(finished[bt_id]['raw_options'])['bt']
            for relative, expected_hash in owned['sha256'].items():
                assert hashlib.sha256((Path(bt['root']) / relative).read_bytes()).hexdigest() == expected_hash
            for identity in http_ids:
                assert hashlib.sha256(Path(finished[identity]['final_filepath']).read_bytes()).hexdigest() == demo['ordinary_sha256']
            assert hashlib.sha256(Path(finished[video_id]['final_filepath']).read_bytes()).hexdigest() == demo['media_sha256']
            assert bt['selected_complete'] and Path(owned['path']).read_bytes()
            assert hashlib.sha256(Path(owned['path']).read_bytes()).hexdigest() == owned['metainfo_sha256']
            original = next(row for row in tasks() if row['id'] == original_task_id)
            assert json.loads(original['raw_options'])['bt'].get('attempt', 0) == 0
            assert {p.name for p in Path(original['output_path']).iterdir()} == {'.mediadock-owner.json'}
            action({'action': 'invoke', 'id_suffix': 'btWorkspaceEntry'})
            checks.append({'own_actual_start_payload_hash': 'PASS', 'task_id': bt_id, 'http_ids': http_ids,
                           'video_id': video_id, 'normal_video_pause_resume': 'PASS', 'zero_content_before_confirm': 'PASS',
                           'one_task_per_torrent': True, 'start_ui_invocations': invoke['invoke_calls'], 'original_content_never_started': True})

        original_preview('first')
        # Normal reopen holds pending tasks paused before any owned-content
        # Start can cause later queue pumping. Never start the original Task.
        close_gui(); save(); launch()
        restored_original = next(row for row in tasks() if row['id'] == original_task_id)
        assert restored_original['status'] == 'paused'
        assert json.loads(restored_original['raw_options'])['bt'].get('attempt', 0) == 0
        assert {p.name for p in Path(restored_original['output_path']).iterdir()} == {'.mediadock-owner.json'}
        original_preview('reopened')
        action({'action': 'value', 'id_suffix': 'btSource', 'value': base + '/owned.torrent'})
        until(snapshot, lambda value: enabled(value, 'btEnqueue'))
        assert sum(row['path'] == '/owned.torrent' for row in receipts) == 1 and len(tasks()) == 1
        checks.append({'url_auto_read_single_request': 'PASS'})
        action({'action': 'value', 'id_suffix': 'btSource', 'value': 'magnet:?xt=urn:btih:' + 'f'*40})
        until(snapshot, lambda value: any(node['name'] == '正在获取磁力元数据' for node in value['nodes']))
        time.sleep(.8)
        assert not enabled(snapshot(), 'btReadMetadata') and len(tasks()) == 1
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
              lambda value: any(node['id'].endswith('.btQueuePolicyLast') and not node['offscreen'] for node in value['nodes']))
        action({'action': 'capture', 'path': str(work / 'global-settings-bottom.png')}, settings=True)
        action({'action': 'invoke', 'id_suffix': 'settingsSave'}, settings=True)
        saved = until(state, lambda value: value.get('bt_global_trackers', {}).get('url_enabled', False))['bt_global_trackers']
        assert saved['manual_enabled'] and saved['version'] == 1
        action({'action': 'value', 'id_suffix': 'btSource', 'value': str(torrent)})
        until(snapshot, lambda value: enabled(value, 'btEnqueue'))
        action({'action': 'invoke', 'id_suffix': 'btEnqueue'})
        created = next(row for row in until(tasks, lambda rows: len(rows) == 2) if row['id'] != original_task_id)
        bt = json.loads(created['raw_options'])['bt']; config = bt['trackers']
        assert config['original'][0]['url'] == original_url and config['original'][0]['tier'] == 0
        assert [row['url'] for row in config['effective']] == [original_url, manual_url, extra_url]
        assert [row['tier'] for row in config['effective']] == [0, 1, 2]
        assert bt['hashes']['v1'] == hashlib.sha1(encode(info)).hexdigest()
        assert bt['global_trackers_snapshot']['version'] == saved['version']
        if args.rc == 'RC7':
            assert torrent.read_bytes() == blob
            cached = data / 'bt-session/metadata' / (hashlib.sha256(blob).hexdigest() + '.torrent')
            assert cached.read_bytes() == blob
            checks.append({'nodes_original_and_cache_bytes': 'PASS', 'original_identity': bt['hashes']})
        checks.append({'global_save_and_append_actual_product_gui': 'PASS', 'effective_count': 3, 'original_blob_sha256': hashlib.sha256(blob).hexdigest()})
        action({'action': 'capture', 'path': str(work / 'queued-task.png')})
        expected = deepcopy(bt['trackers']); task_id = created['id']
        list_fetches = sum(row['path'] == '/trackers.txt' for row in receipts)
        # Also hold the preview-only synthetic Task paused before testing Start.
        close_gui(); save(); launch()
        assert next(row for row in tasks() if row['id'] == task_id)['status'] == 'paused'
        assert next(row for row in tasks() if row['id'] == original_task_id)['status'] == 'paused'
        own_transmission()
        stable_ids = {row['id'] for row in tasks()}
        saved_transfers = deepcopy(state()['transfers'])
        close_gui(); save()
        launch()
        restored = tasks(); assert {row['id'] for row in restored} == stable_ids
        assert json.loads(next(row for row in restored if row['id'] == task_id)['raw_options'])['bt']['trackers'] == expected
        assert state()['transfers'] == saved_transfers
        assert state()['bt_global_trackers'] == saved
        assert sum(row['path'] == '/trackers.txt' for row in receipts) == list_fetches == 1
        action({'action': 'capture', 'path': str(work / 'same-db-reopen.png')})
        checks.append({'same_database_reopen': 'PASS', 'task_id': task_id, 'settings_and_tracker_snapshot_retained': True})
        # Reopen the same database without creating or starting another Task.
        original = next(row for row in restored if row['id'] == original_task_id)
        assert json.loads(original['raw_options'])['bt'].get('attempt', 0) == 0
        assert {p.name for p in Path(original['output_path']).iterdir()} == {'.mediadock-owner.json'}
        until(snapshot, lambda value: any(node['id'] == 'task_id=' + original_task_id + ';queue=bt;registered=true' for node in value['nodes']))
        original_spec = json.loads(Path(args.original_input).read_text(encoding='utf-8'))
        assert hashlib.sha256(Path(original_spec['torrent']).read_bytes()).hexdigest() == original_spec['sha256']
        close_gui()
        for log in work.glob('gui*.log'):
            text = log.read_text(encoding='utf-8', errors='replace')
            assert 'file:///D:/Codex/MediaDock/src/mediadock/qml' not in text and 'ReferenceError' not in text
        result['status'] = 'CHECKS_PASS_PENDING_CLEANUP'
    except BaseException as error:
        result.update(status='FAIL', error=type(error).__name__ + ': ' + str(error))
        raise
    finally:
        cleanup_errors = []
        try: close_gui()
        except Exception as error: cleanup_errors.append('GUI:' + type(error).__name__)
        if server:
            try: server.shutdown(); server.server_close()
            except Exception as error: cleanup_errors.append('HTTP_server:' + type(error).__name__)
        if thread:
            thread.join(timeout=3)
            if thread.is_alive(): cleanup_errors.append('HTTP_server_thread_alive')
        if fixture:
            try: fixture.close()
            except Exception as error: cleanup_errors.append('fixture:' + type(error).__name__)
            result['fixture_exit'] = fixture.process.returncode
            if fixture.process.returncode != 0: cleanup_errors.append('fixture_nonzero_exit')
        result['cleanup_errors'] = cleanup_errors
        result['status'] = 'PASS' if result['status'] == 'CHECKS_PASS_PENDING_CLEANUP' and not cleanup_errors else 'FAIL'
        save()
        if cleanup_errors: raise RuntimeError('GUI gate cleanup failed; see retained FAIL receipt')
    print(json.dumps({**result, 'checks': checks, 'cleanups': cleanups}, ensure_ascii=True), flush=True)


if __name__ == '__main__': main()
