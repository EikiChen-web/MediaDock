"""Fetch the pinned official development input; never touches release packages."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import subprocess
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.37.0"
ASSET = "aria2-1.37.0-win-64bit-build1.zip"
SOURCE = f"https://github.com/aria2/aria2/releases/download/release-{VERSION}/{ASSET}"


def main() -> None:
    destination = ROOT / "tools" / "aria2"
    if destination.exists():
        raise SystemExit("tools/aria2 already exists; refusing to overwrite")
    request = urllib.request.Request(
        f"https://api.github.com/repos/aria2/aria2/releases/tags/release-{VERSION}",
        headers={"User-Agent": "MediaDock-development"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        release = json.load(response)
    assert release["tag_name"] == f"release-{VERSION}"
    assert not release["draft"] and not release["prerelease"]
    assets = [item for item in release["assets"] if item["name"] == ASSET]
    assert len(assets) == 1 and assets[0]["browser_download_url"] == SOURCE
    asset = assets[0]
    assert 0 < asset["size"] < 10_000_000
    with urllib.request.urlopen(SOURCE, timeout=60) as response:
        assert response.url.startswith("https://")
        payload = response.read(asset["size"] + 1)
    assert len(payload) == asset["size"]
    digest = hashlib.sha256(payload).hexdigest()
    if asset.get("digest"):
        assert asset["digest"] == "sha256:" + digest
    archive = zipfile.ZipFile(io.BytesIO(payload))
    prefix = ASSET.removesuffix(".zip") + "/"
    members = []
    for item in archive.infolist():
        assert item.filename.startswith(prefix)
        relative = Path(item.filename[len(prefix):])
        assert not relative.anchor and not relative.root and not relative.drive
        assert not relative.is_absolute() and ".." not in relative.parts
        assert (destination / relative).resolve().is_relative_to(destination.resolve())
        assert not any(":" in part for part in relative.parts)
        assert (item.external_attr >> 16) & 0o170000 != 0o120000
        if not item.is_dir():
            members.append((item, relative))
    assert sum(item.file_size for item, _ in members) < 30_000_000
    assert any(str(path) == "aria2c.exe" for _, path in members)
    destination.mkdir()
    for item, relative in members:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(archive.read(item))
    binary = destination / "aria2c.exe"
    output = subprocess.run([str(binary), "--version"], check=True,
                            capture_output=True, text=True, timeout=10).stdout
    assert output.startswith("aria2 version 1.37.0")
    metadata = {
        "schema_version": 1, "key": "aria2", "version": VERSION,
        "path": "tools/aria2/aria2c.exe", "asset": ASSET,
        "source_url": SOURCE, "size_bytes": len(payload), "sha256": digest,
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "upstream_asset_digest": asset.get("digest"),
        "verification": "Official GitHub HTTPS release metadata and size; locally computed hashes are acquisition/copy identities, not an upstream signature.",
        "version_output": output,
        "notices": sorted(str(path).replace("\\", "/") for _, path in members if path.suffix.lower() != ".exe"),
    }
    with (ROOT / "tools" / "aria2-input.json").open("x", encoding="utf-8") as stream:
        json.dump(metadata, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(metadata, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
