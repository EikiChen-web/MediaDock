"""Verify the complete managed BT sidecar, without importing native code."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import stat

from .bt_network import PROTOCOL, valid_host_version
from .bt_transfer import no_reparse, safe_relative

RUNTIME_FILES = frozenset({
    "BtEngineHost.exe", "libtorrent/__init__.pyd", "python312.dll",
    "_bz2.pyd", "_ctypes.pyd", "_decimal.pyd", "_hashlib.pyd", "_lzma.pyd", "_queue.pyd",
    "_socket.pyd", "_uuid.pyd", "_wmi.pyd", "select.pyd", "unicodedata.pyd",
    "libcrypto-3-x64.dll", "libffi-8.dll", "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll",
})
NOTICES = frozenset({"licenses/libtorrent.txt", "licenses/python.txt", "licenses/native-notices.txt"})

# Audited GK inventory 92189054a7bd1e341898980bc28d72d6df84846ed1bf89475925f5506ab2f740.
# This is a layout contract, not a wildcard search or system-DLL fallback.
RUNTIME_FILES_V2 = RUNTIME_FILES | frozenset({
    "_multiprocessing.pyd", "_sqlite3.pyd", "_ssl.pyd", "libssl-3-x64.dll",
    "pyexpat.pyd", "python3.dll", "shiboken6.abi3.dll", "sqlite3.dll",
    "shiboken6/msvcp140.dll", "shiboken6/msvcp140_1.dll", "shiboken6/msvcp140_2.dll",
    "shiboken6/msvcp140_codecvt_ids.dll", "shiboken6/Shiboken.pyd",
})
LAYOUT_V2 = "rc9-host-runtime-32-v2"
FIELDS = frozenset({"schema", "component", "protocol", "host_version", "libtorrent",
                    "python", "source_snapshot_sha256", "files"})


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate inventory key")
        result[key] = value
    return result


def _regular_file(path):
    path = no_reparse(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("inventory members must be ordinary unlinked files")
    return path, info


def verify_component(directory):
    """Fail closed on missing/extra files, links, incompatible identity or hashes."""
    try:
        directory = no_reparse(Path(directory).absolute())
        manifest, manifest_info = _regular_file(directory / "inventory.json")
        if not 0 < manifest_info.st_size <= 128 * 1024:
            raise ValueError()
        value = json.loads(manifest.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        if not isinstance(value, dict) or type(value.get("schema")) is not int:
            raise ValueError()
        schema = value["schema"]
        if schema == 1:
            expected = RUNTIME_FILES | NOTICES
            if not FIELDS <= value.keys() or value.keys() - (FIELDS | {"commit"}):
                raise ValueError()
        elif schema == 2:
            expected = RUNTIME_FILES_V2 | NOTICES
            if (value.keys() != FIELDS | {"layout_version", "commit"}
                    or value.get("layout_version") != LAYOUT_V2
                    or value.get("host_version") != "0.3.0-beta2"):
                raise ValueError()
        else:
            raise ValueError()
        if (value.get("component") != "bt_host"
                or type(value.get("protocol")) is not int or value["protocol"] != PROTOCOL
                or not valid_host_version(value.get("host_version"))
                or value.get("libtorrent") != "2.1.1.0" or value.get("python") != "3.12.14"
                or not isinstance(value.get("source_snapshot_sha256"), str)
                or not re.fullmatch("[0-9a-f]{64}", value.get("source_snapshot_sha256", ""))):
            raise ValueError()
        if "commit" in value and (not isinstance(value["commit"], str)
                                  or not re.fullmatch("[0-9a-f]{40}", value["commit"])):
            raise ValueError()
        records = value["files"]
        if not isinstance(records, list) or len(records) != len(expected):
            raise ValueError()
        seen = set()
        for item in records:
            if not isinstance(item, dict) or item.keys() != {"path", "bytes", "sha256"}:
                raise ValueError()
            name = safe_relative(item["path"])
            if name not in expected or name in seen:
                raise ValueError()
            seen.add(name)
            path, info = _regular_file(directory / name)
            if (type(item["bytes"]) is not int or item["bytes"] <= 0
                    or info.st_size != item["bytes"] or not isinstance(item["sha256"], str)
                    or not re.fullmatch("[0-9a-f]{64}", item["sha256"])):
                raise ValueError()
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]:
                    raise ValueError()
        actual = set()
        for path in directory.rglob("*"):
            no_reparse(path)
            if path.is_file():
                actual.add(path.relative_to(directory).as_posix())
        if actual != expected | {"inventory.json"}:
            raise ValueError()
        return value
    except (OSError, KeyError, TypeError, ValueError):
        raise RuntimeError("BT bundled 组件缺失、损坏或版本不兼容；HTTP / 视频仍可使用") from None
