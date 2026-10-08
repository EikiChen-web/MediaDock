"""Freeze a complete new Beta2 package inventory for the isolated GUI launcher."""
import argparse
import json
import re

from btux_demo import ROOT, digest, package
from build_bt_candidate import run, snapshot


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--rc", choices=["RC1", "RC2", "RC3", "RC4", "RC5", "RC6", "RC7", "RC8"], default="RC1")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9]{4,20}", args.id): raise ValueError("Fresh candidate ID required")
    result_path = ROOT / ".cache/btux" / ("build"+args.id) / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    candidate = ROOT / "dist/candidates" / ("MediaDock-BT-UX-Beta2-"+args.rc+"-"+args.id)
    assert result["status"] == "BUILD_STAGING_PASS" and result["candidate"] == str(candidate)
    assert run(["git", "rev-parse", "HEAD"]) == result["commit"]
    assert not run(["git", "status", "--porcelain"])
    assert snapshot()["sha256"] == result["gui_source_snapshot_sha256"] == result["host_source_snapshot_sha256"]
    records = [{"path": p.relative_to(candidate).as_posix(), "bytes": p.stat().st_size, "sha256": digest(p)}
               for p in sorted(candidate.rglob("*")) if p.is_file()]
    frozen_files = json.loads((result_path.parent / "package-files.json").read_text(encoding="utf-8"))
    assert records == frozen_files, "Package changed after successful staging"
    by_path = {r["path"]: r for r in records}
    for member, hash_key, size_key in (
        ("MediaDock.exe", "exe_sha256", "exe_bytes"),
        ("tools/bt_host/BtEngineHost.exe", "host_sha256", "host_bytes"),
        ("tools/manifest.json", "manifest_sha256", None),
        ("tools/bt_host/inventory.json", "inventory_sha256", None)):
        assert by_path[member]["sha256"] == result[hash_key]
        if size_key: assert by_path[member]["bytes"] == result[size_key]
    inventory = json.loads((candidate / "tools/bt_host/inventory.json").read_text(encoding="utf-8"))
    assert inventory["source_snapshot_sha256"] == result["host_source_snapshot_sha256"]
    binding = {"candidate": str(candidate), "commit": result["commit"], "files": records,
               "source_snapshot_sha256": result["gui_source_snapshot_sha256"],
               "build_result_sha256": digest(result_path)}
    path = ROOT / ".cache/btux" / (args.id+"-binding.json")
    with path.open("x", encoding="utf-8") as stream: json.dump(binding, stream, indent=2)
    expected = digest(path)
    package(path, expected)
    if args.rc in {"RC2", "RC3"}:
        launcher = path.parent / (args.id + "-human-launcher.cmd")
        command = '@echo off\r\n"' + str(ROOT / ".venv/Scripts/python.exe") + '" -B "' + str(ROOT / "scripts/btux_human_launcher.py") + '" --binding "' + str(path) + '" --binding-sha256 ' + expected + '\r\npause\r\n'
        with launcher.open("x", encoding="utf-8", newline="") as stream:
            stream.write(command)
    print(json.dumps({"binding": str(path), "sha256": expected, "files": len(records)}))


if __name__ == "__main__": main()
