"""Bounded owned source-GUI accessibility capability probe, never an acceptance gate."""
import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'src')]
from verify_btux_rc3_package import start_owned, job_pids
from verify_bt_public import finish_job
from bt_demo import process_handle


def windows(job):
    user = ctypes.WinDLL('user32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, ctypes.c_ssize_t)
    user.EnumWindows.argtypes = [callback_type, ctypes.c_ssize_t]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    owned = job_pids(job); found = []
    @callback_type
    def collect(hwnd, _):
        pid = wintypes.DWORD(); user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in owned and user.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(1024); user.GetWindowTextW(hwnd, title, len(title))
            if title.value.startswith('MediaDock'):
                found.append((int(hwnd), pid.value, title.value))
        return True
    if not user.EnumWindows(collect, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return user, found


@contextmanager
def owned_window(job, hwnd, pid):
    kernel, handle, creation = process_handle(pid)
    try:
        user, found = windows(job)
        if kernel.WaitForSingleObject(handle, 0) != 258 or not any(row[:2] == (hwnd, pid) for row in found):
            raise RuntimeError('Owned window/process changed before action')
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        image = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(image))
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        yield {'pid': pid, 'creation': creation, 'image': image.value}
    finally:
        kernel.CloseHandle(handle)


def ui(job, hwnd, pid, work, request, name):
    path = work / (name + '.request.json')
    with path.open('x', encoding='utf-8') as stream:
        json.dump(request, stream)
    with owned_window(job, hwnd, pid) as identity:
        completed = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
            str(ROOT / 'scripts/rc4_native_ui.ps1'), '-WindowHandle', str(hwnd), '-ProcessId', str(pid), '-CreationTime', str(identity['creation']), '-Request', str(path)],
            capture_output=True, encoding='utf-8', errors='strict', timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    (work / (name + '.stdout')).write_text(completed.stdout, encoding='utf-8')
    (work / (name + '.stderr')).write_text(completed.stderr, encoding='utf-8')
    completed.check_returncode()
    return json.loads(completed.stdout)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--id', required=True); args = parser.parse_args()
    if not args.id.isalnum(): raise ValueError('Fresh probe ID required')
    work = ROOT / '.cache/btux' / args.id; work.mkdir()
    env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'), MEDIADOCK_PROJECT_ROOT=str(ROOT), MEDIADOCK_DATA_DIR=str(work / 'data'))
    env.pop('QT_QPA_PLATFORM', None)
    process, job, output = start_owned([str(ROOT / '.venv/Scripts/python.exe'), '-B', '-m', 'mediadock.main'], ROOT, env, work / 'gui.log')
    try:
        deadline = time.monotonic() + 25
        found = []
        while time.monotonic() < deadline and not found:
            user, found = windows(job); time.sleep(.1)
        if len(found) != 1: raise RuntimeError('Owned GUI window not found')
        hwnd, pid, _ = found[0]
        data = ui(job, hwnd, pid, work, {'action': 'snapshot'}, 'main')
        print(json.dumps(data, ensure_ascii=True), flush=True)
        ui(job, hwnd, pid, work, {'action': 'invoke', 'name': '设置'}, 'settings-invoke')
        deadline = time.monotonic() + 5
        settings = []
        while time.monotonic() < deadline and not settings:
            user, found = windows(job); settings = [row for row in found if '全局设置' in row[2]]; time.sleep(.1)
        if len(settings) != 1: raise RuntimeError('Owned Settings window missing')
        data = ui(job, settings[0][0], settings[0][1], work, {'action': 'snapshot'}, 'settings')
        print(json.dumps(data, ensure_ascii=True), flush=True)
    finally:
        cleanup = {}; failures = []
        try:
            user, found = windows(job)
            for hwnd, pid, _ in sorted(found, key=lambda row: '全局设置' not in row[2]):
                with owned_window(job, hwnd, pid):
                    if not user.PostMessageW(hwnd, 0x10, 0, 0):
                        raise ctypes.WinError(ctypes.get_last_error())
            try: process.wait(timeout=15)
            except subprocess.TimeoutExpired: pass
        except Exception as error:
            failures.append(type(error).__name__ + ': ' + str(error))
        try:
            cleanup = finish_job(job, process, process.poll() is None)
        except Exception as error:
            failures.append(type(error).__name__ + ': ' + str(error))
        finally:
            try:
                job.close()
                process.wait(timeout=10)
            finally:
                output.close()
                (work / 'cleanup.json').write_text(json.dumps({**cleanup, 'cleanup_errors': failures}, indent=2), encoding='utf-8')


if __name__ == '__main__': main()
