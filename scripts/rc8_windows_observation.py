"""Read-only Windows metrics for an already identity-bound owned process."""
import ctypes
from ctypes import wintypes


class ThreadEntry(ctypes.Structure):
    _fields_ = [('size',wintypes.DWORD),('usage',wintypes.DWORD),('thread',wintypes.DWORD),
                ('owner',wintypes.DWORD),('base',wintypes.LONG),('delta',wintypes.LONG),('flags',wintypes.DWORD)]


def thread_ids(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD,wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Thread32First.argtypes = [wintypes.HANDLE,ctypes.POINTER(ThreadEntry)]
    kernel.Thread32Next.argtypes = [wintypes.HANDLE,ctypes.POINTER(ThreadEntry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(4,0)
    if snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = ThreadEntry(); entry.size = ctypes.sizeof(entry)
        present = kernel.Thread32First(snapshot,ctypes.byref(entry))
        found = []
        while present:
            if entry.owner == pid:
                found.append(entry.thread)
            entry.size = ctypes.sizeof(entry)
            present = kernel.Thread32Next(snapshot,ctypes.byref(entry))
        return found
    finally:
        kernel.CloseHandle(snapshot)


def resources(kernel, handle, pid):
    class Memory(ctypes.Structure):
        _fields_ = [('size',wintypes.DWORD),('faults',wintypes.DWORD),
                    *[(key,ctypes.c_size_t) for key in ('peak_ws','ws','peak_paged','paged','peak_nonpaged','nonpaged','pagefile','peak_pagefile','private')]]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
    kernel.GetProcessTimes.restype = wintypes.BOOL
    values = [wintypes.FILETIME() for _ in range(4)]
    if not kernel.GetProcessTimes(handle,*(ctypes.byref(v) for v in values)):
        raise ctypes.WinError(ctypes.get_last_error())
    psapi = ctypes.WinDLL('psapi',use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE,ctypes.POINTER(Memory),wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    memory = Memory(); memory.size = ctypes.sizeof(memory)
    if not psapi.GetProcessMemoryInfo(handle,ctypes.byref(memory),memory.size):
        raise ctypes.WinError(ctypes.get_last_error())
    cpu = sum((v.dwHighDateTime<<32)|v.dwLowDateTime for v in values[2:])/10_000_000
    return {'cpu_seconds':cpu,'working_set_bytes':memory.ws,'private_bytes':memory.private,'threads':len(thread_ids(pid))}
