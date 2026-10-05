"""Owned, authenticated aria2 process. All methods run outside the GUI thread."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
from threading import RLock
import time
import urllib.error
import urllib.request

from mediadock.services.http_file_source import FileTransferError, HttpFileSource
from mediadock.services.owned_process_job import OwnedProcessJob


class RpcError(FileTransferError):
    def __init__(self, *, rejected=False, method=""):
        super().__init__("rpc", "RPC 失败：本机引擎未响应或拒绝请求")
        self.rejected = rejected
        self.method = method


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

    def start(self, cap: int):
        with self.mutex:
            if self.closed:
                raise FileTransferError("engine", "引擎不可用：会话已关闭")
            if self.process is not None:
                if self.process.poll() is not None:
                    raise FileTransferError("engine", "引擎不可用：aria2 已意外退出；请重新打开应用后继续")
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
                    "--follow-torrent=false", "--follow-metalink=false", "--enable-dht=false",
                    "--enable-dht6=false", "--enable-peer-exchange=false", "--bt-enable-lpd=false",
                    "--check-certificate=true", "--auto-save-interval=1",
                    "--file-allocation=none", "--allow-overwrite=false", "--auto-file-renaming=false",
                    "--always-resume=true", "--max-tries=1", "--connect-timeout=4", "--timeout=5",
                    "--quiet=true", "--summary-interval=0", "--all-proxy=", "--http-proxy=",
                    "--https-proxy=", "--ftp-proxy=", "--no-proxy=*", "--disk-cache=0"]
            env = {key: value for key, value in os.environ.items()
                   if key.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT"}}
            env.update({"HOME": str(self.root), "USERPROFILE": str(self.root),
                        "APPDATA": str(self.root), "LOCALAPPDATA": str(self.root),
                        "TEMP": str(self.root), "TMP": str(self.root)})
            try:
                self.process = subprocess.Popen(args, cwd=self.root, env=env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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
        payload = json.dumps({"jsonrpc": "2.0", "id": secrets.token_hex(8),
                              "method": "aria2." + method,
                              "params": ["token:" + self.secret, *args]}).encode()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/jsonrpc", payload,
                                         {"Content-Type": "application/json"})
        try:
            try:
                response = opener.open(request, timeout=.7)
            except urllib.error.HTTPError as exc:
                if exc.code != 400:
                    exc.close()
                    raise RpcError() from None
                response = exc
            with response:
                result = json.loads(response.read(2_000_000))
            if "error" in result:
                raise RpcError(rejected=True, method=method)
            return result["result"]
        except RpcError:
            raise
        except (OSError, ValueError, KeyError):
            raise RpcError() from None

    def status(self, gid):
        return self.rpc("tellStatus", gid, ["gid", "status", "totalLength", "completedLength", "downloadSpeed", "errorCode"])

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
                self.process.kill()
                self.process.wait(timeout=3)

    def close(self):
        with self.mutex:
            self.closed = True
            if self.process is not None and self.process.poll() is None:
                try:
                    self.rpc("forcePauseAll")
                    self.rpc("shutdown")
                    self.process.wait(timeout=3)
                except (FileTransferError, subprocess.TimeoutExpired):
                    self._terminate()
            if self.relay is not None:
                self.relay.close()
            if self.lock_file is not None:
                self.lock_file.close()
                self.lock_file = None
            if self.job is not None:
                self.job.close()
