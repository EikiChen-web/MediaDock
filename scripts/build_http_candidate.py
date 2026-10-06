"""Build a fresh HTTP candidate and verify its application-owned sidecar tools."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv/Scripts/python.exe"
sys.path.insert(0, str(ROOT / "src"))
from mediadock.release_staging import _prepare_tools, stage_release, sha256_file
from mediadock.version import WINDOWS_VERSION


def run(arguments, *, env=None, timeout=30):
    return subprocess.run([str(a) for a in arguments], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, check=True).stdout.strip()


def snapshot():
    names = run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"]).split("\0")
    files = [{"path": name, "bytes": (ROOT / name).stat().st_size, "sha256": sha256_file(ROOT / name)}
             for name in sorted(set(names) - {""})]
    raw = json.dumps(files, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return {"sha256": hashlib.sha256(raw).hexdigest(), "files": files}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9]{4,16}", args.id):
        raise ValueError("Candidate id must be 4-16 lowercase letters/digits")
    evidence = ROOT / ".cache" / ("p1c-build-" + args.id)
    output = ROOT / ".cache/nuitka/work" / ("p1c-" + args.id)
    candidate = ROOT / "dist/candidates" / ("MediaDock-HTTP-P1C-RC1-" + args.id)
    if any(p.exists() for p in (evidence, output, candidate)):
        raise FileExistsError("Fresh evidence, compiler output and candidate paths are required")
    if run(["git", "branch", "--show-current"]) != "feature/aria2-http":
        raise RuntimeError("Unexpected branch")
    run(["git", "diff", "--check"])
    if run(["git", "status", "--porcelain"]):
        raise RuntimeError("Phase 1C RC1 requires a clean committed source tree")
    head = run(["git", "rev-parse", "HEAD"])
    baseline = json.loads(run(["git", "show", "9e5befbc5ee9caf3360ebdad403dc252d440ab87:tools/manifest.json"]))
    source_manifest = ROOT / "tools/manifest.json"
    current = json.loads(source_manifest.read_text(encoding="utf-8"))
    if [item for item in current["tools"] if item["key"] != "aria2"] != baseline["tools"]:
        raise RuntimeError("An existing media-tool input record changed")
    prepared = _prepare_tools(ROOT / "tools", source_manifest)
    aria2 = next(t for t in prepared if t.spec.name == "aria2")
    if aria2.version != "1.37.0" or aria2.sha256 != "be2099c214f63a3cb4954b09a0becd6e2e34660b886d4c898d260febfe9d70c2":
        raise RuntimeError("aria2 input identity mismatch")
    if aria2.source_path.stat().st_size != 5649408:
        raise RuntimeError("aria2 binary size mismatch")
    if run([aria2.source_path, "--version"]).splitlines()[0] != "aria2 version 1.37.0":
        raise RuntimeError("aria2 actual version mismatch")
    before = snapshot()
    if args.check:
        print(json.dumps({"preflight": "PASS", "commit": head, "source_snapshot": before["sha256"], "candidate": str(candidate)}))
        return 0

    evidence.mkdir()
    output.mkdir(parents=True)
    temp = evidence / "temp"
    temp.mkdir()
    def save(name, value):
        (evidence / name).write_text(json.dumps(value, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    save("source-before.json", before)
    child = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX", "MEDIADOCK_PROJECT_ROOT", "QT_QPA_PLATFORM"):
        child.pop(key, None)
    child.update(TEMP=str(temp), TMP=str(temp), PYTHONPATH=str(ROOT / "src"),
                 MEDIADOCK_DATA_DIR=str(evidence / "data"), NUITKA_CACHE_DIR=str(ROOT / ".cache/nuitka"),
                 PYTHONNOUSERSITE="1")
    command = [str(PYTHON), "-B", "-m", "nuitka", "--mode=onefile", "--assume-yes-for-downloads",
               "--mingw64", "--enable-plugin=pyside6", "--include-qt-plugins=qml", "--windows-console-mode=disable",
               f"--windows-icon-from-ico={ROOT / 'src/mediadock/resources/icons/mediadock.ico'}",
               "--company-name=MediaDock", "--product-name=MediaDock", "--file-description=MediaDock downloader",
               f"--file-version={WINDOWS_VERSION}", f"--product-version={WINDOWS_VERSION}", f"--output-dir={output}",
               "--output-filename=MediaDock.exe", f"--include-data-dir={ROOT / 'src/mediadock/qml'}=mediadock/qml",
               f"--include-data-dir={ROOT / 'src/mediadock/resources'}=mediadock/resources",
               "--nofollow-import-to=pytest,coverage", "--remove-output", str(ROOT / "src/mediadock/main.py")]
    state = {"commit": head, "source_snapshot_sha256": before["sha256"], "candidate": str(candidate),
             "started_utc": datetime.now(timezone.utc).isoformat(), "status": "BUILDING"}
    save("result.json", state)
    save("build-command.json", {"arguments": command, "PATH_unchanged": child.get("PATH") == os.environ.get("PATH")})
    print(json.dumps(state), flush=True)
    try:
        with (evidence / "build.log").open("xb") as log:
            subprocess.run(command, cwd=ROOT, env=child, stdout=log, stderr=subprocess.STDOUT, check=True)
        if snapshot() != before or run(["git", "rev-parse", "HEAD"]) != head:
            raise RuntimeError("Source changed during build")
        fresh = output / "MediaDock.exe"
        stage_release(executable=fresh, tool_root=ROOT / "tools", source_manifest=source_manifest, release_dir=candidate)
        manifest = json.loads((candidate / "tools/manifest.json").read_text(encoding="utf-8"))
        versions = []
        for tool in manifest["tools"]:
            path = candidate / tool["relative_path"]
            if sha256_file(path) != tool["sha256"]:
                raise RuntimeError("Staged tool hash mismatch: " + tool["name"])
            flag = "-version" if tool["name"] in {"ffmpeg", "ffprobe"} else "--version"
            line = run([path, flag], env=child).splitlines()[0]
            if tool["version"] not in line:
                raise RuntimeError("Staged tool version mismatch: " + tool["name"])
            versions.append({**tool, "version_output": line})
        if sha256_file(fresh) != sha256_file(candidate / "MediaDock.exe"):
            raise RuntimeError("Staged EXE hash mismatch")
        files = [{"path": p.relative_to(candidate).as_posix(), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
                 for p in sorted(candidate.rglob("*")) if p.is_file()]
        save("package-files.json", files)
        state.update(status="BUILD_STAGING_PASS", finished_utc=datetime.now(timezone.utc).isoformat(),
                     exe_bytes=fresh.stat().st_size, exe_sha256=sha256_file(fresh),
                     manifest_sha256=sha256_file(candidate / "tools/manifest.json"), tools=versions)
        save("result.json", state)
        print(json.dumps(state), flush=True)
    except Exception as exc:
        state.update(status="FAILED", failure=type(exc).__name__ + ": " + str(exc))
        save("result.json", state)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
