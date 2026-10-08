"""Owned, authenticated aria2 process. All methods run outside the GUI thread."""
from __future__ import annotations

import json
import http.client
from concurrent.futures import Future
from datetime import datetime, timezone
import os
from pathlib import Path
import secrets
import socket
import subprocess
from threading import Event, Lock, RLock, Thread
import time
from mediadock.services.aria2_diagnostics import Aria2Diagnostics

from mediadock.services.http_file_source import FileTransferError, HttpFileSource
from mediadock.core.file_transfer import HTTP_RETRY_POLICY
from mediadock.services.owned_process_job import OwnedProcessJob


class RpcError(FileTransferError):
    def __init__(self, *, rejected=False, method="", code=None, gid_missing=False):
        code = code or ("rpc_jsonrpc_error" if rejected else "unknown_rpc_error")
        message = "引擎不可用：文件引擎已停止，请重新打开应用后继续" if code.startswith("engine_") else "RPC 失败：本机引擎未响应或拒绝请求"
        super().__init__(code, message, code=code)
        self.rejected = rejected
        self.method = method
        self.gid_missing = gid_missing


class Aria2Process:
    def __init__(self, executable: str, data_root: Path):
        self.executable = executable
        self.root = Path(data_root) / "aria2-session"
        self.session = secrets.token_hex(16)
        self.secret = secrets.token_urlsafe(48)
        self.port = 0
        self.process = None
        self.job = None
        self.relay = None
        self.lock_file = None
        self.closed = False
        self.mutex = RLock()
        self.diagnostics = Aria2Diagnostics(self.root, self.session)
        self.failure_code = ""
        self.failure_callback = None
        self._health_lock = Lock()
        self._health_future = None
        self._health_requested = Event()
        self._supervisor = None
        self._readers = []
        self._stop_reason = ""
        self._active = set()
        self._rpc_calls = 0
        self._rpc_errors = 0
        self._exit_observation = None
        self._capacity = 0
        self.download_limit = 0

    def set_download_limit(self, value):
        from mediadock.models.settings import rate_limit
        value = rate_limit(value)
        with self.mutex:
            self.download_limit = value
            if self.process is None:
                return {"state": "pending", "download": value, "scope": "aria2_daemon"}
            self.rpc("changeGlobalOption", {"max-overall-download-limit": str(value)})
            actual = self.rpc("getGlobalOption")
            if int(actual.get("max-overall-download-limit", -1)) != value:
                raise RpcError(code="rpc_rate_unconfirmed")
            return {"state": "applied", "download": value, "scope": "aria2_daemon"}

    def _observe_exit(self):
        with self._health_lock:
            if self._exit_observation is None:
                self._exit_observation = (datetime.now(timezone.utc).isoformat(), len(self._active))

    def task_active(self, task_id, active=True):
        with self._health_lock:
            (self._active.add if active else self._active.discard)(task_id)

    @property
    def unavailable_code(self):
        # The process handle is authoritative even before the supervisor's next
        # observation. Reading it never terminates or restarts the shared daemon.
        if self.failure_code:
            return self.failure_code
        if self.process is not None and self.process.poll() is not None:
            return "engine_process_exited"
        return ""

    def _engine_failed(self, code):
        with self._health_lock:
            if not self.failure_code:
                self.failure_code = code
                self.diagnostics.record("engine_unavailable", code=code, active_tasks=len(self._active))

    def _supervise(self):
        while self.process.poll() is None:
            if not self._health_requested.wait(.05):
                continue
            self._health_requested.clear()
            with self._health_lock:
                future = self._health_future
            if future is None or future.done():
                continue
            healthy = False
            for delay in (0, .1, .25):
                if self.closed or self.process.poll() is not None:
                    break
                time.sleep(delay)
                try:
                    self.rpc("getSessionInfo")
                    healthy = True
                    break
                except RpcError:
                    continue
            self.diagnostics.record("health_check", healthy=healthy, process_alive=self.process.poll() is None)
            if not healthy and not self.closed:
                if self.process.poll() is not None:
                    self._engine_failed("engine_process_exited")
                # A control timeout is not evidence that the shared daemon's
                # writers stopped. Keep it alive, with slots/files reserved;
                # a later same-GID query can converge without restarting it.
            if self.process.poll() is not None:
                self._observe_exit()
            future.set_result(healthy)
        self._observe_exit()
        if not self.closed and not self.failure_code:
            self._engine_failed("engine_process_exited")
        if self.failure_code and not self.closed and self.failure_callback:
            try:
                self.failure_callback(self.failure_code)
            except RuntimeError:
                pass  # Qt owner was destroyed during shutdown.
        with self._health_lock:
            future = self._health_future
            observed_at, active = self._exit_observation
            if future is not None and not future.done():
                future.set_result(False)
        for reader in self._readers:
            reader.join(timeout=.5)
        self.diagnostics.record("process_exit", pid=self.process.pid, exit_code=self.process.poll(),
            stop_reason=self._stop_reason or "unexpected_exit", exit_observed_at=observed_at, active_tasks=active,
            rpc_calls=self._rpc_calls, rpc_errors=self._rpc_errors, safe_tail=self.diagnostics.output_tail())

    def check_health(self):
        with self._health_lock:
            if self.failure_code or self.closed:
                return False
            if self._health_future is None or self._health_future.done():
                self._health_future = Future()
                self._health_requested.set()
            future = self._health_future
        # This only observes the control plane; application shutdown owns exit.
        try:
            return future.result(timeout=4)
        except TimeoutError:
            return False

    def task_rpc(self, method, *args):
        if method not in {"tellStatus", "forcePause"}:
            raise ValueError("Only idempotent status/stop calls may be retried")
        for attempt in range(3):
            if self.failure_code:
                raise RpcError(code=self.failure_code, method=method)
            try:
                return self.rpc(method, *args)
            except FileTransferError as exc:
                if not isinstance(exc, RpcError):
                    exc = RpcError(method=method)
                if exc.rejected:
                    raise
                healthy = self.check_health()
                self.diagnostics.record("task_rpc_recovery", method=method, code=exc.category,
                                        health_check=healthy, process_alive=self.process is not None and self.process.poll() is None)
                if not healthy:
                    raise RpcError(code=self.failure_code or exc.category, method=method) from None
                if attempt == 2:
                    raise exc
                time.sleep(.05 * (attempt + 1))

    def unpause_once(self, gid):
        try:
            return self.rpc("unpause", gid)
        except RpcError as exc:
            if exc.rejected:
                raise
            healthy = self.check_health()
            self.diagnostics.record("task_rpc_recovery", method="unpause", code=exc.category,
                                    health_check=healthy, process_alive=self.process is not None and self.process.poll() is None)
            if not healthy:
                raise RpcError(code=self.failure_code or exc.category, method="unpause") from None
            # Never replay a possibly accepted unpause. Its resulting GID state
            # distinguishes an accepted command from a still-paused transfer.
            if self.status(gid)["status"] not in {"active", "waiting", "complete", "error"}:
                raise

    def confirm_stopped(self, gid):
        if self.process is None:
            return True
        if self.process.poll() is not None:
            self.check_health()
            return True
        try:
            def inactive(value):
                return isinstance(value, dict) and value.get("gid") == gid and value.get("status") in {"paused", "complete", "error", "removed"}
            value = self.status(gid)
            if inactive(value):
                return True
            if not isinstance(value, dict) or value.get("gid") != gid or value.get("status") not in {"active", "waiting"}:
                return False
            try:
                self.task_rpc("forcePause", gid)
            except RpcError:
                pass  # Completion or a lost pause reply is resolved by status.
            for _ in range(3):
                if inactive(self.status(gid)):
                    return True
                time.sleep(.1)
        except RpcError as exc:
            if exc.gid_missing:
                return True
        except (KeyError, TypeError):
            pass
        return self.process.poll() is not None

    def start(self, cap: int):
        with self.mutex:
            # Queue alone admits tasks. Leave room for live independent limits;
            # never lower the daemon ceiling or interrupt admitted writers.
            cap = max(8, int(cap))
            if self.closed:
                raise FileTransferError("engine", "引擎不可用：会话已关闭")
            if self.process is not None:
                if self.failure_code or self.process.poll() is not None:
                    raise RpcError(code=self.failure_code or "engine_process_exited")
                if cap > self._capacity:
                    try:
                        self.rpc("changeGlobalOption", {"max-concurrent-downloads": str(cap)})
                    except RpcError:
                        pass  # A lost reply is resolved by the actual option.
                    actual = self.rpc("getGlobalOption")
                    try:
                        applied = int(actual["max-concurrent-downloads"])
                    except (KeyError, TypeError, ValueError):
                        raise RpcError(code="rpc_capacity_unconfirmed") from None
                    if applied < cap:
                        raise RpcError(code="rpc_capacity_unconfirmed")
                    self._capacity = applied
                return
            if not self.executable or not Path(self.executable).is_file():
                raise FileTransferError("engine", "引擎不可用：未找到应用管理的 aria2 1.37.0；视频下载不受影响")
            self.root.mkdir(parents=True, exist_ok=True)
            self.lock_file = (self.root / "owner.lock").open("a+b")
            try:
                if os.name == "nt":
                    import msvcrt
                    self.lock_file.seek(0)
                    msvcrt.locking(self.lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self.lock_file.close()
                self.lock_file = None
                raise FileTransferError("engine", "引擎不可用：此数据目录已有引擎会话") from None
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                self.port = reservation.getsockname()[1]
            args = [self.executable, "--no-conf=true", "--no-netrc=true", "--enable-rpc=true",
                    "--rpc-listen-all=false", "--rpc-allow-origin-all=false", "--disable-ipv6=true",
                    f"--rpc-listen-port={self.port}", f"--rpc-secret={self.secret}",
                    f"--stop-with-process={os.getpid()}", f"--max-concurrent-downloads={cap}",
                    f"--max-overall-download-limit={self.download_limit}",
                    "--follow-torrent=false", "--follow-metalink=false", "--enable-dht=false",
                    "--enable-dht6=false", "--enable-peer-exchange=false", "--bt-enable-lpd=false",
                    "--check-certificate=true", "--auto-save-interval=1",
                    "--file-allocation=none", "--allow-overwrite=false", "--auto-file-renaming=false",
                    "--always-resume=true", f"--max-tries={HTTP_RETRY_POLICY['max_tries']}",
                    f"--connect-timeout={HTTP_RETRY_POLICY['connect_timeout']}",
                    f"--timeout={HTTP_RETRY_POLICY['timeout']}", f"--retry-wait={HTTP_RETRY_POLICY['retry_wait']}",
                    "--quiet=true", "--summary-interval=0", "--all-proxy=", "--http-proxy=",
                    "--https-proxy=", "--ftp-proxy=", "--no-proxy=*", "--disk-cache=0"]
            env = {key: value for key, value in os.environ.items()
                   if key.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT"}}
            env.update({"HOME": str(self.root), "USERPROFILE": str(self.root),
                        "APPDATA": str(self.root), "LOCALAPPDATA": str(self.root),
                        "TEMP": str(self.root), "TMP": str(self.root)})
            try:
                self.process = subprocess.Popen(args, cwd=self.root, env=env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                for channel in ("stdout", "stderr"):
                    reader = Thread(target=self.diagnostics.drain, args=(getattr(self.process, channel), channel),
                                    daemon=True, name="aria2-output-" + channel)
                    reader.start()
                    self._readers.append(reader)
                self.diagnostics.record("process_start", pid=self.process.pid, parent_pid=os.getpid(), active_tasks=len(self._active))
                self._supervisor = Thread(target=self._supervise, daemon=True, name="aria2-owner")
                self._supervisor.start()
                self.job = OwnedProcessJob(self.process)
                # aria2's own parent monitor also covers death during process creation.
                # It shuts down and checkpoints if this Python process is killed.
                for _ in range(40):
                    if self.process.poll() is not None:
                        raise FileTransferError("engine", "引擎不可用：aria2 启动失败或 RPC 端口冲突")
                    try:
                        result = self.rpc("getVersion")
                        if result.get("version") != "1.37.0":
                            raise FileTransferError("engine", "引擎不可用：需要固定版本 aria2 1.37.0")
                        self.relay = HttpFileSource()
                        self._capacity = cap
                        self.set_download_limit(self.download_limit)
                        return
                    except RpcError:
                        time.sleep(.05)
                raise FileTransferError("engine", "引擎不可用：RPC 启动超时")
            except Exception as exc:
                self._terminate()
                if isinstance(exc, OSError):
                    raise FileTransferError("engine", "引擎不可用：aria2 启动或进程保护失败") from None
                raise

    def rpc(self, method, *args):
        begin, phase = time.monotonic(), "connect"
        self._rpc_calls += 1
        safe_method = method if method in {"getVersion", "getSessionInfo", "tellStatus", "tellActive", "tellWaiting",
            "addUri", "unpause", "forcePause", "forceRemove", "removeDownloadResult", "forcePauseAll", "shutdown",
            "changeGlobalOption", "getGlobalOption"} else "other"
        payload = json.dumps({"jsonrpc": "2.0", "id": secrets.token_hex(8),
                              "method": "aria2." + method,
                              "params": ["token:" + self.secret, *args]}).encode()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=.7)
        try:
            connection.connect()
            phase = "read"
            connection.request("POST", "/jsonrpc", payload, {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status not in {200, 400}:
                raise RpcError(code="rpc_auth_error" if response.status in {401, 403} else "rpc_http_error", method=method)
            raw = response.read(2_000_000)
            phase = "json"
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError("Invalid envelope")
            if "error" in result:
                error = result["error"]
                message = str(error.get("message", "")) if isinstance(error, dict) else ""
                auth = "unauthorized" in message.lower()
                raise RpcError(rejected=True, method=method, code="rpc_auth_error" if auth else "rpc_jsonrpc_error",
                               gid_missing=method == "tellStatus" and "not found" in message.lower())
            if response.status != 200:
                raise RpcError(code="rpc_http_error", method=method)
            return result["result"]
        except RpcError as exc:
            self._record_rpc_failure(safe_method, exc, begin)
            raise
        except (OSError, ValueError, KeyError, http.client.HTTPException) as exc:
            code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
            if self.process is not None and self.process.poll() is not None:
                category = "engine_process_exited"
            elif code in {10061, 111}:
                category = "rpc_connect_refused"
            elif code in {10054, 104} or isinstance(exc, http.client.RemoteDisconnected):
                category = "rpc_connection_reset"
            elif isinstance(exc, TimeoutError):
                category = "rpc_connect_timeout" if phase == "connect" else "rpc_read_timeout"
            elif phase == "json":
                category = "rpc_json_invalid"
            else:
                category = "unknown_rpc_error"
            failure = RpcError(code=category, method=method)
            self._record_rpc_failure(safe_method, failure, begin, type(exc).__name__, code)
            raise failure from None
        finally:
            connection.close()

    def _record_rpc_failure(self, method, exc, begin, exception_class="RpcError", os_code=None):
        # Missing GIDs are normal before submission, not control-plane failures.
        if exc.gid_missing:
            return
        self._rpc_errors += 1
        self.diagnostics.record("rpc_failure", method=method, code=exc.category,
            exception_class=exception_class, os_code=os_code, elapsed=round(time.monotonic()-begin, 6),
            process_alive=self.process is not None and self.process.poll() is None)

    def status(self, gid):
        value = self.task_rpc("tellStatus", gid, ["gid", "status", "totalLength", "completedLength", "downloadSpeed", "errorCode", "errorMessage"])
        if (not isinstance(value, dict) or value.get("gid") != gid
                or value.get("status") not in {"active", "waiting", "paused", "complete", "error", "removed"}):
            raise RpcError(code="rpc_json_invalid", method="tellStatus")
        return value

    def add_once(self, gid, url, options):
        try:
            existing = self.status(gid)
        except RpcError as exc:
            if not exc.rejected:
                raise
        else:
            return existing
        try:
            self.rpc("addUri", [url], {**options, "gid": gid, "pause": "true"})
        except RpcError:
            # Never retry addUri: an accepted request may have lost its reply.
            return self.status(gid)
        return self.status(gid)

    def _terminate(self):
        with self.mutex:
            if self.process is not None and self.process.poll() is None:
                self._stop_reason = "owner_force_terminate"
                self.diagnostics.record("owner_force_terminate", pid=self.process.pid, active_tasks=len(self._active))
                self.process.kill()
                self.process.wait(timeout=3)

    def close(self):
        with self.mutex:
            if getattr(self, "_cleanup_complete", False):
                return
            self.closed = True
            if self.process is not None and self.process.poll() is None:
                self._stop_reason = "normal_shutdown"
                try:
                    self.rpc("forcePauseAll")
                    self.rpc("shutdown")
                    # aria2 1.37 schedules RPC shutdown after three seconds;
                    # allow the shutdown command and disk cleanup to run.
                    self.process.wait(timeout=8)
                except (FileTransferError, subprocess.TimeoutExpired):
                    self._terminate()
            if self.relay is not None:
                self.relay.close()
            if self.lock_file is not None:
                self.lock_file.close()
                self.lock_file = None
            if self.job is not None:
                self.job.close()
        if self._supervisor is not None:
            self._supervisor.join(timeout=2)
        self._cleanup_complete = True
