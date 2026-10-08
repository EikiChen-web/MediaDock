"""BT task identities and managed paths. No native or Qt imports."""
from __future__ import annotations

import json
import ntpath
import os
from pathlib import Path
import re
import stat
import unicodedata
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from .bt_errors import BtInputError as ValueError

ENGINE = "libtorrent_bt"
MAX_METADATA = 2 * 1024 * 1024
MAX_FILES = 10000
MAX_PATH = 220
MAX_NATIVE_PATH = 1024  # UTF-16 units; fixed native Windows long-path support.


def is_bt_task(task):
    return "bt" in (task.get("raw_options") or {})


def hashes(value):
    if not isinstance(value, dict) or not value or set(value) - {"v1", "v2"}:
        raise ValueError("BT 内容身份无效")
    result = {}
    for kind, digest in value.items():
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{%d}" % (40 if kind == "v1" else 64), digest):
            raise ValueError("BT 内容身份无效")
        result[kind] = digest
    return result


def overlaps(left, right):
    return any(right.get(kind) == value for kind, value in hashes(left).items())


def assert_unique(identities, tasks, task_id=""):
    for task in tasks:
        if task.get("id") != task_id and is_bt_task(task):
            if overlaps(identities, task["raw_options"]["bt"]["hashes"]):
                raise ValueError("相同 BT 内容已存在，请使用已有任务")


def safe_relative(value):
    if not isinstance(value, str) or len(value) > MAX_PATH:
        raise ValueError("BT 文件路径过长或无效")
    if "\\" in value or ntpath.splitdrive(value)[0] or value.startswith("/"):
        raise ValueError("BT 文件路径必须是安全相对路径")
    parts = value.split("/")
    for part in parts:
        if (not part or len(part.encode("utf-16-le")) // 2 > 255
                or part in {".", ".."} or part[-1] in " ."
                or re.search(r'[<>:"\\|?*\x00-\x1f\x7f]', part)
                or re.match(r"(?i)^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", part)
                or part.casefold().startswith(".mediadock")):
            raise ValueError("BT 文件含不安全的 Windows 路径")
    return value


def validate_files(files):
    if not isinstance(files, list) or not 0 < len(files) <= MAX_FILES:
        raise ValueError("BT 文件数量无效或超限")
    seen = set()
    for index, entry in enumerate(files):
        if entry.get("index") != index or type(entry.get("size")) is not int or entry["size"] < 0:
            raise ValueError("BT 文件清单无效")
        path = safe_relative(entry.get("path"))
        key = unicodedata.normalize("NFC", path).casefold()
        if key in seen:
            raise ValueError("BT 文件路径冲突")
        seen.add(key)
        if entry.get("symlink"):
            raise ValueError("不支持 BT 符号链接")
    for path in seen:
        parts = path.split("/")
        if any("/".join(parts[:i]) in seen for i in range(1, len(parts))):
            raise ValueError("BT 文件与目录路径冲突")
    return files


def priorities(files, selected):
    validate_files(files)
    if not isinstance(selected, list) or len(selected) != len(files) or any(type(v) is not int or v not in {0, 4, 7} for v in selected):
        raise ValueError("BT 文件优先级无效")
    if any(v and f.get("pad") for f, v in zip(files, selected)):
        raise ValueError("不能选择 pad 文件")
    if not sum(f["size"] for f, v in zip(files, selected) if v):
        raise ValueError("请选择至少一个非空文件")
    return selected


def filesystem_path(path):
    """Use Windows extended paths for I/O, keeping ordinary task identities."""
    path = Path(path).absolute()
    if os.name == "nt" and not str(path).startswith("\\\\"):
        return Path("\\\\?\\" + str(path))
    return path


def no_reparse(path):
    path = Path(path).absolute()
    for entry in [path, *path.parents]:
        candidate = filesystem_path(entry)
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("BT 不支持链接或 reparse 路径")
    return path


def local_directory(path):
    if str(path).startswith("\\\\"):
        raise ValueError("BT 目标必须是本机已有目录")
    path = no_reparse(path)
    if not path.is_dir() or str(path).startswith("\\\\"):
        raise ValueError("BT 目标必须是本机已有目录")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) != 3:
            raise ValueError("BT 原型只支持本机固定驱动器")
    return path


def validate_targets(root, files):
    root = Path(root).absolute()
    for entry in validate_files(files):
        target = no_reparse(root / entry["path"])
        if (len(str(target).encode("utf-16-le")) // 2 > MAX_NATIVE_PATH
                or not target.is_relative_to(root)):
            raise ValueError("BT 目标路径超限")


def reserve_root(parent, task_id, identities, files=None):
    parent = local_directory(parent)
    root = parent / ("MediaDock-BT-" + task_id)
    if len(str(root)) > 150:
        raise ValueError("请选择更短的 BT 保存目录")
    if files is not None:
        validate_targets(root, files)
    root.mkdir()
    marker = root / ".mediadock-owner.json"
    directory_identity = root.lstat()
    marker_identity = None
    try:
        with marker.open("x", encoding="utf-8") as stream:
            marker_identity = os.fstat(stream.fileno())
            json.dump({"schema": 1, "task": task_id, "hashes": hashes(identities)}, stream)
    except Exception:
        # Only remove our own newly created, unchanged, empty directory/file.
        # No recursive operation, and no cleanup of a historical reservation.
        try:
            no_reparse(root)
            current = root.lstat()
            if (current.st_dev, current.st_ino) == (directory_identity.st_dev, directory_identity.st_ino):
                children = list(root.iterdir())
                if children == [marker] and marker_identity is not None:
                    no_reparse(marker)
                    current_marker = marker.lstat()
                    if (current_marker.st_dev, current_marker.st_ino) == (marker_identity.st_dev, marker_identity.st_ino):
                        marker.unlink()
                        children = list(root.iterdir())
                if not children:
                    root.rmdir()
        except (OSError, ValueError):
            pass  # Keep unexpected content/identity; never remove it for cleanup.
        raise
    return str(root)


