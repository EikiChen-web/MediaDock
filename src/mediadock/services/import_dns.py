"""Cancellable IPv4 DNS for Windows Direct imports; never used by SOCKS."""
from __future__ import annotations

import ctypes as C
import os
import socket
from threading import Event, Lock
import time


class Result(C.Structure):
    _fields_ = [("version", C.c_uint32), ("status", C.c_int32), ("options", C.c_uint64),
                ("records", C.c_void_p), ("reserved", C.c_void_p)]


class Record(C.Structure):
    # DNS_RECORDW header followed by DNS_A_DATA. Other union members are never read.
    _fields_ = [("next", C.c_void_p), ("name", C.c_void_p), ("type", C.c_uint16),
                ("length", C.c_uint16), ("flags", C.c_uint32), ("ttl", C.c_uint32),
                ("reserved", C.c_uint32), ("ip", C.c_ubyte * 4)]


_lock = Lock()
_pending = {}
_Callback = getattr(C, "WINFUNCTYPE", C.CFUNCTYPE)(None, C.c_void_p, C.POINTER(Result))


@_Callback
def _complete(context, pointer):
    with _lock:
        state, _, _, _, dll, done = _pending[context]
    result = pointer.contents
    try:
        state["status"] = result.status
        node, seen = result.records, set()
        while node and node not in seen and len(seen) < 1024:
            seen.add(node)
            record = C.cast(node, C.POINTER(Record)).contents
            if record.type == 1 and record.length == 4:
                state["ips"].append(socket.inet_ntoa(bytes(record.ip)))
            node = record.next
    finally:
        if result.records:
            dll.DnsRecordListFree(result.records, 1)
            result.records = None
        with _lock:
            state["done"] = True
            if state["returned"]:
                _pending.pop(context, None)
        done.set()


def resolve_ipv4(host, cancel, deadline):
    if os.name != "nt":
        raise ValueError("此平台尚未提供可取消的 Direct DNS 导入")
    class Request(C.Structure):
        _fields_ = [("version", C.c_uint32), ("name", C.c_wchar_p), ("type", C.c_uint16),
                    ("options", C.c_uint64), ("servers", C.c_void_p), ("interface", C.c_uint32),
                    ("callback", _Callback), ("context", C.c_void_p)]
    class Cancel(C.Structure):
        _fields_ = [("reserved", C.c_byte * 32)]
    dll = C.WinDLL("dnsapi", use_last_error=True)
    dll.DnsQueryEx.argtypes = [C.POINTER(Request), C.POINTER(Result), C.POINTER(Cancel)]
    dll.DnsQueryEx.restype = C.c_int32
    dll.DnsCancelQuery.argtypes = [C.POINTER(Cancel)]
    dll.DnsCancelQuery.restype = C.c_int32
    dll.DnsRecordListFree.argtypes = [C.c_void_p, C.c_int]
    dll.DnsRecordListFree.restype = None
    done = Event()
    state = {"returned": False, "done": False, "ips": [], "status": -1}
    key = id(state)
    request = Request(version=1, name=host, type=1, callback=_complete, context=key)
    result, cancellation = Result(version=1), Cancel()
    # Keep every ctypes argument/callback alive until both cancellation returned
    # and the Windows completion callback ran. A stuck OS query cannot grow an
    # unlimited set of outstanding lookups.
    with _lock:
        if len(_pending) >= 2:
            raise ValueError("Direct DNS 请求额度已满")
        _pending[key] = (state, request, result, cancellation, dll, done)
    try:
        status = dll.DnsQueryEx(C.byref(request), C.byref(result), C.byref(cancellation))
        if status != 9506:  # DNS_REQUEST_PENDING
            _complete(key, C.pointer(result))
        while not done.wait(min(.05, max(0, deadline - time.monotonic()))):
            if cancel.is_set() or time.monotonic() >= deadline:
                dll.DnsCancelQuery(C.byref(cancellation))
                raise ValueError("导入 DNS 已取消或超时")
        if cancel.is_set() or time.monotonic() >= deadline:
            raise ValueError("导入 DNS 已取消或超时")
        if state["status"] or not state["ips"]:
            raise ValueError("导入 DNS 查询失败")
        return list(dict.fromkeys(state["ips"]))
    finally:
        with _lock:
            state["returned"] = True
            if state["done"]:
                _pending.pop(key, None)
