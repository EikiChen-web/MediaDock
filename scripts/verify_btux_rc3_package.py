"""Read-only candidate check; bounded owned GUI/launcher lifecycle smoke."""
import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'src')]
from btux_demo import digest, package
from bt_demo import process_handle
from mediadock.services.owned_process_job import OwnedProcessJob
from mediadock.services.settings_service import SettingsService
from verify_bt_public import finish_job


def wait_for(reader, predicate, seconds=90):
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        try:
            last = reader()
        except (OSError, ValueError):
            last = None
        if last is not None and predicate(last):
            return last
        time.sleep(.1)
    raise TimeoutError('Owned smoke condition did not converge: ' + repr(last))


def start_owned(command, cwd, env, logfile, *, launcher=False):
    if launcher:
        bootstrap = (
            "import sys,runpy; assert sys.stdin.buffer.readline(4)==b'GO\\n'; "
            "sys.path[:0]=" + repr([str(ROOT / 'scripts'), str(ROOT / 'src'), str(ROOT / '.venv/Lib/site-packages')]) + "; "
            "sys.argv=" + repr(command) + "; runpy.run_path(sys.argv[0],run_name='__main__')"
        )
    else:
        bootstrap = (
            "import sys,subprocess; assert sys.stdin.buffer.readline(4)==b'GO\\n'; "
            "sys.exit(subprocess.call(" + repr(command) + ",stdin=subprocess.DEVNULL))"
        )
    output = logfile.open('xb')
    process = subprocess.Popen([str(ROOT / '.runtime/python/python.exe'), '-I', '-B', '-c', bootstrap],
                               cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=output, stderr=output,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        job = OwnedProcessJob(process)
    except BaseException:
        process.kill(); process.wait(timeout=10); output.close()
        raise
    try:
        process.stdin.write(b'GO\n'); process.stdin.flush(); process.stdin.close()
    except BaseException:
        job.close(); process.wait(timeout=10); output.close()
        raise
    return process, job, output


def job_pids(job):
    kernel = job.kernel
    kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    kernel.QueryInformationJobObject.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(65536)
    if not kernel.QueryInformationJobObject(job.handle, 3, buffer, len(buffer), None):
        raise ctypes.WinError(ctypes.get_last_error())
    assigned, count = struct.unpack_from('<II', buffer.raw)
    if count != assigned or count > (len(buffer) - 8) // ctypes.sizeof(ctypes.c_size_t):
        raise RuntimeError('Incomplete owned Job PID list')
    kind = '<Q' if ctypes.sizeof(ctypes.c_size_t) == 8 else '<I'
    return {struct.unpack_from(kind, buffer.raw, 8 + i * ctypes.sizeof(ctypes.c_size_t))[0] for i in range(count)}


def close_owned_gui(job, demo_work, candidate):
    user = ctypes.WinDLL('user32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, ctypes.c_ssize_t)
    user.EnumWindows.argtypes = [callback_type, ctypes.c_ssize_t]
    user.EnumWindows.restype = wintypes.BOOL
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.IsWindowVisible.restype = wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetWindowTextW.restype = ctypes.c_int
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetClassNameW.restype = ctypes.c_int
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    user.PostMessageW.restype = wintypes.BOOL
    def windows():
        owned = job_pids(job)
        found = []
        @callback_type
        def collect(hwnd, _):
            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in owned and user.IsWindowVisible(hwnd):
                title, name = ctypes.create_unicode_buffer(1024), ctypes.create_unicode_buffer(256)
                user.GetWindowTextW(hwnd, title, len(title)); user.GetClassNameW(hwnd, name, len(name))
                if title.value.startswith('MediaDock') and name.value.startswith('Qt'):
                    found.append((hwnd, pid.value, title.value, name.value))
            return True
        if not user.EnumWindows(collect, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return found
    found = wait_for(windows, lambda value: bool(value))
    if len(found) != 1:
        raise RuntimeError('Expected exactly one owned MediaDock Qt window')
    hwnd, pid, title, name = found[0]
    kernel, handle, creation = process_handle(pid)
    try:
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        buffer, length = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
        image = Path(buffer.value).resolve(strict=True)
        if image != (candidate / 'MediaDock.exe').resolve(strict=True) and not image.is_relative_to((demo_work / 'temp').resolve(strict=True)):
            raise RuntimeError('Qt window image is outside the bound candidate/owned demo temp')
        current_pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(current_pid))
        if current_pid.value != pid or pid not in job_pids(job) or kernel.WaitForSingleObject(handle, 0) != 258:
            raise RuntimeError('Owned GUI identity changed before normal close')
        if not user.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE; normal application shutdown
            raise ctypes.WinError(ctypes.get_last_error())
        return {'pid': pid, 'creation': creation, 'image': str(image), 'title': title, 'class': name, 'normal_close_requested': True}
    finally:
        kernel.CloseHandle(handle)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', required=True)
    parser.add_argument('--binding', required=True)
    parser.add_argument('--binding-sha256', required=True)
    args = parser.parse_args()
    if os.name != 'nt' or not re.fullmatch('[a-z0-9]{4,20}', args.id):
        raise ValueError('Windows and fresh alphanumeric evidence ID required')
    candidate = package(args.binding, args.binding_sha256)
    if '-RC3-' not in candidate.name:
        raise ValueError('RC3 candidate binding required')
    work = ROOT / '.cache/btux' / args.id
    work.mkdir()
    data, temp = work / 'data', work / 'temp'
    data.mkdir(); temp.mkdir(); (data / 'downloads').mkdir()
    settings = SettingsService(data / 'settings.json', defaults={'download_directory': str(data / 'downloads'), 'archive_directory': str(data / 'archives')})
    settings.set('tool_updates', {'check_on_startup': False, 'auto_install': False, 'frequency': 'daily', 'yt_dlp_channel': 'stable'})
    settings.set('archive_enabled', False); settings.save()
    env = dict(os.environ)
    for key in ('PYTHONHOME', 'PYTHONPATH', 'PYTHONPYCACHEPREFIX', 'QT_QPA_PLATFORM', 'MEDIADOCK_BT_HOST', 'MEDIADOCK_BT_PYTHON', 'MEDIADOCK_PROJECT_ROOT'):
        env.pop(key, None)
    env.update(MEDIADOCK_DATA_DIR=str(data), TEMP=str(temp), TMP=str(temp), PYTHONNOUSERSITE='1')
    result = {'status': 'RUNNING', 'candidate': str(candidate), 'binding_sha256': args.binding_sha256, 'human_verdict': 'NOT_EXECUTED'}
    process = job = output = None
    try:
        shot = work / 'packaged-main.png'
        process, job, output = start_owned([str(candidate / 'MediaDock.exe'), '--screenshot', str(shot)], candidate, env, work / 'screenshot.log')
        process.wait(timeout=180)
        cleanup = finish_job(job, process, False)
        result['screenshot'] = {'path': str(shot), 'bytes': shot.stat().st_size, 'sha256': digest(shot), 'exit': process.returncode, 'cleanup': cleanup}
        if process.returncode or cleanup['terminated'] or not shot.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'):
            raise RuntimeError('Packaged screenshot did not exit cleanly')
        job.close(); output.close(); process = job = output = None

        command = [str(ROOT / 'scripts/btux_human_launcher.py'), '--binding', str(Path(args.binding).resolve()), '--binding-sha256', args.binding_sha256]
        process, job, output = start_owned(command, ROOT, env, work / 'human-launcher.log', launcher=True)
        def demo_identity():
            value = (work / 'human-launcher.log').read_text(encoding='utf-8')
            match = re.search(r'^Demo ID: (rc3[0-9a-f]{10})$', value, re.MULTILINE)
            if process.poll() is not None:
                raise RuntimeError('Human coordinator exited before readiness')
            return match.group(1) if match else None
        demo_id = wait_for(demo_identity, lambda value: bool(value))
        demo_work = ROOT / '.cache/btux' / ('demo' + demo_id)
        def status():
            if process.poll() is not None:
                raise RuntimeError('Human coordinator exited unexpectedly')
            return json.loads((demo_work / 'status.json').read_text(encoding='utf-8'))
        first = wait_for(status, lambda value: value['state'] == 'running' and value['gui_running'])
        if first['pid'] != process.pid or len(first['launches']) != 1 or first['launches'][0]['command'] != [str(candidate / 'MediaDock.exe')]:
            raise RuntimeError('Demo/GUI command binding mismatch')
        human = demo_work / 'HUMAN-SANITY.txt'
        text = human.read_text(encoding='utf-8')
        checklist = text.split('Checklist:\n', 1)[1].split('\n\n', 1)[0].splitlines()
        if len(checklist) != 8 or any(not line.startswith(f'{i}. ') for i, line in enumerate(checklist, 1)):
            raise RuntimeError('RC3 human checklist must contain exactly eight checks')
        for label in ['MediaDock v0.3.0-beta2 RC3 HUMAN SANITY', *[f'Season-{i} {kind}:' for i in range(5) for kind in ('path', 'URL', 'Magnet')], 'Redirect torrent URL:', 'Actual fixture Tracker URL:', 'Tracker list source URL:', 'HTTP fixture URL:', 'Video fixture URL:', 'Private fixture:', '8. Pause', 'Human verdict: NOT_EXECUTED']:
            if label not in text:
                raise RuntimeError('Missing raw human sanity data: ' + label)
        if '\\u0026' in text or 'magnet:?' not in text or '&' not in text or args.binding_sha256 not in text:
            raise RuntimeError('Human sanity strings/binding mismatch')
        for filename, operation in (('REOPEN-GUI.cmd', 'gui'), ('STOP-DEMO.cmd', 'stop')):
            content = (demo_work / filename).read_text(encoding='utf-8')
            expected = f'"{ROOT / ".venv/Scripts/python.exe"}" -B "{ROOT / "scripts/btux_demo.py"}" {operation} --id "{demo_id}"'
            if expected not in content:
                raise RuntimeError('Same-ID companion command mismatch')
        result['human_data'] = {'path': str(human), 'bytes': human.stat().st_size, 'sha256': digest(human), 'demo_id': demo_id}
        result['normal_closes'] = [close_owned_gui(job, demo_work, candidate)]
        closed = wait_for(status, lambda value: not value['gui_running'] and value['launches'][0].get('exit') == 0)
        reopened = subprocess.run([str(ROOT / '.venv/Scripts/python.exe'), '-B', str(ROOT / 'scripts/btux_demo.py'), 'gui', '--id', demo_id], cwd=ROOT, env=env, capture_output=True, text=True, timeout=20, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        result['reopen_output'] = reopened.stdout
        second = wait_for(status, lambda value: len(value['launches']) == 2 and value['gui_running'])
        if second['data'] != first['data'] or second['launches'][1]['command'] != [str(candidate / 'MediaDock.exe')] or not (Path(second['data']) / 'mediadock.db').is_file():
            raise RuntimeError('Reopen did not use the same bound GUI/database')
        result['normal_closes'].append(close_owned_gui(job, demo_work, candidate))
        wait_for(status, lambda value: not value['gui_running'] and value['launches'][1].get('exit') == 0)
        stopped = subprocess.run([str(ROOT / '.venv/Scripts/python.exe'), '-B', str(ROOT / 'scripts/btux_demo.py'), 'stop', '--id', demo_id], cwd=ROOT, env=env, capture_output=True, text=True, timeout=25, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        result['stop_output'] = stopped.stdout
        process.wait(timeout=15)
        cleanup = finish_job(job, process, False)
        final = json.loads((demo_work / 'status.json').read_text(encoding='utf-8'))
        result.update(demo_final=final, launcher_exit=process.returncode, launcher_cleanup=cleanup)
        if process.returncode or cleanup['terminated'] or final['state'] != 'stopped' or final['cleanup_errors'] or final['forced_gui_cleanup'] or final['fixture_exit'] != 0:
            raise RuntimeError('Human coordinator lifecycle did not finish cleanly')
        package(args.binding, args.binding_sha256)
        result['status'] = 'PASS'
    except BaseException as error:
        result.update(status='FAIL', error_type=type(error).__name__, error=str(error))
        raise
    finally:
        if job is not None:
            try:
                result['final_cleanup'] = finish_job(job, process, process.poll() is None)
            finally:
                job.close()
        if output is not None:
            output.close()
        (work / 'result.json').write_text(json.dumps(result, indent=2, ensure_ascii=True) + '\n', encoding='utf-8')
    print(json.dumps({'status': result['status'], 'evidence': str(work / 'result.json'), 'human_verdict': 'NOT_EXECUTED'}))


if __name__ == '__main__':
    main()
