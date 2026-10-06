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
from mediadock.services.owned_process_job import OwnedProcessJob

MAX_FRAME = 4 * 1024 * 1024


class BtProcess:
    def __init__(self, command, root, *, source_root=None):
        self.command = list(command)
        self.root = Path(root) / "bt-session"
        self.source_root = source_root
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
                raise RuntimeError(response.get("error") or "BT 请求失败")
            return response["value"]
        finally:
            with self.lock:
                self.pending.pop(request_id, None)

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
            self.close()
            raise RuntimeError("BT 停止无法确认；宿主已停止，任务待恢复") from None

    def close(self):
        with self.close_lock:
            self._close()

    def _close(self):
        if self.closed:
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