def verify_root(root, task_id, identities, files):
    root = local_directory(root)
    marker = root / ".mediadock-owner.json"
    no_reparse(marker)
    record = json.loads(marker.read_text(encoding="utf-8"))
    if record != {"schema": 1, "task": task_id, "hashes": hashes(identities)}:
        raise ValueError("BT 目录所有权不匹配")
    validate_targets(root, files)
    # Check unexpected reparse points too, including partfile and empty folders.
    for base, dirs, names in os.walk(filesystem_path(root), followlinks=False):
        for name in dirs + names:
            no_reparse(Path(base) / name)
    return root


def discard_empty_reservation(task):
    """Undo only this fresh task's empty owned reservation; never delete payload."""
    bt = task["raw_options"]["bt"]
    root = local_directory(bt["root"])
    marker = root / ".mediadock-owner.json"
    no_reparse(marker)
    expected = {"schema": 1, "task": task["id"], "hashes": hashes(bt["hashes"])}
    if json.loads(marker.read_text(encoding="utf-8")) != expected:
        raise ValueError("BT 目录所有权不匹配")
    if list(root.iterdir()) != [marker]:
        return False
    marker.unlink()
    try:
        root.rmdir()  # Nonrecursive; an unexpected new file prevents removal.
    except OSError:
        # Preserve ownership if a concurrent file prevents empty-root removal.
        no_reparse(root)
        with marker.open("x", encoding="utf-8") as stream:
            json.dump(expected, stream)
        raise
    return True


def validate_network(mode, magnet="", trackers=()):
    if mode not in {"loopback", "direct"}:
        raise ValueError("BT 代理尚未实现；请选择本机演示或明确直连")
    peers = []
    if magnet:
        if len(magnet) > 16384 or not magnet.startswith("magnet:?"):
            raise ValueError("无效磁力链接")
        fields = parse_qsl(urlsplit(magnet).query, keep_blank_values=True)
        if any(k not in {"xt", "dn", "tr", "x.pe"} for k, _ in fields):
            raise ValueError("不支持磁力链接的外部获取字段")
        trackers = [*trackers, *(v for k, v in fields if k == "tr")]
        for key, value in fields:
            if key == "x.pe":
                host, sep, port = value.rpartition(":")
                if not sep or host != "127.0.0.1" or not port.isdecimal() or not 0 < int(port) < 65536:
                    raise ValueError("原型只接受明确的本机 peer")
                peers.append([host, int(port)])
    for value in trackers:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https", "udp"} or not parsed.hostname:
            raise ValueError("Tracker 地址无效")
        if mode == "loopback" and parsed.hostname != "127.0.0.1":
            raise ValueError("本机演示禁止非本机 tracker")
    return peers


def make_bt_task(metadata, parent, selected, mode, down_limit=0, up_limit=0):
    from .bt_network import default_profile, validate_profile
    identities = hashes(metadata["hashes"])
    files = validate_files(metadata["files"])
    selected = priorities(files, selected)
    profile = validate_profile(metadata.get("profile", default_profile()))
    if profile["mode"] != mode:
        raise ValueError("BT 元数据与网络 profile 不匹配；请重新读取")
    if any(type(n) is not int or not 0 <= n <= 1024**3 for n in (down_limit, up_limit)):
        raise ValueError("BT 限速无效（0 表示不限速）")
    task_id = str(uuid4())
    # Validate all metadata before reserving a directory.
    root = ""
    bt = {"schema": 1, "engine": ENGINE, "task_id": task_id, "hashes": identities,
          "files": files, "priorities": selected, "root": root, "network": mode,
          "peers": metadata.get("peers", []), "metadata_key": metadata["metadata_key"],
          "download_limit": down_limit, "upload_limit": up_limit, "share": False,
          "phase": "queued", "attempt": 0, "resume_generation": 0,
          "uploaded": 0, "selected_complete": False}
    bt.update(profile=profile, private=bool(metadata.get("private", False)), network_history=[])
    bt["creation_profile"] = dict(profile)
    from .bt_trackers import initial
    bt["trackers"] = initial(metadata.get("trackers", []))
    if metadata.get("tracker_config"):
        from .bt_trackers import configuration
        bt["trackers"] = configuration({"trackers": metadata["tracker_config"]})
    if metadata.get("original_source"):
        bt["import_source"] = metadata["original_source"]
    if metadata.get("global_trackers_snapshot"):
        from copy import deepcopy
        bt["global_trackers_snapshot"] = deepcopy(metadata["global_trackers_snapshot"])
    root = reserve_root(parent, task_id, identities, files)
    bt["root"] = root
    task = {"id": task_id, "url": "bt:" + next(iter(identities.values())), "site": "bt",
            "title": metadata["name"], "output_path": root, "status": "pending",
            "total_bytes": sum(f["size"] for f, v in zip(files, selected) if v),
            "proxy_mode": "direct", "cookie_mode": "none", "raw_options": {"bt": bt}}
    try:
        verify_root(root, task_id, identities, files)
    except Exception:
        discard_empty_reservation(task)
        raise
    return task
