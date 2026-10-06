"""Verify the complete managed BT sidecar, without importing native code."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from .bt_network import PROTOCOL, valid_host_version
from .bt_transfer import no_reparse, safe_relative

RUNTIME_FILES = frozenset({
    "BtEngineHost.exe", "libtorrent/__init__.pyd", "python312.dll",
    "_bz2.pyd", "_ctypes.pyd", "_decimal.pyd", "_hashlib.pyd", "_lzma.pyd", "_queue.pyd",
    "_socket.pyd", "_uuid.pyd", "_wmi.pyd", "select.pyd", "unicodedata.pyd",
    "libcrypto-3-x64.dll", "libffi-8.dll", "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll",
})
NOTICES = frozenset({"licenses/libtorrent.txt", "licenses/python.txt", "licenses/native-notices.txt"})


def verify_component(directory):
    """Fail closed on missing/extra files, links, incompatible identity or hashes."""
    directory = no_reparse(Path(directory).absolute())
    try:
        manifest = no_reparse(directory / "inventory.json")
        if manifest.stat().st_size > 128 * 1024:
            raise ValueError()
        value = json.loads(manifest.read_text(encoding="utf-8"))
        if (value.get("schema") != 1 or value.get("component") != "bt_host"
                or value.get("protocol") != PROTOCOL or not valid_host_version(value.get("host_version"))
                or value.get("libtorrent") != "2.1.1.0" or value.get("python") != "3.12.14"
                or not re.fullmatch("[0-9a-f]{64}", value.get("source_snapshot_sha256", ""))):
            raise ValueError()
        records = value["files"]
        expected = RUNTIME_FILES | NOTICES
        if not isinstance(records, list) or len(records) != len(expected):
            raise ValueError()
        seen = set()
        for item in records:
            name = safe_relative(item["path"])
            if name not in expected or name in seen:
                raise ValueError()
            seen.add(name)
            path = no_reparse(directory / name)
            if (type(item["bytes"]) is not int or item["bytes"] <= 0
                    or path.stat().st_size != item["bytes"]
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
