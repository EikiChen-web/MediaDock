"""Build a clean, frozen GUI and a fresh native BT sidecar in one candidate."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mediadock.core.bt_component import RUNTIME_FILES, verify_component
from mediadock.core.bt_network import HOST_VERSION, PROTOCOL
from mediadock.version import APP_VERSION, RELEASE_LABEL, WINDOWS_VERSION
from mediadock.release_staging import _prepare_tools, stage_release, sha256_file
from mediadock.services.owned_process_job import OwnedProcessJob
from verify_bt_public import finish_job

BASELINE = "ece3ab0b0a57d09c66d084e109a761f3c6384e66"
PYTHON = ROOT / ".venv/Scripts/python.exe"
NATIVE = ROOT / ".cache/bt2a/venv/Lib/site-packages/libtorrent/__init__.cp312-win_amd64.pyd"


def run(arguments, *, env=None, timeout=30):
    return subprocess.run([str(v) for v in arguments], cwd=ROOT, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="strict", timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW, check=True).stdout.strip()


def snapshot():
    names = run(["git", "ls-files", "--cached", "-z"]).split("\0")
    files = [{"path": name, "bytes": (ROOT / name).stat().st_size, "sha256": sha256_file(ROOT / name)}
             for name in sorted(set(names) - {""})]
    raw = json.dumps(files, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return {"sha256": hashlib.sha256(raw).hexdigest(), "files": files}


def compiler_command(command):
    if command[:4] != [str(PYTHON), "-B", "-m", "nuitka"]:
        raise ValueError("Unexpected compiler invocation")
    return [str(ROOT / ".runtime/python/python.exe"), "-B", "-c",
        "import sys,runpy; assert sys.stdin.buffer.readline(4)==b'GO\\n'; "
        "sys.argv=['nuitka',*sys.argv[1:]]; runpy.run_module('nuitka',run_name='__main__',alter_sys=True)", *command[4:]]


def compile_owned(command, env, output):
    env = dict(env)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / ".venv/Lib/site-packages"), env["PYTHONPATH"]])
    with output.open("xb") as log:
        process = subprocess.Popen(compiler_command(command), cwd=ROOT, env=env,
                                   stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            job = OwnedProcessJob(process)
        except Exception:
            process.kill()
            process.wait(timeout=10)
            raise
        try:
            process.stdin.write(b"GO\n")
            process.stdin.flush()
            process.stdin.close()
            code = process.wait(timeout=1800)
            cleanup = finish_job(job, process, False)
            if cleanup["active_before_cleanup"]:
                raise RuntimeError("Compiler left an active child process")
        except subprocess.TimeoutExpired:
            finish_job(job, process, True)
            raise
        finally:
            job.close()
            process.wait(timeout=10)
            if not process.stdin.closed:
                process.stdin.close()
    if code:
        raise RuntimeError("Compiler failed; see retained build log")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--rc", choices=["RC1", "RC2", "RC3", "RC4", "RC5", "RC6", "RC7", "RC8", "RC9"], default="RC1")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9]{4,20}", args.id):
        raise ValueError("Fresh 4-20 character alphanumeric ID required")
    evidence = ROOT / ".cache/btux" / ("build" + args.id)
    candidate = ROOT / "dist/candidates" / ("MediaDock-BT-UX-Beta2-" + args.rc + "-" + args.id)
    if evidence.exists() or candidate.exists():
        raise FileExistsError("Fresh build/evidence/candidate paths required")
    expected_branch = "feature/bt-file-management" if args.rc == "RC9" else "feature/bt-download-ux"
    if run(["git", "branch", "--show-current"]) != expected_branch:
        raise RuntimeError("Unexpected branch")
    run(["git", "diff", "--check"])
    if run(["git", "status", "--porcelain"]):
        raise RuntimeError("A clean committed Beta2 tree is required")
    head = run(["git", "rev-parse", "HEAD"])
    baseline = {"RC1": BASELINE, "RC2": "ff98098673ac10b0c375336942d0e7be466a4f57",
                "RC3": "2c489603df4e0ec68ed7bf45509ec45648c9c62f",
                "RC4": "f994cdb9244fb3252f0578b03c7e7a8eecf61f1e",
                "RC5": "b6ff6a5991598844f0528d08c45bc54bac4a782b",
                "RC6": "b0eb84425e4645a3c7c13896523a9817fafbf4a8",
                "RC7": "7376bae1f353484f37cf5697cc875e8ef43e3ca8",
                "RC8": "531b01282b15249a1c051095229d18e5428021d2",
                "RC9": "8b8eb7a3c485190a0fe3fff032237acd5f77942e"}[args.rc]
    run(["git", "merge-base", "--is-ancestor", baseline, head])
    source_manifest = ROOT / "tools/manifest.json"
    baseline_manifest = run(["git", "show", baseline + ":tools/manifest.json"])
    if json.loads(baseline_manifest) != json.loads(source_manifest.read_text(encoding="utf-8")):
        raise RuntimeError("Existing bundled tool metadata changed")
    prepared = _prepare_tools(ROOT / "tools", source_manifest)
    lock = json.loads((ROOT / "docs/libtorrent-native-lock.json").read_text(encoding="utf-8"))
    if NATIVE.stat().st_size != lock["native_extension_bytes"] or sha256_file(NATIVE) != lock["native_extension_sha256"]:
        raise RuntimeError("Native dependency lock mismatch")
    if run([PYTHON, "-B", "-c", "import sys; print(sys.version.split()[0])"]) != "3.12.14":
        raise RuntimeError("Python version mismatch")
    toolchain = json.loads(run([PYTHON, "-B", "-c",
        "import importlib.metadata as m,json; print(json.dumps({n:m.version(n) for n in ('Nuitka','PySide6')}))"]))
    if toolchain != {"Nuitka": "4.1.3", "PySide6": "6.11.1"}:
        raise RuntimeError("GUI compiler/runtime version mismatch")
    before = snapshot()
    runtime_inputs = {p.relative_to(ROOT).as_posix(): sha256_file(p) for p in (
        NATIVE, ROOT / ".runtime/python/python312.dll", ROOT / ".runtime/python/LICENSE.txt")}
    if args.check:
        print(json.dumps({"preflight": "PASS", "commit": head, "snapshot": before["sha256"],
                          "candidate": str(candidate), "toolchain": toolchain}))
        return
    evidence.mkdir(parents=True)
    host_output, gui_output = evidence / "host", evidence / "gui"
    host_output.mkdir()
    gui_output.mkdir()
    temp = evidence / "temp"
    temp.mkdir()
    def save(name, value):
        (evidence / name).write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    def unchanged():
        if snapshot() != before or run(["git", "status", "--porcelain"]) or run(["git", "rev-parse", "HEAD"]) != head:
            raise RuntimeError("Frozen source changed during build")
        if any(sha256_file(ROOT / p) != sha for p,sha in runtime_inputs.items()):
            raise RuntimeError("Frozen native runtime input changed")
    save("source-before.json", before)
    save("runtime-inputs.json", runtime_inputs)
    state = {"status": "BUILDING", "baseline_commit": baseline, "commit": head,
        "gui_source_snapshot_sha256": before["sha256"], "host_source_snapshot_sha256": before["sha256"],
        "started_utc": datetime.now(timezone.utc).isoformat(), "candidate": str(candidate), "toolchain": toolchain,
        "native_extension_sha256": lock["native_extension_sha256"], "native_extension_bytes": lock["native_extension_bytes"]}
    state.update(app_version=APP_VERSION, release_label=RELEASE_LABEL, windows_version=WINDOWS_VERSION,
                 host_version=HOST_VERSION, ipc_protocol=PROTOCOL)
    save("result.json", state)
    child = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX", "QT_QPA_PLATFORM", "MEDIADOCK_BT_HOST", "MEDIADOCK_BT_PYTHON"):
        child.pop(key, None)
    child.update(TEMP=str(temp), TMP=str(temp), NUITKA_CACHE_DIR=str(ROOT / ".cache/nuitka"),
                 PYTHONNOUSERSITE="1", MEDIADOCK_DATA_DIR=str(evidence / "data"))
    host_env = dict(child, PYTHONPATH=os.pathsep.join([str(ROOT / "src"), str(NATIVE.parents[1])]))
    host_command = [str(PYTHON), "-B", "-m", "nuitka", "--mode=standalone", "--mingw64",
        "--assume-yes-for-downloads", "--windows-console-mode=force", f"--output-dir={host_output}",
        f"--file-version={WINDOWS_VERSION}", f"--product-version={WINDOWS_VERSION}",
        "--output-filename=BtEngineHost.exe", "--include-package=libtorrent", "--nofollow-import-to=pytest,PySide6",
        f"--report={evidence / 'host-compilation.xml'}", "--remove-output", str(ROOT / "src/mediadock/bt_host.py")]
    gui_env = dict(child, PYTHONPATH=str(ROOT / "src"))
    gui_command = [str(PYTHON), "-B", "-m", "nuitka", "--mode=onefile", "--mingw64", "--assume-yes-for-downloads",
        "--enable-plugin=pyside6", "--include-qt-plugins=qml", "--windows-console-mode=disable",
        f"--windows-icon-from-ico={ROOT / 'src/mediadock/resources/icons/mediadock.ico'}",
        "--company-name=MediaDock", "--product-name=MediaDock", "--file-description=MediaDock downloader",
        f"--file-version={WINDOWS_VERSION}", f"--product-version={WINDOWS_VERSION}", f"--output-dir={gui_output}",
        "--output-filename=MediaDock.exe", f"--include-data-dir={ROOT / 'src/mediadock/qml'}=mediadock/qml",
        f"--include-data-dir={ROOT / 'src/mediadock/resources'}=mediadock/resources",
        "--nofollow-import-to=pytest,coverage,libtorrent", f"--report={evidence / 'gui-compilation.xml'}",
        "--remove-output", str(ROOT / "src/mediadock/main.py")]
    save("build-commands.json", {"host": host_command, "gui": gui_command,
        "host_actual": compiler_command(host_command), "gui_actual": compiler_command(gui_command),
        "compiler_site_packages": str(ROOT / ".venv/Lib/site-packages"),
        "PATH_unchanged": host_env.get("PATH") == gui_env.get("PATH") == os.environ.get("PATH")})
    try:
        compile_owned(host_command, host_env, evidence / "host-build.log")
        unchanged()
        component = host_output / "bt_host.dist"
        actual = {p.relative_to(component).as_posix() for p in component.rglob("*") if p.is_file()}
        if actual != RUNTIME_FILES:
            raise RuntimeError("Native output file set differs from managed component allowlist")
        if sha256_file(component / "libtorrent/__init__.pyd") != lock["native_extension_sha256"]:
            raise RuntimeError("Built native extension identity mismatch")
        prior_runtime = json.loads((ROOT / "docs/libtorrent-host-files.json").read_text(encoding="utf-8"))
        for record in prior_runtime["files"]:
            if record["path"] == "BtEngineHost.exe":
                continue
            path = component / record["path"]
            if path.stat().st_size != record["bytes"] or sha256_file(path) != record["sha256"]:
                raise RuntimeError("Locked native runtime dependency changed")
        notices = component / "licenses"
        notices.mkdir()
        shutil.copy2(ROOT / "docs/libtorrent-COPYING.txt", notices / "libtorrent.txt")
        shutil.copy2(ROOT / "docs/bt-notices/python.txt", notices / "python.txt")
        text = (ROOT / "docs/bt-notices/origins.txt").read_text(encoding="utf-8")
        for name in ("boost", "openssl", "libffi", "liblzma", "nuitka-runtime", "nuitka-license", "nuitka-notice"):
            text += "\n\n=== " + name + " ===\n" + (ROOT / "docs/bt-notices" / (name + ".txt")).read_text(encoding="utf-8")
        (notices / "native-notices.txt").write_text(text, encoding="utf-8")
        files = [{"path": p.relative_to(component).as_posix(), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
            for p in sorted(component.rglob("*")) if p.is_file()]
        inventory = {"schema": 1, "component": "bt_host", "protocol": PROTOCOL, "host_version": HOST_VERSION,
            "libtorrent": "2.1.1.0", "python": "3.12.14", "source_snapshot_sha256": before["sha256"],
            "commit": head, "files": files}
        (component / "inventory.json").write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
        verify_component(component)
        compile_owned(gui_command, gui_env, evidence / "gui-build.log")
        unchanged()
        fresh = gui_output / "MediaDock.exe"
        stage_release(executable=fresh, tool_root=ROOT / "tools", source_manifest=source_manifest,
                      release_dir=candidate, bt_component=component)
        release_notes = ROOT / ("release-notes-" + RELEASE_LABEL + ".md")
        shutil.copy2(release_notes, candidate / release_notes.name)
        if sha256_file(release_notes) != sha256_file(candidate / release_notes.name):
            raise RuntimeError("Release notes staging identity mismatch")
        verify_component(candidate / "tools/bt_host")
        manifest = json.loads((candidate / "tools/manifest.json").read_text(encoding="utf-8"))
        versions = []
        for item in manifest["tools"]:
            path = candidate / item["relative_path"]
            if sha256_file(path) != item["sha256"]:
                raise RuntimeError("Staged tool hash mismatch")
            flag = "-version" if item["name"] in {"ffmpeg", "ffprobe"} else "--version"
            line = run([path, flag], env=child).splitlines()[0]
            if item["version"] not in line:
                raise RuntimeError("Tool version mismatch")
            versions.append({**item, "version_output": line})
        if sha256_file(candidate / "MediaDock.exe") != sha256_file(fresh):
            raise RuntimeError("GUI staging identity mismatch")
        files = [{"path": p.relative_to(candidate).as_posix(), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
            for p in sorted(candidate.rglob("*")) if p.is_file()]
        save("package-files.json", files)
        unchanged()
        host = candidate / "tools/bt_host/BtEngineHost.exe"
        state.update(status="BUILD_STAGING_PASS", finished_utc=datetime.now(timezone.utc).isoformat(),
            exe_bytes=fresh.stat().st_size, exe_sha256=sha256_file(fresh),
            host_bytes=host.stat().st_size, host_sha256=sha256_file(host),
            manifest_sha256=sha256_file(candidate / "tools/manifest.json"),
            inventory_sha256=sha256_file(candidate / "tools/bt_host/inventory.json"), tools=versions)
        state.update(release_notes=release_notes.name, release_notes_sha256=sha256_file(release_notes))
        save("result.json", state)
        print(json.dumps(state), flush=True)
    except BaseException as error:
        state.update(status="FAILED", failure=type(error).__name__ + ": " + str(error))
        save("result.json", state)
        raise


if __name__ == "__main__":
    main()
