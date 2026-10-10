"""Owned actual-window three-engine stress; source observations and full EXE are separate."""
from __future__ import annotations
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from threading import Event, Thread
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'src')]
from verify_bt_dependency import Child
from verify_btux_rc3_package import start_owned, job_pids
from verify_bt_public import finish_job
from probe_rc4_accessibility import windows, owned_window, ui
from bt_demo import process_handle
from rc8_windows_observation import resources
from mediadock.services.bt_process import BtProcess
from mediadock.services.settings_service import SettingsService
from mediadock.services.database import Database
from mediadock.services.workspace_coordinator import DownloadCoordinator
from mediadock.core.bt_network import default_profile
from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.file_transfer import make_file_task
from mediadock.models.task import DownloadTask
from mediadock.core.queue_policy import RECOMMENDED


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered)-1, int((len(ordered)-1)*fraction))] if ordered else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', required=True)
    parser.add_argument('--candidate', required=True)
    parser.add_argument('--gui-sha256', required=True)
    parser.add_argument('--host-sha256', required=True)
    parser.add_argument('--lane', choices=['source', 'packaged'], required=True)
    parser.add_argument('--seconds', type=int, default=180)
    parser.add_argument('--payload-scale', type=int, choices=[1,2,4], default=1)
    parser.add_argument('--db-lock', action='store_true')
    parser.add_argument('--baseline', action='store_true')
    parser.add_argument('--geometry-only', action='store_true')
    parser.add_argument('--complete', action='store_true')
    parser.add_argument('--theme', choices=['light','dark'], default='dark')
    parser.add_argument('--recovery-gate', action='store_true')
    parser.add_argument('--data-root')
    args = parser.parse_args()
    if not re.fullmatch('[a-z0-9]{4,24}', args.id) or not 120 <= args.seconds <= 900:
        raise ValueError('Bounded fresh stress identity required')
    if args.seconds > 240 and args.payload_scale != 4:
        raise ValueError('Long stress requires the enlarged three-engine payload')
    if args.recovery_gate and (not args.complete or args.baseline or args.geometry_only or args.db_lock):
        raise ValueError('C1 requires its complete lifecycle gate without baseline/geometry/lock controls')
    if bool(args.data_root) != bool(args.recovery_gate):
        raise ValueError('A short isolated data root is required only for the C1 lane')
    candidate = Path(args.candidate).resolve(strict=True)
    gui = candidate / 'MediaDock.exe'
    host = candidate / 'tools/bt_host/BtEngineHost.exe'
    if digest(gui) != args.gui_sha256 or digest(host) != args.host_sha256:
        raise ValueError('Candidate SHA mismatch')
    work = ROOT / '.cache/btux' / args.id
    work.mkdir()
    if args.recovery_gate:
        common = Path(subprocess.check_output(['git', 'rev-parse', '--git-common-dir'], cwd=ROOT, text=True).strip()).resolve()
        allowed_data = common.parent / '.cache/rc9'
        data = Path(args.data_root).resolve()
        if (not data.is_relative_to(allowed_data.resolve()) or data == allowed_data.resolve()
                or data.exists() or len(str(data / 'bt')) >= 150):
            raise ValueError('Fresh short RC9 data root required')
        data.mkdir(parents=True)
    else:
        data = work / 'data'; data.mkdir()
    for kind in ('bt', 'http', 'video'):
        (data / kind).mkdir()
    settings = SettingsService(data / 'settings.json')
    settings.update({'workspace': 'bt', 'theme': args.theme, 'default_container': 'mp4', 'cookie_mode': 'none',
        'site_cookie_modes': {'generic': 'none', 'youtube': 'none'},
        'network': {'default_route': 'direct', 'sleep_requests': 0, 'sleep_interval_min': 0, 'sleep_interval_max': 0},
        'tool_updates': {'check_on_startup': False, 'auto_update': False},
        'queue': {**RECOMMENDED, 'bt': 3},
        'bt_profile': default_profile(),
        'transfers': {'schema': 1, 'bt': {'directory': str(data/'bt'), 'download_limit': 131072, 'upload_limit': 65536},
            'file': {'directory': str(data/'http'), 'download_limit': 65536},
            'video': {'directory': str(data/'video'), 'download_limit': 65536}}}, save=True)
    fixture = Child([str(ROOT / '.cache/bt2a/venv/Scripts/python.exe'), '-B',
        str(ROOT / 'scripts/btux_rc8_fixture.py'), '--root', str(work/'fixture'), '--healthy', '4',
        '--payload-scale', str(args.payload_scale)], ROOT,
        {k:v for k,v in os.environ.items() if k not in {'PYTHONPATH', 'PYTHONHOME'}})
    fixture.process.stdin.reconfigure(newline='\n')
    process = job = output = None
    sampler_stop = Event(); sampler = None
    measures, actions, checks, cleanup, resource_samples = [], [], [], [], []
    result = {'status': 'RUNNING', 'lane': 'COMPLETE_PACKAGED_MEDIADOCK_EXE' if args.lane == 'packaged'
        else 'SOURCE_GUI_WITH_PACKAGED_HOST', 'baseline': args.baseline,
        'candidate': candidate.name, 'gui_sha256': args.gui_sha256, 'host_sha256': args.host_sha256,
        'data_root': str(data), 'NETWORK_FIELD_VALIDATION': 'PARTIAL'}
    result['theme'] = args.theme
    result['requested_stress_seconds'] = args.seconds
    result['payload_scale'] = args.payload_scale
    result['measurement_scripts'] = [{'path': name, 'sha256': digest(ROOT/'scripts'/name)} for name in (
        'verify_btux_rc8_stress.py','btux_rc8_fixture.py','rc8_native_ui.ps1','rc8_profile_gui.py','rc8_windows_observation.py')]
    if args.recovery_gate:
        result['measurement_scripts'].append({'path': 'rc9_recovery_gate.py', 'sha256': digest(ROOT/'scripts/rc9_recovery_gate.py')})
        result['gate'] = 'RC9_C1_NORMAL_EXIT_RECOVERY'
    result['source_snapshot'] = [{'path': str(path.relative_to(ROOT)), 'sha256': digest(path)} for path in
        sorted((ROOT/'src').rglob('*')) if path.is_file() and path.suffix in {'.py','.qml'}]
    lock_thread = None
    def save():
        (work/'result.json').write_text(json.dumps({**result, 'checks': checks, 'actions': actions,
            'window_samples': measures[-12000:], 'resources': resource_samples[-1200:], 'cleanup': cleanup}, indent=2), encoding='utf-8')
    def tasks():
        connection = sqlite3.connect((data/'mediadock.db').as_uri()+'?mode=ro', uri=True, timeout=.5)
        try:
            connection.row_factory = sqlite3.Row
            return [dict(r) for r in connection.execute('SELECT id,status,engine,queue_kind,downloaded_bytes,error_code FROM tasks')]
        finally:
            connection.close()
    def runtime(kind):
        connection = sqlite3.connect((data/'mediadock.db').as_uri()+'?mode=ro',uri=True,timeout=.5)
        try:
            connection.row_factory = sqlite3.Row
            rows = connection.execute('SELECT id,status,downloaded_bytes,raw_options_json FROM tasks WHERE queue_kind=?',(kind,))
            return {r['id']:{'status':r['status'],'bytes':r['downloaded_bytes'],
                'options':json.loads(r['raw_options_json'])['bt' if kind=='bt' else 'file_transfer']} for r in rows}
        finally:
            connection.close()
    def until(predicate, seconds=45):
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(.1)
        raise TimeoutError('Owned stress condition deadline')
    def main_window():
        return next((row for row in windows(job)[1] if '全局设置' not in row[2]), None)
    count = 0
    def action(request, *, settings=False):
        nonlocal count
        row = until(lambda: next((r for r in windows(job)[1] if ('全局设置' in r[2]) == settings), None))
        count += 1
        path = work / f'ui{count:04d}.request.json'
        path.write_text(json.dumps(request), encoding='utf-8')
        with owned_window(job, row[0], row[1]) as identity:
            ui_env = dict(os.environ, PSModulePath=str(Path(os.environ['SYSTEMROOT'])/'System32/WindowsPowerShell/v1.0/Modules'))
            try:
                done = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                    str(ROOT/'scripts/rc8_native_ui.ps1'), '-WindowHandle', str(row[0]), '-ProcessId', str(row[1]),
                    '-CreationTime', str(identity['creation']), '-Request', str(path)], capture_output=True,
                    encoding='utf-8', env=ui_env, timeout=25, creationflags=subprocess.CREATE_NO_WINDOW)
            except subprocess.TimeoutExpired as error:
                for suffix, captured in (('stdout', error.stdout), ('stderr', error.stderr)):
                    value = captured.decode('utf-8', errors='replace') if isinstance(captured, bytes) else captured or ''
                    (work/f'ui{count:04d}.{suffix}').write_text(value, encoding='utf-8')
                raise
        # Helper output is an explicit ID/timing projection without value/help text/URLs.
        (work/f'ui{count:04d}.stdout').write_text(done.stdout, encoding='utf-8')
        (work/f'ui{count:04d}.stderr').write_text(done.stderr, encoding='utf-8')
        done.check_returncode()
        receipt = json.loads(done.stdout)
        actions.append({'at': time.monotonic(), 'action': request['action'], 'target': request.get('id_suffix', request.get('name')),
                        'uia_total_ms': receipt['uia_total_ms'], 'find_ms': receipt['find_ms'],
                        'invoke_attempts':receipt['invoke_attempts'],'invoke_calls':receipt['invoke_calls'],
                        'second_blocked':receipt['second_blocked'],
                        'stale_snapshot_nodes':receipt.get('stale_nodes',0)})
        return receipt
    def snapshot():
        for retry in range(3):
            try:
                return action({'action':'snapshot'})
            except subprocess.CalledProcessError as error:
                details = (work/f'ui{count:04d}.stderr').read_text(encoding='utf-8')
                if retry == 2 or 'ElementNotAvailableException' not in details:
                    raise
                result.setdefault('snapshot_retries',[]).append({'request':count,'reason':'ElementNotAvailableException','read_only':True})
                time.sleep(.1)
    def set_cap(cap):
        action({'action':'invoke','id_suffix':'settingsEntry'})
        action({'action':'scroll_settings'}, settings=True)
        capture('settings-'+args.theme+'-cap-'+str(cap), settings=True)
        action({'action':'number','id_suffix':'btConcurrency','value':cap},settings=True)
        action({'action':'invoke','id_suffix':'settingsSave'},settings=True)
        until(lambda: json.loads((data/'settings.json').read_text(encoding='utf-8'))['queue']['bt'] == cap)
    def capture(name, *, settings=False):
        row = until(lambda: next((r for r in windows(job)[1] if ('全局设置' in r[2]) == settings), None))
        ui(job,row[0],row[1],work,{'action':'capture','path':str(work/(name+'.png'))},'capture'+name)
    def close_gui():
        nonlocal process, job, output, sampler
        if job is None:
            return
        errors = []
        try:
            user, found = windows(job)
            for hwnd, pid, _ in sorted(found, key=lambda r: '全局设置' not in r[2]):
                with owned_window(job, hwnd, pid):
                    if not user.PostMessageW(hwnd, 0x10, 0, 0):
                        raise ctypes.WinError(ctypes.get_last_error())
            code = process.wait(timeout=35)
            cleaned = finish_job(job, process, False)
            cleanup.append({'gui_exit': code, **cleaned})
            if args.lane == 'source' and code == 0:
                # The owning process has exited. Preserve its last observation
                # before the second source GUI can overwrite profile.json.
                saved_profile = work/f'profile-gui{len(cleanup)-1}.json'
                shutil.copyfile(work/'profile.json', saved_profile)
                json.loads(saved_profile.read_text(encoding='utf-8'))
                result.setdefault('source_profiles', []).append({'path':saved_profile.name,
                    'sha256':digest(saved_profile)})
        except Exception as error:
            errors.append(type(error).__name__)
        finally:
            sampler_stop.set()
            if sampler:
                sampler.join(3); sampler = None
            try:
                if process.poll() is None or job_pids(job):
                    cleanup.append({'failure_cleanup': finish_job(job, process, True)})
            except Exception as error:
                errors.append(type(error).__name__)
            try: job.close()
            except Exception as error: errors.append(type(error).__name__)
            try: process.wait(timeout=10)
            except Exception as error: errors.append(type(error).__name__)
            try: output.close()
            except Exception as error: errors.append(type(error).__name__)
            if errors: cleanup.append({'cleanup_errors':errors})
            process = job = output = None
        if errors: raise RuntimeError('Owned GUI cleanup failed')
    try:
        fixture.process.stdin.write('GO\n'); fixture.process.stdin.flush()
        demo = fixture.until(lambda e: e['event'] == 'ready', timeout=90)
        result['fixture'] = demo['stress']
        db = Database(data/'mediadock.db')
        queue = DownloadCoordinator(db, restore=False, policy={**RECOMMENDED, 'bt': 3})
        owner = BtProcess([str(host)], data, component_directory=host.parent)
        bt_ids = []
        try:
            for record in [*demo['seasons']]:
                identity = str(uuid4())
                owner.add_converged('preview', identity, 1, {'network': 'loopback', 'profile': default_profile(), 'path': record['path'], 'magnet': ''})
                metadata = until(lambda: owner.request('status', identity, 1).get('metadata'))
                assert metadata['hashes']['v1'] == record['info_hash'] and digest(record['path']) == record['metainfo_sha256']
                task = make_bt_task(metadata, str(data/'bt'), [0 if f.get('pad') else 4 for f in metadata['files']], 'loopback')
                task['status'] = 'paused'
                bt_ids.append(queue.enqueue(task)['id'])
                owner.stop_converged(identity, 1)
            assert len(queue.get_task(bt_ids[0])['raw_options']['bt']['files']) == 47
            assert len(queue.get_task(bt_ids[0])['raw_options']['bt']['trackers']['original']) >= 164
        finally:
            owner.close()
        ordinary = make_file_task(demo['base']+'/ordinary.bin', str(data/'http'), 'owned.bin', connections=1, expected_sha256=demo['ordinary_sha256'])
        ordinary['status'] = 'paused'
        http_id = queue.enqueue(ordinary)['id']
        video = DownloadTask(url=demo['base']+'/media.mp4', title='自有视频压力数据', status='paused',
            output_path=str(data/'video'), container='mp4', cookie_mode='none', proxy_mode='direct',
            raw_options={'archive_enabled': False, 'custom_format': '', 'proxy_url': ''})
        video_id = queue.enqueue(video)['id']
        checks.append({'setup': 'PASS', 'task_count': 6, 'zero_content_before_start':
            all(t['downloaded_bytes'] == 0 for t in tasks())})
        del queue, db
        env = dict(os.environ)
        for key in ('QT_QPA_PLATFORM', 'PYTHONHOME', 'PYTHONPATH', 'MEDIADOCK_BT_HOST', 'MEDIADOCK_BT_PYTHON', 'MEDIADOCK_PROJECT_ROOT'):
            env.pop(key, None)
        env['MEDIADOCK_DATA_DIR'] = str(data)
        env['QML_DISK_CACHE_PATH'] = str(work / 'qmlcache')
        if args.lane == 'source':
            env.update(MEDIADOCK_PROJECT_ROOT=str(ROOT), MEDIADOCK_BT_HOST=str(host), RC8_PROFILE_ROOT=str(work))
            command = [str(ROOT/'.venv/Scripts/python.exe'), '-B', str(ROOT/'scripts/rc8_profile_gui.py')]
        else:
            command = [str(gui)]
        def launch():
            nonlocal process, job, output, sampler
            sampler_stop.clear()
            process, job, output = start_owned(command, ROOT, env, work/f'gui{len(cleanup)}.log')
            hwnd, pid, _ = until(main_window, 90)
            with owned_window(job, hwnd, pid) as identity:
                result.setdefault('gui_processes', []).append(identity)
            user = ctypes.WinDLL('user32', use_last_error=True)
            user.SendMessageTimeoutW.argtypes = [wintypes.HWND,wintypes.UINT,ctypes.c_size_t,ctypes.c_ssize_t,wintypes.UINT,wintypes.UINT,ctypes.POINTER(ctypes.c_size_t)]
            user.SendMessageTimeoutW.restype = ctypes.c_ssize_t
            user.IsHungAppWindow.argtypes = [wintypes.HWND]; user.IsHungAppWindow.restype = wintypes.BOOL
            user.IsWindow.argtypes = [wintypes.HWND]; user.IsWindow.restype = wintypes.BOOL
            def sample():
                kernel, handle, _ = process_handle(pid)
                previous = 0
                try:
                    while not sampler_stop.wait(.1):
                        if kernel.WaitForSingleObject(handle,0) != 258 or not user.IsWindow(hwnd):
                            break  # Normal destruction is not an unresponsive GUI.
                        response = ctypes.c_size_t()
                        start = time.monotonic()
                        ok = user.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, 500, ctypes.byref(response))
                        if not ok and not user.IsWindow(hwnd):
                            break
                        measures.append({'at': start, 'wm_null_ms': round((time.monotonic()-start)*1000, 3),
                            'responded': bool(ok), 'hung': bool(user.IsHungAppWindow(hwnd))})
                        if start-previous >= 1 and kernel.WaitForSingleObject(handle,0) == 258:
                            resource_samples.append({'at':start,**resources(kernel,handle,pid)})
                            previous = start
                except Exception as error:
                    result['sampler_error'] = type(error).__name__
                finally:
                    kernel.CloseHandle(handle)
            sampler = Thread(target=sample, daemon=True, name='rc8-window-probe'); sampler.start()
        launch()
        snapshot()
        if args.recovery_gate:
            from rc9_recovery_gate import run_gate
            run_gate(data=data, work=work, demo=demo, bt_ids=bt_ids, http_id=http_id, video_id=video_id,
                args=args, action=action, capture=capture, close_gui=close_gui, launch=launch,
                until=until, tasks=tasks, digest=digest, checks=checks, result=result)
            delay = [r['wm_null_ms'] for r in measures]
            result['response_ms'] = {'p50': percentile(delay,.5), 'p95': percentile(delay,.95),
                'p99': percentile(delay,.99), 'max': max(delay)}
            result['hung_count'] = sum(r['hung'] for r in measures)
            result['timeout_count'] = sum(not r['responded'] for r in measures)
            assert not result['hung_count'] and not result['timeout_count']
            result['status'] = 'CHECKS_PASS_PENDING_CLEANUP'
            return
        if args.geometry_only:
            action({'action':'geometry'})
            for kind in ('http', 'video', 'bt'):
                action({'action':'invoke', 'id_suffix':kind+'WorkspaceEntry'})
            action({'action':'geometry'})
            action({'action':'range_probe'})
            action({'action':'geometry'})
            close_gui()
            result['status'] = 'GEOMETRY_CHECKS_PENDING_CLEANUP'
            return
        # Establish the user's three-engine scene before adding the remaining
        # BT concurrency load; retain all six tasks and the 167-Tracker torrent.
        for kind, identities in (('http', [http_id]), ('video', [video_id]), ('bt', [bt_ids[0]])):
            action({'action':'invoke', 'id_suffix':kind+'WorkspaceEntry'})
            for identity in identities:
                action({'action':'invoke', 'id_suffix':'taskPrimaryAction', 'task_id':identity, 'queue_kind':kind})
        until(lambda: all(next(t for t in tasks() if t['id']==i)['downloaded_bytes'] > 16384 for i in (bt_ids[0],http_id,video_id)), 60)
        began = time.monotonic(); first = {t['id']:t['downloaded_bytes'] for t in tasks()}
        result['overlap_started'] = began
        overlap_ids = {'bt':bt_ids[0], 'http':http_id, 'video':video_id}
        previous_overlap = {kind:first[identity] for kind,identity in overlap_ids.items()}
        overlap_samples = []
        cycle = 0; lock_started = Event()
        while time.monotonic()-began < args.seconds:
            action({'action':'invoke','id_suffix':'btWorkspaceEntry'})
            action({'action':'invoke','id_suffix':'taskSettingsButton','task_id':bt_ids[0], 'queue_kind':'bt'})
            action({'action':'invoke','name':'Tracker'})
            snap = snapshot()
            rows = [n for n in snap['nodes'] if '.trackerRow_' in n['id'] and not n['offscreen']]
            assert rows, 'Real Tracker delegates required'
            if cycle == 0:
                capture('trackers-'+args.theme)
            clicked = action({'action':'select_tracker'})
            clicked_id = clicked['nodes'][0]['tracker_id']
            selected = snapshot()
            assert any(n['id'].endswith('.trackerEdit') and n['enabled'] for n in selected['nodes']), 'Actual Tracker row selection required'
            assert any(n['id'].endswith('.'+clicked_id) and n.get('selected') is True for n in selected['nodes']), 'Stable Tracker identity selection required'
            if cycle == 0:
                capture('trackers-selected-'+args.theme)
            action({'action':'scroll','id_suffix':'trackerList','delta':-960})
            action({'action':'invoke','id_suffix':'trackerSort'})
            action({'action':'invoke','name':'文件'})
            action({'action':'invoke','name':'BT'})
            action({'action':'double_invoke','name':'关闭'})
            for kind in ('http','video','bt'):
                action({'action':'invoke','id_suffix':kind+'WorkspaceEntry'})
            cycle += 1
            if cycle == 2:
                for identity in bt_ids[1:]:
                    action({'action':'invoke', 'id_suffix':'taskPrimaryAction', 'task_id':identity, 'queue_kind':'bt'})
                until(lambda: sum(t['status'] in {'starting','downloading','analyzing','seeding'} for t in tasks() if t['queue_kind']=='bt') == 3)
                set_cap(4)
                until(lambda: sum(t['status'] in {'starting','downloading','analyzing','seeding'} for t in tasks() if t['queue_kind']=='bt') == 4)
                original_writers = runtime('bt')
                set_cap(3)
                def preserved_writers():
                    current = runtime('bt')
                    for identity in bt_ids:
                        before, after = original_writers[identity], current[identity]
                        assert after['options']['attempt'] == before['options']['attempt']
                        assert after['options']['profile']['generation'] == before['options']['profile']['generation']
                        assert after['status'] in {'starting','downloading','seeding'}
                    return current if all(current[i]['bytes'] > original_writers[i]['bytes'] for i in bt_ids) else None
                preserved = until(preserved_writers)
                checks.append({'bt_cap_3_4_3':'PASS','original_writers':{i:{'attempt':r['options']['attempt'],
                    'profile_generation':r['options']['profile']['generation'],
                    'byte_growth':r['bytes']-original_writers[i]['bytes']} for i,r in preserved.items()}})
                action({'action':'invoke','id_suffix':'httpWorkspaceEntry'})
                http_before = runtime('http')[http_id]
                action({'action':'invoke','id_suffix':'taskPrimaryAction','task_id':http_id,'queue_kind':'http'})
                action({'action':'invoke','id_suffix':'taskSettingsButton','task_id':http_id,'queue_kind':'http'})
                until(lambda: any(n['id'].endswith('.httpTaskSettingsSave') and n['enabled'] for n in snapshot()['nodes']))
                action({'action':'invoke','name':'关闭'})
                repeat = action({'action':'double_invoke','id_suffix':'taskPrimaryAction','task_id':http_id,'queue_kind':'http'})
                assert repeat['invoke_attempts']==2 and repeat['invoke_calls'] in {1,2}
                assert repeat['invoke_calls']==2 or repeat['second_blocked'] in {'disabled','stale'}
                # PrimaryAction changes from Resume to Pause. Two real clicks
                # may pause the new attempt; inspect the actual state and wait
                # for a positive stop before explicitly recovering that scene.
                action({'action':'invoke','id_suffix':'taskSettingsButton','task_id':http_id,'queue_kind':'http'})
                def settled_http():
                    status = next(t for t in tasks() if t['id']==http_id)['status']
                    if status == 'downloading':
                        return 'downloading'
                    return 'stopped' if any(n['id'].endswith('.httpTaskSettingsSave') and n['enabled'] for n in snapshot()['nodes']) else None
                settled = until(settled_http)
                action({'action':'invoke','name':'关闭'})
                if settled == 'stopped':
                    action({'action':'invoke','id_suffix':'taskPrimaryAction','task_id':http_id,'queue_kind':'http'})
                until(lambda: next(t for t in tasks() if t['id']==http_id)['status'] == 'downloading')
                http_after = runtime('http')[http_id]
                assert http_after['options']['gid'] == http_before['options']['gid']
                delta = http_after['options']['attempt']-http_before['options']['attempt']
                assert 1 <= delta <= 2
                checks.append({'http_pause_resume_during_bt':'PASS','rapid_primary_click':{
                    'attempted':repeat['invoke_attempts'],'invoked':repeat['invoke_calls'],
                    'second_blocked':repeat['second_blocked'],'settled_state':settled,'attempt_delta':delta,
                    'same_gid_sha256':hashlib.sha256(http_after['options']['gid'].encode()).hexdigest()}})
            if args.db_lock and cycle == 2:
                def contend():
                    connection = None
                    try:
                        connection = sqlite3.connect(data/'mediadock.db', timeout=2)
                        connection.execute('BEGIN IMMEDIATE')
                        lock_started.set()
                        # Directed, owned lock control. Normal-load samples stay separately identifiable.
                        Event().wait(8)
                    except Exception as error:
                        result['owned_db_lock_error'] = type(error).__name__
                    finally:
                        if connection:
                            for release in (connection.rollback,connection.close):
                                try: release()
                                except Exception as error:
                                    result.setdefault('owned_db_lock_release_errors',[]).append(type(error).__name__)
                        result['owned_db_lock_released_at'] = time.monotonic()
                lock_thread = Thread(target=contend, name='rc8-owned-lock-control'); lock_thread.start()
                if not lock_started.wait(3): raise RuntimeError('Lock control not established')
                result['owned_db_lock_at'] = time.monotonic()
            def growing_overlap():
                current = {task['id']:task for task in tasks()}
                if all(current[identity]['status']=='downloading' and
                       current[identity]['downloaded_bytes'] > previous_overlap[kind]
                       for kind,identity in overlap_ids.items()):
                    return {kind:current[identity]['downloaded_bytes'] for kind,identity in overlap_ids.items()}
                return None
            current_overlap = until(growing_overlap)
            overlap_samples.append({'cycle':cycle, 'at':time.monotonic(),
                'growth':{kind:current_overlap[kind]-previous_overlap[kind] for kind in overlap_ids},
                'bytes':current_overlap, 'all_three_downloading':True})
            previous_overlap = current_overlap
            result['overlap_samples'] = overlap_samples
            save()
        after = {t['id']:t['downloaded_bytes'] for t in tasks()}
        checks.append({'actual_three_engine_growth': {i:after[i]-first[i] for i in (bt_ids[0],http_id,video_id)}, 'cycles':cycle})
        assert all(after[i] > first[i] for i in (bt_ids[0],http_id,video_id))
        close_gui()
        before = {t['id']:t['downloaded_bytes'] for t in tasks()}
        launch(); snapshot()
        reopened = tasks()
        assert {t['id'] for t in reopened} == set(before)
        assert all(t['downloaded_bytes'] == before[t['id']] and t['status'] in {'paused','completed'} for t in reopened)
        checks.append({'same_database_reopen': 'PASS', 'automatic_restart': False})
        if args.complete:
            # Raise only the rate of our owned BT fixture; product configuration
            # still goes through visible Settings and native revision ACK.
            action({'action':'invoke','id_suffix':'settingsEntry'})
            action({'action':'invoke','name':'BT / Magnet'},settings=True)
            action({'action':'number','id_suffix':'settingsbtDownloadLimit','value':0},settings=True)
            action({'action':'invoke','id_suffix':'settingsSave'},settings=True)
            for kind, identities in (('http',[http_id]),('video',[video_id]),('bt',bt_ids)):
                action({'action':'invoke','id_suffix':kind+'WorkspaceEntry'})
                for identity in identities:
                    task = next(t for t in tasks() if t['id']==identity)
                    if task['status'] == 'paused':
                        action({'action':'invoke','id_suffix':'taskPrimaryAction','task_id':identity,'queue_kind':kind})
            until(lambda: all(t['status']=='completed' for t in tasks()), 480)
            connection = sqlite3.connect((data/'mediadock.db').as_uri()+'?mode=ro',uri=True)
            connection.row_factory = sqlite3.Row
            try:
                records = {r['id']:dict(r) for r in connection.execute('SELECT id,raw_options_json,final_filepath FROM tasks')}
            finally:
                connection.close()
            for identity, record in zip(bt_ids,demo['seasons']):
                root = Path(json.loads(records[identity]['raw_options_json'])['bt']['root'])
                for name, expected in record['sha256'].items():
                    target = root/name
                    assert target.resolve(strict=True).is_relative_to(data.resolve()) and digest(target)==expected
            assert digest(records[http_id]['final_filepath']) == demo['ordinary_sha256']
            assert digest(records[video_id]['final_filepath']) == demo['media_sha256']
            checks.append({'all_outputs_sha256':'PASS','bt_files':sum(len(r['sha256']) for r in demo['seasons']),
                           'http':'PASS','video':'PASS','resume_after_reopen':'PASS'})
        close_gui()
        delay = [r['wm_null_ms'] for r in measures]
        result['response_ms'] = {'p50':percentile(delay,.5), 'p95':percentile(delay,.95), 'p99':percentile(delay,.99), 'max':max(delay)}
        result['hung_count'] = sum(r['hung'] for r in measures)
        result['timeout_count'] = sum(not r['responded'] for r in measures)
        result['status'] = 'BASELINE_CHECKS_PENDING_CLEANUP' if args.baseline else 'CHECKS_PASS_PENDING_CLEANUP'
        if not args.baseline:
            assert not result['hung_count'] and not result['timeout_count'], 'GUI must respond throughout real load and owned lock control'
    except Exception as error:
        result.update(status='FAIL', error_type=type(error).__name__, error=str(error))
        if job:
            try:
                capture('failure-scene')
                result['failure_scene'] = 'failure-scene.png'
            except Exception as observation_error:
                result['failure_scene_error'] = type(observation_error).__name__
        raise
    finally:
        if lock_thread:
            lock_thread.join(12)
            result['owned_db_lock_thread_exited'] = not lock_thread.is_alive()
        if job:
            try: close_gui()
            except Exception as error: cleanup.append({'close_error':type(error).__name__})
        try:
            if fixture.process.poll() is None:
                fixture.send(op='stop')
                fixture.process.stdin.close()
                fixture.process.wait(timeout=10)
            result['fixture_exit'] = fixture.process.returncode
            result['fixture_cleanup'] = finish_job(fixture.job,fixture.process,False)
            result['fixture_job_pids_before_close'] = sorted(job_pids(fixture.job))
            fixture.close()
            result['fixture_exit'] = fixture.process.returncode
        except Exception as error:
            result['fixture_cleanup_error'] = type(error).__name__
            # Owned fixture diagnostics only; scrub URI substrings even here.
            result['fixture_error_tail'] = re.sub(r'(?i)\b(?:https?|udp|wss)://\S+','[URI redacted]',str(error))[-2048:]
            try: fixture.close()
            except Exception as error: result['fixture_final_cleanup_error'] = type(error).__name__
        clean = bool(cleanup) and all(c.get('gui_exit') == 0 and not c.get('terminated')
            and c.get('active_after_cleanup') == 0 and c.get('active_before_cleanup') == 0 for c in cleanup)
        clean = clean and result.get('fixture_exit') == 0 and not result.get('fixture_cleanup',{}).get('terminated',True)
        clean = clean and not any(result.get(key) for key in ('fixture_cleanup_error','fixture_final_cleanup_error','sampler_error','owned_db_lock_error','owned_db_lock_release_errors'))
        scripts_unchanged = all(digest(ROOT/'scripts'/record['path']) == record['sha256']
            for record in result['measurement_scripts'])
        result['measurement_scripts_unchanged'] = scripts_unchanged
        clean = clean and scripts_unchanged
        if lock_thread:
            clean = clean and result.get('owned_db_lock_thread_exited') is True and 'owned_db_lock_released_at' in result
        if result['status'] in {'CHECKS_PASS_PENDING_CLEANUP','BASELINE_CHECKS_PENDING_CLEANUP','GEOMETRY_CHECKS_PENDING_CLEANUP'}:
            success = 'GEOMETRY_MEASURED' if args.geometry_only else 'BASELINE_MEASURED' if args.baseline else 'PASS'
            result['status'] = success if clean else 'FAIL'
        save()
        if (args.geometry_only or args.recovery_gate) and result['status'] == 'FAIL':
            raise RuntimeError('Owned GUI observation or cleanup failed')
        if args.recovery_gate:
            print(json.dumps({'status': result['status'], 'evidence': str(work/'result.json')}), flush=True)
    print(json.dumps({'status':result['status'],'evidence':str(work/'result.json')}), flush=True)
    if result['status'] == 'FAIL':
        raise RuntimeError('Stress failed; retained receipt is authoritative')


if __name__ == '__main__':
    main()
