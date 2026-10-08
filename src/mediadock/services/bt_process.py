"""Bounded private pipe client. Native BT imports only occur in the child."""
from __future__ import annotations

from concurrent.futures import Future
from collections import deque
import json
import os
import queue
from pathlib import Path
import subprocess
from threading import Lock, RLock, Thread
import time
from uuid import uuid4

from mediadock.core.bt_transfer import no_reparse
from mediadock.core.bt_component import verify_component
from mediadock.core.bt_network import PROTOCOL, HOST_VERSION, valid_host_version
from mediadock.core.bt_errors import BtRemoteError
from mediadock.services.owned_process_job import OwnedProcessJob

MAX_FRAME = 4 * 1024 * 1024


class BtStopUncertain(RuntimeError):
    """A live shared host may still own this writer; keep the Queue slot."""


class BtProcess:
    def __init__(self, command, root, *, source_root=None, component_directory=None):
        self.command = list(command)
        self.root = Path(root) / "bt-session"
        self.source_root = source_root
        self.component_directory = component_directory
        self.handshake = None
        self._component_host_version = None
        self.generation = str(uuid4())
        self.process = None
        self.job = None
        self.pending = {}
        self.lock = RLock()
        self.write_lock = Lock()
        self.close_lock = Lock()
        self.outgoing = queue.Queue(maxsize=64)
        self.start_lock = Lock()
        self.readers = []
        self.closed = False
        self.tail = deque(maxlen=12)
        self.exit_code = None
        self.exit_reason = "not_started"

    def start(self):
        with self.start_lock:
            if self.closed:
                raise RuntimeError("BT 宿主已关闭")
            if self.process is not None:
                if self.process.poll() is not None:
                    raise RuntimeError("BT 宿主已退出，请重新打开应用恢复 BT 任务")
                return
            if not self.command or not Path(self.command[0]).is_file():
                raise RuntimeError("BT 宿主未安装；其他下载功能仍可使用")
            if self.component_directory is not None:
                self._component_host_version = verify_component(self.component_directory)["host_version"]
                expected = Path(self.component_directory).absolute() / "BtEngineHost.exe"
                if len(self.command) != 1 or Path(self.command[0]).absolute() != expected:
                    raise RuntimeError("BT bundled 宿主路径不匹配")
            no_reparse(self.root)
            self.root.mkdir(parents=True, exist_ok=True)
            env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT"}}
            env.update(TEMP=str(self.root), TMP=str(self.root), PYTHONNOUSERSITE="1")
            if self.source_root:
                env["PYTHONPATH"] = str(self.source_root)
            command = self.command + ["--root", str(self.root), "--generation", self.generation]
            self.process = subprocess.Popen(command, cwd=self.root, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), bufsize=0)
            try:
                self.job = OwnedProcessJob(self.process)
            except Exception:
                self.process.kill()
                self.process.wait(timeout=10)
                raise
            self.exit_reason = "running"
            for function in (self._read, self._errors, self._write):
                thread = Thread(target=function, daemon=True, name="bt-pipe")
                thread.start()
                self.readers.append(thread)

    def _read(self):
        buffer = bytearray()
        try:
            while True:
                chunk = self.process.stdout.read(65536)
                if not chunk:
                    break
                buffer.extend(chunk)
                if len(buffer) > MAX_FRAME:
                    raise ValueError("BT 响应超限")
                while b"\n" in buffer:
                    line, _, rest = buffer.partition(b"\n")
                    buffer[:] = rest
                    result = json.loads(line)
                    with self.lock:
                        pending = self.pending.get(result.get("request"))
                    if pending is None:
                        continue
                    future, task, attempt = pending
                    if (result.get("generation") != self.generation or result.get("task") != task
                            or result.get("attempt") != attempt):
                        raise ValueError("BT 响应身份不匹配")
                    if not future.done():
                        future.set_result(result)
        except Exception:
            self.exit_reason = "pipe_protocol_error"
        finally:
            self._record_exit()
            with self.lock:
                for future, _, _ in self.pending.values():
                    if not future.done():
                        future.set_exception(RuntimeError("BT 宿主连接中断"))

    def _errors(self):
        # Never retain native stderr text: it may contain an input path or URL.
        while self.process.stderr.read(4096):
            self.tail.append("native_stderr_received")

    def _write(self):
        try:
            while not self.closed:
                try:
                    encoded = self.outgoing.get(timeout=.1)
                except queue.Empty:
                    if self.process.poll() is not None:
                        return
                    continue
                view = memoryview(encoded)
                while view:
                    written = self.process.stdin.write(view)
                    if not written:
                        raise RuntimeError("BT 管道写入失败")
                    view = view[written:]
        except Exception:
            self.exit_reason = "pipe_write_failed"
            with self.lock:
                for future, _, _ in self.pending.values():
                    if not future.done():
                        future.set_exception(RuntimeError("BT 管道写入失败"))

    def request(self, operation, task="0", attempt=0, data=None, timeout=15):
        self.start()
        if operation not in {"hello", "close"} and self.handshake is None:
            self.request("hello", timeout=timeout)
        request_id = str(uuid4())
        payload = {"request": request_id, "task": task, "attempt": attempt,
                   "generation": self.generation, "op": operation, "data": data or {}}
        encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
        if len(encoded) > MAX_FRAME:
            raise ValueError("BT 请求超限")
        future = Future()
        with self.lock:
            if len(self.pending) >= 64:
                raise RuntimeError("BT 请求队列已满")
            self.pending[request_id] = (future, task, attempt)
        try:
            self.outgoing.put(encoded, timeout=1)
            response = future.result(timeout=timeout)
            if not response.get("ok"):
                raise BtRemoteError(response.get("error") or "BT 请求失败", response.get("error_code"))
            value = response["value"]
            if operation == "hello":
                if (not isinstance(value, dict) or value.get("protocol") != PROTOCOL
                        or not valid_host_version(value.get("host_version"))
                        or (self.component_directory is not None and value.get("host_version") != self._component_host_version)
                        or value.get("version") != "2.1.1.0"
                        or not self._matches_host_pid(value.get("pid"))):
                    self.close()
                    raise RuntimeError("BT 宿主 IPC / 原生版本不兼容；HTTP / 视频仍可使用")
                self.handshake = value
            return value
        finally:
            with self.lock:
                self.pending.pop(request_id, None)

    def _matches_host_pid(self, pid):
        if type(pid) is not int or pid <= 0:
            return False
        if pid == self.process.pid:
            return True
        # A Windows venv launcher redirects to a child interpreter. Only the
        # explicit development source path may bind to a child in our own Job.
        if self.component_directory is not None or not self.source_root or os.name != "nt":
            return False
        if not self.job or not self.job.handle:
            return False
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
        kernel.IsProcessInJob.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            member = wintypes.BOOL()
            return bool(kernel.IsProcessInJob(handle, self.job.handle, ctypes.byref(member)) and member.value)
        finally:
            kernel.CloseHandle(handle)

    def _record_exit(self):
        with self.lock:
            code = self.process.poll() if self.process else self.exit_code
            if code is not None:
                self.exit_code = code
                if self.exit_reason == "running":
                    self.exit_reason = "host_exited"
            return code

    def diagnostics(self):
        code = self._record_exit()
        return {"engine": "libtorrent_bt", "expected_version": "2.1.1.0",
                "protocol": PROTOCOL, "host_version": HOST_VERSION,
                "pid": self.process.pid if self.process else None,
                "exit_code": code,
                "exit_reason": self.exit_reason, "safe_log_tail": list(self.tail)}

    def add_converged(self, operation, task, attempt, data):
        try:
            return self.request(operation, task, attempt, data)
        except Exception:
            try:
                state = self.request("inspect", task, attempt)
            except Exception:
                self.close()
                raise RuntimeError("BT 添加结果无法确认；宿主已停止，任务待恢复") from None
            if state["present"] and state["attempt"] == attempt:
                return {"added": True}
            raise

    def stop_converged(self, task, attempt):
        try:
            return self.request("stop", task, attempt)
        except Exception:
            # A lost reply is not evidence that this shared host is unhealthy.
            deadline = time.monotonic() + 16
            errors = 0
            while time.monotonic() < deadline:
                try:
                    state = self.request("inspect", task, attempt, timeout=2)
                    errors = 0
                    if not state["present"]:
                        return state["stop"] or {"stopped": True, "resume_saved": False}
                    if state["attempt"] != attempt:
                        raise RuntimeError("BT 停止身份不匹配")
                    if not state["stopping"]:
                        return self.request("stop", task, attempt)
                except Exception:
                    errors += 1
                    if errors >= 3:
                        break
                time.sleep(.1)
            if self.process is not None and self.process.poll() is None:
                raise BtStopUncertain("BT 停止无法确认；共享宿主及任务名额保留") from None
            self.close()
            raise RuntimeError("BT 宿主已退出；任务待恢复") from None

    def close(self):
        with self.close_lock:
            self._close()

    def _close(self):
        if getattr(self, "_cleanup_complete", False):
            return
        try:
            if self.process is not None and self.process.poll() is None:
                try:
                    self.request("close", timeout=2)
                    self.exit_reason = "normal_close"
                except Exception:
                    self.exit_reason = "bounded_shutdown"
                self.process.stdin.close()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.exit_reason = "shutdown_timeout"
        finally:
            self.closed = True
            if self.job:
                self.job.close()
            if self.process:
                self.process.wait(timeout=10)
                self.exit_code = self.process.returncode
                for thread in self.readers:
                    thread.join(timeout=2)
                self._record_exit()
                for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
                    pipe.close()
            self._cleanup_complete = True
