"""Local demo receipts and Windows-owned listener discovery; never a product API."""
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
from uuid import uuid4


def run_child(command, cwd, timeout):
    import subprocess
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    from mediadock.services.owned_process_job import OwnedProcessJob
    process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        job = OwnedProcessJob(process)
    except Exception:
        process.kill()
        process.wait(timeout=10)
        raise
    try:
        return process.wait(timeout=timeout)
    finally:
        job.close()
        process.wait(timeout=10)


def atomic_json(path, value):
    atomic_bytes(path, json.dumps(value, indent=2).encode('utf-8'))


def atomic_bytes(path, data):
    temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def listeners(pid):
    api = ctypes.WinDLL('iphlpapi', use_last_error=True)
    fn = api.GetExtendedTcpTable
    fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
                   wintypes.ULONG, ctypes.c_int, wintypes.ULONG]
    fn.restype = wintypes.DWORD
    size = wintypes.DWORD()
    code = fn(None, ctypes.byref(size), False, 2, 3, 0)
    if code not in (0, 122):
        raise OSError(code, 'Cannot read owned TCP listeners')
    for _ in range(3):
        data = ctypes.create_string_buffer(size.value)
        code = fn(data, ctypes.byref(size), False, 2, 3, 0)
        if code == 122:
            continue
        if code:
            raise OSError(code, 'Cannot read owned TCP listeners')
        count = struct.unpack_from('<I', data.raw)[0]
        rows = []
        for index in range(count):
            state, address, port, _, _, owner = struct.unpack_from('<6I', data.raw, 4 + index * 24)
            if owner == pid and state == 2:
                rows.append((socket.inet_ntoa(struct.pack('<I', address)), socket.ntohs(port & 65535)))
        return rows
    raise RuntimeError('TCP listener table kept changing')


def child_host(gui_pid, host_path):
    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD),
                    ('pid', wintypes.DWORD), ('heap', ctypes.c_size_t), ('module', wintypes.DWORD),
                    ('threads', wintypes.DWORD), ('parent', wintypes.DWORD),
                    ('priority', wintypes.LONG), ('flags', wintypes.DWORD), ('exe', wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    rows = {}
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(handle, ctypes.byref(entry))
        while more:
            rows[entry.pid] = (entry.parent, entry.exe)
            more = kernel.Process32NextW(handle, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(handle)
    candidates = []
    from bt_demo import process_handle
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    for pid, (_, name) in rows.items():
        if name.casefold() != 'btenginehost.exe':
            continue
        parent = pid
        seen = set()
        while parent in rows and parent not in seen and parent != gui_pid:
            seen.add(parent)
            parent = rows[parent][0]
        if parent != gui_pid:
            continue
        api, process, creation = process_handle(pid)
        try:
            size = wintypes.DWORD(32768)
            image = ctypes.create_unicode_buffer(size.value)
            if not kernel.QueryFullProcessImageNameW(process, 0, image, ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())
            if Path(image.value).resolve() == Path(host_path).resolve() and api.WaitForSingleObject(process, 0) == 258:
                candidates.append((pid, creation))
        finally:
            api.CloseHandle(process)
    if len(candidates) != 1:
        raise RuntimeError('Start sharing one demo task in the demo GUI first')
    return candidates[0]
