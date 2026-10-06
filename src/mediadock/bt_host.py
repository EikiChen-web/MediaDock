"""Private native BT host. The GUI must never import this module.

JSON lines on inherited pipes; all libtorrent operations and alerts stay on one
host thread. No network activity starts until an authenticated-by-inheritance
parent request arrives. No executable commands are accepted over the pipe.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import sys
import threading
import time
from uuid import uuid4

from mediadock.core.bt_transfer import (
    MAX_METADATA, hashes, local_directory, no_reparse, overlaps, priorities,
    safe_relative, validate_files, validate_network, verify_root,
)

MAX_FRAME = 4 * 1024 * 1024


def raw_paths(lt, data):
    """Inspect original fields with the library decoder before path sanitization."""
    value = lt.bdecode(data)
    info = value[b"info"]
    name = info.get(b"name.utf-8", info.get(b"name", b"" )).decode("utf-8", "strict")
    safe_relative(name)
    original = []
    for entry in info.get(b"files", []):
        relative = safe_relative("/".join(p.decode("utf-8", "strict") for p in entry.get(b"path.utf-8", entry[b"path"])))
        original.append({"index": len(original), "path": relative, "size": entry[b"length"]})
        if b"l" in entry.get(b"attr", b""):
            raise ValueError("不支持 BT 符号链接")
    if original:
        validate_files(original)
    leaves = []
    def tree(node, parts):
        if len(parts) > 32:
            raise ValueError("BT 目录层级超限")
        for key, child in node.items():
            if key:
                component = key.decode("utf-8", "strict")
                safe_relative(component)
                tree(child, [*parts, component])
            else:
                if b"l" in child.get(b"attr", b""):
                    raise ValueError("不支持 BT 符号链接")
                leaves.append({"index": len(leaves), "path": "/".join(parts), "size": child[b"length"]})
    tree(info.get(b"file tree", {}), [])
    if leaves:
        validate_files(leaves)


class Host:
    def __init__(self, root, generation):
        import libtorrent as lt
        if lt.__version__ != "2.1.1.0":
            raise RuntimeError("BT 原生版本不匹配")
        self.lt = lt
        self.root = local_directory(root)
        self.generation = generation
        self.session = None
        self.network = None
        self.entries = {}
        self.pending = {}
        self.stopped = {}
        self.sequence = 0
        self.closing = False
        self.lock = (self.root / "host.lock").open("a+b")
        import msvcrt
        self.lock.seek(0)
        self.lock.write(b"0")
        self.lock.flush()
        self.lock.seek(0)
        msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
        for name in ("metadata", "resume", "preview"):
            (self.root / name).mkdir(exist_ok=True)
            no_reparse(self.root / name)

    def reply(self, request, value=None, error=""):
        result = {k: request[k] for k in ("request", "task", "attempt", "generation")}
        result.update(ok=not error, value=value, error=error)
        encoded = json.dumps(result, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
        if len(encoded) > MAX_FRAME:
            raise RuntimeError("BT 响应超限")
        sys.stdout.buffer.write(encoded)
        sys.stdout.buffer.flush()

    def ensure_session(self, mode):
        validate_network(mode)
        if self.session is not None and self.network != mode:
            if self.entries:
                raise ValueError("请先停止其他 BT 任务，再切换本机/直连模式")
            self.session.pause()
            self.session = None
        if self.session is None:
            lt = self.lt
            settings = {"listen_interfaces": "127.0.0.1:0" if mode == "loopback" else "0.0.0.0:0",
                "enable_dht": False, "enable_lsd": False, "enable_upnp": False,
                "enable_natpmp": False, "dht_bootstrap_nodes": "",
                "enable_incoming_utp": False, "enable_outgoing_utp": False,
                "allow_multiple_connections_per_ip": mode == "loopback",
                "close_redundant_connections": False, "max_metadata_size": MAX_METADATA,
                "connections_limit": 80, "alert_queue_size": 2000,
                "alert_mask": int(lt.alert.category_t.error_notification | lt.alert.category_t.status_notification
                                  | lt.alert.category_t.storage_notification | lt.alert.category_t.peer_notification
                                  | lt.alert.category_t.connect_notification)}
            if mode == "loopback":
                settings["outgoing_interfaces"] = "127.0.0.1"
            self.session = lt.session(settings, flags=0)
            self.session.add_extension("ut_metadata")
            if mode == "loopback":
                f = lt.ip_filter()
                f.add_rule("0.0.0.0", "255.255.255.255", 1)
                f.add_rule("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", 1)
                f.add_rule("127.0.0.1", "127.0.0.1", 0)
                self.session.set_ip_filter(f)
            self.network = mode

    def identity(self, info):
        value = info.info_hashes()
        return hashes({**({"v1": str(value.v1)} if value.has_v1() else {}),
                       **({"v2": str(value.v2)} if value.has_v2() else {})})

    def describe(self, info):
        fs = info.files()
        rows = [{"index": i, "path": fs.file_path(i).replace("\\", "/"), "size": fs.file_size(i),
                 "pad": bool(fs.file_flags(i) & self.lt.file_storage.flag_pad_file),
                 "symlink": bool(fs.file_flags(i) & self.lt.file_storage.flag_symlink)}
                for i in range(fs.num_files())]
        validate_files(rows)
        if info.web_seeds():
            raise ValueError("原型禁用 web seeds")
        identities = self.identity(info)
        return {"name": info.name()[:512], "hashes": identities, "files": rows,
                "private": bool(info.priv()), "version": self.lt.__version__}

    def load_info(self, data):
        if len(data) > MAX_METADATA:
            raise ValueError("BT 元数据超限")
        raw_paths(self.lt, data)
        info = self.lt.torrent_info(data)
        self.describe(info)
        return info

    def metadata(self, entry):
        if entry.get("metadata"):
            return entry["metadata"]
        if not entry["handle"].status().has_metadata:
            return None
        info = entry["handle"].torrent_file()
        result = self.describe(info)
        for other in self.entries.values():
            if other is not entry and other.get("metadata") and overlaps(result["hashes"], other["metadata"]["hashes"]):
                raise ValueError("BT 内容身份别名冲突")
        # Never persist an arbitrary magnet or pass it to another downloader.
        params = self.lt.add_torrent_params()
        params.ti = info
        params.trackers = entry["trackers"]
        blob = self.lt.bencode(self.lt.write_torrent_file(params, self.lt.write_flags.allow_missing_piece_layer))
        self.load_info(blob)
        key = hashlib.sha256(blob).hexdigest()
        path = self.root / "metadata" / (key + ".torrent")
        no_reparse(path)
        if not path.exists():
            with path.open("xb") as output:
                output.write(blob)
        elif hashlib.sha256(path.read_bytes()).hexdigest() != key:
            raise ValueError("BT 缓存身份错误")
        result.update(metadata_key=key, peers=entry["peers"])
        entry["metadata"] = result
        entry["hashes"] = result["hashes"]
        return result

    def restricted(self, params, mode, info=None):
        lt = self.lt
        trackers = [t.url for t in info.trackers()] if info else list(params.trackers)
        validate_network(mode, trackers=trackers)
        params.trackers = trackers
        params.url_seeds = []
        params.http_seeds = []
        params.flags = (lt.torrent_flags.paused | lt.torrent_flags.upload_mode
                        | lt.torrent_flags.default_dont_download | lt.torrent_flags.apply_ip_filter
                        | lt.torrent_flags.override_trackers | lt.torrent_flags.override_web_seeds
                        | lt.torrent_flags.duplicate_is_error)
        return params

    def dispatch(self, request):
        if not isinstance(request, dict) or set(request) != {"request", "task", "attempt", "generation", "op", "data"}:
            raise ValueError("BT 消息字段无效")
        if request["generation"] != self.generation or not re.fullmatch(r"[0-9a-f-]{1,64}", str(request["task"])):
            raise ValueError("BT 消息代次无效")
        if type(request["attempt"]) is not int or not isinstance(request["data"], dict):
            raise ValueError("BT 消息类型无效")
        op, task, data = request["op"], request["task"], request["data"]
        if op == "hello":
            return {"version": self.lt.__version__, "pid": os.getpid()}
        if op == "close":
            if self.entries:
                raise ValueError("BT 活动尚未停止")
            self.closing = True
            return {}
        if op in {"preview", "add"}:
            if task in self.entries:
                raise ValueError("BT 任务已存在；请查询状态")
            self.ensure_session(data["network"])
            lt = self.lt
            if op == "preview":
                if any(e["preview"] for e in self.entries.values()):
                    raise ValueError("已有元数据读取请求")
                peers = validate_network(data["network"], data.get("magnet", ""))
                if data.get("magnet"):
                    params = lt.parse_magnet_uri(data["magnet"])
                    info = None
                else:
                    source = no_reparse(data["path"])
                    if source.stat().st_size > MAX_METADATA:
                        raise ValueError("BT 元数据超限")
                    info = self.load_info(source.read_bytes())
                    params = lt.add_torrent_params()
                    params.ti = info
                params = self.restricted(params, data["network"], info)
                preview_root = self.root / "preview" / task
                preview_root.mkdir(exist_ok=False)
                params.save_path = str(preview_root)
                if info:
                    params.file_priorities = [0] * info.num_files()
                params.flags &= ~lt.torrent_flags.paused
                bt = None
            else:
                bt = data["bt"]
                if bt["schema"] != 1 or bt["task_id"] != task or bt["network"] != data["network"]:
                    raise ValueError("BT 持久化身份错误")
                key = bt["metadata_key"]
                if not re.fullmatch("[0-9a-f]{64}", key):
                    raise ValueError("BT 元数据键无效")
                path = self.root / "metadata" / (key + ".torrent")
                no_reparse(path)
                blob = path.read_bytes()
                if hashlib.sha256(blob).hexdigest() != key:
                    raise ValueError("BT 元数据摘要错误")
                info = self.load_info(blob)
                meta = self.describe(info)
                if meta["hashes"] != bt["hashes"] or meta["files"] != bt["files"]:
                    raise ValueError("BT 任务元数据不匹配")
                priorities(bt["files"], bt["priorities"])
                verify_root(bt["root"], task, bt["hashes"], bt["files"])
                peers = bt.get("peers", [])
                if any(p[0] != "127.0.0.1" or type(p[1]) is not int or not 0 < p[1] < 65536 for p in peers):
                    raise ValueError("BT peer 无效")
                params = lt.add_torrent_params()
                # Resume bytes are only advisory: actual content is rechecked below.
                resume_path = self.root / "resume" / (task + ".resume")
                no_reparse(resume_path)
                resume_state = "missing"
                if resume_path.exists():
                    try:
                        if resume_path.stat().st_size > MAX_METADATA * 4:
                            raise ValueError("oversize")
                        params = lt.read_resume_data(resume_path.read_bytes())
                        resume_state = "loaded_rechecking"
                    except Exception:
                        params = lt.add_torrent_params()
                        resume_state = "corrupt_rechecking"
                # Discard untrusted maps, peers, tracker and path data from resume.
                params.ti = info
                params.save_path = bt["root"]
                params.part_file_dir = ""
                params.renamed_files = {}
                params.peers = []
                params.banned_peers = []
                params = self.restricted(params, data["network"], info)
                params.file_priorities = bt["priorities"]
            identity = self.identity(info) if info else hashes({
                **({"v1": str(params.info_hashes.v1)} if params.info_hashes.has_v1() else {}),
                **({"v2": str(params.info_hashes.v2)} if params.info_hashes.has_v2() else {})})
            for existing in self.entries.values():
                if overlaps(identity, existing["hashes"]):
                    raise ValueError("BT 内容已存在，拒绝第二个写入者")
            created = time.monotonic()
            handle = self.session.add_torrent(params)
            entry = {"handle": handle, "attempt": request["attempt"], "preview": op == "preview",
                     "peers": peers, "bt": bt, "metadata": None, "checked": False,
                     "recheck_requested": False,
                     "hashes": identity, "trackers": list(params.trackers),
                     "priority_confirmed": False, "phase": "metadata" if op == "preview" else "checking",
                     "resume_state": "none" if op == "preview" else resume_state,
                     "error": "", "saved": False, "tracker_error": 0, "pause_confirmed": False,
                     "discovery_started": created,
                     "discovery": {"created_ms": 0, "connect_peer_ms": None, "peer_connected_ms": None,
                         "metadata_received_ms": None, "peer_error_code": 0,
                         "explicit_peer_count": len(peers), "tracker_count": len(params.trackers)}}
            self.entries[task] = entry
            if bt:
                handle.set_download_limit(bt["download_limit"])
                handle.set_upload_limit(bt["upload_limit"])
                handle.resume()
            if op == "preview":
                for host, port in peers:
                    handle.connect_peer((host, port))
                    if entry["discovery"]["connect_peer_ms"] is None:
                        entry["discovery"]["connect_peer_ms"] = round((time.monotonic() - created) * 1000)
            return {"added": True}
        entry = self.entries.get(task)
        if op == "inspect":
            return {"present": entry is not None, "attempt": entry["attempt"] if entry else None,
                    "stopping": task in self.pending,
                    "stop": self.stopped.get((task, request["attempt"]))}
        if entry is None or entry["attempt"] != request["attempt"]:
            raise ValueError("BT 任务或尝试已过期")
        handle = entry["handle"]
        if op == "status":
            status = handle.status()
            meta = self.metadata(entry)
            # Metadata can become visible between the main-loop poll and this
            # snapshot. Drain the real queued alert before returning its timing.
            self.poll()
            selected = entry["bt"]["priorities"] if entry["bt"] else []
            progress = list(handle.file_progress(self.lt.file_progress_flags_t.piece_granularity)) if meta else []
            total = sum(f["size"] for f, p in zip(meta["files"], selected) if p) if meta else 0
            done = sum(n for n, p in zip(progress, selected) if p)
            complete = bool(total > 0 and done == total and entry["checked"] and entry["priority_confirmed"]
                            and not entry["error"] and status.is_finished and int(status.state) not in (0, 1, 7))
            return {"metadata": meta if entry["preview"] else None, "phase": entry["phase"], "downloaded": done, "total": total,
                    "download_rate": status.download_payload_rate, "upload_rate": status.upload_payload_rate,
                    "uploaded": status.all_time_upload, "payload": status.total_payload_download,
                    "peers": status.num_peers, "connected_seeds": status.num_seeds,
                    "all_seeds": None, "complete": complete, "full_seed": bool(status.is_seeding),
                    "file_progress": progress, "error": entry["error"], "tracker_error": entry["tracker_error"],
                    "resume_state": entry["resume_state"], "paused": bool(status.paused),
                    "discovery": dict(entry["discovery"]) if entry["preview"] else {}}
        if op == "stop":
            if task in self.pending:
                raise ValueError("BT 正在停止，请查询状态")
            self.pending[task] = {"request": request, "deadline": time.monotonic() + 12, "stage": "pause"}
            entry["phase"] = "stopping"
            if entry["pause_confirmed"] and handle.status().paused:
                self.after_pause(task, entry)
            else:
                handle.pause()
            return None
        raise ValueError("不支持的 BT 操作")

    def after_pause(self, task, entry):
        pending = self.pending[task]
        if entry["preview"]:
            pending["stage"] = "remove"
            self.session.remove_torrent(entry["handle"])
        else:
            pending["stage"] = "save"
            entry["handle"].save_resume_data(self.lt.save_resume_flags_t.flush_disk_cache | self.lt.save_resume_flags_t.save_info_dict)

    def poll(self):
        if self.session is None:
            return
        lt = self.lt
        for alert in self.session.pop_alerts():
            entry_item = next(((key, e) for key, e in self.entries.items()
                               if hasattr(alert, "handle") and alert.handle == e["handle"]), None)
            if not entry_item:
                continue
            task, entry = entry_item
            handle = entry["handle"]
            pending = self.pending.get(task)
            if entry["preview"]:
                discovery = entry["discovery"]
                if isinstance(alert, lt.peer_connect_alert) and discovery["peer_connected_ms"] is None:
                    discovery["peer_connected_ms"] = round((time.monotonic() - entry["discovery_started"]) * 1000)
                elif isinstance(alert, lt.metadata_received_alert):
                    discovery["metadata_received_ms"] = round((time.monotonic() - entry["discovery_started"]) * 1000)
                elif isinstance(alert, (lt.peer_error_alert, lt.peer_disconnected_alert)):
                    if alert.error.value():
                        discovery["peer_error_code"] = alert.error.value()
            if isinstance(alert, lt.torrent_checked_alert) and not entry["preview"] and not pending:
                if not entry["recheck_requested"]:
                    # 2.1.1 ignores force_recheck during checking_resume_data.
                    # Wait for initial load, then require a fresh disk check.
                    entry["recheck_requested"] = True
                    handle.force_recheck()
                else:
                    entry["checked"] = True
                    handle.prioritize_files(entry["bt"]["priorities"])
            elif isinstance(alert, lt.file_prio_alert) and entry["checked"] and not pending:
                if list(handle.get_file_priorities()) != entry["bt"]["priorities"]:
                    entry["error"] = "BT 优先级确认失败"
                    handle.pause()
                else:
                    entry["priority_confirmed"] = True
                    entry["phase"] = "sharing" if entry["bt"]["share"] else "downloading"
                    handle.unset_flags(lt.torrent_flags.upload_mode)
                    for host, port in entry["peers"]:
                        handle.connect_peer((host, port))
            elif isinstance(alert, lt.torrent_paused_alert):
                entry["pause_confirmed"] = True
                if pending and pending["stage"] == "pause":
                    self.after_pause(task, entry)
            elif isinstance(alert, lt.torrent_resumed_alert):
                entry["pause_confirmed"] = False
            elif isinstance(alert, lt.save_resume_data_alert) and pending and pending["stage"] == "save":
                path = self.root / "resume" / (task + ".resume")
                temporary = path.with_name(task + "." + uuid4().hex + ".tmp")
                try:
                    no_reparse(path)
                    data = lt.write_resume_data_buf(alert.params)
                    with temporary.open("xb") as stream:
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, path)
                    entry["saved"] = True
                except (OSError, ValueError, RuntimeError):
                    entry["error"] = "BT 恢复检查点保存失败；保留上次有效检查点"
                finally:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass
                pending["stage"] = "remove"
                self.session.remove_torrent(handle)
            elif isinstance(alert, lt.save_resume_data_failed_alert) and pending:
                entry["error"] = "BT 恢复检查点保存失败"
                pending["stage"] = "remove"
                self.session.remove_torrent(handle)
            elif isinstance(alert, lt.torrent_removed_alert) and pending:
                receipt = {"stopped": True, "resume_saved": entry["saved"], "error": entry["error"]}
                self.stopped[(task, entry["attempt"])] = receipt
                if len(self.stopped) > 256:
                    del self.stopped[next(iter(self.stopped))]
                self.reply(pending["request"], receipt)
                del self.pending[task]
                del self.entries[task]
            elif isinstance(alert, (lt.file_error_alert, lt.torrent_error_alert)):
                entry["error"] = "BT 磁盘/任务错误（代码 %d）" % alert.error.value()
                handle.pause()
            elif isinstance(alert, lt.tracker_error_alert):
                entry["tracker_error"] = alert.error.value()
        for task, pending in list(self.pending.items()):
            if time.monotonic() > pending["deadline"]:
                self.reply(pending["request"], error="BT 停止确认超时；保留任务占用")
                del self.pending[task]

    def close(self):
        if self.session is not None:
            self.session.pause()
            self.entries.clear()
            self.session = None
        self.lock.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--generation", required=True)
    args = parser.parse_args()
    host = Host(args.root, args.generation)
    messages = queue.Queue(maxsize=64)
    ended = threading.Event()
    def reader():
        buffer = bytearray()
        try:
            while not ended.is_set():
                chunk = os.read(0, 65536)
                if not chunk:
                    break
                buffer.extend(chunk)
                if len(buffer) > MAX_FRAME:
                    break
                while b"\n" in buffer:
                    line, _, rest = buffer.partition(b"\n")
                    buffer[:] = rest
                    messages.put(json.loads(line), timeout=1)
        finally:
            ended.set()
    threading.Thread(target=reader, daemon=True).start()
    try:
        while not host.closing and not ended.is_set():
            try:
                request = messages.get(timeout=.025)
            except queue.Empty:
                host.poll()
                continue
            try:
                response = host.dispatch(request)
                if response is not None:
                    host.reply(request, response)
            except Exception as error:
                if not all(k in request for k in ("request", "task", "attempt", "generation")):
                    break
                # Native exception text can contain tracker URLs and local paths.
                message = str(error) if isinstance(error, ValueError) else "BT 操作失败（" + type(error).__name__ + "）"
                host.reply(request, error=message)
            host.poll()
    finally:
        ended.set()
        host.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("BT_HOST_UNAVAILABLE:" + type(error).__name__, file=sys.stderr, flush=True)
        sys.exit(2)
