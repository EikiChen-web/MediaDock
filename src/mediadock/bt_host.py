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

from mediadock.core.bt_errors import BtInputError, BtMetainfoError, BtRemoteError
from mediadock.core.bt_metainfo import validate_nodes, validate_web_seeds, runtime_metainfo, original_trackers
from mediadock.core.bt_trackers import configuration, edit, initial, native_rows, parse_list, rows, status_rows, preview_diagnostics

from mediadock.core.bt_transfer import (
    MAX_METADATA, bt_native_save_path, bt_part_file_dir, hashes, local_directory,
    no_reparse, overlaps, priorities, safe_relative, validate_files, verify_bt_storage,
)
from mediadock.core.bt_network import (
    PROTOCOL, HOST_VERSION, default_profile, validate_profile, validate_sources,
    session_settings, task_profile,
)

MAX_FRAME = 4 * 1024 * 1024


def raw_paths(lt, data, value=None):
    """Inspect original fields with the library decoder before path sanitization."""
    value = lt.bdecode(data) if value is None else value
    validate_nodes(value)
    validate_web_seeds(value)
    info = value[b"info"]
    name = info.get(b"name.utf-8", info.get(b"name", b"" )).decode("utf-8", "strict")
    safe_relative(name)
    original = []
    for entry in info.get(b"files", []):
        relative = safe_relative("/".join(p.decode("utf-8", "strict") for p in entry.get(b"path.utf-8", entry[b"path"])))
        original.append({"index": len(original), "path": relative, "size": entry[b"length"]})
        if b"l" in entry.get(b"attr", b""):
            raise BtInputError("不支持 BT 符号链接")
    if original:
        validate_files(original)
    leaves = []
    def tree(node, parts):
        if len(parts) > 32:
            raise BtInputError("BT 目录层级超限")
        for key, child in node.items():
            if key:
                component = key.decode("utf-8", "strict")
                safe_relative(component)
                tree(child, [*parts, component])
            else:
                if b"l" in child.get(b"attr", b""):
                    raise BtInputError("不支持 BT 符号链接")
                leaves.append({"index": len(leaves), "path": "/".join(parts), "size": child[b"length"]})
    tree(info.get(b"file tree", {}), [])
    if leaves:
        validate_files(leaves)
    return value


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
        self.profile = None
        self.network_status = {"bound_port": 0, "listen_error": 0, "dht_bootstrap": False}
        self.entries = {}
        self.pending = {}
        self.stopped = {}
        self.sequence = 0
        self.closing = False
        self.limits = {"revision": 0, "download": 0, "upload": 0}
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

    def reply(self, request, value=None, error="", error_code="native_host_failure"):
        result = {k: request[k] for k in ("request", "task", "attempt", "generation")}
        result.update(ok=not error, value=value, error=error)
        if error:
            result["error_code"] = error_code
        encoded = json.dumps(result, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
        if len(encoded) > MAX_FRAME:
            raise RuntimeError("BT 响应超限")
        sys.stdout.buffer.write(encoded)
        sys.stdout.buffer.flush()

    def ensure_session(self, profile):
        profile = validate_profile(profile)
        mode = profile["mode"]
        if self.session is not None and self.profile != profile:
            raise BtInputError("BT profile 不匹配；必须先退出旧宿主再切换")
        if self.session is None:
            lt = self.lt
            settings = {**session_settings(profile), "max_metadata_size": MAX_METADATA,
                "alert_mask": int(lt.alert.category_t.error_notification | lt.alert.category_t.status_notification
                                  | lt.alert.category_t.storage_notification | lt.alert.category_t.peer_notification
                                  | lt.alert.category_t.connect_notification | lt.alert.category_t.tracker_notification
                                  | lt.alert.category_t.dht_notification)}
            self.session = lt.session(settings, flags=0)
            # Local peers otherwise belong to a class that bypasses session
            # rates. Apply the global class explicitly to every supported IP.
            classes = lt.ip_filter()
            classes.add_rule("0.0.0.0", "255.255.255.255", 1 << lt.session.global_peer_class_id)
            classes.add_rule("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", 1 << lt.session.global_peer_class_id)
            self.session.set_peer_class_filter(classes)
            self.apply_limits()
            self.session.add_extension("ut_metadata")
            if profile["pex"]:
                self.session.add_extension("ut_pex")
            f = lt.ip_filter()
            f.add_rule("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", 1)
            f.add_rule("0.0.0.0", "0.255.255.255", 1)
            f.add_rule("169.254.0.0", "169.254.255.255", 1)
            f.add_rule("224.0.0.0", "255.255.255.255", 1)
            if mode == "loopback":
                f.add_rule("0.0.0.0", "255.255.255.255", 1)
                f.add_rule("127.0.0.1", "127.0.0.1", 0)
            self.session.set_ip_filter(f)
            self.network = mode
            self.profile = profile

    def apply_limits(self):
        if self.session is not None:
            self.session.apply_settings({"download_rate_limit": self.limits["download"],
                                         "upload_rate_limit": self.limits["upload"]})
            actual = self.session.get_settings()
            if any(actual[direction + "_rate_limit"] != self.limits[direction] for direction in ("download", "upload")):
                raise BtRemoteError("BT 会话速度限制未确认")
        return {**self.limits, "applied": self.session is not None, "scope": "session_including_local_peers"}

    def resume_path(self, task):
        # Checkpoints never import peer/DNS discovery state from another profile.
        profile = self.profile or default_profile()
        directory = self.root / "resume" / profile["id"] / profile["generation"]
        no_reparse(directory)
        directory.mkdir(parents=True, exist_ok=True)
        return directory / (task + ".resume")

    def identity(self, info):
        value = info.info_hashes()
        return hashes({**({"v1": str(value.v1)} if value.has_v1() else {}),
                       **({"v2": str(value.v2)} if value.has_v2() else {})})

    def describe(self, info, source_trackers=None):
        fs = info.files()
        rows = [{"index": i, "path": fs.file_path(i).replace("\\", "/"), "size": fs.file_size(i),
                 "pad": bool(fs.file_flags(i) & self.lt.file_storage.flag_pad_file),
                 "symlink": bool(fs.file_flags(i) & self.lt.file_storage.flag_symlink)}
                for i in range(fs.num_files())]
        try:
            validate_files(rows)
        except BtInputError as error:
            raise BtMetainfoError(str(error)) from None
        if info.web_seeds():
            raise BtRemoteError("BT Web seed 运行时隔离校验失败")
        identities = self.identity(info)
        return {"name": info.name()[:512], "hashes": identities, "files": rows,
                "private": bool(info.priv()), "version": self.lt.__version__,
                "trackers": source_trackers if source_trackers is not None else [{"url": t.url, "tier": t.tier} for t in info.trackers()]}

    def load_info(self, data):
        if len(data) > MAX_METADATA:
            raise BtMetainfoError("BT 元数据超限")
        try:
            value, safe, info_bytes = runtime_metainfo(data)
            raw_paths(self.lt, data, value)
            source_trackers = original_trackers(data)
            # 2.1.1 session.add_torrent also imports ti.nodes(), independently
            # of ATP.dht_nodes. Load only the exact-byte runtime projection.
            info = self.lt.torrent_info(safe)
            if info.nodes() or info.web_seeds() or info.info_section() != info_bytes:
                raise BtRemoteError("BT metainfo 运行时隔离校验失败")
            self.describe(info, source_trackers)
        except BtMetainfoError:
            raise
        except BtRemoteError:
            raise
        except BtInputError as error:
            raise BtMetainfoError(str(error)) from None
        except Exception:
            raise BtMetainfoError("不是有效种子文件或 metainfo 结构无效") from None
        return info

    def metadata(self, entry):
        if entry.get("metadata_error"):
            return None
        if entry.get("metadata"):
            return entry["metadata"]
        if not entry["handle"].status().has_metadata:
            return None
        info = entry["handle"].torrent_file()
        config = entry["tracker_config"]
        if info.priv() and config["effective"] != config["original"]:
            # Explicit disclosure before metadata cannot be undone. Once private
            # is known, no supplementary tracker remains eligible for announce.
            config["effective"] = [dict(row) for row in config["original"]]
            config["revision"] += 1
            entry["handle"].replace_trackers(native_rows(config, self.profile))
        result = self.describe(info, [{"url": row["url"], "tier": row["tier"]} for row in config["original"]])
        for other in self.entries.values():
            if other is not entry and other.get("metadata") and overlaps(result["hashes"], other["metadata"]["hashes"]):
                raise BtInputError("BT 内容身份别名冲突")
        # Never persist an arbitrary magnet or pass it to another downloader.
        blob = entry.get("original_blob")
        if blob is None:
            params = self.lt.add_torrent_params()
            params.ti = info
            params.trackers = [item["url"] for item in config["original"]]
            params.tracker_tiers = [item["tier"] for item in config["original"]]
            blob = self.lt.bencode(self.lt.write_torrent_file(params, self.lt.write_flags.allow_missing_piece_layer))
        self.load_info(blob)
        key = hashlib.sha256(blob).hexdigest()
        path = self.root / "metadata" / (key + ".torrent")
        no_reparse(path)
        if not path.exists():
            with path.open("xb") as output:
                output.write(blob)
        elif hashlib.sha256(path.read_bytes()).hexdigest() != key:
            raise BtInputError("BT 缓存身份错误")
        result.update(metadata_key=key, peers=[] if info.priv() else entry["peers"], profile=self.profile)
        raw_value, _, _ = runtime_metainfo(blob)
        result["ignored_sources"] = {"web_seeds": validate_web_seeds(raw_value), "runtime_disabled": True}
        result["trackers"] = [{"url": item["url"], "tier": item["tier"]} for item in config["original"]]
        result["tracker_config"] = config
        result.update(preview_diagnostics(config, self.profile, result["private"]))
        entry["metadata"] = result
        entry["hashes"] = result["hashes"]
        return result

    def restricted(self, params, profile, info=None, peers=(), discovery_extra=(), tracker_view=None):
        lt = self.lt
        source = tracker_view if tracker_view is not None else ([{"url": t.url, "tier": t.tier} for t in info.trackers()] if info else None)
        trackers = [t["url"] for t in source] if source is not None else list(params.trackers)
        tiers = [t["tier"] for t in source] if source is not None else list(params.tracker_tiers)
        if info is not None:
            # Known metainfo can be viewed without a discovery source. Retain
            # originals elsewhere, but give native only the profile-safe view.
            effective = native_rows(initial([{"url": url, "tier": tiers[i] if i < len(tiers) else 0}
                                             for i, url in enumerate(trackers)]), profile)
            validate_sources(profile, trackers=[item["url"] for item in effective])
            params.trackers = [item["url"] for item in effective]
            params.tracker_tiers = [item["tier"] for item in effective]
        else:
            # Unknown magnets still require the existing source/consent policy.
            _, allowed = validate_sources(profile, trackers=[*trackers, *discovery_extra], explicit_peers=bool(peers))
            params.trackers = [url for url in trackers if url in allowed]
            params.tracker_tiers = [tiers[i] if i < len(tiers) else 0 for i,t in enumerate(trackers) if t in allowed]
        params.url_seeds = []
        params.http_seeds = []
        params.flags = (lt.torrent_flags.paused | lt.torrent_flags.upload_mode
                        | lt.torrent_flags.default_dont_download | lt.torrent_flags.apply_ip_filter
                        | lt.torrent_flags.override_trackers | lt.torrent_flags.override_web_seeds
                        | lt.torrent_flags.duplicate_is_error)
        params.flags |= lt.torrent_flags.disable_lsd
        if not profile["dht"] or (info and info.priv()):
            params.flags |= lt.torrent_flags.disable_dht
        if not profile["pex"] or (info and info.priv()):
            params.flags |= lt.torrent_flags.disable_pex
        params.peers = []
        params.banned_peers = []
        params.dht_nodes = []
        if params.ti is not None and params.ti.nodes():
            raise BtRemoteError("BT metainfo 节点隔离校验失败")
        if params.ti is not None and params.ti.web_seeds():
            raise BtRemoteError("BT Web seed 运行时隔离校验失败")
        return params

    def dispatch(self, request):
        if not isinstance(request, dict) or set(request) != {"request", "task", "attempt", "generation", "op", "data"}:
            raise BtInputError("BT 消息字段无效")
        if request["generation"] != self.generation or not re.fullmatch(r"[0-9a-f-]{1,64}", str(request["task"])):
            raise BtInputError("BT 消息代次无效")
        if type(request["attempt"]) is not int or not isinstance(request["data"], dict):
            raise BtInputError("BT 消息类型无效")
        op, task, data = request["op"], request["task"], request["data"]
        if op == "hello":
            return {"version": self.lt.__version__, "pid": os.getpid(), "protocol": PROTOCOL, "host_version": HOST_VERSION}
        if op == "limits":
            from mediadock.models.settings import rate_limit
            if set(data) != {"revision", "download", "upload"} or type(data["revision"]) is not int or data["revision"] < 1:
                raise BtInputError("BT 速度配置版本无效")
            checked = {"revision": data["revision"], "download": rate_limit(data["download"]), "upload": rate_limit(data["upload"])}
            if checked["revision"] < self.limits["revision"] or (checked["revision"] == self.limits["revision"] and checked != self.limits):
                raise BtInputError("BT 速度配置已过期")
            self.limits = checked
            return self.apply_limits()
        if op == "close":
            if self.entries:
                raise BtInputError("BT 活动尚未停止")
            self.closing = True
            return {}
        if op in {"preview", "add"}:
            if task in self.entries:
                raise BtInputError("BT 任务已存在；请查询状态")
            profile = data.get("profile")
            if profile is None and data["network"] == "loopback":
                profile = default_profile()
            profile = validate_profile(profile)
            if data["network"] != profile["mode"]:
                raise BtInputError("BT 网络模式与 profile 不匹配")
            self.ensure_session(profile)
            lt = self.lt
            if op == "preview":
                if any(e["preview"] for e in self.entries.values()):
                    raise BtInputError("已有元数据读取请求")
                supplement = data.get("supplement", "")
                supplement_urls = []
                if supplement:
                    if not data.get("magnet") or data.get("public_consent") is not True or data.get("disclosure_consent") is not True:
                        raise BtInputError("未知 Magnet 补充 Tracker 需要公开声明及披露确认")
                    parsed = parse_list(supplement, profile)
                    if not parsed["valid"] or parsed["invalid"]:
                        raise BtInputError("Tracker 补充含无效条目或为空")
                    supplement_urls = parsed["urls"]
                peers, _ = validate_sources(profile, data.get("magnet", ""), trackers=supplement_urls)
                if data.get("magnet"):
                    params = lt.parse_magnet_uri(data["magnet"])
                    info = None
                else:
                    source = no_reparse(data["path"])
                    if source.stat().st_size > MAX_METADATA:
                        raise BtMetainfoError("BT 元数据超限")
                    blob = source.read_bytes()
                    info = self.load_info(blob)
                    params = lt.add_torrent_params()
                    params.ti = info
                source_trackers = original_trackers(blob) if info else [
                    {"url": url, "tier": params.tracker_tiers[i] if i < len(params.tracker_tiers) else 0}
                    for i, url in enumerate(params.trackers)]
                config = initial(source_trackers)
                params = self.restricted(params, profile, info, peers, discovery_extra=supplement_urls,
                                         tracker_view=source_trackers if info else None)
                if info is not None:
                    effective = native_rows(config, profile)
                    validate_sources(profile, trackers=[item["url"] for item in effective])
                    params.trackers = [item["url"] for item in effective]
                    params.tracker_tiers = [item["tier"] for item in effective]
                if supplement:
                    config = edit({"private": None, "public_tracker_consent": True,
                                   "profile": profile, "trackers": config}, "add", text=supplement)
                    effective = native_rows(config, profile)
                    validate_sources(profile, trackers=[item["url"] for item in effective], explicit_peers=bool(peers))
                    params.trackers = [item["url"] for item in effective]
                    params.tracker_tiers = [item["tier"] for item in effective]
                if info and info.priv():
                    peers = []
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
                    raise BtInputError("BT 持久化身份错误")
                if task_profile(bt) != profile:
                    raise BtInputError("BT 任务与活动 profile 不匹配")
                key = bt["metadata_key"]
                if not re.fullmatch("[0-9a-f]{64}", key):
                    raise BtInputError("BT 元数据键无效")
                path = self.root / "metadata" / (key + ".torrent")
                no_reparse(path)
                blob = path.read_bytes()
                if hashlib.sha256(blob).hexdigest() != key:
                    raise BtInputError("BT 元数据摘要错误")
                info = self.load_info(blob)
                meta = self.describe(info, original_trackers(blob))
                if meta["hashes"] != bt["hashes"] or meta["files"] != bt["files"]:
                    raise BtInputError("BT 任务元数据不匹配")
                priorities(bt["files"], bt["priorities"])
                verify_bt_storage(bt, task, bt["hashes"], bt["files"])
                peers = [] if info.priv() else bt.get("peers", [])
                for peer in peers:
                    if not isinstance(peer, list) or len(peer) != 2 or type(peer[1]) is not int:
                        raise BtInputError("BT peer 无效")
                    validate_sources(profile, "magnet:?x.pe=" + str(peer[0]) + ":" + str(peer[1]))
                params = lt.add_torrent_params()
                # Resume bytes are only advisory: actual content is rechecked below.
                resume_path = self.resume_path(task)
                # Phase 2A loopback checkpoints contain no public discovery state.
                if profile == default_profile() and not resume_path.exists():
                    resume_path = self.root / "resume" / (task + ".resume")
                no_reparse(resume_path)
                resume_state = "missing"
                if resume_path.exists():
                    try:
                        if resume_path.stat().st_size > MAX_METADATA * 4:
                            raise BtInputError("oversize")
                        params = lt.read_resume_data(resume_path.read_bytes())
                        resume_state = "loaded_rechecking"
                    except Exception:
                        params = lt.add_torrent_params()
                        resume_state = "corrupt_rechecking"
                # Discard untrusted maps, peers, tracker and path data from resume.
                params.ti = info
                params.save_path = bt_native_save_path(bt)
                params.part_file_dir = bt_part_file_dir(bt, task)
                params.renamed_files = {}
                params.peers = []
                params.banned_peers = []
                # Resume's per-piece priorities can override the new file
                # selection even when get_file_priorities() reports its ACK.
                # Task file priorities are the sole selection authority.
                params.piece_priorities = []
                config = self.checked_tracker_config(bt, meta, info)
                effective = native_rows(config, profile)
                params = self.restricted(params, profile, info, peers,
                                         discovery_extra=[item["url"] for item in effective], tracker_view=meta["trackers"])
                params.file_priorities = bt["priorities"]
                params.trackers = [item["url"] for item in effective]
                params.tracker_tiers = [item["tier"] for item in effective]
            maintenance = data.get("maintenance", False)
            if type(maintenance) is not bool or (maintenance and op != "add"):
                raise BtInputError("BT 文件操作类型无效")
            if maintenance:
                peers = []
                params.trackers = []
                params.tracker_tiers = []
                params.flags |= (lt.torrent_flags.stop_when_ready | lt.torrent_flags.disable_dht
                                 | lt.torrent_flags.disable_pex | lt.torrent_flags.disable_lsd)
            identity = self.identity(info) if info else hashes({
                **({"v1": str(params.info_hashes.v1)} if params.info_hashes.has_v1() else {}),
                **({"v2": str(params.info_hashes.v2)} if params.info_hashes.has_v2() else {})})
            for existing in self.entries.values():
                if overlaps(identity, existing["hashes"]):
                    raise BtInputError("BT 内容已存在，拒绝第二个写入者")
            created = time.monotonic()
            handle = self.session.add_torrent(params)
            entry = {"handle": handle, "attempt": request["attempt"], "preview": op == "preview",
                     "peers": peers, "bt": bt, "metadata": None, "checked": False,
                     "recheck_requested": False,
                     "maintenance": maintenance,
                     "hashes": identity, "trackers": list(params.trackers), "tracker_tiers": list(params.tracker_tiers),
                     "original_blob": blob if info else None,
                     "tracker_config": config,
                     "announce_requested": None,
                     "priority_confirmed": False, "phase": "metadata" if op == "preview" else "checking",
                     "resume_state": "none" if op == "preview" else resume_state,
                     "error": "", "saved": False, "tracker_error": 0, "tracker_state": "idle", "pause_confirmed": False,
                     "discovery_started": created,
                     "discovery": {"created_ms": 0, "connect_peer_ms": None, "peer_connected_ms": None,
                         "metadata_received_ms": None, "peer_error_code": 0,
                         "explicit_peer_count": len(peers), "tracker_count": len(params.trackers)}}
            self.entries[task] = entry
            if bt:
                handle.set_download_limit(0)
                handle.set_upload_limit(0)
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
            raise BtInputError("BT 任务或尝试已过期")
        if entry.get('maintenance') and op in {'trackers', 'announce'}:
            raise BtInputError('文件维护期间不允许 Tracker 通告或运行时修改')
        handle = entry["handle"]
        if op == "trackers":
            if task in self.pending or entry["preview"]:
                raise BtInputError("BT 正在停止或读取元数据")
            metadata = self.describe(handle.torrent_file(), original_trackers(entry["original_blob"]))
            config = self.checked_tracker_config({**entry["bt"], "trackers": data.get("config")}, metadata, handle.torrent_file())
            previous = entry["tracker_config"]
            if config["revision"] < previous["revision"] or (config["revision"] == previous["revision"] and
                    config["effective"] != previous["effective"]):
                raise BtInputError("Tracker 配置版本过期")
            desired = native_rows(config, self.profile)
            if config["revision"] > previous["revision"]:
                handle.replace_trackers(desired)
                # trackers() synchronizes with the native session; do not claim
                # application based solely on the asynchronous setter returning.
                actual = [{"url": item["url"], "tier": item["tier"]} for item in handle.trackers()]
                if sorted(actual, key=lambda item: (item["tier"], item["url"])) != sorted(desired, key=lambda item: (item["tier"], item["url"])):
                    raise BtInputError("Tracker 宿主配置未确认")
                entry["tracker_config"] = config
            return {"revision": config["revision"], "applied": True}
        if op == "announce":
            if (task in self.pending or entry["preview"] or handle.status().paused
                    or data.get("revision") != entry["tracker_config"]["revision"]):
                raise BtInputError("BT 未活动或 Tracker 配置尚未确认")
            now = time.monotonic()
            if entry["announce_requested"] is None or now - entry["announce_requested"] >= 30:
                handle.force_reannounce()
                entry["announce_requested"] = now
            return {"revision": data["revision"], "requested": True, "message": "已请求重新通告；遵守最短间隔，尚不代表收到响应"}
        if op == "status":
            status = handle.status()
            meta = self.metadata(entry)
            # Metadata can become visible between the main-loop poll and this
            # snapshot. Drain the real queued alert before returning its timing.
            self.poll()
            selected = entry["bt"]["priorities"] if entry["bt"] else []
            progress = list(handle.file_progress(self.lt.file_progress_flags_t.piece_granularity)) if meta else []
            transferred = list(handle.file_progress()) if meta else []
            total = sum(f["size"] for f, p in zip(meta["files"], selected) if p) if meta else 0
            done = sum(n for n, p in zip(progress, selected) if p)
            complete = bool(total > 0 and done == total and entry["checked"] and entry["priority_confirmed"]
                            and not entry["error"] and status.is_finished and int(status.state) not in (0, 1, 7))
            peer_sources = {"dht": 0, "pex": 0, "tracker": 0}
            for peer in handle.get_peer_info():
                for source in peer_sources:
                    if int(peer.source) & int(getattr(self.lt.peer_info, source)):
                        peer_sources[source] += 1
            network = dict(self.network_status)
            network.update(configured_port=self.profile["listen_port"],
                bound_port=self.session.listen_port() if self.profile["mode"] != "socks5" else 0,
                dht_nodes=int(self.session.status().dht_nodes))
            if network["listen_error"] and self.profile["mode"] != "socks5":
                entry["error"] = "BT 监听失败（代码 %d）；请更换端口" % network["listen_error"]
            phase = entry["phase"]
            if phase == "downloading" and not complete and not status.num_peers:
                phase = "waiting_peers"
            return {"metadata": meta if entry["preview"] else None, "phase": phase, "downloaded": done, "total": total,
                    "download_rate": status.download_payload_rate, "upload_rate": status.upload_payload_rate,
                    "uploaded": status.all_time_upload, "payload": status.total_payload_download,
                    "payload_upload": status.total_payload_upload,
                    "protocol_download": max(0, status.total_download - status.total_payload_download),
                    "peers": status.num_peers, "connected_seeds": status.num_seeds,
                    "all_seeds": None, "complete": complete, "full_seed": bool(status.is_seeding),
                    "file_progress": progress, "error": entry["error"], "tracker_error": entry["tracker_error"],
                    "file_transferred": transferred, "file_verified": bool(entry["checked"] and entry["priority_confirmed"]),
                    "file_operation_complete": bool(entry.get("maintenance") and entry["checked"] and entry["priority_confirmed"]),
                    "file_priorities": list(handle.get_file_priorities()) if meta else [],
                    "error_code": entry.get("error_code", "native_host_failure") if entry["error"] else "",
                    "tracker_state": entry.get("tracker_state", "idle"),
                    "trackers": status_rows(entry["tracker_config"], handle.trackers(), self.profile),
                    "tracker_revision": entry["tracker_config"]["revision"],
                    "tracker_config": entry["tracker_config"],
                    "resume_state": entry["resume_state"], "paused": bool(status.paused),
                    "network_status": network, "peer_sources": peer_sources,
                    "discovery": dict(entry["discovery"]) if entry["preview"] else {}}
        if op == "stop":
            if task in self.pending:
                raise BtInputError("BT 正在停止，请查询状态")
            self.pending[task] = {"request": request, "deadline": time.monotonic() + 12, "stage": "pause"}
            entry["phase"] = "stopping"
            if entry["pause_confirmed"] and handle.status().paused:
                self.after_pause(task, entry)
            else:
                handle.pause()
            return None
        raise BtInputError("不支持的 BT 操作")

    def checked_tracker_config(self, bt, metadata, info=None):
        original = initial(metadata["trackers"])
        config = configuration(bt, metadata["trackers"])
        def identity(items):
            return [(row["url"], row["tier"]) for row in items]
        if identity(config["original"]) != identity(original["original"]):
            # RC1–RC5 persisted normalized/de-duplicated originals. Accept only
            # that exact provable projection; do not rebuild effective rows.
            try:
                legacy = rows([{"url": t.url, "tier": t.tier} for t in info.trackers()] if info is not None else metadata["trackers"])
            except (BtInputError, UnicodeError):
                raise BtInputError("原始 Tracker 身份不匹配") from None
            if identity(config["original"]) != identity(legacy):
                raise BtInputError("原始 Tracker 身份不匹配")
        if metadata["private"] and identity(config["effective"]) != identity(config["original"]):
            raise BtInputError("Private torrent 的授权 Tracker 只读")
        return config

    def after_pause(self, task, entry):
        pending = self.pending[task]
        # Freeze counters after the pause acknowledgement, before removing the
        # handle, so a caller can account for traffic during stop convergence.
        status = entry["handle"].status()
        pending["traffic"] = {"download": int(status.total_download),
            "upload": int(status.total_upload), "payload_download": int(status.total_payload_download),
            "payload_upload": int(status.total_payload_upload)}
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
            if hasattr(lt, "listen_failed_alert") and isinstance(alert, lt.listen_failed_alert):
                self.network_status["listen_error"] = alert.error.value()
            elif hasattr(lt, "listen_succeeded_alert") and isinstance(alert, lt.listen_succeeded_alert):
                self.network_status["bound_port"] = alert.port
            elif hasattr(lt, "dht_bootstrap_alert") and isinstance(alert, lt.dht_bootstrap_alert):
                self.network_status["dht_bootstrap"] = True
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
                    try:
                        self.metadata(entry)
                    except Exception as error:
                        # A malformed/oversized Magnet or unwritable cache is a
                        # preview failure, never authority to close other writers.
                        entry["metadata_error"] = True
                        entry["error"] = str(error) if isinstance(error, BtMetainfoError) else "BT 元数据验证或缓存失败；本次预览已停止"
                        entry["error_code"] = getattr(error, "code", "native_host_failure")
                        try:
                            handle.replace_trackers([])
                            handle.pause()
                        except Exception:
                            pass  # Stop convergence remains the owner's authority.
                elif isinstance(alert, (lt.peer_error_alert, lt.peer_disconnected_alert)):
                    if alert.error.value():
                        discovery["peer_error_code"] = alert.error.value()
            if isinstance(alert, lt.torrent_checked_alert) and not entry["preview"] and not pending:
                if not entry["recheck_requested"]:
                    # 2.1.1 ignores force_recheck during checking_resume_data.
                    # Wait for initial load, then require a fresh disk check.
                    entry["recheck_requested"] = True
                    if entry.get("maintenance"):
                        handle.set_flags(lt.torrent_flags.stop_when_ready)
                    handle.force_recheck()
                    if entry.get("maintenance"):
                        handle.resume()
                else:
                    entry["checked"] = True
                    handle.prioritize_files(entry["bt"]["priorities"])
            elif isinstance(alert, lt.file_prio_alert) and entry["checked"] and not pending:
                if list(handle.get_file_priorities()) != entry["bt"]["priorities"]:
                    entry["error"] = "BT 优先级确认失败"
                    handle.pause()
                else:
                    entry["priority_confirmed"] = True
                    if entry.get("maintenance"):
                        entry["phase"] = "file_operation_complete"
                        handle.pause()
                    else:
                        meta = self.metadata(entry)
                        selected = entry["bt"]["priorities"]
                        progress = list(handle.file_progress(self.lt.file_progress_flags_t.piece_granularity)) if meta else []
                        total = sum(f["size"] for f, p in zip(meta["files"], selected) if p) if meta else 0
                        done = sum(n for n, p in zip(progress, selected) if p)
                        if entry["bt"]["share"] and (total <= 0 or done != total or not handle.status().is_finished):
                            entry["error"] = "所选文件内容缺失或校验未通过，无法做种；请检查文件或重新下载"
                            entry["error_code"] = "bt_seed_verification_failed"
                            handle.pause()
                        else:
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
                path = self.resume_path(task)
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
                receipt = {"stopped": True, "resume_saved": entry["saved"], "error": entry["error"],
                           "traffic": pending["traffic"]}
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
                entry["tracker_state"] = "retrying"
            elif isinstance(alert, lt.tracker_announce_alert):
                entry["tracker_state"] = "announcing"
            elif isinstance(alert, lt.tracker_reply_alert):
                entry["tracker_state"] = "ok"
                try:
                    live_rows = status_rows(entry["tracker_config"], handle.trackers(), self.profile)
                    remaining_error = next((r["error_code"] for r in live_rows if r.get("error_code")), 0)
                    entry["tracker_error"] = int(remaining_error or 0)
                except Exception:
                    entry["tracker_error"] = 0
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
                message = str(error) if isinstance(error, BtInputError) else "BT 操作失败（" + type(error).__name__ + "）"
                host.reply(request, error=message, error_code=getattr(error, "code", "native_host_failure"))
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
