"""Hash-bound Beta2 demo coordinator; generated data is isolated and retained."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from bt_demo import process_handle
from btux_support import atomic_json
from btux_human import human_sanity
from verify_bt_dependency import Child
from verify_bt_public import finish_job
from mediadock.services.owned_process_job import OwnedProcessJob


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def package(binding, expected):
    path = Path(binding).resolve()
    if not re.fullmatch("[0-9a-f]{64}", expected) or digest(path) != expected:
        raise ValueError("Demo binding hash mismatch")
    value = json.loads(path.read_text(encoding="utf-8"))
    candidate = Path(value["candidate"]).resolve()
    if (candidate.parent != (ROOT / "dist/candidates").resolve()
            or not re.fullmatch(r"MediaDock-BT-UX-Beta2-RC[12345678]-[a-z0-9]{4,20}", candidate.name)):
        raise ValueError("Only this Beta2 candidate family is allowed")
    seen = set()
    for record in value["files"]:
        member = (candidate / record["path"]).resolve()
        if not member.is_relative_to(candidate) or record["path"] in seen:
            raise ValueError("Unsafe or duplicate package member")
        seen.add(record["path"])
        if member.stat().st_size != record["bytes"] or digest(member) != record["sha256"]:
            raise ValueError("Candidate member identity mismatch")
    actual = {p.relative_to(candidate).as_posix() for p in candidate.rglob("*") if p.is_file()}
    if actual != seen:
        raise ValueError("Candidate file set changed")
    from mediadock.core.bt_component import verify_component
    inventory = verify_component(candidate / "tools/bt_host")
    if (inventory["commit"] != value["commit"] or inventory["host_version"] != "0.3.0-beta2"
            or inventory["source_snapshot_sha256"] != value["source_snapshot_sha256"]):
        raise ValueError("Candidate commit/version binding mismatch")
    return candidate


def state(work):
    return json.loads((work / "status.json").read_text(encoding="utf-8"))


def live(work):
    value = state(work)
    if value["state"] != "running" or time.time()-value["heartbeat"] > 5:
        raise ValueError("Demo coordinator is not live")
    kernel, handle, _ = process_handle(value["pid"], value["creation"])
    if kernel.WaitForSingleObject(handle, 0) != 258:
        kernel.CloseHandle(handle)
        raise ValueError("Demo coordinator exited")
    return value, kernel, handle


def database_sample(path):
    if not path.exists():
        return []
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.05) as connection:
        values = connection.execute("SELECT id,status,downloaded_bytes,speed,raw_options_json,updated_at FROM tasks ORDER BY created_at,id").fetchall()
    result = []
    for identity, status, downloaded, speed, encoded, updated in values:
        raw = json.loads(encoded)
        bt = raw.get("bt", {})
        config = bt.get("trackers", {})
        result.append({"id": identity, "status": status, "bytes": downloaded, "speed": speed,
            "category": "bt" if bt else "file" if "file_transfer" in raw else "video",
            "hashes": bt.get("hashes"), "phase": bt.get("phase"), "attempt": bt.get("attempt"),
            "updated_at": updated, "peers": bt.get("connected_peers"), "uploaded": bt.get("uploaded"),
            "updated_age": time.time()-datetime.fromisoformat(updated).timestamp(),
            "profile_generation": bt.get("profile", {}).get("generation"),
            "resume_generation": bt.get("resume_generation"), "tracker_revision": config.get("revision"),
            "tracker_applied": config.get("applied_revision"),
            "tracker_ids": [r["id"] for r in config.get("effective", [])],
            "wait_reason": raw.get("wait_reason", "")})
    return result


def run(args, work):
    work.mkdir()
    data, temp = work / "data", work / "temp"
    data.mkdir(); temp.mkdir(); (data / "downloads").mkdir()
    from mediadock.services.settings_service import SettingsService
    settings = SettingsService(data / "settings.json", defaults={"download_directory": str(data / "downloads"),
        "archive_directory": str(data / "archives")})
    for key, value in {"tool_updates": {"check_on_startup": False, "auto_install": False, "frequency": "daily", "yt_dlp_channel": "stable"},
        "cookie_mode": "none", "site_cookie_modes": {"youtube": "none", "generic": "none"},
        "archive_enabled": False, "sleep_requests": 0, "sleep_interval_min": 0, "sleep_interval_max": 0}.items():
        settings.set(key, value)
    settings.save()
    candidate = None if args.source else package(args.binding, args.binding_sha256)
    env = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX", "QT_QPA_PLATFORM", "MEDIADOCK_BT_HOST", "MEDIADOCK_BT_PYTHON", "MEDIADOCK_PROJECT_ROOT"):
        env.pop(key, None)
    env.update(MEDIADOCK_DATA_DIR=str(data), TEMP=str(temp), TMP=str(temp), PYTHONNOUSERSITE="1")
    native = ROOT / ".cache/bt2a/venv/Scripts/python.exe"
    fixture_command = [str(native), "-B", str(ROOT / "scripts/btux_fixture.py"), "--root", str(work / "fixture")]
    if candidate is not None and "-RC3-" in candidate.name:
        fixture_command.extend(["--healthy", "4"])
    fixture = Child(fixture_command, ROOT, env)
    fixture.process.stdin.reconfigure(newline="\n")
    token = uuid4().hex
    kernel, handle, creation = process_handle(os.getpid()); kernel.CloseHandle(handle)
    record = {"state": "starting", "pid": os.getpid(), "creation": creation, "token": token,
              "data": str(data), "temp": str(temp), "source": args.source}
    gui, job, output = None, None, None
    launches = []
    seen = ""
    forced = False
    def publish():
        record.update(heartbeat=time.time(), gui_running=gui is not None and gui.poll() is None, launches=launches)
        atomic_json(work / "status.json", record)
    def start_gui():
        nonlocal gui, job, output
        if gui is not None and gui.poll() is None:
            return
        if job is not None:
            cleanup = finish_job(job, gui, False)
            job.close(); output.close()
            launches[-1].update(exit=gui.returncode, cleanup=cleanup)
            if cleanup["active_before_cleanup"] or gui.returncode:
                raise RuntimeError("Previous GUI did not exit normally")
        child = dict(env)
        if args.source:
            child.update(PYTHONPATH=str(ROOT / "src"), MEDIADOCK_PROJECT_ROOT=str(ROOT), MEDIADOCK_BT_PYTHON=str(native))
            command = [str(ROOT / ".venv/Scripts/python.exe"), "-B", "-m", "mediadock.main"]
        else:
            current = package(args.binding, args.binding_sha256)
            command = [str(current / "MediaDock.exe")]
        output = (work / ("gui-"+str(len(launches))+".log")).open("xb")
        bootstrap = ("import sys,subprocess; assert sys.stdin.buffer.readline(4)==b'GO\\n'; "
                     "sys.exit(subprocess.call("+repr(command)+",stdin=subprocess.DEVNULL))")
        wrapper = [str(ROOT / ".runtime/python/python.exe"), "-I", "-B", "-c", bootstrap]
        gui = subprocess.Popen(wrapper, cwd=ROOT if args.source else candidate, env=child,
            stdin=subprocess.PIPE, stdout=output, stderr=output, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            job = OwnedProcessJob(gui)
        except Exception:
            gui.kill(); gui.wait(timeout=10); output.close(); raise
        gui.stdin.write(b"GO\n"); gui.stdin.flush(); gui.stdin.close()
        k, h, c = process_handle(gui.pid); k.CloseHandle(h)
        launches.append({"pid": gui.pid, "creation": c, "command": command, "started": time.monotonic()})
    try:
        publish()
        fixture.process.stdin.write("GO\n"); fixture.process.stdin.flush()
        ready = fixture.until(lambda e: e["event"] == "ready", timeout=90)
        record.update(state="running", demo=ready)
        human_path = human_sanity(work, ready, candidate=candidate or "source", binding_sha256=args.binding_sha256, demo_id=args.id)
        record["human_sanity"] = str(human_path)
        print("HUMAN-SANITY: " + str(human_path), flush=True)
        start_gui(); publish()
        deadline = time.monotonic()+1800
        with (work / "timeline.jsonl").open("x", encoding="utf-8") as timeline:
            while time.monotonic() < deadline:
                if fixture.process.poll() is not None:
                    raise RuntimeError("Owned fixture exited unexpectedly")
                control = work / "control.json"
                try: request = json.loads(control.read_text(encoding="utf-8"))
                except (OSError, ValueError): request = {}
                if request.get("token") == token and request.get("nonce") != seen:
                    seen = request["nonce"]
                    if request.get("op") == "stop": break
                    if request.get("op") == "gui": start_gui()
                if gui is not None and gui.poll() is not None and job is not None:
                    cleanup = finish_job(job, gui, False)
                    job.close(); job = None; output.close(); output = None
                    launches[-1].update(exit=gui.returncode, cleanup=cleanup)
                    if gui.returncode or cleanup["active_before_cleanup"]:
                        raise RuntimeError("GUI or child did not exit normally")
                try:
                    rows = database_sample(data / "mediadock.db")
                except sqlite3.OperationalError:
                    rows = None
                traffic_file = work / "fixture/traffic.json"
                try: traffic = json.loads(traffic_file.read_text(encoding="utf-8"))
                except (OSError, ValueError): traffic = None
                sample = {"at": time.monotonic(), "tasks": rows, "seed_traffic": traffic}
                timeline.write(json.dumps(sample)+"\n"); timeline.flush()
                record["latest"] = sample
                publish(); time.sleep(.5)
    except BaseException as error:
        record["error_type"] = type(error).__name__
        raise
    finally:
        cleanup_errors = []
        try:
            if gui is not None and gui.poll() is None:
                forced = True
                cleanup = finish_job(job, gui, True)
                launches[-1].update(exit=gui.returncode, cleanup=cleanup)
            if job is not None:
                try:
                    if not forced:
                        cleanup = finish_job(job, gui, False)
                        launches[-1].update(exit=gui.returncode, cleanup=cleanup)
                        if gui.returncode or cleanup["terminated"]:
                            raise RuntimeError("GUI did not exit normally")
                finally:
                    job.close(); job = None
        except Exception as error:
            cleanup_errors.append(type(error).__name__)
        finally:
            if job is not None: job.close()
            if output is not None: output.close()
        try: fixture.close()
        except Exception as error: cleanup_errors.append(type(error).__name__)
        record.update(state="failed" if cleanup_errors or "error_type" in record else "stopped",
            cleanup_errors=cleanup_errors, forced_gui_cleanup=forced, fixture_exit=fixture.process.returncode)
        publish()
        if cleanup_errors: raise RuntimeError("Demo cleanup failed; see retained status")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["run", "gui", "stop", "status"])
    parser.add_argument("--id", required=True)
    parser.add_argument("--source", action="store_true")
    parser.add_argument("--binding")
    parser.add_argument("--binding-sha256", default="")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9]{4,20}", args.id):
        raise ValueError("Alphanumeric demo ID required")
    work = ROOT / ".cache/btux" / ("demo"+args.id)
    if args.mode == "run":
        if not args.source and not args.binding:
            raise ValueError("Packaged demo requires a hash-bound package")
        run(args, work)
    elif args.mode == "status":
        print(json.dumps(state(work), indent=2))
    else:
        value, kernel, handle = live(work)
        try:
            atomic_json(work / "control.json", {"token": value["token"], "nonce": uuid4().hex, "op": args.mode})
            if args.mode == "stop" and kernel.WaitForSingleObject(handle, 15000) != 0:
                raise TimeoutError("Owned demo stop did not converge")
            print("Owned demo request accepted: "+args.mode)
        finally:
            kernel.CloseHandle(handle)


if __name__ == "__main__":
    main()
