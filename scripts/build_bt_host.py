"""Build only the isolated BT host with the existing MediaDock compiler."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mediadock.services.owned_process_job import OwnedProcessJob
from mediadock.version import WINDOWS_VERSION


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("Alphanumeric build ID required")
    build = ROOT / ".cache/bt2a" / args.id
    build.mkdir()
    temp = build / "temp"
    temp.mkdir()
    source = ROOT / "src/mediadock/bt_host.py"
    def snapshot():
        inputs = [*sorted((ROOT / "src/mediadock").rglob("*.py")), Path(__file__),
                  ROOT / ".cache/bt2a/venv/Lib/site-packages/libtorrent/__init__.cp312-win_amd64.pyd"]
        return {str(path.relative_to(ROOT)): sha(path) for path in inputs}
    before = snapshot()
    env = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX"):
        env.pop(key, None)
    env.update(PYTHONPATH=os.pathsep.join([str(ROOT / "src"), str(ROOT / ".cache/bt2a/venv/Lib/site-packages")]),
               PYTHONNOUSERSITE="1", TEMP=str(temp), TMP=str(temp),
               NUITKA_CACHE_DIR=str(ROOT / ".cache/nuitka"))
    command = [str(ROOT / ".venv/Scripts/python.exe"), "-B", "-m", "nuitka", "--mode=standalone",
               "--mingw64", "--assume-yes-for-downloads", "--windows-console-mode=force",
               f"--file-version={WINDOWS_VERSION}", f"--product-version={WINDOWS_VERSION}",
               f"--output-dir={build}", "--output-filename=BtEngineHost.exe",
               "--include-package=libtorrent", "--nofollow-import-to=pytest,PySide6",
               f"--report={build / 'compilation-report.xml'}", "--remove-output", str(source)]
    (build / "inputs.json").write_text(json.dumps({"command": command, "sha256": before,
        "PATH_unchanged": env.get("PATH") == os.environ.get("PATH")}, indent=2), encoding="utf-8")
    with (build / "build.log").open("xb") as output:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            job = OwnedProcessJob(process)
        except Exception:
            process.kill()
            process.wait(timeout=10)
            raise
        try:
            result = process.wait(timeout=1200)
        finally:
            job.close()
            process.wait(timeout=10)
    if result != 0:
        raise RuntimeError(f"Nuitka failed exit={result}; see build.log")
    if snapshot() != before:
        raise RuntimeError("Build inputs changed")
    package = build / "bt_host.dist"
    if not (package / "BtEngineHost.exe").is_file():
        raise RuntimeError("Standalone host missing")
    files = [{"path": p.relative_to(package).as_posix(), "bytes": p.stat().st_size, "sha256": sha(p)}
             for p in sorted(package.rglob("*")) if p.is_file()]
    (build / "files.json").write_text(json.dumps(files, indent=2), encoding="utf-8")
    print(json.dumps({"build": "PASS", "package": str(package), "files": len(files)}), flush=True)


if __name__ == "__main__":
    main()
