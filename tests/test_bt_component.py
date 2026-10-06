import hashlib
import json

import pytest

from mediadock.core.bt_component import NOTICES, RUNTIME_FILES, verify_component
from mediadock.core.bt_network import HOST_VERSION, PROTOCOL


def component(root):
    root.mkdir()
    files = []
    for name in sorted(RUNTIME_FILES | NOTICES):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        value = ("fixture " + name).encode()
        path.write_bytes(value)
        files.append({"path": name, "bytes": len(value), "sha256": hashlib.sha256(value).hexdigest()})
    manifest = {"schema": 1, "component": "bt_host", "host_version": HOST_VERSION, "protocol": PROTOCOL,
        "libtorrent": "2.1.1.0", "python": "3.12.14", "source_snapshot_sha256": "a" * 64, "files": files}
    (root / "inventory.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def test_complete_component_inventory_includes_runtime_and_notices(tmp_path):
    root = tmp_path / "component"
    expected = component(root)
    assert verify_component(root) == expected


@pytest.mark.parametrize("damage", ["extra", "missing", "hash", "protocol", "native", "path", "license", "duplicate"])
def test_component_fails_closed_without_system_runtime_fallback(tmp_path, damage):
    root = tmp_path / "component"
    value = component(root)
    if damage == "extra":
        (root / "python.exe").write_bytes(b"unmanaged")
    elif damage == "missing":
        (root / "python312.dll").unlink()
    elif damage == "hash":
        (root / "libtorrent/__init__.pyd").write_bytes(b"tampered")
    elif damage == "protocol":
        value["protocol"] = 1
    elif damage == "native":
        value["libtorrent"] = "2.0.0"
    elif damage == "path":
        value["files"][0]["path"] = "../escape.dll"
    elif damage == "license":
        value["files"] = [f for f in value["files"] if not f["path"].startswith("licenses/")]
    elif damage == "duplicate":
        value["files"][-1] = dict(value["files"][0])
    (root / "inventory.json").write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(RuntimeError, match="BT bundled"):
        verify_component(root)
